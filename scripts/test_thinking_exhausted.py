"""Повтор с низким уровнем рассуждений, когда рассуждения Argon съели max_tokens (v3.12.3, инцидент 2026-12-20: стихи → пустой ответ).
Без сети. docs/claude/models-and-costs.md → «Рассуждения съели лимит»."""
import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot  # noqa: E402

ARGON, NEON, HAIKU, HELIUM = (bot.MODELS[k]["id"] for k in ("argon_g", "neon_g", "haiku", "helium"))


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def gresp(text="", finish="MAX_TOKENS", thoughts=8096, cand=0):
    parts = [{"text": "думаю", "thought": True}] + ([{"text": text}] if text else [])
    return {"candidates": [{"content": {"parts": parts}, "finishReason": finish}],
            "usageMetadata": {"promptTokenCount": 9000, "candidatesTokenCount": cand, "thoughtsTokenCount": thoughts}}


def sdk(data, model=ARGON):
    return bot.google_native_response(data, model)


# --- чистая функция ---------------------------------------------------------------------------------------------

def test_empty_by_max_tokens_retries_low():
    assert bot.thinking_exhausted_retry(sdk(gresp()), ARGON, {"model": ARGON}) == "low"


def test_truncated_text_when_thinking_ate_budget():
    r = sdk(gresp("Ох уж этот чатик…", thoughts=7794, cand=302))
    assert bot.thinking_exhausted_retry(r, ARGON, {"model": ARGON}) == "low"


def test_long_visible_answer_cut_is_not_retried():
    r = sdk(gresp("очень длинный текст", thoughts=500, cand=7596))   # рассуждения в пределах запаса — обрезал сам текст
    assert bot.thinking_exhausted_retry(r, ARGON, {"model": ARGON}) is None


def test_normal_answer_not_retried():
    r = sdk(gresp("стихи", finish="STOP", thoughts=5357, cand=394))
    assert bot.thinking_exhausted_retry(r, ARGON, {"model": ARGON}) is None


def test_only_models_with_field():
    assert bot.thinking_exhausted_retry(sdk(gresp(), NEON), NEON, {"model": NEON}) is None     # у Neon low не помогает
    assert bot.thinking_exhausted_retry(sdk(gresp(), HELIUM), HELIUM, {"model": HELIUM}) is None


def test_not_for_fallback_link_and_not_twice():
    assert bot.thinking_exhausted_retry(sdk(gresp()), ARGON, {"model": NEON}) is None
    assert bot.thinking_exhausted_retry(sdk(gresp()), ARGON, {"model": ARGON, "thinking_level": "low"}) is None


# --- параметры полосы -------------------------------------------------------------------------------------------

def test_payload_override_and_default():
    base = {"model": ARGON, "max_tokens": 8096, "messages": [{"role": "user", "content": "hi"}]}
    assert "thinkingConfig" not in bot.google_native_payload(base)["generationConfig"]   # без замены — как раньше
    p = bot.google_native_payload({**base, "thinking_level": "low"})
    assert p["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}


def test_kwargs_for_model_keeps_override_only_for_own_model():
    kw = {"model": ARGON, "max_tokens": 8096, "thinking_level": "low", "messages": []}
    assert bot.kwargs_for_model(kw, ARGON)["thinking_level"] == "low"
    assert "thinking_level" not in bot.kwargs_for_model(kw, NEON)
    assert "thinking_level" not in bot.kwargs_for_model(kw, HAIKU)


# --- call_claude целиком (фейковая сеть Google) -----------------------------------------------------------------

@pytest.fixture
def net(monkeypatch):
    calls, answers, tracked = [], [], []
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "gkey")
    monkeypatch.setattr(bot.time, "sleep", lambda s: None)
    monkeypatch.setattr(bot, "_track_response", lambda m, r, label="aux": tracked.append((m, label)))

    def post(url, json=None, **k):
        calls.append(json)
        return SimpleNamespace(status_code=200, json=lambda d=answers.pop(0): d, text="")
    monkeypatch.setattr(bot.http_requests, "post", post)
    return calls, answers, tracked


def _call():
    return run(bot.call_claude(None, None, label="диалог chat=1", usage_label="dialog", model=ARGON,
                               max_tokens=bot.out_tokens(ARGON, 4096), messages=[{"role": "user", "content": "стихи"}]))


def test_call_claude_retries_once_with_low(net):
    calls, answers, tracked = net
    answers += [gresp(), gresp("На шерстяном ковре, где спит гранат…", finish="STOP", thoughts=0, cand=557)]
    r = _call()
    assert bot.response_text(r).startswith("На шерстяном")
    assert len(calls) == 2
    assert "thinkingConfig" not in calls[0]["generationConfig"]
    assert calls[1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert calls[1]["generationConfig"]["maxOutputTokens"] == calls[0]["generationConfig"]["maxOutputTokens"]
    assert tracked == [(ARGON, "dialog"), (ARGON, "dialog")]   # оба вызова в usage_log


def test_call_claude_retry_fails_returns_empty_once(net):
    calls, answers, _ = net
    answers += [gresp(), gresp()]
    r = _call()
    assert bot.response_text(r) == "" and len(calls) == 2   # второго повтора нет — вызывающий скажет «пустой ответ»


def test_call_claude_normal_answer_single_call(net):
    calls, answers, _ = net
    answers += [gresp("Привет", finish="STOP", thoughts=300, cand=20)]
    assert bot.response_text(_call()) == "Привет" and len(calls) == 1


# --- sync_create: ночные обзоры идут этим путём (v3.14.1) -------------------------------------------------------

def _sync():
    return bot.sync_create(label="daily_review", model=ARGON, max_hops=1,
                           max_tokens=bot.out_tokens(ARGON, bot.DAILY_REVIEW_OUT_TOKENS),
                           messages=[{"role": "user", "content": "лог"}])


def test_sync_create_retries_once_with_low(net):
    calls, answers, tracked = net
    answers += [gresp(), gresp("Обзор дня", finish="STOP", thoughts=0, cand=50)]
    assert bot.response_text(_sync()) == "Обзор дня"
    assert len(calls) == 2
    assert calls[1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert tracked == [(ARGON, "daily_review"), (ARGON, "daily_review")]


def test_sync_create_keeps_first_text_if_retry_is_empty(net):
    calls, answers, _ = net
    answers += [gresp("Половина обзора", thoughts=7794, cand=302), gresp()]
    assert bot.response_text(_sync()) == "Половина обзора" and len(calls) == 2


def test_sync_create_normal_answer_single_call(net):
    calls, answers, _ = net
    answers += [gresp("Обзор", finish="STOP", thoughts=300, cand=20)]
    assert bot.response_text(_sync()) == "Обзор" and len(calls) == 1


def test_sync_create_retry_error_returns_first_answer(net, monkeypatch):
    calls, answers, _ = net
    answers += [gresp("Половина обзора", thoughts=7794, cand=302)]
    first = bot._sync_call

    def fail_retry(kwargs, label, max_hops):
        if kwargs.get("thinking_level"):
            raise RuntimeError("api down")
        return first(kwargs, label, max_hops)
    monkeypatch.setattr(bot, "_sync_call", fail_retry)
    assert bot.response_text(_sync()) == "Половина обзора" and len(calls) == 1
