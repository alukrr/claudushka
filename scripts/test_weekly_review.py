"""Недельный обзор (v3.9.0, ТЗ docs/claude/tz-weekly-review.md, issue #16). Без сети, БД временная, модель — заглушка.

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python3 -m pytest scripts/test_weekly_review.py -q
"""
import asyncio
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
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

CHAT = -1001234567890
BERLIN = bot.BERLIN_TZ
# воскресенье 20.12.2026, сразу после 21:00 — момент запуска ночного джоба
SUNDAY = datetime(2026, 12, 20, 21, 0, 5, tzinfo=BERLIN)
WEDNESDAY = datetime(2026, 12, 16, 21, 0, 5, tzinfo=BERLIN)
UIDS = [900000001 + i for i in range(20)]


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    return tmp_path / "t.db"


def _resp(text):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn")


def _put(ts, content="привет", is_bot=False, uid=1, name="Саша", chat=CHAT):
    conn = db.get_conn()
    conn.execute("INSERT INTO group_messages (chat_id, user_id, sender_name, content, is_bot, timestamp) VALUES (?,?,?,?,?,?)",
                 (chat, uid, name, content, 1 if is_bot else 0, int(ts)))
    conn.commit()
    conn.close()


def _topics(n=1, size=50, tag="Т"):
    return [{"title": f"{tag}{i}", "from": "10:00", "to": "11:00", "participants": ["Саша"], "gist": "г" * size,
             "moments": ["м" * size], "quotes": ["ц" * size]} for i in range(n)]


def _digest(day: date, human=20, topics=None, people=None):
    return {"chat_id": CHAT, "day": day.isoformat(), "human_msgs": human,
            "topics": _topics(2) if topics is None else topics,
            "stats": {"human": human, "bot": 1, "people": people if people is not None else [{"uid": UIDS[0], "name": "Саша", "msgs": human}]}}


# ------------------------------------------------------------------ db

def test_digest_upsert_and_priority(tmpdb):
    def put(src, topics='["x"]'):
        db.save_review_digest(CHAT, "2026-12-14", 1, 2, 7, topics, "{}", src)
    put("backfill", '["b1"]')
    put("backfill", '["b2"]')                                   # backfill поверх backfill — обновляет
    assert db.get_review_digests(CHAT, "2026-12-14", "2026-12-14")[0]["topics"] == ["b2"]
    put("nightly", '["n"]')                                     # ночная — поверх добора
    r = db.get_review_digests(CHAT, "2026-12-14", "2026-12-14")[0]
    assert r["topics"] == ["n"] and r["source"] == "nightly"
    put("backfill", '["b3"]')                                   # добор НЕ затирает ночную
    assert db.get_review_digests(CHAT, "2026-12-14", "2026-12-14")[0]["topics"] == ["n"]
    put("nightly", '["n2"]')                                    # ночная — поверх ночной
    assert db.get_review_digests(CHAT, "2026-12-14", "2026-12-14")[0]["topics"] == ["n2"]


def test_get_digests_range_order_and_parsing(tmpdb):
    for d, n in (("2026-12-16", 3), ("2026-12-14", 1), ("2026-12-15", 2), ("2026-12-20", 9)):
        db.save_review_digest(CHAT, d, 0, 1, n, json.dumps([{"title": d}]), json.dumps({"human": n}), "nightly")
    db.save_review_digest(CHAT - 1, "2026-12-15", 0, 1, 5, "[]", "{}", "nightly")      # чужой чат
    rows = db.get_review_digests(CHAT, "2026-12-14", "2026-12-16")
    assert [r["day"] for r in rows] == ["2026-12-14", "2026-12-15", "2026-12-16"]
    assert rows[1]["topics"] == [{"title": "2026-12-15"}] and rows[1]["stats"] == {"human": 2} and rows[1]["human_msgs"] == 2


def test_get_digests_broken_json_is_empty(tmpdb):
    db.save_review_digest(CHAT, "2026-12-14", 0, 1, 5, "{обрезано", "не json", "nightly")
    r = db.get_review_digests(CHAT, "2026-12-14", "2026-12-14")[0]
    assert r["topics"] == [] and r["stats"] == {}


def test_purge_review_digests(tmpdb):
    for d in ("2026-11-10", "2026-11-15", "2026-11-16", "2026-12-20"):
        db.save_review_digest(CHAT, d, 0, 1, 1, "[]", "{}", "nightly")
    n = db.purge_review_digests(35, "2026-12-20")                # граница 2026-11-15: старше — удалить, она сама остаётся
    assert n == 1
    assert [r["day"] for r in db.get_review_digests(CHAT, "2026-01-01", "2027-01-01")] == ["2026-11-15", "2026-11-16", "2026-12-20"]


