"""Платная запись кэша Gemini 4 с 2027-01-12: где выключаем (`cacheControl: OFF`) и как считаем записанное.
Без сети. docs/claude/prompt-cache.md → «Платная запись кэша Gemini 4»."""
import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot  # noqa: E402

ARGON, NEON, HELIUM = "google-direct/gemini-4-argon", "google-direct/gemini-4-neon", "google-direct/gemini-helium"
LITE, HAIKU, OPUS = "google-direct/gemini-3.1-flash-lite", "claude-haiku-5-5", "claude-opus-5-6"
HI = [{"role": "user", "content": "hi"}]
OFF = {"mode": "OFF"}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Resp:
    status_code, text = 200, ""

    def __init__(self, **meta):
        self._data = {"candidates": [{"content": {"parts": [{"text": "ок"}]}, "finishReason": "STOP"}],
                      "usageMetadata": {"promptTokenCount": 10_000, "candidatesTokenCount": 5, **meta}}

    def json(self):
        return self._data


@pytest.fixture
def net(monkeypatch):
    sent, usage = [], []
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(bot, "GOOGLE_CACHE_WRITE_SINCE", "2000-01-01")
    monkeypatch.setattr(bot.http_requests, "post", lambda url, **kw: sent.append(kw["json"]) or Resp())
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **kw: usage.append(a))
    bot._fallback_until.clear()
    return sent, usage


@pytest.mark.parametrize("model", [ARGON, NEON, HELIUM])
def test_gemini4_write_off_unless_asked(model):
    assert bot.google_native_payload({"model": model, "messages": HI})["cacheControl"] == OFF
    assert "cacheControl" not in bot.google_native_payload({"model": model, "messages": HI, "cache_write": True})


def test_older_gemini_gets_no_field():
    assert "cacheControl" not in bot.google_native_payload({"model": LITE, "messages": HI})


def test_write_estimate_rules():
    after, before = datetime(2027, 1, 12, tzinfo=bot.BERLIN_TZ), datetime(2027, 1, 11, 23, 59, tzinfo=bot.BERLIN_TZ)
    assert bot.google_cache_write_tokens(ARGON, 10_000, 0, after) == 10_000 - 2050
    assert bot.google_cache_write_tokens(ARGON, 10_000, 6000, after) == 10_000 - 6000 - 2050
    assert bot.google_cache_write_tokens(ARGON, 10_000, 9000, after) == 0      # не отрицательное
    assert bot.google_cache_write_tokens(ARGON, 4095, 0, after) == 0           # меньше минимума
    assert bot.google_cache_write_tokens(ARGON, 10_000, 0, before) == 0        # запись ещё бесплатна
    assert bot.google_cache_write_tokens(LITE, 10_000, 0, after) == 0


def test_response_splits_input_and_write(monkeypatch):
    monkeypatch.setattr(bot, "GOOGLE_CACHE_WRITE_SINCE", "2000-01-01")
    data = Resp(cachedContentTokenCount=6000).json()
    u = bot.google_native_response(data, ARGON, cache_write=True).usage
    assert (u.input_tokens, u.cache_creation_input_tokens, u.cache_read_input_tokens) == (2050, 1950, 6000)
    off = bot.google_native_response(data, ARGON).usage
    assert (off.input_tokens, off.cache_creation_input_tokens) == (4000, 0)


def test_write_costs_1_25x():
    meta = bot.MODELS["neon_g"]
    price_in, _ = bot.effective_price(meta)
    assert bot.calc_llm_cost(NEON, 0, 0, cache_write_5m=1_000_000) == pytest.approx(price_in * 1.25)


@pytest.mark.parametrize("label,writes", [("dialog", True), ("dev", True), ("safety_scan", True),
                                          ("activity", False), ("/review", False), ("forget", False)])
def test_call_claude_sets_write_by_label(net, label, writes):
    sent, usage = net
    run(bot.call_claude(None, 1, label="x chat=1", usage_label=label, model=NEON, max_tokens=100, messages=HI))
    assert ("cacheControl" not in sent[-1]) is writes
    cache_write_column = usage[-1][6]   # _record_usage(kind, model, label, cost, inp, out, cache_write, cache_read)
    assert cache_write_column == (10_000 - 2050 if writes else 0)


def test_sync_create_one_off_is_off(net):
    sent, _ = net
    bot.sync_create(label="daily_review", model=ARGON, max_tokens=100, messages=HI)
    bot.sync_create(label="memory_dedup", model=HELIUM, max_tokens=100, messages=HI)
    assert [p["cacheControl"] for p in sent] == [OFF, OFF]


def test_claude_never_sees_the_key(monkeypatch):
    seen = {}
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "k")
    monkeypatch.setattr(bot.claude_client_noretry.messages, "create", lambda **kw: seen.update(kw) or SimpleNamespace())
    bot.claude_api_create(model=HAIKU, max_tokens=10, messages=HI, cache_write=True)
    assert "cache_write" not in seen


def test_fallback_from_claude_to_google_keeps_the_flag():
    kw = {"model": OPUS, "max_tokens": 9000, "messages": HI, "cache_write": True}
    base = bot.kwargs_for_model(kw, OPUS)
    assert bot.kwargs_for_model(base, ARGON)["cache_write"] is True


def test_new_cache_field_logged_once(caplog):
    bot._google_cache_fields_warned.clear()
    data = Resp(someCacheThingCount=1).json()
    bot.google_native_response(data, ARGON)
    bot.google_native_response(data, ARGON)
    assert sum("someCacheThingCount" in r.getMessage() for r in caplog.records) == 1
