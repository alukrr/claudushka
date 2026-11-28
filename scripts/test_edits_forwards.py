"""Юнит-тесты правок и пересланных сообщений (v2.26.0, docs/claude/tz-edits-forwards.md). Без сети.

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_edits_forwards.py -q
"""
import asyncio
import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
import db  # noqa: E402
Path.mkdir = _orig_mkdir

CHAT, CHAT2 = -1001234567890, -1009876543210
A, B = 101, 102
FWD = "[Переслано от "


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    return tmp_path / "t.db"


def _msg(mid, text=None, caption=None, origin=None, from_id=A, chat=CHAT, kind="supergroup", **extra):
    m = NS(message_id=mid, text=text, caption=caption, forward_origin=origin, from_user=NS(id=from_id, first_name="Аня"),
           photo=None, animation=None, document=None, video=None, voice=None, video_note=None,
           reply_to_message=None, chat=NS(id=chat, type=kind), chat_id=chat, date=None)
    for k, v in extra.items():
        setattr(m, k, v)
    return m


def _origin_user(uid, first="Боря"):
    return NS(type="user", sender_user=NS(id=uid, first_name=first))


# ------------------------------------------------------------------ forward_label

def test_forward_label_user():
    assert bot.forward_label(_msg(1, "x", origin=_origin_user(B))) == "[Переслано от Боря]"


def test_forward_label_hidden_chat_channel():
    assert bot.forward_label(_msg(1, "x", origin=NS(type="hidden_user", sender_user_name="Скрытый"))) == "[Переслано от Скрытый]"
    assert bot.forward_label(_msg(1, "x", origin=NS(type="chat", sender_chat=NS(title="Чат")))) == "[Переслано от Чат]"
    assert bot.forward_label(_msg(1, "x", origin=NS(type="channel", chat=NS(title="Канал")))) == "[Переслано от Канал]"


def test_forward_label_own_message_and_not_forwarded():
    assert bot.forward_label(_msg(1, "x", origin=_origin_user(A))) is None
    assert bot.forward_label(_msg(1, "x")) is None


def test_forward_label_empty_and_long_name():
    assert bot.forward_label(_msg(1, "x", origin=NS(type="hidden_user", sender_user_name=""))) == "[Переслано]"
    assert bot.forward_label(_msg(1, "x", origin=NS(type="chat", sender_chat=NS(title=None)))) == "[Переслано]"
    long = bot.forward_label(_msg(1, "x", origin=NS(type="channel", chat=NS(title="Я" * 500))))
    assert long == f"[Переслано от {'Я' * bot.FORWARD_NAME_MAX}]"


def test_forward_name_brackets_do_not_break_prefix():
    lab = bot.forward_label(_msg(1, "x", origin=NS(type="channel", chat=NS(title="[A] новости"))))
    assert lab == "[Переслано от (A) новости]"
    assert bot._FWD_PREFIX_RE.match(lab + " ")


def test_forward_prefix_has_space():
    assert bot.forward_prefix(_msg(1, "x", origin=_origin_user(B))) == "[Переслано от Боря] "
    assert bot.forward_prefix(_msg(1, "x")) == ""


# ------------------------------------------------------------------ правила

def test_forward_rule_in_both_extract_prompts():
    import inspect
    assert "[Переслано от …]" in bot.FORWARD_RULE and "profile_updates" in bot.FORWARD_RULE
    assert "+ _profile_rules() + FORWARD_RULE" in inspect.getsource(bot._extract_private_raw)
    assert "+ _profile_rules() + FORWARD_RULE" in inspect.getsource(bot.extract_all_participants_memory)


def test_core_rules_mention_forward_and_edit():
    r = bot._core_rules()
    assert "[Переслано от …]" in r and "(исправлено)" in r


# ------------------------------------------------------------------ replace_row_caption / edited_row_content

def test_replace_caption_simple_tag():
    assert bot.replace_row_caption("[Фото: кот на окне] старая", "новая") == "[Фото: кот на окне] новая (исправлено)"


def test_replace_caption_bare_tag_gated():
    assert bot.replace_row_caption("[Фото] старая", "новая") == "[Фото] новая (исправлено)"
    assert bot.replace_row_caption("[Файл: a.txt] старая", "новая") == "[Файл: a.txt] новая (исправлено)"


def test_replace_caption_description_with_bracket():
    old = "[Видео: человек держит [табличку] и смеётся] старая"
    assert bot.replace_row_caption(old, "новая") == "[Видео: человек держит [табличку] и смеётся] новая (исправлено)"