def test_group_messages_coverage(tmpdb):
    assert db.group_messages_coverage(CHAT) == (0, None)
    _put(5000, uid=1)
    _put(3000, uid=2, is_bot=True)
    conn = db.get_conn()
    conn.execute("UPDATE group_messages SET hidden = 1 WHERE timestamp = 3000")
    conn.commit()
    conn.close()
    assert db.group_messages_coverage(CHAT) == (2, 3000)          # hidden не важен
    _put(100, chat=CHAT - 1)
    assert db.group_messages_coverage(CHAT) == (2, 3000)


def test_weekly_flag_migration_copies_daily(tmpdb):
    """Старая база без колонки: чат с выключенным дневным получает недельный 0, остальные 1; новые чаты — 1."""
    conn = db.get_conn()
    conn.execute("INSERT INTO allowed_chats (chat_id, name, status, daily_review_enabled) VALUES (-1, 'on', 'approved', 1)")
    conn.execute("INSERT INTO allowed_chats (chat_id, name, status, daily_review_enabled) VALUES (-2, 'off', 'approved', 0)")
    conn.execute("ALTER TABLE allowed_chats DROP COLUMN weekly_review_enabled")
    conn.execute("DELETE FROM schema_migrations WHERE name = 'weekly_review_flag'")
    conn.commit()
    conn.close()
    db.init_db()
    conn = db.get_conn()
    got = {r["chat_id"]: r["weekly_review_enabled"] for r in conn.execute("SELECT chat_id, weekly_review_enabled FROM allowed_chats")}
    conn.close()
    assert got == {-1: 1, -2: 0}
    conn = db.get_conn()
    conn.execute("INSERT INTO allowed_chats (chat_id, name, status) VALUES (-3, 'new', 'approved')")
    conn.commit()
    assert conn.execute("SELECT weekly_review_enabled FROM allowed_chats WHERE chat_id = -3").fetchone()[0] == 1
    conn.close()
    db.init_db()                                                 # повторный старт маркер не повторяет: ручное значение живёт
    assert db.set_chat_weekly_review_enabled(-1, False) and not db.set_chat_weekly_review_enabled(-99, True)
    db.init_db()
    conn = db.get_conn()
    assert conn.execute("SELECT weekly_review_enabled FROM allowed_chats WHERE chat_id = -1").fetchone()[0] == 0
    conn.close()


def test_get_review_chats_takes_either_flag(tmpdb):
    conn = db.get_conn()
    for cid, d, w, b in ((-1, 1, 1, 0), (-2, 0, 1, 0), (-3, 1, 0, 0), (-4, 0, 0, 0), (-5, 1, 1, 1)):
        conn.execute("INSERT INTO allowed_chats (chat_id, name, status, daily_review_enabled, weekly_review_enabled, banned) "
                     "VALUES (?, 'x', 'approved', ?, ?, ?)", (cid, d, w, b))
    conn.commit()
    conn.close()
    assert sorted(c["chat_id"] for c in db.get_review_chats()) == [-3, -2, -1]


# ------------------------------------------------------------------ дни и окна

def test_last_digest_day_before_and_after_21():
    assert bot._last_digest_day(datetime(2026, 12, 20, 20, 59, tzinfo=BERLIN)) == date(2026, 12, 19)
    assert bot._last_digest_day(datetime(2026, 12, 20, 21, 0, tzinfo=BERLIN)) == date(2026, 12, 20)
    assert bot._last_digest_day(datetime(2026, 12, 20, 0, 5, tzinfo=BERLIN)) == date(2026, 12, 19)
    assert bot._last_digest_day(datetime(2026, 12, 20, 23, 59, tzinfo=BERLIN)) == date(2026, 12, 20)


def test_last_digest_day_dst_night():
    # ночь перехода CEST→CET 2026-10-25: 02:30 — ещё «вчерашний» день, 21:30 — уже сегодняшний
    assert bot._last_digest_day(datetime(2026, 10, 25, 2, 30, tzinfo=BERLIN)) == date(2026, 10, 24)
    assert bot._last_digest_day(datetime(2026, 10, 25, 21, 30, tzinfo=BERLIN)) == date(2026, 10, 25)
    since, until = bot._day_window(date(2026, 10, 25))
    assert until.timestamp() - since.timestamp() == 25 * 3600           # окно честно 25 часов
    assert since.hour == until.hour == 21


# ------------------------------------------------------------------ счётчики

def _e(uid, label, is_bot=False, ts=0):
    return {"ts": ts, "uid": uid, "label": label, "is_bot": is_bot, "line": f"{label}: x"}


def test_stats_by_uid_with_nick_change_and_bots_apart():
    entries = [_e(1, "Саша"), _e(2, "Лена"), _e(1, "Александр"), _e(1, "Александр"), _e(0, "Клодушка", is_bot=True), _e(None, "?")]
    st = bot.review_day_stats(entries)
    assert st["human"] == 5 and st["bot"] == 1
    assert st["people"] == [{"uid": 1, "name": "Александр", "msgs": 3}, {"uid": 2, "name": "Лена", "msgs": 1}]


