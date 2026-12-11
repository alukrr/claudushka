"""Юнит-тесты поиска Claude Haiku 5.5 через Claude API (провайдер haiku, docs/claude/native-search.md). Без сети:
клиент и _record_usage подменены. Запуск из корня репозитория:
    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_claude_search.py -q
"""
import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir


class Block:
    def __init__(self, d):
        self.d = d

    def model_dump(self):
        return self.d


def resp(blocks, stop="end_turn", searches=1, inp=9000, out=300):
    usage = SimpleNamespace(input_tokens=inp, output_tokens=out, cache_creation_input_tokens=0, cache_read_input_tokens=0,
                            server_tool_use=SimpleNamespace(web_search_requests=searches))
    return SimpleNamespace(content=[Block(b) for b in blocks], stop_reason=stop, usage=usage)


RESULT = {"type": "web_search_tool_result", "content": [
    {"type": "web_search_result", "url": "https://www.tagesschau.de/a", "title": "T"},
    {"type": "web_search_result", "url": "https://dw.com/b", "title": "D"}]}
TEXTS = [{"type": "text", "text": "Курс евро "},
         {"type": "text", "text": "1.09 на 29.11.2026", "citations": [{"type": "web_search_result_location",
                                                                        "url": "https://ecb.europa.eu/r"}]}]


class FakeClient:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def rec(monkeypatch):
    rows = []
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: rows.append(a))
    return rows


def run(coro):
    return asyncio.run(coro)


def test_parse_joins_text_and_orders_urls():
    text, urls, errors = bot.parse_claude_search([RESULT] + TEXTS)
    assert text == "Курс евро 1.09 на 29.11.2026"
    assert urls[0] == "https://ecb.europa.eu/r" and len(urls) == 3 and errors == []


def test_parse_search_error_block():
    _, urls, errors = bot.parse_claude_search([{"type": "web_search_tool_result",
                                                "content": {"type": "web_search_tool_result_error",
                                                            "error_code": "max_uses_exceeded"}}])
    assert urls == [] and errors == ["max_uses_exceeded"]


def test_success_billing_and_sources(monkeypatch, rec):
    cli = FakeClient([resp([RESULT] + TEXTS, searches=2)])
    monkeypatch.setattr(bot, "claude_search_client", cli)
    text, sources = run(bot._claude_web_search("курс евро"))
    assert text.startswith("Курс евро") and sources[0] == ("ecb.europa.eu", "https://ecb.europa.eu/r")
    assert ("tagesschau.de", "https://www.tagesschau.de/a") in sources
    kw = cli.calls[0]
    assert kw["model"] == "claude-haiku-5-5" and kw["tools"] == [bot.SEARCH_HAIKU_TOOL]
    assert "курс евро" in kw["messages"][0]["content"]
    llm = [a for a in rec if a[0] == "llm"]
    assert len(llm) == 1 and llm[0][1] == "claude-haiku-5-5" and llm[0][2] == "claude_search"
    assert llm[0][3] == pytest.approx(9000 * 0.10e-6 + 300 * 0.50e-6)
    assert [a[3] for a in rec if a[0] == "search"] == [0.010, 0.010]


def test_pause_turn_continues_with_assistant_content(monkeypatch, rec):
    first = resp([RESULT], stop="pause_turn")
    cli = FakeClient([first, resp(TEXTS, searches=0)])
    monkeypatch.setattr(bot, "claude_search_client", cli)
    text, _ = run(bot._claude_web_search("q"))
    assert text == "Курс евро 1.09 на 29.11.2026"
    assert len(cli.calls) == 2 and cli.calls[1]["messages"][1] == {"role": "assistant", "content": [RESULT]}
    assert len([a for a in rec if a[0] == "llm"]) == 2


def test_pause_turn_capped(monkeypatch, rec):
    cli = FakeClient([resp(TEXTS, stop="pause_turn")] * 5)
    monkeypatch.setattr(bot, "claude_search_client", cli)
    assert run(bot._claude_web_search("q"))
    assert len(cli.calls) == bot.SEARCH_HAIKU_MAX_TURNS