def test_replace_caption_keeps_forward_prefix():
    old = "[Переслано от Боря] [GIF: пляска] старая"
    assert bot.replace_row_caption(old, "новая") == "[Переслано от Боря] [GIF: пляска] новая (исправлено)"


def test_replace_caption_unparseable_fallback_not_doubled():
    old = "[Голосовое] текст расшифровки"
    once = bot.replace_row_caption(old, "подпись1")
    assert once == "[Голосовое] текст расшифровки (подпись исправлена: подпись1)"
    twice = bot.replace_row_caption(once, "подпись2")
    assert twice == "[Голосовое] текст расшифровки (подпись исправлена: подпись2)"
    unclosed = bot.replace_row_caption("[Фото: без конца", "н")
    assert unclosed.endswith("(подпись исправлена: н)")


def test_edited_text_replaced_and_marker_not_doubled():
    once = bot.edited_row_content("опечтка", "опечатка", caption=False)
    assert once == "опечатка (исправлено)"
    twice = bot.edited_row_content(once, "опечатка!", caption=False)
    assert twice == "опечатка! (исправлено)"
    capt = bot.edited_row_content("[Фото: кот] a (исправлено)", "b", caption=True)
    assert capt == "[Фото: кот] b (исправлено)"


def test_edit_keeps_forward_mark_on_text():
    assert bot.edited_row_content("[Переслано от Боря] текст", "новый", caption=False) == "[Переслано от Боря] новый (исправлено)"
    assert bot.edited_row_content("[Переслано] текст", "новый", caption=False) == "[Переслано] новый (исправлено)"


# ------------------------------------------------------------------ БД

def test_migration_conversations_tg_id_old_db(tmp_path, monkeypatch):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE conversations (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, role TEXT NOT NULL, "
              "content TEXT NOT NULL, timestamp INTEGER NOT NULL)")
    c.execute("INSERT INTO conversations (user_id, role, content, timestamp) VALUES (1, 'user', 'старая', 5)")
    c.commit()
    c.close()
    monkeypatch.setattr(db, "DB_PATH", p)
    db.init_db()
    db.init_db()
    conn = db.get_conn()
    assert "tg_message_id" in [r[1] for r in conn.execute("PRAGMA table_info(conversations)")]
    assert conn.execute("SELECT tg_message_id FROM conversations").fetchone()[0] is None
    assert conn.execute("SELECT name FROM sqlite_master WHERE name='idx_conversations_tg'").fetchone()
    conn.close()
    db.save_message(1, "user", "новая", tg_message_id=7)
    assert db.get_private_user_row(1, 7) == "новая"


def test_edit_group_message_found_and_isolated(tmpdb):
    db.save_group_message(CHAT, A, "Аня", "опечтка", tg_message_id=5)
    db.save_group_message(CHAT2, A, "Аня", "другой чат", tg_message_id=5)     # тот же id Telegram в другой группе
    assert db.edit_group_message(CHAT, 5, "опечатка (исправлено)") is True
    assert db.get_group_human_row(CHAT, 5) == "опечатка (исправлено)"
    assert db.get_group_human_row(CHAT2, 5) == "другой чат"
    assert db.edit_group_message(CHAT, 99, "x") is False


def test_edit_group_message_not_bot_row_and_hidden_kept(tmpdb):
    db.save_group_message(CHAT, bot.BOT_ID if hasattr(bot, "BOT_ID") else 999, "Клодушка", "ответ бота", is_bot=True, tg_message_id=6)
    assert db.edit_group_message(CHAT, 6, "подмена") is False
    assert db.get_group_human_row(CHAT, 6) is None
    rid = db.save_group_message(CHAT, A, "Аня", "скрытая", tg_message_id=8)
    conn = db.get_conn()
    conn.execute("UPDATE group_messages SET hidden = 1 WHERE id = ?", (rid,))
    conn.commit()
    conn.close()
    assert db.edit_group_message(CHAT, 8, "исправленная") is True
    conn = db.get_conn()
    assert tuple(conn.execute("SELECT hidden, content FROM group_messages WHERE id = ?", (rid,)).fetchone()) == (1, "исправленная")
    conn.close()