def test_stats_people_capped_and_sorted():
    entries = []
    for i in range(20):
        entries += [_e(100 + i, f"П{i}")] * (i + 1)
    st = bot.review_day_stats(entries)
    assert len(st["people"]) == bot.REVIEW_DIGEST_PEOPLE_MAX == 15
    assert [p["msgs"] for p in st["people"]] == sorted((p["msgs"] for p in st["people"]), reverse=True)
    assert st["people"][0]["uid"] == 119 and st["human"] == sum(range(1, 21))


# ------------------------------------------------------------------ добор

@pytest.mark.parametrize("count,min_ts,since,ok", [
    (10, 5000, 1000, True),                                      # ничего не срезано
    (bot.db.GROUP_MESSAGES_KEEP, 900, 1000, True),               # срезано, но самая старая строка раньше начала окна
    (bot.db.GROUP_MESSAGES_KEEP, 1000, 1000, True),
    (bot.db.GROUP_MESSAGES_KEEP, 1001, 1000, False),             # окно начинается раньше самой старой строки
    (0, None, 1000, True),
    (bot.db.GROUP_MESSAGES_KEEP, None, 1000, False),
])
def test_raw_history_covers(count, min_ts, since, ok):
    assert bot.raw_history_covers(count, min_ts, since) is ok


def _fake_builder(monkeypatch):
    built = []

    async def fake(chat_id, since, until, source, entries=None):
        day = until.astimezone(BERLIN).date().isoformat()
        built.append((day, source))
        return {"chat_id": chat_id, "day": day, "human_msgs": 9, "topics": _topics(1), "stats": {"people": []}}
    monkeypatch.setattr(bot, "build_day_digest", fake)
    return built


def test_collect_backfills_only_missing_and_covered(tmpdb, monkeypatch):
    built = _fake_builder(monkeypatch)
    end = date(2026, 12, 20)
    db.save_review_digest(CHAT, "2026-12-18", 0, 1, 5, json.dumps(_topics(1)), "{}", "nightly")
    monkeypatch.setattr(db, "group_messages_coverage", lambda c: (10, 123))                  # count < KEEP — всё покрыто
    rows = asyncio.run(bot.collect_week_digests(CHAT, end))
    assert sorted(d for d, _ in built) == ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-19", "2026-12-20"]
    assert all(s == "backfill" for _, s in built)
    assert len(rows) == 7 and [r["day"] for r in rows] == sorted(r["day"] for r in rows)


def test_collect_skips_days_before_raw_history(tmpdb, monkeypatch):
    built = _fake_builder(monkeypatch)
    end = date(2026, 12, 20)
    since_17, _ = bot._day_window(date(2026, 12, 17))
    # история срезана: самая старая строка — на начале окна 17-го → 14, 15, 16 не покрыты (их окна начинаются раньше), 17+ покрыты
    monkeypatch.setattr(db, "group_messages_coverage", lambda c: (db.GROUP_MESSAGES_KEEP, int(since_17.timestamp())))
    rows = asyncio.run(bot.collect_week_digests(CHAT, end))
    assert sorted(d for d, _ in built) == ["2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"]
    assert len(rows) == 4


def test_collect_keeps_error_of_one_day_local(tmpdb, monkeypatch):
    async def fake(chat_id, since, until, source, entries=None):
        raise RuntimeError("boom")
    monkeypatch.setattr(bot, "build_day_digest", fake)
    monkeypatch.setattr(db, "group_messages_coverage", lambda c: (1, 1))
    assert asyncio.run(bot.collect_week_digests(CHAT, date(2026, 12, 20))) == []


# ------------------------------------------------------------------ build_day_digest

def _patch_aux(monkeypatch, handler):
    calls = []

    async def fake(**kw):
        calls.append(kw)
        return handler(kw)
    monkeypatch.setattr(bot, "aux_create", fake)
    return calls


def _seed_day(since: datetime, n=8, uid=1, name="Саша"):
    for i in range(n):
        _put(since.timestamp() + 600 + i * 60, f"сообщение {i}", uid=uid, name=name)


def test_build_day_digest_few_humans_no_model(tmpdb, monkeypatch):
    calls = _patch_aux(monkeypatch, lambda kw: _resp("{}"))
    since, until = bot._day_window(date(2026, 12, 15))
    _seed_day(since, n=3)
    d = asyncio.run(bot.build_day_digest(CHAT, since, until, "nightly"))
    assert not calls and d["topics"] == [] and d["human_msgs"] == 3 and d["day"] == "2026-12-15"
    row = db.get_review_digests(CHAT, "2026-12-15", "2026-12-15")[0]
    assert row["topics"] == [] and row["stats"]["human"] == 3 and row["source"] == "nightly"


