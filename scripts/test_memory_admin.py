"""Тесты /memory админа бота для другого человека (issue #28, docs/claude/memory.md). Без сети, во временной SQLite.

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_memory_admin.py -q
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
import db  # noqa: E402
Path.mkdir = _orig_mkdir

ADMIN, USER, TARGET, BOT_ID = 1, 2, 3, 999
CHAT, OTHER_CHAT = -1001000000001, -1001000000002


def _author(uid, is_bot=False):
    return SimpleNamespace(id=uid, is_bot=is_bot)


def _replied(author, **kw):
    return SimpleNamespace(from_user=author, **kw)


class _Msg:
    def __init__(self, chat_id, reply_to=None):
        self.chat = SimpleNamespace(id=chat_id)
        self.reply_to_message = reply_to
        self.replies = []

    async def reply_text(self, text, **kw):
        self.replies.append(text)


def _parse(args, is_group=True, reply_to=None):
    return bot.parse_memory_target(args, is_group, _Msg(CHAT, reply_to), BOT_ID)


@pytest.mark.parametrize("args,is_group,expected", [
    ([], True, ("own",)),
    ([], False, ("own",)),
    ([str(TARGET)], True, ("other", TARGET, "group", CHAT)),
    ([str(OTHER_CHAT), str(TARGET)], False, ("other", TARGET, "group", OTHER_CHAT)),
    (["0", str(TARGET)], False, ("other", TARGET, "private", None)),
    (["private", str(TARGET)], False, ("other", TARGET, "private", None)),
    (["PRIVATE", str(TARGET)], False, ("other", TARGET, "private", None)),
    ([str(BOT_ID)], True, ("bot",)),
    (["0", str(BOT_ID)], False, ("bot",)),
])
def test_parse_forms(args, is_group, expected):
    assert _parse(args, is_group) == expected


@pytest.mark.parametrize("args,is_group", [
    (["@nick"], True), (["Вася"], True), (["-100"], True), (["0"], True), (["+5"], True), (["1_000"], True), (["²"], True),
    (["1", "2"], True), ([str(TARGET)], False), (["5", str(TARGET)], False), (["private", "x"], False),
    ([str(CHAT), "-3"], False), (["-0", str(TARGET)], False), (["1", "2", "3"], False), (["9" * 30], True),
])
def test_parse_garbage(args, is_group):
    assert _parse(args, is_group) == ("usage",)


def test_parse_reply():
    assert _parse([], True, _replied(_author(TARGET))) == ("other", TARGET, "group", CHAT)
    # пересланное: берём автора реплая, а не автора оригинала
    fwd = _replied(_author(TARGET), forward_origin=SimpleNamespace(sender_user=_author(USER)))
    assert _parse([], True, fwd) == ("other", TARGET, "group", CHAT)
    assert _parse([], True, _replied(_author(BOT_ID, True))) == ("bot",)
    assert _parse([], True, _replied(_author(77, True))) == ("bot",)
    assert _parse([], True, _replied(_author(777000), sender_chat=SimpleNamespace(id=-100))) == ("bot",)
    assert _parse([], True, _replied(None)) == ("bot",)
    # тема форума: «ответ» на служебное сообщение о создании темы — не реплай
    assert _parse([], True, _replied(_author(TARGET), forum_topic_created=SimpleNamespace(name="t"))) == ("own",)
    # в личке реплай ничего не значит
    assert _parse([], False, _replied(_author(TARGET))) == ("own",)
    # явный аргумент важнее реплая
    assert _parse([str(USER)], True, _replied(_author(TARGET))) == ("other", USER, "group", CHAT)


# --- команда целиком ---

@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    monkeypatch.setattr(bot, "ADMIN_IDS", {ADMIN})
    c = db.get_conn()
    c.execute("INSERT INTO allowed_chats (chat_id, name, status) VALUES (?, 'Тестовая', 'approved')", (CHAT,))
    c.commit()
    c.close()
    db.get_or_create_user(TARGET, "nick", "Цель Полная")
    db.get_or_create_user(ADMIN)
    db.get_or_create_user(USER)
    db.add_memory_facts(TARGET, ["групповой факт цели"], "group", CHAT)
    db.add_memory_facts(TARGET, ["факт из другой группы"], "group", OTHER_CHAT)
    db.add_memory_facts(TARGET, ["личный факт цели"], "private", None)
    db.add_memory_facts(ADMIN, ["факт админа"], "group", CHAT)
    db.add_memory_facts(USER, ["факт обычного"], "group", CHAT)
    db.apply_profile_ops([("set", TARGET, "group", CHAT, "city", "Гамбург"), ("set", TARGET, "private", 0, "city", "Берлин")])


def _run(uid, args=(), chat_type="supergroup", reply_to=None, send_error=None, cmd=None):
    msg = _Msg(CHAT if chat_type != "private" else uid, reply_to)
    sent = []

    async def send_message(chat_id, text, **kw):
        if send_error:
            raise send_error
        sent.append((chat_id, text))

    update = SimpleNamespace(effective_user=SimpleNamespace(id=uid), effective_chat=SimpleNamespace(id=msg.chat.id, type=chat_type),
                             effective_message=msg, message=msg)
    context = SimpleNamespace(args=list(args), bot=SimpleNamespace(id=BOT_ID, send_message=send_message))
    asyncio.run((cmd or bot.cmd_memory)(update, context))
    return msg.replies, sent


@pytest.mark.parametrize("cmd", [bot.cmd_memory, bot.cmd_memory_full])
def test_admin_group_goes_to_dm_only(tmpdb, cmd):
    replies, sent = _run(ADMIN, [str(TARGET)], cmd=cmd)
    assert replies == [bot.MEMORY_ADMIN_SENT]
    assert {c for c, _ in sent} == {ADMIN}
    text = "\n".join(t for _, t in sent)
    assert f"id {TARGET}" in text and "Цель Полная" in text and "«Тестовая»" in text
    assert "Гамбург" in text and "групповой факт цели" in text
    assert "личный факт" not in text and "другой группы" not in text and "Берлин" not in text and "факт админа" not in text


def test_admin_group_reply(tmpdb):
    replies, sent = _run(ADMIN, reply_to=_replied(_author(TARGET)))
    assert replies == [bot.MEMORY_ADMIN_SENT]
    assert any("групповой факт цели" in t for _, t in sent)


@pytest.mark.parametrize("error", [bot.Forbidden("bot can't initiate conversation with a user"), bot.BadRequest("Chat not found")])
def test_admin_group_no_dm(tmpdb, error):
    replies, sent = _run(ADMIN, [str(TARGET)], send_error=error)
    assert replies == [bot.MEMORY_ADMIN_NO_PM] and sent == []


def test_admin_group_other_send_error_not_leaked(tmpdb):
    replies, _ = _run(ADMIN, [str(TARGET)], send_error=bot.BadRequest("Message is too long"))
    assert len(replies) == 1 and replies[0] != bot.MEMORY_ADMIN_NO_PM
    assert "too long" not in replies[0] and "факт" not in replies[0]


def test_admin_private_forms(tmpdb):
    replies, sent = _run(ADMIN, [str(CHAT), str(TARGET)], "private")
    text = "\n".join(replies)
    assert not sent and "групповой факт цели" in text and "Гамбург" in text and "личный факт" not in text
    replies, _ = _run(ADMIN, ["0", str(TARGET)], "private")
    text = "\n".join(replies)
    assert "в личке" in replies[0] and "Берлин" in text and "Гамбург" not in text
    assert all(f in text for f in ("личный факт цели", "групповой факт цели", "факт из другой группы"))


def test_admin_unknown_user(tmpdb):
    replies, sent = _run(ADMIN, ["555"])
    assert replies == [bot.MEMORY_ADMIN_SENT]
    assert [t for _, t in sent] == [f"Память о id 555 в чате «Тестовая» ({CHAT}):", bot.MEMORY_ADMIN_EMPTY]


def test_admin_usage_and_bot_stay_in_chat(tmpdb):
    assert _run(ADMIN, ["Вася"]) == ([bot.MEMORY_ADMIN_USAGE], [])
    assert _run(ADMIN, reply_to=_replied(_author(BOT_ID, True))) == ([bot.MEMORY_ADMIN_BOT], [])


def test_admin_without_args_sees_own_in_chat(tmpdb):
    replies, sent = _run(ADMIN)
    assert not sent and "факт админа" in "\n".join(replies)


@pytest.mark.parametrize("args,reply_to", [([str(TARGET)], None), ([], _replied(_author(TARGET))), (["мусор"], None),
                                           ([str(CHAT), str(TARGET)], None)])
def test_non_admin_unchanged(tmpdb, args, reply_to):
    replies, sent = _run(USER, args, reply_to=reply_to)
    assert (replies, sent) == _run(USER)
    assert "факт обычного" in replies[0] and "цели" not in replies[0]


def test_extra_admin_ids_env():
    """EXTRA_ADMIN_IDS (только стенд) добавляет админов, мусор пропускается; боевые id остаются."""
    import subprocess
    code = ("from pathlib import Path\n"
            "o = Path.mkdir\n"
            "Path.mkdir = lambda self, *a, **k: None if str(self) == '/app/data' else o(self, *a, **k)\n"
            "import bot; print(sorted(bot.ADMIN_IDS))")
    root = Path(__file__).resolve().parent.parent
    res = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=True,
                         env={**os.environ, "EXTRA_ADMIN_IDS": " 424242, x,,-5"})
    assert res.stdout.strip() == "[424242, 592441, 63014107]"
    assert "EXTRA_ADMIN_IDS: 1 id" in res.stderr and "424242" not in res.stderr
    quiet = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=True,
                           env={k: v for k, v in os.environ.items() if k != "EXTRA_ADMIN_IDS"})
    assert "EXTRA_ADMIN_IDS" not in quiet.stderr
