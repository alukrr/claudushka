"""Счётчики активности /stats (ТЗ docs/claude/tz-activity-stats.md, issue #18). Без сети.

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_activity_stats.py -q
"""
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
import db  # noqa: E402
Path.mkdir = _orig_mkdir

CHAT, OTHER = -1001, -1002


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    return tmp_path / "t.db"


def _day_of(ts):
    return datetime.fromtimestamp(ts, bot.BERLIN_TZ).strftime("%Y-%m-%d")


# --- слова ---------------------------------------------------------------------------------------------------------

def test_activity_words():
    assert bot.activity_words("Привет, как дела?") == 3
    assert bot.activity_words("") == 0
    assert bot.activity_words(None) == 0
    assert bot.activity_words("😀🎉 !!!") == 0


# --- счётчики и выборки --------------------------------------------------------------------------------------------

def test_bump_and_selects(tmpdb):
    db.activity_bump("2026-12-10", CHAT, 1, 5, 0)
    db.activity_bump("2026-12-10", CHAT, 1, 3, 1)
    db.activity_bump("2026-12-12", CHAT, 1, 2, 0)
    db.activity_bump("2026-12-12", CHAT, 2, 10, 0)
    db.activity_bump("2026-12-13", CHAT, 2, 1, 0)      # вне окна
    db.activity_bump("2026-12-11", OTHER, 1, 99, 9)    # другой чат
    by_user = db.activity_by_user(CHAT, "2026-12-10", "2026-12-12")   # границы включительно
    assert by_user == [{"user_id": 1, "msgs": 3, "words": 10, "media": 1},
                       {"user_id": 2, "msgs": 1, "words": 10, "media": 0}]
    assert db.activity_by_day(CHAT, "2026-12-10", "2026-12-12") == [
        {"day": "2026-12-10", "msgs": 2, "words": 8}, {"day": "2026-12-12", "msgs": 2, "words": 12}]
    assert db.activity_first_day(CHAT) == "2026-12-10"
    assert db.activity_first_day(-5) is None


def test_berlin_day_boundary():
    ts = int(datetime(2026, 1, 10, 23, 30, tzinfo=timezone.utc).timestamp())   # зимой Берлин = UTC+1 -> уже 11-е
    assert _day_of(ts) == "2026-01-11"


def test_count_activity_rules(tmpdb):
    day = bot._berlin_day()
    bot._count_activity(SimpleNamespace(text="раз два три", caption=None), CHAT, 1)
    bot._count_activity(SimpleNamespace(text=None, caption="подпись к фото", photo=[1]), CHAT, 1)
    bot._count_activity(SimpleNamespace(text="привет мир", caption=None), CHAT, 1, forwarded=True)
    bot._count_activity(SimpleNamespace(text=None, caption=None, voice=object()), CHAT, 1)
    r = db.activity_by_user(CHAT, day, day)[0]
    assert (r["msgs"], r["words"], r["media"]) == (4, 3 + 3, 2)   # пересланное и голосовое — без слов; фото и голос — медиа


def test_count_activity_failure_does_not_raise(tmpdb, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret text")
    monkeypatch.setattr(db, "activity_bump", boom)
    bot._count_activity(SimpleNamespace(text="x"), CHAT, 1)   # не падает


# --- посев ---------------------------------------------------------------------------------------------------------

def test_seed(tmpdb):
    ts = int(datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc).timestamp())
    conn = db.get_conn()
    for uid, content, is_bot in [(1, "[Переслано от Х] три слова тут", 0), (1, "[Фото: кошка на диване]", 0),
                                 (1, "привет как дела", 0), (None, "без юзера", 0), (7, "реплика бота", 1)]:
        conn.execute("INSERT INTO group_messages (chat_id, user_id, sender_name, content, is_bot, timestamp) VALUES (?,?,?,?,?,?)",
                     (CHAT, uid, "n", content, is_bot, ts))
    conn.commit()
    conn.close()
    db.activity_seed(_day_of)
    r = db.activity_by_user(CHAT, "2026-12-01", "2026-12-31")
    assert r == [{"user_id": 1, "msgs": 3, "words": 3, "media": 1}]
    db.activity_seed(_day_of)   # повтор — маркер, без удвоения
    assert db.activity_by_user(CHAT, "2026-12-01", "2026-12-31")[0]["msgs"] == 3
    conn = db.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations WHERE name='activity_seed'").fetchone()[0] == 1
    conn.close()


def test_names(tmpdb):
    conn = db.get_conn()
    conn.execute("INSERT INTO group_messages (chat_id, user_id, sender_name, content, is_bot, timestamp) VALUES (?,?,?,?,0,1)",
                 (CHAT, 1, "Старый", "a"))
    conn.execute("INSERT INTO group_messages (chat_id, user_id, sender_name, content, is_bot, timestamp) VALUES (?,?,?,?,0,2)",
                 (CHAT, 1, "Новый", "b"))
    conn.execute("INSERT INTO users (telegram_id, username, full_name) VALUES (2, 'un', 'Полное Имя')")
    conn.commit()
    conn.close()
    assert db.activity_names(CHAT, [1, 2, 3]) == {1: "Новый", 2: "Полное Имя", 3: None}


# --- деньги по людям -----------------------------------------------------------------------------------------------

def test_usage_grouped_user_id(tmpdb):
    conn = db.get_conn()
    for uid, cost in [(1, 0.5), (1, 0.25), (2, 0.1), (None, 0.3)]:
        conn.execute("INSERT INTO usage_log (ts, chat_id, user_id, kind, cost_usd, billed) VALUES (100, ?, ?, 'llm', ?, 1)",
                     (CHAT, uid, cost))
    conn.commit()
    conn.close()
    got = {r["user_id"]: round(r["cost"], 4) for r in db.usage_grouped(0, 200, ("user_id",), chat_id=CHAT, billed=True)}
    assert got == {1: 0.75, 2: 0.1, None: 0.3}
    with pytest.raises(ValueError):
        db.usage_grouped(0, 200, ("bogus",))