def test_build_day_digest_labels_and_cap(tmpdb, monkeypatch):
    big = json.dumps({"topics": _topics(40, size=300)}, ensure_ascii=False)
    calls = _patch_aux(monkeypatch, lambda kw: _resp(big))
    since, until = bot._day_window(date(2026, 12, 15))
    _seed_day(since)
    d = asyncio.run(bot.build_day_digest(CHAT, since, until, "backfill"))
    assert [c["label"] for c in calls] == ["weekly_backfill"]
    assert all(calls[0].get(k) == v for k, v in bot.aux_json_params(bot.REVIEW_TOPICS_SCHEMA).items())
    assert calls[0]["model"] == bot.DEFAULT_MODEL_ID
    row = db.get_review_digests(CHAT, "2026-12-15", "2026-12-15")[0]
    assert row["source"] == "backfill" and row["topics"]
    raw = json.dumps(row["topics"], ensure_ascii=False)
    assert len(raw) <= bot.REVIEW_DIGEST_MAX_CHARS
    assert len(d["full_topics"]) == 40                           # для дневного обзора — без обрезки
    asyncio.run(bot.build_day_digest(CHAT, since, until, "nightly"))
    assert calls[1]["label"] == "daily_review_chunk"


def test_build_day_digest_all_parts_failed_still_saves(tmpdb, monkeypatch):
    def boom(kw):
        raise RuntimeError("api down")
    _patch_aux(monkeypatch, boom)
    since, until = bot._day_window(date(2026, 12, 15))
    _seed_day(since)
    d = asyncio.run(bot.build_day_digest(CHAT, since, until, "nightly"))
    assert d["topics"] == [] and d["human_msgs"] == 8
    assert db.get_review_digests(CHAT, "2026-12-15", "2026-12-15")[0]["stats"]["people"][0]["msgs"] == 8


def test_topics_for_db_single_huge_topic_stays_valid_json():
    huge = [{"title": "Т" * 100, "gist": "г" * (bot.REVIEW_DIGEST_MAX_CHARS * 2)}]
    out = bot._topics_for_db(huge)
    assert out and len(json.dumps(out, ensure_ascii=False)) <= bot.REVIEW_DIGEST_MAX_CHARS
    assert bot._topics_for_db([]) == []


# ------------------------------------------------------------------ prepare_week_input

def test_week_input_size_limit_with_fat_days():
    end = date(2026, 12, 20)
    days = [end - timedelta(days=i) for i in range(6, -1, -1)]
    digests = [_digest(d, topics=_topics(60, size=400)) for d in days]
    for d in digests:
        assert len(json.dumps(d["topics"], ensure_ascii=False)) > 20000
    text, meta = bot.prepare_week_input(digests, end)
    header = text.split("\n\n")[0]
    assert len(header) <= bot.WEEKLY_HEADER_MAX_CHARS
    assert len(text) <= bot.WEEKLY_INPUT_MAX_CHARS + bot.WEEKLY_HEADER_MAX_CHARS + 2
    assert meta["topic_days"] == 7 and text.count("=== ") == 7


def test_week_input_header_missing_quiet_and_no_uid():
    end = date(2026, 12, 20)                                      # воскресенье
    digests = [
        _digest(date(2026, 12, 16), human=30, people=[{"uid": UIDS[0], "name": "Саша", "msgs": 20}, {"uid": UIDS[1], "name": "Лена", "msgs": 10}]),
        _digest(date(2026, 12, 18), human=40, people=[{"uid": UIDS[1], "name": "Лена-новая", "msgs": 25}, {"uid": UIDS[0], "name": "Саша", "msgs": 15}]),
        _digest(date(2026, 12, 19), human=2, topics=[], people=[]),
    ]
    text, meta = bot.prepare_week_input(digests, end)
    head = text.split("\n\n")[0]
    assert "14.12–20.12" in head and "Сообщений людей за неделю: 72" in head
    assert "Лена-новая — 35, Саша — 35" in head or "Саша — 35, Лена-новая — 35" in head      # агрегация по uid, имя — самое свежее
    assert "Нет данных: Пн 14.12, Вт 15.12, Ср 16.12" not in head                                # 16.12 есть
    assert "Нет данных: Пн 14.12, Вт 15.12, Чт 17.12, Вс 20.12" in head
    assert "Тихие дни" in head and "Сб 19.12" in head
    assert "=== Ср 16.12 (сообщений людей: 30) ===" in text and "=== Пт 18.12" in text and "=== Сб 19.12" not in text
    assert not any(str(u) in text for u in UIDS)                                                  # uid модели не показываем
    assert meta == {"human": 72, "start": date(2026, 12, 14), "end": end, "topic_days": 2}


def test_week_input_top_five_only():
    end = date(2026, 12, 20)
    people = [{"uid": UIDS[i], "name": f"Имя{i}", "msgs": 50 - i} for i in range(10)]
    text, _ = bot.prepare_week_input([_digest(end, people=people)], end)
    head = text.split("\n\n")[0]
    assert "Имя4" in head and "Имя5" not in head