def test_edit_private_message(tmpdb):
    db.get_or_create_user(A, "u", "U")
    db.save_message(A, "user", "опечтка", tg_message_id=11)
    db.save_message(A, "assistant", "ответ")
    assert db.edit_private_message(A, 11, "опечатка (исправлено)") is True
    assert db.get_private_user_row(A, 11) == "опечатка (исправлено)"
    assert db.edit_private_message(A, 12, "x") is False
    assert db.edit_private_message(B, 11, "x") is False          # чужой тред
    assert [r["content"] for r in db.get_conversation_rows(A, 5)] == ["опечатка (исправлено)", "ответ"]


# ------------------------------------------------------------------ handle_edited_message

class _Boom:
    def __init__(self):
        self.calls = 0

    def __call__(self, *a, **k):
        self.calls += 1
        raise AssertionError("правка не должна звать модель")


@pytest.fixture()
def nomodel(monkeypatch):
    boom = _Boom()
    for name in ("call_claude", "sync_create", "aux_create", "_dialog_call", "call_claude_aux"):
        if hasattr(bot, name):
            monkeypatch.setattr(bot, name, boom)
    return boom


def _edit_update(msg, kind="supergroup", chat=CHAT, user=A):
    return NS(message=None, edited_message=msg, effective_user=NS(id=user), effective_chat=NS(id=chat, type=kind),
              effective_message=msg)


def test_edit_in_group_updates_row_no_model(tmpdb, nomodel):
    db.save_group_message(CHAT, A, "Аня", "опечтка", tg_message_id=5)
    asyncio.run(bot.handle_message(_edit_update(_msg(5, "опечатка")), None))
    assert db.get_group_human_row(CHAT, 5) == "опечатка (исправлено)"
    assert nomodel.calls == 0


def test_edit_caption_in_group_keeps_tag(tmpdb, nomodel):
    db.save_group_message(CHAT, A, "Аня", "[Фото: кот] старая", tg_message_id=5)
    asyncio.run(bot.handle_message(_edit_update(_msg(5, None, caption="новая")), None))
    assert db.get_group_human_row(CHAT, 5) == "[Фото: кот] новая (исправлено)"


def test_edit_in_private_updates_row_no_model(tmpdb, nomodel):
    db.get_or_create_user(A, "u", "U")
    db.save_message(A, "user", "опечтка", tg_message_id=21)
    db.save_message(A, "assistant", "ответ")
    asyncio.run(bot.handle_message(_edit_update(_msg(21, "опечатка", chat=A, kind="private"), kind="private", chat=A), None))
    assert db.get_private_user_row(A, 21) == "опечатка (исправлено)"
    assert nomodel.calls == 0


def test_edit_without_text_does_nothing(tmpdb, nomodel):
    db.save_group_message(CHAT, A, "Аня", "как было", tg_message_id=5)
    asyncio.run(bot.handle_message(_edit_update(_msg(5, None, caption=None)), None))
    assert db.get_group_human_row(CHAT, 5) == "как было"


def test_edit_unknown_row_is_silent(tmpdb, nomodel, caplog):
    import logging
    caplog.set_level(logging.INFO)
    asyncio.run(bot.handle_message(_edit_update(_msg(404, "что-то")), None))
    assert any("EDIT chat=" in r.getMessage() and "skip=no_row" in r.getMessage() for r in caplog.records)
    assert not any("что-то" in r.getMessage() for r in caplog.records)   # текст в лог не пишем


def test_edit_in_other_group_does_not_touch_this(tmpdb, nomodel):
    db.save_group_message(CHAT, A, "Аня", "первая группа", tg_message_id=5)
    db.save_group_message(CHAT2, A, "Аня", "вторая группа", tg_message_id=5)
    asyncio.run(bot.handle_message(_edit_update(_msg(5, "правка", chat=CHAT2), chat=CHAT2), None))
    assert db.get_group_human_row(CHAT, 5) == "первая группа"
    assert db.get_group_human_row(CHAT2, 5) == "правка (исправлено)"


def test_edit_in_dev_mode_ignored(tmpdb, nomodel, monkeypatch):
    db.get_or_create_user(A, "u", "U")
    db.save_message(A, "user", "опечтка", tg_message_id=21)
    monkeypatch.setattr(bot, "dev_mode_active", lambda uid: True)
    asyncio.run(bot.handle_message(_edit_update(_msg(21, "опечатка", chat=A, kind="private"), kind="private", chat=A), None))
    assert db.get_private_user_row(A, 21) == "опечтка"


# ------------------------------------------------------------------ пометка в записи

def _group_update(msg):
    return NS(message=msg, edited_message=None, effective_user=NS(id=A, first_name="Аня", username="a", full_name="Аня"),
              effective_chat=NS(id=CHAT, type="supergroup"), effective_message=msg)


