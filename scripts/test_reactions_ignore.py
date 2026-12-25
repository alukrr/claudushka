"""Реже реакции, /reactions, ручной игнор /ignore (docs/claude/tz-reactions-ignore.md). Без сети, во временной SQLite.

    TELEGRAM_BOT_TOKEN=x python -m pytest scripts/test_reactions_ignore.py -q
"""
import asyncio
import os
import sqlite3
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
from telegram.error import BadRequest, NetworkError  # noqa: E402
Path.mkdir = _orig_mkdir

CHAT = -1001234567890
BOT = 999
MEMBER, TARGET, MANAGER, TG_ADMIN, BOT_ADMIN, OTHER_BOT = 101, 102, 103, 104, 105, 106


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    db.ensure_group(CHAT, "Тест", None)
    db.add_chat_manager(CHAT, MANAGER, TG_ADMIN)
    monkeypatch.setattr(bot, "context_bot_id", BOT)
    monkeypatch.setattr(bot, "ADMIN_IDS", {BOT_ADMIN})
    for d in (bot._reaction_last_check, bot._reaction_new_lines, bot._reaction_allowed_cache, bot._reacted,
              bot._photo_albums, bot._recent_photos, bot._recent_albums):
        d.clear()


class _Bot:
    def __init__(self, fail=None):
        self.fail = fail

    async def get_chat_member(self, chat_id, uid):
        if self.fail:
            raise self.fail
        if uid not in (MEMBER, TARGET, MANAGER, TG_ADMIN, BOT_ADMIN, OTHER_BOT):
            raise BadRequest("user not found")
        status = "administrator" if uid == TG_ADMIN else "member"
        return SimpleNamespace(status=status, is_member=True,
                               user=SimpleNamespace(id=uid, is_bot=uid == OTHER_BOT, full_name=f"u{uid}", username=None))


def _user(uid, is_bot=False):
    return SimpleNamespace(id=uid, is_bot=is_bot, first_name=f"Имя{uid}", full_name=f"Имя{uid}", username=None)


def _msg(uid, text="", reply=None, **kw):
    out = []

    async def reply_text(t, **k):
        out.append(t)
        return SimpleNamespace(message_id=900)
    base = dict(text=text, caption=None, photo=None, document=None, animation=None, video=None, voice=None, video_note=None,
                media_group_id=None, reply_to_message=reply, entities=[], caption_entities=[], message_id=int(time.time() * 1000) % 10**9,
                date=datetime.now(timezone.utc), from_user=_user(uid), forward_origin=None, quote=None, sender_chat=None,
                reply_text=reply_text, out=out)
    base.update(kw)
    return SimpleNamespace(**base)


def _upd(uid, message, chat_id=CHAT):
    chat = SimpleNamespace(id=chat_id, type="supergroup" if chat_id < 0 else "private", title="Тест")
    return SimpleNamespace(effective_chat=chat, effective_user=_user(uid), message=message, effective_message=message,
                           edited_message=None)


def _cmd(fn, uid, *args, reply=None, chat_id=CHAT, tg=None):
    m = _msg(uid, reply=reply)
    ctx = SimpleNamespace(args=list(args), bot=tg or _Bot())
    asyncio.run(fn(_upd(uid, m, chat_id), ctx))
    return "\n".join(m.out)


def _bot_reply():
    return SimpleNamespace(from_user=_user(BOT, is_bot=True), text="реплика бота", caption=None, sender_chat=None,
                           message_id=5, photo=None, document=None, forum_topic_created=None)


# ---------------------------------------------------------------- реже

def test_thresholds():
    assert (bot.REACTION_RECHECK_MIN, bot.REACTION_MIN_NEW, bot.REACTION_DAILY_CAP, bot.REACTION_GAP_MIN) == (5, 5, 10, 20)


def test_gap_between_own_reactions_survives_restart():
    now = 1_800_000_000
    db.set_user_reactions(CHAT, 1, BOT, "Клодушка", ["👍"], now)
    db.set_user_reactions(CHAT, 2, MEMBER, "Аня", ["👍"], now + 1100)   # чужая реакция зазор не продлевает
    bot._reaction_last_check.clear()                                     # «рестарт»
    bot._reaction_new_lines[CHAT] = bot.REACTION_MIN_NEW
    assert not bot.reaction_should_check(CHAT, MEMBER, "шутка", now=now + 19 * 60)
    assert bot.reaction_should_check(CHAT, MEMBER, "шутка", now=now + 20 * 60)


# ---------------------------------------------------------------- /reactions