def test_week_label_entries_feed_finish_review():
    digests = [_digest(date(2026, 12, 19), people=[{"uid": 1, "name": "Саша#2345", "msgs": 3}, {"uid": 2, "name": "Лена", "msgs": 1}])]
    entries = bot.week_label_entries(digests)
    assert bot.review_suffixed_labels(entries) == ["Саша#2345"]
    text = bot._finish_review(_resp("Саша#2345 победил Лена."), CHAT, "тест", entries)
    assert text == "Саша победил Лена."


def test_weekly_system_prompt_mentions_numbers_rule(monkeypatch):
    monkeypatch.setattr(bot, "persona_review_style", lambda c: "СТИЛЬ")
    monkeypatch.setattr(bot.db, "get_chat_bot_names", lambda c: "")
    s = bot._weekly_review_system(CHAT)
    assert "СТИЛЬ" in s and "ТОЛЬКО из шапки" in s and "фельетон" in s and "2500-3500" in s
    assert bot._REVIEW_BLOCKS_RULE in s and bot._REVIEW_PLAIN_RULE in s and bot._REVIEW_BLOCKS_RULE in bot._review_system(CHAT)


# ------------------------------------------------------------------ пометки

def test_week_note_prefix_and_history_text():
    note = bot._review_week_note(321, date(2026, 12, 14), date(2026, 12, 20))
    assert note.startswith("(обзор недели по 321 сообщениям за 7 дней (14.12–20.12);")
    assert bot.REVIEW_NOTE_PREFIXES == ("(обзор дня по", "(обзор недели по")
    review = "Вступление.\n\n🔥 Сюжет недели\nтекст\n\n⚖ Герой\nтекст\n\nАфоризм."
    out = bot._review_history_text(321, review, note)
    assert out.startswith(note) and "Сюжет недели" in out and len(out) <= bot.REVIEW_HISTORY_MAX_CHARS
    daily = bot._review_history_text(5, review)
    assert daily.startswith(bot._review_sent_note(5))                # дневной формат не изменился


def test_build_review_log_drops_both_review_notes():
    rows = [
        {"ts": 1000, "sender": "Клодушка", "text": bot._review_sent_note(9) + "\nТемы", "is_bot": True, "user_id": 0},
        {"ts": 1001, "sender": "Клодушка", "text": bot._review_week_note(9, date(2026, 12, 14), date(2026, 12, 20)) + "\nТемы", "is_bot": True, "user_id": 0},
        {"ts": 1002, "sender": "Саша", "text": bot._review_week_note(9, date(2026, 12, 14), date(2026, 12, 20)), "is_bot": False, "user_id": 5},
        {"ts": 1003, "sender": "Саша", "text": "живая реплика", "is_bot": False, "user_id": 5},
    ]
    log = bot.build_review_log(rows)
    assert [e["line"].split(": ", 1)[1] for e in log][-1] == "живая реплика" and len(log) == 2   # реплика человека с тем же текстом остаётся


def test_leaked_week_note_is_dropped_from_reply():
    leaked = bot._review_week_note(9, date(2026, 12, 14), date(2026, 12, 20)) + "\nТемы обзора: …"
    text, changed = bot.strip_leaked_service_note(leaked)
    assert text == "" and changed
    text, changed = bot.strip_leaked_service_note(bot._review_sent_note(9) + "\nТемы")
    assert text == "" and changed


def test_abuse_skip_prefixes_include_week_note():
    p = bot._abuse_skip_prefixes()
    assert "(обзор недели по" in p and "(обзор дня по" in p
    assert bot._review_week_note(1, date(2026, 12, 14), date(2026, 12, 20)).startswith(p)


def test_core_rules_mention_week_note():
    assert bot.REVIEW_WEEK_LABEL in bot._core_rules()


# ------------------------------------------------------------------ ночной джоб

class _TgBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append(text)
        return SimpleNamespace(message_id=len(self.sent))


def _job(monkeypatch, now, *, daily=1, weekly=1, tier="paid", weekly_text="Недельный обзор: сюжет недели.\n\nБлок\nтекст\n\nАфоризм.",
         chunk_fail=False):
    monkeypatch.setattr(bot, "_berlin_now", lambda: now)
    monkeypatch.setattr(db, "get_review_chats", lambda: [{"chat_id": CHAT, "daily_review_enabled": daily, "weekly_review_enabled": weekly}])
    monkeypatch.setattr(bot, "chat_tier", lambda c: tier)
    monkeypatch.setattr(bot, "context_bot_id", 7)
    monkeypatch.setattr(bot, "persona_review_style", lambda c: "стиль")

    def handler(kw):
        label = kw["label"]
        if label in ("daily_review_chunk", "weekly_backfill"):
            if chunk_fail:
                raise RuntimeError("down")
            return _resp(json.dumps({"topics": _topics(1, tag="Выжимка")}, ensure_ascii=False))
        if label == "weekly_review":
            return _resp(weekly_text)
        return _resp("Дневной обзор: сюжет дня.\n\nБлок\nтекст\n\nАфоризм.")
    calls = _patch_aux(monkeypatch, handler)
    tg = _TgBot()
    return calls, tg


