"""Голос с 2026-12-11 (ТЗ pool-gone): ТОЛЬКО Google напрямую (gemini-3.1-flash-lite, метка voice); запасного пути через пул нет.
Ошибка Google или нет GEMINI_API_KEY → None (вызывающий отвечает отказом/плейсхолдером). docs/claude/media.md."""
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
    monkeypatch.setattr(bot, "GEMINI_RETRY_DELAY", 0)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: rec.append((a, k)))
    answers = {"google": Resp(200, "Из Google")}

    def post(url, **k):
        assert url.startswith(bot.GOOGLE_API_BASE_URL), f"запрос не в Google: {url}"     # пула нет
        calls.append((url, k["headers"]["x-goog-api-key"]))
        r = answers["google"]
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(bot.http_requests, "post", post)
    return calls, rec, answers


def test_defaults_google_only():
    assert bot.GEMINI_AUDIO_DIRECT_MODEL == "gemini-3.1-flash-lite" or os.environ.get("GEMINI_AUDIO_DIRECT_MODEL")
    assert not hasattr(bot, "GEMINI_AUDIO_MODEL_NAME") and not hasattr(bot, "POOL_BASE_URL")      # запасной путь через пул удалён
    assert not hasattr(bot, "_audio_direct_down_until")


def test_google_ok(env):
    calls, rec, answers = env
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) == "Из Google"
    assert len(calls) == 1 and bot.GEMINI_AUDIO_DIRECT_MODEL in calls[0][0] and calls[0][1] == "gkey"
    assert rec[0][0][1:3] == (bot.GEMINI_AUDIO_DIRECT_MODEL, "voice")


def test_google_empty_200_is_no_speech(env):
    calls, _, answers = env
    answers["google"] = Resp(200, "")
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) is None
    assert len(calls) == 1


@pytest.mark.parametrize("google", [Resp(429), Resp(402), Resp(503), Resp(404), RuntimeError("сеть")])
def test_google_fail_returns_none_without_other_lane(env, google):
    calls, rec, answers = env
    answers["google"] = google
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) is None      # честный отказ: расшифровки нет
    assert rec == []                                                           # деньги не списаны
    assert all(c[0].startswith(bot.GOOGLE_API_BASE_URL) for c in calls)


def test_no_google_key_returns_none_without_request(env, monkeypatch):
    calls, rec, _ = env
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) is None
    assert calls == [] and rec == []


def test_direct_cost_audio_tokens_priced_higher(env):
    _, rec, _ = env
    meta = {"promptTokenCount": 1030, "candidatesTokenCount": 100, "thoughtsTokenCount": 20,
            "promptTokensDetails": [{"modality": "TEXT", "tokenCount": 30}, {"modality": "AUDIO", "tokenCount": 1000}]}
    bot._record_gemini_direct_audio_usage(meta, "gemini-3.1-flash-lite")
    args, kw = rec[0]
    assert args[:3] == ("llm", "gemini-3.1-flash-lite", "voice") and args[4:6] == (1030, 120) and kw["thinking"] == 20
    assert args[3] == pytest.approx((30 * 0.25 + 1000 * 0.50 + 120 * 1.50) / 1e6)