def test_errors_give_none(monkeypatch, rec):
    monkeypatch.setattr(bot, "claude_search_client", FakeClient([RuntimeError("boom")]))
    assert run(bot._claude_web_search("q")) is None
    monkeypatch.setattr(bot, "claude_search_client", FakeClient([resp([{"type": "text", "text": "  "}])]))
    assert run(bot._claude_web_search("q")) is None
    err = {"type": "web_search_tool_result", "content": {"error_code": "unavailable"}}
    monkeypatch.setattr(bot, "claude_search_client", FakeClient([resp([err, {"type": "text", "text": "не смогла"}])]))
    assert run(bot._claude_web_search("q")) is None
    monkeypatch.setattr(bot, "claude_search_client", None)
    assert run(bot._claude_web_search("q")) is None


def test_text_capped(monkeypatch, rec):
    monkeypatch.setattr(bot, "claude_search_client", FakeClient([resp([RESULT, {"type": "text", "text": "x" * 9000}])]))
    text, _ = run(bot._claude_web_search("q"))
    assert len(text) == bot.SEARCH_GPT_MAX_CHARS


@pytest.mark.parametrize("key,mode,expected", [
    (True, "auto", "haiku"), (True, "haiku", "haiku"), (True, "tavily", "tavily"),
    (False, "auto", "tavily"), (False, "haiku", "tavily"), (False, "tavily", "tavily"),
    (True, "gpt", "haiku"), (True, "claude", "haiku"),      # устаревшие режимы (gpt мигрирован в auto) — как auto
])
def test_provider_for_paid(monkeypatch, key, mode, expected):
    monkeypatch.setattr(bot, "chat_tier", lambda c: "paid")
    monkeypatch.setattr(bot.db, "get_chat_search_mode_db", lambda c: mode)
    monkeypatch.setattr(bot, "claude_search_client", object() if key else None)
    assert bot.search_provider_for(1, bot.DEFAULT_MODEL_ID) == expected


def test_free_never_haiku(monkeypatch):
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")
    monkeypatch.setattr(bot.db, "get_chat_search_mode_db", lambda c: "haiku")
    monkeypatch.setattr(bot, "claude_search_client", object())
    monkeypatch.setattr(bot, "SEARCH_PROVIDER_FREE", "tavily")
    assert bot.search_provider_for(1, bot.DEFAULT_MODEL_ID) == "tavily"


def test_chain_haiku_then_tavily(monkeypatch):
    calls = []

    async def none_haiku(q):
        calls.append("haiku")

    async def haiku_ok(q):
        calls.append("haiku")
        return "haiku-text", [("x.com", "https://x.com")]

    async def aux(fn, *a, label=""):
        return "q" if label == "should_search" else "tavily-result"

    monkeypatch.setattr(bot, "_SEARCH_FN", {"haiku": haiku_ok})
    monkeypatch.setattr(bot, "call_claude_aux", aux)
    monkeypatch.setattr(bot, "_search_allowed", lambda *a: True)
    monkeypatch.setattr(bot, "react", lambda *a, **k: None)
    monkeypatch.setattr(bot, "tavily", object())
    msg = SimpleNamespace(message=SimpleNamespace())
    assert run(bot.search_with_provider(msg, 1, 1, False, "курс", "", "haiku")) ==         ("q", "haiku-text", [("x.com", "https://x.com")])
    assert calls == ["haiku"]
    calls.clear()
    monkeypatch.setattr(bot, "_SEARCH_FN", {"haiku": none_haiku})
    assert run(bot.search_with_provider(msg, 1, 1, False, "курс", "", "haiku")) == ("q", "tavily-result", [])
    assert calls == ["haiku"]                                # цепочка из одного провайдера: пусто → Tavily
    calls.clear()
    assert run(bot.search_with_provider(msg, 1, 1, False, "курс", "", "tavily")) == ("q", "tavily-result", [])
    assert calls == []                                       # tavily-режим Haiku не зовёт


def test_no_gpt_search_left():
    """Поиск GPT через пул удалён (2026-12-11): ни функции, ни режима, ни провайдера."""
    assert not hasattr(bot, "_gpt_web_search") and "gpt" not in bot.SEARCH_MODES
    assert "gpt" not in bot.SEARCH_CHAIN and "gpt" not in bot._SEARCH_FN and "gpt" not in bot.SEARCH_PROVIDER_LABELS
    assert bot.SEARCH_PROVIDER_FREE == "tavily"


def test_client_targets_claude_api_not_pool():
    assert bot.CLAUDE_API_BASE_URL == "https://api.anthropic.com"
    assert "haiku" in bot.SEARCH_MODES and "haiku" in bot.SEARCH_PROVIDER_LABELS