def test_off_blocks_check_but_not_working_reaction(monkeypatch):
    bot._reaction_new_lines[CHAT] = bot.REACTION_MIN_NEW
    assert bot.reaction_should_check(CHAT, MEMBER, "шутка")
    assert "выключены" in _cmd(bot.cmd_reactions, TG_ADMIN, "off")
    assert not bot.reaction_should_check(CHAT, MEMBER, "шутка")
    queued, spawned = [], []
    monkeypatch.setattr(bot, "REACTIONS", True)
    monkeypatch.setattr(bot, "_queue_reaction", lambda m, e, on_ok=None: queued.append(e))
    monkeypatch.setattr(bot, "_reaction_task", lambda *a: spawned.append(a))
    assert bot.react(SimpleNamespace(chat_id=CHAT, message_id=7), bot.REACTION_SEARCH)
    assert queued == [bot.REACTION_SEARCH]
    bot._reaction_new_lines[CHAT] = 99
    asyncio.run(bot.handle_message(_upd(MEMBER, _msg(MEMBER, "шутка")), SimpleNamespace(bot=_Bot(), args=[])))
    assert spawned == []


@pytest.mark.parametrize("uid,allowed", [(MEMBER, False), (MANAGER, True), (TG_ADMIN, True), (BOT_ADMIN, True)])
def test_reactions_rights(uid, allowed):
    assert "включены" in _cmd(bot.cmd_reactions, uid)                  # смотреть — все
    out = _cmd(bot.cmd_reactions, uid, "off")
    assert db.get_reactions_enabled(CHAT) is (not allowed)
    assert ("👀" in out) is allowed


def test_reactions_private_bad_arg_and_unknown_chat():
    assert "только в групповых" in _cmd(bot.cmd_reactions, MEMBER, "off", chat_id=MEMBER)
    assert _cmd(bot.cmd_reactions, TG_ADMIN, "bogus") == bot.REACTIONS_USAGE
    assert db.get_reactions_enabled(-5) is True
    ok, why = asyncio.run(bot.apply_setting("reactions", -5, False))
    assert not ok and why


def test_migration_old_db(tmp_path, monkeypatch):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE allowed_chats (chat_id INTEGER PRIMARY KEY, name TEXT, status TEXT DEFAULT 'pending', requested_by INTEGER, "
              "approved_by INTEGER, created_at INTEGER, approved_at INTEGER)")
    c.execute("INSERT INTO allowed_chats (chat_id, name) VALUES (?, 'x')", (CHAT,))
    c.commit()
    c.close()
    monkeypatch.setattr(db, "DB_PATH", p)
    db.init_db()
    db.init_db()
    assert db.get_reactions_enabled(CHAT) is True
    assert db.set_reactions_enabled(CHAT, False) and db.get_reactions_enabled(CHAT) is False
    assert db.block_user(CHAT, TARGET, TG_ADMIN) and db.is_user_blocked(CHAT, TARGET)


# ---------------------------------------------------------------- /ignore

@pytest.mark.parametrize("uid,allowed", [(MEMBER, False), (MANAGER, True), (TG_ADMIN, True), (BOT_ADMIN, True)])
def test_ignore_rights(uid, allowed):
    _cmd(bot.cmd_ignore, uid, str(TARGET))
    assert db.is_user_blocked(CHAT, TARGET) is allowed
    db.block_user(CHAT, TARGET, TG_ADMIN)
    _cmd(bot.cmd_unignore, uid, str(TARGET))
    assert db.is_user_blocked(CHAT, TARGET) is (not allowed)


def test_ignore_private():
    assert "только в групповых" in _cmd(bot.cmd_ignore, BOT_ADMIN, str(TARGET), chat_id=BOT_ADMIN)


@pytest.mark.parametrize("uid,target,blocked", [(MANAGER, TG_ADMIN, False), (TG_ADMIN, TG_ADMIN, True), (BOT_ADMIN, TG_ADMIN, True),
                                                (TG_ADMIN, BOT_ADMIN, False), (TG_ADMIN, OTHER_BOT, False), (TG_ADMIN, BOT, False),
                                                (TG_ADMIN, 1087968824, False), (TG_ADMIN, -100500, False)])
def test_ignore_forbidden_targets(uid, target, blocked):
    assert _cmd(bot.cmd_ignore, uid, str(target))
    assert db.is_user_blocked(CHAT, target) is blocked


def test_ignore_reply_nick_topic_unknown_and_network():
    anon = SimpleNamespace(from_user=_user(TARGET), sender_chat=SimpleNamespace(id=CHAT), forum_topic_created=None)
    assert _cmd(bot.cmd_ignore, TG_ADMIN, reply=anon) == bot.IGNORE_NOT_A_PERSON
    topic = SimpleNamespace(from_user=_user(TARGET), sender_chat=None, forum_topic_created=object())
    assert "никого не игнорирую" in _cmd(bot.cmd_ignore, TG_ADMIN, reply=topic)
    assert "по нику не ищу" in _cmd(bot.cmd_ignore, TG_ADMIN, "@nick")
    assert "не смогла проверить" in _cmd(bot.cmd_ignore, BOT_ADMIN, str(TARGET), tg=_Bot(NetworkError("x"))).lower()
    assert db.list_blocked_users(CHAT) == []
    assert "проверь id" in _cmd(bot.cmd_ignore, TG_ADMIN, "555")
    reply = SimpleNamespace(from_user=_user(TARGET), sender_chat=None, forum_topic_created=None)
    out = _cmd(bot.cmd_ignore, TG_ADMIN, reply=reply)
    assert db.is_user_blocked(CHAT, TARGET) and "проверь id" not in out
    listing = _cmd(bot.cmd_ignore, TG_ADMIN)
    assert str(TARGET) in listing and "555" in listing and "/unignore" in listing
    assert "/ignore" in _cmd(bot.cmd_autoignore, TG_ADMIN)