def _last_bot_text():
    """Последняя запись бота в group_messages (по id: у засеянных строк время из «будущего» заглушки)."""
    conn = db.get_conn()
    r = conn.execute("SELECT content FROM group_messages WHERE chat_id = ? AND is_bot = 1 ORDER BY id DESC LIMIT 1", (CHAT,)).fetchone()
    conn.close()
    return r[0] if r else None


def _run_job(tg):
    asyncio.run(bot.daily_chat_review(SimpleNamespace(bot=tg)))


def _seed_today(now, n=8):
    since, _ = bot._review_window(now)
    _seed_day(since, n=n)


def _seed_prev_digests(now, days=(1, 2, 3)):
    for k in days:
        d = now.date() - timedelta(days=k)
        db.save_review_digest(CHAT, d.isoformat(), 0, 1, 20, json.dumps(_topics(2, tag=f"Д{k}-")),
                              json.dumps({"human": 20, "bot": 0, "people": [{"uid": UIDS[0], "name": "Саша", "msgs": 20}]}), "nightly")


def test_job_sunday_both_flags_only_weekly(tmpdb, monkeypatch):
    calls, tg = _job(monkeypatch, SUNDAY)
    _seed_today(SUNDAY)
    _seed_prev_digests(SUNDAY)
    _run_job(tg)
    labels = [c["label"] for c in calls]
    assert labels.count("daily_review_chunk") == 1 and "weekly_review" in labels and "daily_review" not in labels
    assert len(tg.sent) == 1 and tg.sent[0].endswith(bot.WEEKLY_REVIEW_FOOTER) and bot.DAILY_REVIEW_FOOTER not in tg.sent[0]
    wk = next(c for c in calls if c["label"] == "weekly_review")
    assert wk["model"] == bot.DAILY_REVIEW_MODEL_ID and wk["max_hops"] == 1 and "Д1-0" in wk["messages"][0]["content"]
    assert "Выжимка0" in wk["messages"][0]["content"]                        # сегодняшняя ночная выжимка вошла в неделю
    saved = _last_bot_text()
    assert saved.startswith("(обзор недели по") and bot.WEEKLY_REVIEW_FOOTER not in saved
    assert db.get_review_digests(CHAT, "2026-12-20", "2026-12-20")[0]["source"] == "nightly"


def test_job_sunday_weekly_failed_falls_back_to_daily(tmpdb, monkeypatch):
    calls, tg = _job(monkeypatch, SUNDAY, weekly_text="")
    _seed_today(SUNDAY)
    _seed_prev_digests(SUNDAY)
    _run_job(tg)
    labels = [c["label"] for c in calls]
    assert "weekly_review" in labels and "daily_review" in labels
    assert len(tg.sent) == 1 and tg.sent[0].endswith(bot.DAILY_REVIEW_FOOTER)
    assert _last_bot_text().startswith("(обзор дня по")


def test_job_sunday_little_data_goes_daily(tmpdb, monkeypatch):
    """Дней с темами меньше WEEKLY_MIN_DAYS (только сегодняшний) → недельного нет, ушёл обычный дневной; модель недельного не звали."""
    calls, tg = _job(monkeypatch, SUNDAY)
    _seed_today(SUNDAY)
    _run_job(tg)
    labels = [c["label"] for c in calls]
    assert "weekly_review" not in labels and "daily_review" in labels
    assert len(tg.sent) == 1 and tg.sent[0].endswith(bot.DAILY_REVIEW_FOOTER)


def test_job_sunday_weekly_off_sends_daily(tmpdb, monkeypatch):
    calls, tg = _job(monkeypatch, SUNDAY, weekly=0)
    _seed_today(SUNDAY)
    _seed_prev_digests(SUNDAY)
    _run_job(tg)
    labels = [c["label"] for c in calls]
    assert "weekly_review" not in labels and "daily_review" in labels


def test_job_weekday_daily_off_weekly_on_only_digest(tmpdb, monkeypatch):
    calls, tg = _job(monkeypatch, WEDNESDAY, daily=0, weekly=1)
    _seed_today(WEDNESDAY)
    _run_job(tg)
    assert [c["label"] for c in calls] == ["daily_review_chunk"] and not tg.sent
    assert db.get_review_digests(CHAT, "2026-12-16", "2026-12-16")[0]["topics"][0]["title"] == "Выжимка0"


def test_job_weekday_weekly_never_sent(tmpdb, monkeypatch):
    calls, tg = _job(monkeypatch, WEDNESDAY)
    _seed_today(WEDNESDAY)
    _seed_prev_digests(WEDNESDAY)
    _run_job(tg)
    assert "weekly_review" not in [c["label"] for c in calls] and len(tg.sent) == 1