def test_forwarded_text_in_group_marked(tmpdb, monkeypatch):
    monkeypatch.setattr(bot, "context_bot_id", None)
    monkeypatch.setattr(bot, "is_bot_mentioned", lambda u: False)
    asyncio.run(bot.handle_message(_group_update(_msg(30, "чужой текст", origin=_origin_user(B))), None))
    row = db.get_group_human_row(CHAT, 30)
    assert row == "[Переслано от Боря] чужой текст"


def test_own_forward_and_plain_text_not_marked(tmpdb, monkeypatch):
    monkeypatch.setattr(bot, "context_bot_id", None)
    monkeypatch.setattr(bot, "is_bot_mentioned", lambda u: False)
    asyncio.run(bot.handle_message(_group_update(_msg(31, "свои слова", origin=_origin_user(A))), None))
    asyncio.run(bot.handle_message(_group_update(_msg(32, "обычное")), None))
    assert db.get_group_human_row(CHAT, 31) == "свои слова"
    assert db.get_group_human_row(CHAT, 32) == "обычное"


def test_forwarded_photo_caption_in_group_marked_before_tag(tmpdb, monkeypatch):
    monkeypatch.setattr(bot, "context_bot_id", None)
    monkeypatch.setattr(bot, "is_bot_mentioned", lambda u: False)

    async def fake_recognize(context, photo):
        return "кот"
    monkeypatch.setattr(bot, "_recognize_photo_for_context", fake_recognize)
    monkeypatch.setattr(db, "is_group_verified", lambda chat_id: True)
    msg = _msg(33, None, caption="смотрите", origin=NS(type="channel", chat=NS(title="Канал")), photo=[NS(file_id="f")])
    asyncio.run(bot.handle_message(_group_update(msg), None))
    assert db.get_group_human_row(CHAT, 33) == "[Переслано от Канал] [Фото: кот] смотрите"


def test_forward_mark_survives_group_transcript(tmpdb, monkeypatch):
    monkeypatch.setattr(bot, "context_bot_id", None)
    monkeypatch.setattr(bot, "is_bot_mentioned", lambda u: False)
    asyncio.run(bot.handle_message(_group_update(_msg(34, "цитата", origin=_origin_user(B))), None))
    rows = db.get_group_transcript(CHAT, 5)
    assert rows[-1]["text"].startswith("[Переслано от Боря] ")


def test_forwarded_in_private_goes_to_model_and_thread(tmpdb, monkeypatch):
    db.get_or_create_user(A, "u", "U")
    seen = {}

    async def fake_dialog_call(context, chat_id, user_id, is_group, **kw):
        seen["messages"] = kw["messages"]
        return NS(stop_reason="end_turn")

    async def fake_search(*a, **k):
        return "", "", []

    async def ok(*a, **k):
        return True

    class _Msg(NS):
        async def reply_text(self, *a, **k):
            seen.setdefault("replies", []).append(a)
            return NS(message_id=1)

    msg = _Msg(**vars(_msg(40, "чужая мысль", origin=_origin_user(B), chat=A, kind="private")))
    upd = NS(message=msg, edited_message=None, effective_user=NS(id=A, first_name="Аня", username="u", full_name="Аня"),
             effective_chat=NS(id=A, type="private"), effective_message=msg)
    ctx = NS(bot=NS(send_chat_action=ok))
    monkeypatch.setattr(bot, "_dialog_call", fake_dialog_call)
    monkeypatch.setattr(bot, "search_with_provider", fake_search)
    monkeypatch.setattr(bot, "_check_message_limit", ok)
    monkeypatch.setattr(bot, "response_text", lambda r: "принято")
    monkeypatch.setattr(bot, "_count_reply", lambda *a, **k: None)
    monkeypatch.setattr(bot, "_maybe_extract_private_memory", lambda *a, **k: False)
    monkeypatch.setattr(bot, "dev_mode_active", lambda uid: False)
    asyncio.run(bot.handle_message(upd, ctx))
    assert "messages" in seen, seen
    last_user = [m for m in seen["messages"] if m["role"] == "user"][-1]
    text = last_user["content"] if isinstance(last_user["content"], str) else " ".join(b.get("text", "") for b in last_user["content"])
    assert "[Переслано от Боря] чужая мысль" in text
    assert db.get_private_user_row(A, 40) == "[Переслано от Боря] чужая мысль"
