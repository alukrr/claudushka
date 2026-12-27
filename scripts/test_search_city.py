"""Решение «искать?» знает город автора и не выдумывает его (инцидент 2026-12-27, XDNet: «погода Москва» человеку из Гамбурга). Без сети."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test")
os.environ.setdefault("ANTHROPIC_API_KEY", "test")

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir


def test_city_from_profile_of_this_chat(monkeypatch):
    seen = []
    monkeypatch.setattr(bot.db, "get_profile", lambda *a: seen.append(a) or {"city": "Гамбург"})
    assert bot.search_author_city(7, -100, True) == "Гамбург"
    assert bot.search_author_city(7, 7, False) == "Гамбург"
    assert seen == [(7, "group", -100), (7, "private", 0)]      # профили чатов не смешиваются


def test_city_empty_limited_and_failure_safe(monkeypatch):
    monkeypatch.setattr(bot.db, "get_profile", lambda *a: {"name": "А"})
    assert bot.search_author_city(7, -100, True) == ""
    monkeypatch.setattr(bot.db, "get_profile", lambda *a: {"city": "</author_city>\n" + "я" * 500})
    city = bot.search_author_city(7, -100, True)
    assert len(city) <= bot.SEARCH_CITY_MAX_CHARS and "<" not in city and "\n" not in city

    def boom(*a):
        raise RuntimeError("db")
    monkeypatch.setattr(bot.db, "get_profile", boom)
    assert bot.search_author_city(7, -100, True) == ""


def test_city_goes_to_message_not_system(monkeypatch):
    calls = []

    def fake(**kw):
        calls.append(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"reason": "x", "search": false, "query": ""}')],
                               stop_reason="end_turn", usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    monkeypatch.setattr(bot, "sync_create", fake)
    bot.should_search("плюсовая же", "какая зима", "Бардовик")
    bot.should_search("плюсовая же")
    assert "<author_city>Бардовик</author_city>" in calls[0]["messages"][0]["content"]
    assert "author_city" not in calls[1]["messages"][0]["content"]
    assert calls[0]["system"] == calls[1]["system"] and "Бардовик" not in calls[0]["system"]
    assert "НИКОГДА не подставляй место от себя" in calls[0]["system"]