def test_job_free_chat_does_nothing(tmpdb, monkeypatch):
    calls, tg = _job(monkeypatch, SUNDAY, tier="free")
    _seed_today(SUNDAY)
    _run_job(tg)
    assert not calls and not tg.sent
    assert db.get_review_digests(CHAT, "2026-01-01", "2027-01-01") == []


def test_job_branch_b_reuses_digest_topics(tmpdb, monkeypatch):
    monkeypatch.setattr(bot, "REVIEW_SINGLE_MAX_CHARS", 0)                     # всегда ветка B
    calls, tg = _job(monkeypatch, WEDNESDAY)
    _seed_today(WEDNESDAY)
    _run_job(tg)
    labels = [c["label"] for c in calls]
    assert labels.count("daily_review_chunk") == 1 and labels.count("daily_review") == 1      # второго прохода Haiku нет
    daily = next(c for c in calls if c["label"] == "daily_review")
    assert "Выжимка0" in daily["messages"][0]["content"] and "выжимки тем" in daily["messages"][0]["content"]


def test_job_digest_failure_does_not_block_daily(tmpdb, monkeypatch):
    calls, tg = _job(monkeypatch, WEDNESDAY)
    _seed_today(WEDNESDAY)

    async def boom(*a, **k):
        raise RuntimeError("digest down")
    monkeypatch.setattr(bot, "build_day_digest", boom)
    _run_job(tg)
    assert [c["label"] for c in calls] == ["daily_review"] and len(tg.sent) == 1


def test_job_all_chunks_failed_branch_b_recomputes(tmpdb, monkeypatch):
    """Выжимка не получилась (темы []) — ветка B считает темы сама, как раньше (здесь тоже падает → дневного нет, но попытка была)."""
    monkeypatch.setattr(bot, "REVIEW_SINGLE_MAX_CHARS", 0)
    calls, tg = _job(monkeypatch, WEDNESDAY, chunk_fail=True)
    _seed_today(WEDNESDAY)
    _run_job(tg)
    assert [c["label"] for c in calls].count("daily_review_chunk") == 2 and not tg.sent


# ------------------------------------------------------------------ prepare_review_input с готовыми темами

def test_prepare_review_input_with_topics_skips_haiku(monkeypatch):
    monkeypatch.setattr(bot, "REVIEW_SINGLE_MAX_CHARS", 0)
    calls = _patch_aux(monkeypatch, lambda kw: _resp("{}"))
    entries = [{"ts": i * 60, "line": f"{i} x", "is_bot": False, "uid": 1, "label": "С"} for i in range(10)]
    branch, content = asyncio.run(bot.prepare_review_input(-1, entries, [{"title": "Готовая тема"}]))
    assert branch == "B" and not calls and "Готовая тема" in content


# ------------------------------------------------------------------ /review week

class _Msg:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kw):
        self.replies.append(text)
        return SimpleNamespace(message_id=1)


def _cmd(monkeypatch, *, admin=False, last_week=0, last_day=0, now=1_800_000_000, week=True, prepared=None, tier="paid"):
    monkeypatch.setattr(bot, "is_admin", lambda uid: admin)

    async def _ica(ctx, cid, uid):
        return True
    monkeypatch.setattr(bot, "is_chat_admin", _ica)
    monkeypatch.setattr(bot, "chat_tier", lambda cid: tier)
    prefixes = []

    def last(cid, p):
        prefixes.append(p)
        return last_week if p == "(" + bot.REVIEW_WEEK_LABEL else last_day
    monkeypatch.setattr(db, "get_last_review_ts", last)
    monkeypatch.setattr(bot.time, "time", lambda: now)
    monkeypatch.setattr(bot, "collect_review_entries", lambda cid: ([], 0))
    asked = []

    async def fake_input(cid, end_day):
        asked.append(end_day)
        return prepared
    monkeypatch.setattr(bot, "weekly_review_input", fake_input)

    async def typing(*a, **k):
        return None
    monkeypatch.setattr(bot, "_typing", typing)
    msg = _Msg()
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=42), effective_chat=SimpleNamespace(id=CHAT, type="supergroup"),
                          message=msg, effective_message=msg)
    ctx = SimpleNamespace(args=["week"] if week else [], bot=SimpleNamespace())
    asyncio.run(bot.cmd_review(upd, ctx))
    return msg.replies, asked, prefixes


def test_week_cooldown_24h_for_chat_admin(monkeypatch):
    now = 1_800_000_000
    r, asked, _ = _cmd(monkeypatch, last_week=now - 23 * 3600, now=now)
    assert len(r) == 1 and r[0].startswith("Недельный обзор уже был") and not asked
    t_last = datetime.fromtimestamp(now - 23 * 3600, BERLIN)
    assert f"{t_last:%d.%m %H:%M}" in r[0] and f"{t_last + timedelta(days=1):%d.%m %H:%M}" in r[0]


def test_week_after_cooldown_asks_input_and_few_data(monkeypatch):
    now = 1_800_000_000
    r, asked, _ = _cmd(monkeypatch, last_week=now - 25 * 3600, now=now)
    assert r == ["Маловато данных за неделю."] and len(asked) == 1