def test_unignore_removes_both_and_autostrike_keeps_manual():
    db.block_user(CHAT, TARGET, TG_ADMIN)
    db.set_ignore(CHAT, TARGET, 2, int(time.time()) + 600, int(time.time()))
    db.set_ignore(CHAT, TARGET, 1, None, int(time.time()))      # новый страйк/сброс лестницы
    db.delete_ignore(CHAT, TARGET)
    assert bot.user_is_ignored(CHAT, TARGET)
    db.set_ignore(CHAT, TARGET, 2, int(time.time()) + 600, int(time.time()))
    assert "Игнор и пауза сняты" in _cmd(bot.cmd_unignore, TG_ADMIN, str(TARGET))
    assert not bot.user_is_ignored(CHAT, TARGET) and db.get_ignore(CHAT, TARGET) is None


def test_autoignore_off_does_not_lift_manual():
    db.block_user(CHAT, TARGET, TG_ADMIN)
    db.set_autoignore_enabled(CHAT, False)
    assert bot.user_is_ignored(CHAT, TARGET) and not bot.user_is_ignored(-7, TARGET)


# ---------------------------------------------------------------- молчание

def _handle(monkeypatch, message):
    reached = []

    async def limit(update, user_id, chat_id, is_group):
        reached.append(user_id)
        return False
    monkeypatch.setattr(bot, "_check_message_limit", limit)
    asyncio.run(bot.handle_message(_upd(message.from_user.id, message), SimpleNamespace(bot=_Bot(), args=[])))
    return reached


def test_handle_message_silent_but_row_saved(monkeypatch):
    m = _msg(TARGET, "привет", reply=_bot_reply())
    assert _handle(monkeypatch, m) == [TARGET]                  # контроль: без игнора проходит гейт
    db.block_user(CHAT, TARGET, TG_ADMIN)
    m = _msg(TARGET, "ты тут?", reply=_bot_reply(), message_id=4242)
    assert _handle(monkeypatch, m) == [] and m.out == []
    assert db.get_group_transcript(CHAT, 5)[-1]["tg_id"] == 4242


def test_album_of_ignored_user_gets_no_answer(monkeypatch):
    db.block_user(CHAT, TARGET, TG_ADMIN)
    answered = []

    async def answer(*a, **k):
        answered.append(1)

    async def download(ctx, file_id):
        return b"x"
    monkeypatch.setattr(bot, "_answer_photos", answer)
    monkeypatch.setattr(bot, "_download_telegram_file", download)
    monkeypatch.setattr(bot, "PHOTO_ALBUM_WAIT_SEC", 0.02)
    monkeypatch.setattr(bot, "PHOTO_ALBUM_GATE_WAIT_SEC", 0.05)

    async def run():
        for i in range(3):
            ph = [SimpleNamespace(file_id=f"f{i}", width=10, height=10, file_size=1)]
            m = _msg(TARGET, "", reply=_bot_reply(), photo=ph, media_group_id="g", message_id=50 + i)
            await bot.handle_message(_upd(TARGET, m), SimpleNamespace(bot=_Bot(), args=[]))
        await asyncio.sleep(0.4)
    asyncio.run(run())
    assert answered == [] and not bot._photo_albums


@pytest.mark.parametrize("fn", ["cmd_imagine", "cmd_search", "cmd_say"])
def test_commands_silent_for_ignored(fn):
    db.block_user(CHAT, TARGET, TG_ADMIN)
    assert _cmd(getattr(bot, fn), TARGET, "кот", reply=_bot_reply()) == ""


def test_say_control_not_ignored():
    assert _cmd(bot.cmd_say, MEMBER)                              # без реплая — подсказка, то есть команда жива


def test_reaction_input_without_ignored_rows(monkeypatch):
    db.save_group_message(CHAT, TARGET, "Вася", "секрет игнорируемого", tg_message_id=1)
    db.save_group_message(CHAT, MEMBER, "Аня", "обычное", tg_message_id=2)
    db.block_user(CHAT, TARGET, TG_ADMIN)
    seen, queued = [], []

    async def aux(**kw):
        seen.append(kw["messages"][0]["content"])
        return '{"react": {"n": 1, "emoji": "👍"}}'

    async def allowed(*a, **k):
        return None
    monkeypatch.setattr(bot, "aux_create", aux)
    monkeypatch.setattr(bot, "response_text", lambda r: r)
    monkeypatch.setattr(bot, "_chat_allowed_reactions", allowed)
    monkeypatch.setattr(bot, "_queue_reaction", lambda t, e, on_ok=None: queued.append(t.message_id))
    asyncio.run(bot._reaction_task(_Bot(), CHAT, MEMBER))
    assert "секрет" not in seen[0] and "обычное" in seen[0] and queued == [2]
