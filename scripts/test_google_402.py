"""402 от Google (кончилась предоплата AI Studio) — переход по цепочке и алерт по своему кошельку (issue #30, инцидент 2026-12-01).

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_google_402.py -q
"""
import asyncio
import logging
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import api_errors  # noqa: E402
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

# Часть 2: полосы — Google (нативная) и Claude API; кошельки раздельные (Google AI Studio / Claude Console).
ARGON_G, NEON_G, HELIUM = (bot.MODELS[k]["id"] for k in ("argon_g", "neon_g", "helium"))
LITE, HAIKU = bot.MODELS["lite"]["id"], bot.MODELS["haiku"]["id"]
DEPLETED = "Your prepayment credits are depleted. Please go to https://ai.studio/projects to manage your project and billing."


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "test-key")   # без ключа звенья своей полосы из цепочки выкидываются
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "test-key")


def google_402():
    return bot._google_status_error(402, DEPLETED, "https://example.invalid")


def claude_balance(status: int = 402):
    """Пустой баланс Claude Console: 402 billing_error (официально) или 400 с текстом про баланс (так его видят пользователи) — с меткой полосы."""
    body = {"type": "error", "error": {"message": "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing",
                                       "type": "billing_error" if status == 402 else "invalid_request_error"}}
    import httpx2
    resp = httpx2.Response(status, request=httpx2.Request("POST", "https://example.invalid"), json=body)
    e = bot.claude_client._make_status_error(f"Error code: {status} - {body}", body=body, response=resp)
    e.lane = api_errors.CLAUDE_LANE
    return e


@pytest.mark.parametrize("next_model", [HAIKU, ARGON_G, NEON_G, None])
def test_google_402_always_switches(next_model):
    assert api_errors.should_fallback(google_402(), next_model=next_model) is True


@pytest.mark.parametrize("status", [402, 400])
@pytest.mark.parametrize("next_model", [LITE, HAIKU, None])
def test_claude_balance_always_switches(status, next_model):
    assert api_errors.should_fallback(claude_balance(status), next_model=next_model) is True
    assert api_errors.is_insufficient_balance(claude_balance(status)) is True


def test_claude_plain_400_is_not_a_balance_problem():
    body = {"error": {"message": "max_tokens: Field required", "type": "invalid_request_error"}}
    import httpx2
    resp = httpx2.Response(400, request=httpx2.Request("POST", "https://example.invalid"), json=body)
    e = bot.claude_client._make_status_error("Error code: 400 - " + str(body), body=body, response=resp)
    e.lane = api_errors.CLAUDE_LANE
    assert api_errors.should_fallback(e) is False and api_errors.is_insufficient_balance(e) is False
    untagged = bot.claude_client._make_status_error("Your credit balance is too low", body=None, response=resp)    # без метки полосы — не баланс Claude
    assert api_errors.is_insufficient_balance(untagged) is False


@pytest.mark.parametrize("google_flag", [None, True])
def test_reason_by_wallet(google_flag):
    assert api_errors.fallback_reason(google_402(), google_flag) == (
        "google_balance", "Google: кончилась предоплата AI Studio (HTTP 402)")
    key, why = api_errors.fallback_reason(claude_balance(402))
    assert key == "claude_balance" and "Claude Console" in why
    assert api_errors.fallback_reason(claude_balance(400))[0] == "claude_balance"


def test_log_names_wallet(caplog):
    with caplog.at_level(logging.ERROR, logger="api_errors"):
        api_errors.log_api_error(google_402(), context_label="t")
        api_errors.log_api_error(claude_balance(), context_label="t")
    google, claude = (r.getMessage() for r in caplog.records)
    assert "ПОПОЛНИ ПРЕДОПЛАТУ Google AI Studio" in google and "Claude" not in google
    assert "ПОПОЛНИ БАЛАНС Claude Console" in claude and "прокси" not in claude and "Google" not in claude


def test_admin_alert_text_and_separate_cooldown(monkeypatch):
    sent = []

    async def notify(text):
        sent.append(text)

    async def user(text):
        pass

    monkeypatch.setattr(api_errors, "_admin_notifier", notify)
    monkeypatch.setattr(api_errors, "_last_balance_alert", {})

    async def run():
        for exc in (google_402(), claude_balance(), google_402(), claude_balance(400)):
            await api_errors.reply_api_error(user, exc, context_label="t")

    asyncio.run(run())
    assert len(sent) == 2                      # по одному на кошелёк, повторы в кулдауне
    assert "Google AI Studio" in sent[0] and "https://aistudio.google.com/billing" in sent[0] and "Claude" not in sent[0]
    assert "Claude Console" in sent[1] and "https://platform.claude.com/spending/billing" in sent[1] and "Google" not in sent[1] and "apitoken" not in sent[1]


@pytest.mark.parametrize("start,links", [(ARGON_G, [ARGON_G, NEON_G, HAIKU]), (HELIUM, [HELIUM, LITE, HAIKU])])
def test_walk_chain(monkeypatch, start, links):
    """Предоплата Google кончилась (402): цепочка идёт по звеньям до двух переходов и уходит в Claude — другой кошелёк."""
    monkeypatch.setattr(bot, "_fallback_until", {})
    monkeypatch.setattr(bot, "_last_fallback_alert", {})
    monkeypatch.setattr(bot, "_fire", lambda coro: coro.close())
    run = bot._FallbackRun(start)
    assert run.advance(google_402(), "dialog") and run.advance(google_402(), "dialog")
    assert run.seq[:len(links)] == links and run.model == links[-1]
    assert not run.advance(google_402(), "dialog")          # дальше звеньев нет — ошибка пробрасывается


def test_haiku_balance_walks_to_google(monkeypatch):
    monkeypatch.setattr(bot, "_fallback_until", {})
    monkeypatch.setattr(bot, "_last_fallback_alert", {})
    monkeypatch.setattr(bot, "_fire", lambda coro: coro.close())
    run = bot._FallbackRun(HAIKU)
    assert run.advance(claude_balance(), "dialog") and run.model == LITE
    assert run.advance(google_402(), "dialog") and run.model == HELIUM
    assert not run.advance(google_402(), "dialog")


def test_max_hops_one_stops_after_first_link(monkeypatch):
    """Автодедуп и обзор (max_hops=1): основная → одно звено, на втором 402 идти некуда — ошибка пробрасывается."""
    monkeypatch.setattr(bot, "_fallback_until", {})
    monkeypatch.setattr(bot, "_last_fallback_alert", {})
    monkeypatch.setattr(bot, "_fire", lambda coro: coro.close())
    run = bot._FallbackRun(HELIUM, True, 1)
    assert run.advance(google_402(), "memory_dedup")
    assert run.model == LITE and not run.advance(google_402(), "memory_dedup")