def test_week_bot_admin_has_no_cooldown_and_no_tier(monkeypatch):
    now = 1_800_000_000
    r, asked, prefixes = _cmd(monkeypatch, admin=True, last_week=now - 60, now=now, tier="free")
    assert r == ["Маловато данных за неделю."] and asked and prefixes == []


def test_week_end_day_is_last_completed(monkeypatch):
    monkeypatch.setattr(bot, "_berlin_now", lambda: datetime(2026, 12, 18, 15, 0, tzinfo=BERLIN))
    _, asked, _ = _cmd(monkeypatch)
    assert asked == [date(2026, 12, 17)]                                       # сегодняшний незавершённый день не входит


def test_week_not_started_daily_cooldown_ignores_week_rows_for_week_cmd(monkeypatch):
    now = 1_800_000_000
    r, asked, prefixes = _cmd(monkeypatch, last_day=now - 60, last_week=0, now=now)   # дневной только что был, недельная команда — своё окно
    assert r == ["Маловато данных за неделю."] and prefixes == ["(" + bot.REVIEW_WEEK_LABEL]


def test_daily_review_cooldown_counts_week_review(monkeypatch):
    now = 1_800_000_000
    last = now - 30 * 60
    r, asked, prefixes = _cmd(monkeypatch, week=False, last_week=last, now=now)
    t0 = datetime.fromtimestamp(last, BERLIN)
    t1 = datetime.fromtimestamp(last + 3600, BERLIN)
    assert r == [f"Обзор уже был в {t0:%H:%M}, следующий — после {t1:%H:%M}."]
    assert prefixes == list(bot.REVIEW_NOTE_PREFIXES)


def test_week_cmd_success_path_saves_note(tmpdb, monkeypatch):
    prepared = ("вход недели", {"human": 77, "start": date(2026, 12, 11), "end": date(2026, 12, 17), "topic_days": 3}, [])
    monkeypatch.setattr(bot, "persona_review_style", lambda c: "стиль")
    monkeypatch.setattr(bot, "context_bot_id", 7)
    seen = {}

    async def fake_call(ctx, chat_id, **kw):
        seen.update(kw)
        return _resp("Вступление недели.\n\nСюжет\nтекст\n\nАфоризм.")
    monkeypatch.setattr(bot, "call_claude", fake_call)
    r, asked, _ = _cmd(monkeypatch, admin=True, prepared=prepared)
    assert r == ["Вступление недели.\n\nСюжет\nтекст\n\nАфоризм."]                # без футера
    assert seen["label"] == f"/review week chat={CHAT}"
    saved = _last_bot_text()
    assert saved.startswith("(обзор недели по 77 сообщениям за 7 дней (11.12–17.12);")


# ------------------------------------------------------------------ настройка и команды

def test_registry_and_menu():
    s = bot.SETTINGS["weekly_review"]
    assert s.label == "Недельный обзор" and s.kind == "bool" and s.who == "chat_admin" and s.free_policy == "allow"
    assert s.cmd == "/weekly_on, /weekly_off"
    review = next(sec for sec in bot.SETTINGS_MENU if sec[0] == "review")
    assert review[3] == ("review_enabled", "weekly_review", "review_persona")
    assert bot.MENU_KEY_CODES["weekly_review"] == "wr"


def test_weekly_setting_writes_own_flag_only(tmpdb):
    conn = db.get_conn()
    conn.execute("INSERT INTO allowed_chats (chat_id, name, status) VALUES (?, 'g', 'approved')", (CHAT,))
    conn.commit()
    conn.close()
    ok, why = asyncio.run(bot.apply_setting("weekly_review", CHAT, False))
    assert ok, why
    row = db.get_chat_row(CHAT)
    assert row["weekly_review_enabled"] == 0 and row["daily_review_enabled"] == 1
    assert bot.SETTINGS["weekly_review"].get(CHAT)["value"] is False
    ok, why = asyncio.run(bot.apply_setting("weekly_review", -999, True))
    assert not ok and "не известен" in why


def test_purge_job_cleans_digests(tmpdb, monkeypatch):
    monkeypatch.setattr(bot, "_berlin_now", lambda: SUNDAY)
    db.save_review_digest(CHAT, "2026-10-01", 0, 1, 1, "[]", "{}", "nightly")
    db.save_review_digest(CHAT, "2026-12-19", 0, 1, 1, "[]", "{}", "nightly")
    asyncio.run(bot.memory_purge_job())
    assert [r["day"] for r in db.get_review_digests(CHAT, "2026-01-01", "2027-01-01")] == ["2026-12-19"]


def test_weekly_commands_registered_and_documented():
    assert "/weekly_on" in bot.USER_HELP and "/weekly_off" in bot.USER_HELP and "/review [week]" in bot.USER_HELP
    assert "/weekly_on" in bot.ADMIN_HELP
