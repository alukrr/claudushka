"""Прозвища бота в группе (настройка bot_names, /names) — docs/claude/group-chat.md → «Прозвища бота». Без сети."""
import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **kw: None if str(self).startswith("/app") else _orig_mkdir(self, *a, **kw)

import bot  # noqa: E402
import db  # noqa: E402
Path.mkdir = _orig_mkdir

G, G2, P = -1001234567890, -1009999999999, 555


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    c = db.get_conn()
    c.execute("INSERT INTO allowed_chats (chat_id, name, status) VALUES (?, 'T', 'approved')", (G,))
    c.commit()
    c.close()
    monkeypatch.setattr(bot, "chat_tier", lambda cid: "paid")
    monkeypatch.setattr(bot, "bot_username", "claudushka_bot", raising=False)
    monkeypatch.setattr(bot, "context_bot_id", 1, raising=False)


def upd(text, chat_id=G, caption=False):
    msg = NS(text=None if caption else text, caption=text if caption else None, photo=[1] if caption else None, document=None,
             animation=None, voice=None, video_note=None, reply_to_message=None, entities=[], caption_entities=[])
    return NS(message=msg, effective_chat=NS(id=chat_id, type="supergroup"))


@pytest.mark.parametrize("text,yes", [
    ("Клава, привет", True), ("клава привет", True), ("КЛАВА!", True), ("Алена, ты тут?", True), ("Алёна", True),
    ("Клодушка, привет", True), ("claude hi", True),
    ("привет, Клава", False), ("Клавиатура сломалась", False), ("Клавдия пришла", False), ("просто текст", False), ("   ", False)])
def test_mention_by_name(text, yes):
    db.set_chat_bot_names(G, "Клава, Алёна")
    assert bot.is_bot_mentioned(upd(text)) is yes


def test_name_works_in_caption_and_only_in_its_chat():
    db.set_chat_bot_names(G, "Клава")
    assert bot.is_bot_mentioned(upd("Клава, что тут?", caption=True)) is True
    assert bot.is_bot_mentioned(upd("Клава, привет", G2)) is False


def test_strip():
    db.set_chat_bot_names(G, "Клава")
    assert bot.strip_trigger("Клава, нарисуй кота", G) == "нарисуй кота"
    assert bot.strip_trigger("Клава, Клава Кока — кто это?", G) == "Клава Кока — кто это?"
    assert bot.strip_trigger("Клава Кока — кто это?") == "Клава Кока — кто это?"   # повторный вызов без chat_id
    assert bot.strip_trigger("Клава, привет", G2) == "Клава, привет"
    assert bot.strip_trigger_for_album(["", "Клава, что тут?"], True, G) == "что тут?"


@pytest.mark.parametrize("value,ok", [
    ("Клава", True), ("Клава, Клавдия", True), ("", True), ("Анна-Мария", True), ("R2D2", True),
    ("a", False), ("Клава<b>", False), ("x" * 21, False), ("а1, б2, в3, г4, д5, е6", False), ("Клодушка", False),
    ("привет", False), ("нарисуй", False), ("123", False), ("@klava", False), (5, False), (None, False)])
def test_validate(value, ok):
    assert (bot._valid_bot_names(value) is None) is ok


def cc(value=None, **kw):
    a = dict(actor_id=1, is_bot_admin=False, is_chat_admin=False, target_chat_id=G, in_target_chat=True, tier="paid", value=value)
    return bot.can_change("bot_names", **{**a, **kw})[0]


def test_rights():
    assert cc() is True and cc("Клава") is False
    assert cc("Клава", is_chat_admin=True) is True
    assert cc("Клава", is_chat_admin=True, tier="free") is True
    assert cc("Клава", is_chat_admin=True, in_target_chat=False) is False
    assert cc("Клава", is_bot_admin=True, in_target_chat=False) is True
    assert cc("Клава", target_chat_id=P) is False         # личка


def names_cmd(args, *, chat_id=G, admin=True, bot_admin=False, monkeypatch):
    out = []

    async def reply(text, **kw):
        out.append(text)

    async def chat_admin(ctx, cid, uid):
        return admin
    monkeypatch.setattr(bot, "is_chat_admin", chat_admin)
    monkeypatch.setattr(bot, "is_admin", lambda uid: bot_admin)
    chat = NS(id=chat_id, type="supergroup" if chat_id < 0 else "private", title="T")
    run(bot.cmd_names(NS(effective_user=NS(id=7), effective_chat=chat, effective_message=NS(reply_text=reply)), NS(args=args)))
    assert len(out) == 1
    return out[0]


def test_command(monkeypatch):
    go = lambda *a, **kw: names_cmd(list(a), monkeypatch=monkeypatch, **kw)  # noqa: E731
    assert "нет" in go()
    assert "Клава" in go("Клава") and db.get_chat_bot_names(G) == "Клава"
    go("add", "Клавдия,", "клава")
    assert db.get_chat_bot_names(G) == "Клава, Клавдия"
    assert "Клава, Клавдия" in go(admin=False)
    assert "админы" in go("off", admin=False) and db.get_chat_bot_names(G)
    assert "нет" in go("rm", "Зина")
    go("rm", "КЛАВА")
    assert db.get_chat_bot_names(G) == "Клавдия"
    assert "/names" in go("rm")
    go("off")
    assert db.get_chat_bot_names(G) == ""
    assert "личке" in go("Клава", chat_id=P)
    assert "другого чата" in go("Клава", str(G), chat_id=P)
    go("Клава", str(G), chat_id=P, bot_admin=True)
    assert db.get_chat_bot_names(G) == "Клава"


def test_prompts_know_names_and_stay_same_without():
    base = bot._memory_text(7, True, G)
    review, weekly = bot._review_system(G), bot._weekly_review_system(G)
    assert bot.bot_names_note(G) == "" and "прозвища" not in base
    db.set_chat_bot_names(G, "Клава")
    assert "Клава" in bot._memory_text(7, True, G)
    assert "Клава" in bot._review_system(G) and "Клава" in bot._weekly_review_system(G)
    assert bot._review_system(G2) == review and bot._weekly_review_system(G2) == weekly   # чужой чат не меняется
    blocks = bot.build_system(7, True, G)
    assert "Клава" not in blocks[0]["text"] and "Клава" in blocks[1]["text"]              # общий кэш персоны не задет
    assert bot.bot_names_note(P) == ""


def test_menu_and_miniapp():
    chat = NS(id=G, type="supergroup", title="T", username=None)
    assert "Прозвища: нет" in bot.settings_main_screen(chat)[0]
    db.set_chat_bot_names(G, "Клава")
    assert "Прозвища: Клава" in bot.settings_main_screen(chat)[0]
    assert "/names" in bot.settings_section_screen(chat, "names")[0]
    assert bot.parse_settings_callback("st:v:bn:Зина", G) is None
    fl = {"bot": False, "chat": True, "in": True, "tier": "paid"}
    e = bot._ma_setting("bot_names", 7, G, fl)
    assert (e["kind"], e["value"], e["can_change"]) == ("text", "Клава", True)
    assert bot._ma_setting("bot_names", 7, G, {**fl, "chat": False})["can_change"] is False
    assert bot._ma_type_error(bot.SETTINGS["bot_names"], ["Клава"])