# --- текст ответа --------------------------------------------------------------------------------------------------

def _rows(n):
    return [{"user_id": 1000 + i, "msgs": 100 - i, "words": 500 - i, "media": 2 if i == 0 else 0} for i in range(n)]


def _names(n):
    return {1000 + i: f"Имя{i}" for i in range(n)}


def test_report_top15_and_rest():
    t = bot.activity_report_text(_rows(19), _names(19), [], "2026-12-12", "2026-12-18", "2026-12-12")
    assert "15. Имя14" in t and "\n16. " not in t
    assert "Ещё 4 человека — " in t
    assert "2 медиа" in t.split("\n")[1] and "медиа" not in t.split("\n")[2]
    assert "Всего: " in t


def test_report_homonyms_and_unknown():
    rows = [{"user_id": 111234, "msgs": 5, "words": 1, "media": 0}, {"user_id": 225678, "msgs": 4, "words": 1, "media": 0},
            {"user_id": 9999777, "msgs": 3, "words": 1, "media": 0}]
    t = bot.activity_report_text(rows, {111234: "Петя", 225678: "петя", 9999777: None}, [], "2026-12-12", "2026-12-18", None)
    assert "Петя#1234" in t and "петя#5678" in t
    assert "id 9777" in t


def test_report_money_visibility():
    rows, names = _rows(2), _names(2)
    money = {"paid": {1000: 0.84, 1001: 0.41, None: 0.30}, "free": {}, "show_free": False}
    plain = bot.activity_report_text(rows, names, [], "2026-12-12", "2026-12-18", None, None)
    assert "$" not in plain
    adm = bot.activity_report_text(rows, names, [], "2026-12-12", "2026-12-18", None, money)
    assert "· $0.84" in adm and "Траты бота за период: $1.55, из них фон (обзор, активность, реакции) — $0.30" in adm
    assert "бесплатно" not in adm
    # админ чата в free-чате (платных нет) — денег нет совсем
    none = bot.activity_report_text(rows, names, [], "2026-12-12", "2026-12-18", None,
                                    {"paid": {}, "free": {1000: 0.2}, "show_free": False})
    assert "$" not in none
    # админ бота в free — «бесплатно»
    fr = bot.activity_report_text(rows, names, [], "2026-12-12", "2026-12-18", None,
                                  {"paid": {}, "free": {1000: 0.2, None: 0.05}, "show_free": True})
    assert "бесплатно" in fr and "$0.25" in fr


def test_report_first_day_and_periods():
    d7 = [{"day": "2026-12-14", "msgs": 7, "words": 1}]
    t = bot.activity_report_text(_rows(1), _names(1), d7, "2026-12-12", "2026-12-18", "2026-12-15")
    assert "Счёт сообщений — с 15.12." in t and "По дням: 12.12 — 0 · 13.12 — 0 · 14.12 — 7" in t and "По неделям" not in t
    t = bot.activity_report_text(_rows(1), _names(1), d7, "2026-12-12", "2026-12-12", "2026-12-12")
    assert "Счёт сообщений" not in t
    t = bot.activity_report_text(_rows(1), _names(1), d7, "2026-11-19", "2026-12-18", "2026-11-01")
    assert "По неделям: KW47" in t and "По дням" not in t and "Счёт сообщений" not in t
    assert "Активность за 30 дней (19.11–18.12):" in t


def test_report_chunks_within_limit():
    names = {1000 + i: "Очень длинное имя участника " * 3 for i in range(200)}
    rows = _rows(200)
    big = {"paid": {1000 + i: 1.5 for i in range(200)}, "free": {}, "show_free": True}
    t = bot.activity_report_text(rows, names, [{"day": f"2026-11-{d:02d}", "msgs": 5, "words": 1} for d in range(19, 31)],
                                 "2026-11-19", "2026-12-18", "2026-11-01", big)
    for chunk in bot.split_lines_for_telegram(t):
        assert len(chunk) <= 4096


def test_activity_report_end_to_end(tmpdb):
    now = datetime(2026, 12, 18, 12, 0, tzinfo=bot.BERLIN_TZ)
    db.activity_bump("2026-12-17", CHAT, 1, 4, 0)
    db.activity_bump("2026-12-18", CHAT, 1, 2, 1)
    conn = db.get_conn()
    conn.execute("INSERT INTO group_messages (chat_id, user_id, sender_name, content, is_bot, timestamp) VALUES (?,?,?,?,0,1)",
                 (CHAT, 1, "Маша", "x"))
    ts = int(datetime(2026, 12, 17, 10, 0, tzinfo=bot.BERLIN_TZ).timestamp())
    conn.execute("INSERT INTO usage_log (ts, chat_id, user_id, kind, cost_usd, billed) VALUES (?,?,?,'llm',0.5,1)", (ts, CHAT, 1))
    conn.execute("INSERT INTO usage_log (ts, chat_id, user_id, kind, cost_usd, billed) VALUES (?,?,NULL,'llm',0.25,1)", (ts, CHAT))
    conn.commit()
    conn.close()
    t = bot._activity_report(CHAT, 7, True, False, now=now)
    assert "1. Маша — 2 сообщ., 6 слов, 1 медиа · $0.50" in t and "Траты бота за период: $0.75, из них фон" in t
    assert "$" not in bot._activity_report(CHAT, 7, False, False, now=now)
