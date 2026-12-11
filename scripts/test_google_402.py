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

# 2026-12-11: пула нет — цепочки только из нативных моделей Google. ARGON/SOL/ARGON_G — лишь значения next_model для таблиц api_errors
# (402 ПУЛА переключает, только если следующее звено нативное; пул в боте закрыт, но таблица api_errors прежняя).
ARGON, SOL = "gemini-4-neon", "gpt-6.1-sol"
ARGON_G, NEON_G, FLASH_G = (bot.MODELS[k]["id"] for k in ("argon_g", "neon_g", "flash_g"))
DEPLETED = "Your prepayment credits are depleted. Please go to https://ai.studio/projects to manage your project and billing."


@pytest.fixture(autouse=True)
def google_key(monkeypatch):
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "test-key")   # без ключа нативные звенья из цепочки выкидываются


def google_402():
    return bot._google_status_error(402, DEPLETED, "https://example.invalid")


def pool_402():
    body = {"error": {"message": "insufficient balance", "type": "billing_error"}}
    import httpx2
    resp = httpx2.Response(402, request=httpx2.Request("POST", "https://example.invalid"), json=body)
    return bot.client._make_status_error(f"Error code: 402 - {body}", body=body, response=resp)


@pytest.mark.parametrize("next_model", [SOL, ARGON, ARGON_G, None])
def test_google_402_always_switches(next_model):
    assert api_errors.should_fallback(google_402(), next_model=next_model) is True


@pytest.mark.parametrize("next_model,expected", [(SOL, False), (ARGON, False), (None, False), (ARGON_G, True)])
def test_pool_402_unchanged(next_model, expected):
    assert api_errors.should_fallback(pool_402(), next_model=next_model) is expected


@pytest.mark.parametrize("google_flag", [None, True])
def test_reason_by_wallet(google_flag):
    assert api_errors.fallback_reason(google_402(), google_flag) == (
        "google_balance", "Google: кончилась предоплата AI Studio (HTTP 402)")
    assert api_errors.fallback_reason(pool_402()) == ("pool_balance", "пул: кончился баланс (402)")


def test_log_names_wallet(caplog):
    with caplog.at_level(logging.ERROR, logger="api_errors"):
        api_errors.log_api_error(google_402(), context_label="t")
        api_errors.log_api_error(pool_402(), context_label="t")
    google, pool = (r.getMessage() for r in caplog.records)
    assert "ПОПОЛНИ ПРЕДОПЛАТУ Google AI Studio" in google and "прокси" not in google
    assert "ПОПОЛНИ БАЛАНС на прокси" in pool


def test_admin_alert_text_and_separate_cooldown(monkeypatch):
    sent = []

    async def notify(text):
        sent.append(text)

    async def user(text):
        pass

    monkeypatch.setattr(api_errors, "_admin_notifier", notify)
    monkeypatch.setattr(api_errors, "_last_balance_alert", {})

    async def run():
        for exc in (google_402(), pool_402(), google_402(), pool_402()):
            await api_errors.reply_api_error(user, exc, context_label="t")

    asyncio.run(run())
    assert len(sent) == 2                      # по одному на кошелёк, повторы в кулдауне
    assert "Google AI Studio" in sent[0] and "ai.studio/projects" in sent[0] and "apitoken" not in sent[0]
    assert "apitoken.sale" in sent[1] and "Google" not in sent[1]


@pytest.mark.parametrize("start,links", [(ARGON_G, [ARGON_G, NEON_G, FLASH_G]), (FLASH_G, [FLASH_G, NEON_G, bot.MODELS["lite"]["id"]])])
def test_walk_chain(monkeypatch, start, links):
    """Предоплата Google кончилась (402): цепочка идёт по звеньям Google до двух переходов (все звенья — один кошелёк, ограничение Части 1)."""
    monkeypatch.setattr(bot, "_fallback_until", {})
    monkeypatch.setattr(bot, "_last_fallback_alert", {})
    monkeypatch.setattr(bot, "_fire", lambda coro: coro.close())
    run = bot._FallbackRun(start)
    assert run.advance(google_402(), "dialog") and run.advance(google_402(), "dialog")
    assert run.seq[:len(links)] == links and run.model == links[-1]
    assert not run.advance(google_402(), "dialog")          # дальше звеньев нет — ошибка пробрасывается


def test_max_hops_one_stops_after_first_google_link(monkeypatch):
    """Автодедуп и обзор (max_hops=1): Google → следующая модель Google, на втором 402 идти некуда — ошибка пробрасывается."""
    monkeypatch.setattr(bot, "_fallback_until", {})
    monkeypatch.setattr(bot, "_last_fallback_alert", {})
    monkeypatch.setattr(bot, "_fire", lambda coro: coro.close())
    run = bot._FallbackRun(FLASH_G, True, 1)
    assert run.advance(google_402(), "memory_dedup")
    assert run.model == NEON_G and not run.advance(google_402(), "memory_dedup")
