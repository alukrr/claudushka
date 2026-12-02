"""Голос с 2026-12-02 (issue #32): основной путь — Google напрямую (gemini-3.1-flash-lite, метка voice), запасной — Hydrogen пула
(метка voice_fallback); docs/claude/media.md."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Resp:
    def __init__(self, status, text="", meta=None):
        self.status_code = status
        self._text, self._meta = text, meta or {}

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": self._text}] if self._text else []}}], "usageMetadata": self._meta}


@pytest.fixture
def env(monkeypatch):
    calls, rec = [], []
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "gkey")
    monkeypatch.setattr(bot, "ANTHROPIC_API_KEY", "poolkey")
    monkeypatch.setattr(bot, "_audio_direct_down_until", 0.0)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: rec.append((a, k)))
    answers = {"google": Resp(429), "pool": Resp(200, "Из пула")}

    def post(url, **k):
        who = "google" if url.startswith(bot.GOOGLE_API_BASE_URL) else "pool"
        calls.append((who, url, k["headers"]["x-goog-api-key"]))
        r = answers[who]
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(bot.http_requests, "post", post)
    return calls, rec, answers


def test_defaults_google_primary_hydrogen_fallback():
    assert bot.GEMINI_AUDIO_DIRECT_MODEL == "gemini-3.1-flash-lite" or os.environ.get("GEMINI_AUDIO_DIRECT_MODEL")
    assert bot.GEMINI_AUDIO_MODEL_NAME == bot.SERVICE_MODELS["hydrogen"]["id"] or os.environ.get("GEMINI_AUDIO_MODEL")


def test_google_ok_no_pool_call(env):
    calls, rec, answers = env
    answers["google"] = Resp(200, "Из Google")
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) == "Из Google"
    assert [c[0] for c in calls] == ["google"]
    assert bot.GEMINI_AUDIO_DIRECT_MODEL in calls[0][1] and calls[0][2] == "gkey"
    assert rec[0][0][1:3] == (bot.GEMINI_AUDIO_DIRECT_MODEL, "voice")


def test_google_empty_200_is_not_a_failure(env):
    calls, _, answers = env
    answers["google"] = Resp(200, "")
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) is None
    assert [c[0] for c in calls] == ["google"]


@pytest.mark.parametrize("google", [Resp(429), Resp(402), Resp(503), Resp(404), RuntimeError("сеть")])
def test_google_fail_goes_to_pool_hydrogen(env, google):
    calls, rec, answers = env
    answers["google"] = google
    meta = {"promptTokenCount": 100, "candidatesTokenCount": 10, "thoughtsTokenCount": 50}
    answers["pool"] = Resp(200, "Из пула", meta)
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) == "Из пула"
    assert [c[0] for c in calls][-2:] == ["google", "pool"] or [c[0] for c in calls][-1] == "pool"
    assert bot.GEMINI_AUDIO_MODEL_NAME in calls[-1][1] and calls[-1][2] == "poolkey"
    assert rec[-1][0][1:3] == (bot.GEMINI_AUDIO_MODEL_NAME, "voice_fallback")
    assert rec[-1][0][5] == 60                      # рассуждения Hydrogen — как выход
    assert rec[-1][0][3] == pytest.approx(100 / 1e6 * 1.5 + 60 / 1e6 * 7.5)   # цена Hydrogen по листу


def test_sticky_skips_google_then_returns(env, monkeypatch):
    calls, _, answers = env
    run(bot._transcribe_audio_gemini(b"x", "audio/ogg"))
    run(bot._transcribe_audio_gemini(b"x", "audio/ogg"))
    assert [c[0] for c in calls] == ["google", "pool", "pool"]      # второй раз Google не трогаем
    monkeypatch.setattr(bot, "_audio_direct_down_until", 0.0)        # окно истекло, Google ожил
    answers["google"] = Resp(200, "Снова Google")
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) == "Снова Google"
    assert calls[-1][0] == "google"


def test_no_google_key_goes_straight_to_pool(env, monkeypatch):
    calls, _, _ = env
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) == "Из пула"
    assert [c[0] for c in calls] == ["pool"]


def test_both_fail_returns_none(env):
    _, rec, answers = env
    answers["pool"] = Resp(500)
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) is None
    assert rec == []


def test_direct_cost_audio_tokens_priced_higher(env):
    _, rec, _ = env
    meta = {"promptTokenCount": 1030, "candidatesTokenCount": 100, "thoughtsTokenCount": 20,
            "promptTokensDetails": [{"modality": "TEXT", "tokenCount": 30}, {"modality": "AUDIO", "tokenCount": 1000}]}
    bot._record_gemini_direct_audio_usage(meta, "gemini-3.1-flash-lite")
    args, kw = rec[0]
    assert args[:3] == ("llm", "gemini-3.1-flash-lite", "voice") and args[4:6] == (1030, 120) and kw["thinking"] == 20
    assert args[3] == pytest.approx((30 * 0.25 + 1000 * 0.50 + 120 * 1.50) / 1e6)
