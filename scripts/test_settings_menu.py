"""Тесты меню /settings (feat/settings-menu, ТЗ docs/claude/tz-settings-menu.md, docs/claude/settings.md → «Меню /settings»).

Меню — третий интерфейс над реестром SETTINGS: проверяем и экраны, и что прав/записи в нём «своих» нет. Без сети, во временной SQLite.
    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_settings_menu.py -q
"""
import asyncio
import inspect
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
import db  # noqa: E402
Path.mkdir = _orig_mkdir

GROUP = -1001234567890
BOT_ADMIN, CHAT_ADMIN, MEMBER = 1, 2, 3
PRIVATE = 777


def run(coro):
    return asyncio.run(coro)


class FakeBot:
    def __init__(self):
        self.deleted, self.sent = [], []
        self.delete_fails = False

    async def delete_message(self, chat_id, message_id):
        if self.delete_fails:
            raise BadRequest("Message can't be deleted")
        self.deleted.append((chat_id, message_id))

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text, kw))
        return SimpleNamespace(message_id=500 + len(self.sent))


class FakeQuery:
    def __init__(self, data, chat_id, uid, *, edit_exc=None):
        chat_type = "private" if chat_id > 0 else "supergroup"
        self.data = data
        self.message = SimpleNamespace(chat=SimpleNamespace(id=chat_id, type=chat_type, title="Чат"), message_id=10)
        self.from_user = SimpleNamespace(id=uid, full_name=f"User{uid}", username=None)
        self.answers, self.edits, self.edit_exc = [], [], edit_exc

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, reply_markup=None):
        if self.edit_exc:
            raise self.edit_exc
        self.edits.append((text, reply_markup))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    c = db.get_conn()
    c.execute("INSERT INTO allowed_chats (chat_id, name, status) VALUES (?, 'Тестовая группа', 'approved')", (GROUP,))
    c.commit()
    c.close()
    monkeypatch.setattr(bot, "chat_tier", lambda cid: "paid")
    monkeypatch.setattr(bot, "is_admin", lambda uid: uid == BOT_ADMIN)
    asked = []

    async def fake_is_chat_admin(context, chat_id, user_id):
        asked.append(user_id)
        return user_id in (BOT_ADMIN, CHAT_ADMIN)
    monkeypatch.setattr(bot, "is_chat_admin", fake_is_chat_admin)

    async def ok_probe(context, chat_id, model_id):
        return None
    monkeypatch.setattr(bot, "_probe_model", ok_probe)
    monkeypatch.setattr(bot, "MINIAPP_PUBLIC_URL", "https://x.example")
    monkeypatch.setattr(bot, "bot_username", "testbot")
    monkeypatch.setattr(bot, "MINIAPP_MAIN_APP", True)
    bot._settings_menu.clear()
    bot._settings_last.clear()
    return SimpleNamespace(asked=asked, bot=FakeBot())


def press(env, data, chat_id=GROUP, uid=MEMBER, **kw):
    q = FakeQuery(data, chat_id, uid, edit_exc=kw.get("edit_exc"))
    run(bot.on_settings_button(SimpleNamespace(callback_query=q), SimpleNamespace(bot=env.bot)))
    return q


def chat_obj(chat_id):
    return SimpleNamespace(id=chat_id, type="private" if chat_id > 0 else "supergroup")


def flat(markup):
    return [b for row in markup.inline_keyboard for b in row]


def texts(markup):
    return [b.text for b in flat(markup)]


# ---------- раскладка и коды ----------
def test_every_registry_key_in_layout_once_and_has_code():
    in_menu = [k for sec in bot.SETTINGS_MENU for k in sec[3]]
    assert sorted(in_menu) == sorted(bot.SETTINGS)                # новая настройка реестра без строки раскладки — тест падает
    assert set(bot.MENU_KEY_CODES) == set(bot.SETTINGS)
    assert len(set(bot.MENU_KEY_CODES.values())) == len(bot.MENU_KEY_CODES)
    assert len({sec[0] for sec in bot.SETTINGS_MENU}) == len(bot.SETTINGS_MENU)


def test_registry_menu_fields_filled():
    for k, s in bot.SETTINGS.items():
        assert s.help and s.cmd, k
    assert bot.SETTINGS["activity"].presets == (0, 5, 10, 20, 35, 50) and bot.SETTINGS["activity"].unit == "%"
    assert all(s.presets is None for k, s in bot.SETTINGS.items() if k != "activity")


# ---------- экраны ----------
def test_private_hides_group_only_sections(env):
    text, markup = bot.settings_main_screen(chat_obj(PRIVATE))
    cbs = [b.callback_data for b in flat(markup) if b.callback_data]
    assert {"st:s:model", "st:s:image", "st:s:persona", "st:s:search"} <= set(cbs)
    assert not {"st:s:review", "st:s:activity", "st:s:autoignore"} & set(cbs)
    assert "Обзор" not in text and "Автоигнор" not in text and "личный чат" in text


def test_group_shows_all_sections_and_values_from_registry(env):
    db.set_activity_percent(GROUP, 20)
    text, markup = bot.settings_main_screen(chat_obj(GROUP))
    assert "Тестовая группа" in text and "Режим: платный · баланс $" in text
    assert len([b for b in flat(markup) if b.callback_data and b.callback_data.startswith("st:s:")]) == 7
    assert "💬 Активность: 20%" in text
    assert f"🧠 Модель: {bot.MODELS[bot._model_key(bot.get_chat_model(GROUP))]['label']}" in text
    assert "🛡 Автоигнор: только админам чата" in text            # значение закрытой настройки в общем сообщении не светится
    assert "📰 Обзор:" in text and "характер" in text


def test_free_mode_main_and_section_show_note_and_pay_button(env, monkeypatch):
    monkeypatch.setattr(bot, "chat_tier", lambda cid: "free")
    text, _ = bot.settings_main_screen(chat_obj(GROUP))
    assert "Режим: бесплатный — /pay" in text and "бесплатный режим" in text
    stext, smarkup = bot.settings_section_screen(chat_obj(GROUP), "model")
    assert "бесплатный режим — всегда Claude Haiku 5.5" in stext
    assert "st:pay" in [b.callback_data for b in flat(smarkup)]


def test_section_marks_current_and_restricted_and_prices(env):
    db.set_chat_image_provider_db(GROUP, "banana")
    text, markup = bot.settings_section_screen(chat_obj(GROUP), "image")
    labels = texts(markup)
    assert any(t.startswith("✓ ") for t in labels) and sum(t.startswith("✓ ") for t in labels) == 1
    assert any("· админам" in t for t in labels)                  # bananapro — restricted_values реестра
    assert "Командой:" in text and "за картинку" in text
    # в личке «· админам» нет
    _, pm = bot.settings_section_screen(chat_obj(PRIVATE), "image")
    assert not any("· админам" in t for t in texts(pm))


def test_model_section_has_prices_like_models_command(env):
    text, _ = bot.settings_section_screen(chat_obj(GROUP), "model")
    p_in, p_out = bot.display_price(bot.MODELS["argon_g"])
    assert f"${p_in:g}/${p_out:g} за MTok" in text


def test_activity_presets_and_current(env):
    db.set_activity_percent(GROUP, 10)
    text, markup = bot.settings_section_screen(chat_obj(GROUP), "activity")
    btns = [b for b in flat(markup) if b.callback_data.startswith("st:v:a:")]
    assert [b.callback_data.split(":")[-1] for b in btns] == ["0", "5", "10", "20", "35", "50"]
    assert [b.text for b in btns if b.text.startswith("✓")] == ["✓ 10%"]
    assert "/activity 0–100" in text


def test_bool_section_review_has_both_keys(env):
    text, markup = bot.settings_section_screen(chat_obj(GROUP), "review")
    assert "Ежедневный обзор" in text and "Характер обзора" in text
    cbs = [b.callback_data for b in flat(markup)]
    assert "st:v:re:1" in cbs and "st:v:re:0" in cbs and "st:v:rp:off" in cbs


def test_hidden_view_section_shows_no_data(env):
    db.set_autoignore_enabled(GROUP, True)
    text, markup = bot.settings_section_screen(chat_obj(GROUP), "autoignore")
    assert bot.MENU_ADMINS_ONLY_VIEW in text and "Сейчас:" not in text
    assert not any(t.startswith("✓") for t in texts(markup))


def test_all_callback_data_fit_and_parse(env, monkeypatch):
    for tier in ("paid", "free"):
        monkeypatch.setattr(bot, "chat_tier", lambda cid, t=tier: t)
        for cid in (GROUP, PRIVATE):
            chat = chat_obj(cid)
            screens = [bot.settings_main_screen(chat)] + [bot.settings_section_screen(chat, sec[0]) for sec in bot._menu_sections(cid)]
            n = 0
            for _, markup in screens:
                for b in flat(markup):
                    if b.callback_data:
                        n += 1
                        assert len(b.callback_data.encode()) <= bot.MENU_CALLBACK_MAX, b.callback_data
                        assert bot.parse_settings_callback(b.callback_data, cid) is not None, b.callback_data
            assert n > 10


def test_every_choice_value_of_registry_has_short_callback():
    for key, s in bot.SETTINGS.items():
        if s.kind == "choice":
            for val, _ in s.choices(GROUP):
                assert len(f"st:v:{bot.MENU_KEY_CODES[key]}:{val}".encode()) <= bot.MENU_CALLBACK_MAX


# ---------- разбор callback_data ----------
def test_parse_garbage_is_stale(env):
    for data in ("", "xx", "st", "st:", "st:q", "st:s", "st:s:nope", "st:v:m", "st:v:zz:1", "st:v:m:nope", "st:v:a:7",
                 "st:v:a:x", "st:v:re:2", "st:h:extra", "pay:5", "st:s:model:x"):
        assert bot.parse_settings_callback(data, GROUP) is None, data
    assert bot.parse_settings_callback("st:v:a:20", GROUP) == ("v", "activity", 20)
    assert bot.parse_settings_callback("st:v:re:1", GROUP) == ("v", "review_enabled", True)
    assert bot.parse_settings_callback("st:v:m:argon_g", GROUP) == ("v", "model", "argon_g")


def test_parse_group_only_key_in_private_is_stale(env):
    assert bot.parse_settings_callback("st:v:a:20", PRIVATE) is None
    assert bot.parse_settings_callback("st:s:review", PRIVATE) is None
    assert bot.parse_settings_callback("st:s:model", PRIVATE) == ("s", "model")


def test_callback_updates_queue_per_chat():
    """PerChatUpdateProcessor ставит callback-апдейт в очередь чата сообщения (effective_chat) — два нажатия подряд не гоняются."""
    from telegram import Update
    from telegram import CallbackQuery, Chat, Message, User
    from datetime import datetime, timezone
    chat = Chat(id=GROUP, type="supergroup")
    msg = Message(message_id=1, date=datetime.now(timezone.utc), chat=chat)
    cq = CallbackQuery(id="1", from_user=User(id=5, first_name="x", is_bot=False), chat_instance="c", message=msg, data="st:h")
    assert bot.PerChatUpdateProcessor.queue_key(Update(update_id=1, callback_query=cq)) == GROUP


# ---------- навигация ----------
def test_navigation_edits_in_place(env):
    q = press(env, "st:s:search")
    assert q.answers == [(None, False)] and len(q.edits) == 1 and q.edits[0][0].startswith("🔎 Поиск")
    q = press(env, "st:h")
    assert "⚙️ Настройки" in q.edits[0][0]


def test_not_modified_is_swallowed(env):
    q = press(env, "st:h", edit_exc=BadRequest("Message is not modified: specified new message content and reply markup are exactly the same"))
    assert q.answers == [(None, False)]                           # без «меню устарело»


def test_deleted_message_is_stale_alert(env):
    q = press(env, "st:s:model", edit_exc=BadRequest("Message to edit not found"))
    assert q.answers == [(bot.MENU_STALE, True)]


def test_stale_callback_data_alert_and_nothing_written(env):
    before = bot.SETTINGS["activity"].get(GROUP)["value"]
    q = press(env, "st:v:a:77")
    assert q.answers == [(bot.MENU_STALE, True)] and q.edits == []
    assert bot.SETTINGS["activity"].get(GROUP)["value"] == before


# ---------- изменение через can_change / apply_setting ----------
def test_member_changes_model_allowed_with_probe_and_status_line(env):
    q = press(env, "st:v:m:neon_g", uid=MEMBER)
    assert q.answers == [("Проверяю…", False)]                    # сразу, до пробы; второго answer нет
    assert bot.get_chat_model(GROUP) == bot.MODELS["neon_g"]["id"]
    text, markup = q.edits[-1]
    assert f"✓ Модель чата — {bot.MODELS['neon_g']['label']}" in text
    assert any(t.startswith("✓ ") and bot.MODELS["neon_g"]["label"] in t for t in texts(markup))
    assert env.asked == []                                        # запрос к Telegram не нужен: модель — «anyone», не restricted


def test_failed_probe_does_not_change_model_and_says_so(env, monkeypatch):
    async def bad_probe(context, chat_id, model_id):
        raise RuntimeError("boom")
    monkeypatch.setattr(bot, "_probe_model", bad_probe)
    before = bot.get_chat_model(GROUP)
    q = press(env, "st:v:m:neon_g")
    assert bot.get_chat_model(GROUP) == before
    assert q.answers == [("Проверяю…", False)]
    assert "✗" in q.edits[-1][0] and "недоступна" in q.edits[-1][0]


def test_member_denied_persona_alert_text_from_can_change_and_no_write(env):
    before = db.get_chat_persona_db(GROUP)
    q = press(env, "st:v:p:toxic", uid=MEMBER)
    ok, why = bot.can_change("persona", actor_id=MEMBER, is_bot_admin=False, is_chat_admin=False, target_chat_id=GROUP,
                             in_target_chat=True, tier="paid", value="toxic")
    assert not ok and q.answers == [(why, True)] and q.edits == []
    assert db.get_chat_persona_db(GROUP) == before
    assert env.asked == [MEMBER]                                  # админство спрошено, т.к. настройка «chat_admin»


def test_chat_admin_changes_persona(env):
    q = press(env, "st:v:p:toxic", uid=CHAT_ADMIN)
    assert db.get_chat_persona_db(GROUP) == "toxic"
    assert q.answers == [("Готово: Характер чата → " + bot.PERSONAS["toxic"]["label"], False)]
    assert "✓ Характер чата" in q.edits[-1][0]


def test_restricted_value_member_denied_admin_ok(env):
    q = press(env, "st:v:i:bananapro", uid=MEMBER)
    assert q.answers[0][1] is True and "bananapro" not in str(db.get_chat_image_provider_db(GROUP))
    q = press(env, "st:v:i:bananapro", uid=CHAT_ADMIN)
    assert db.get_chat_image_provider_db(GROUP) == "bananapro"


def test_free_tier_member_gets_free_text_admin_saves(env, monkeypatch):
    monkeypatch.setattr(bot, "chat_tier", lambda cid: "free")
    q = press(env, "st:v:s:tavily", uid=MEMBER)
    assert q.answers[0][1] is True and "бесплатном режиме" in q.answers[0][0]
    q = press(env, "st:v:s:tavily", uid=BOT_ADMIN)                # админ бота сохраняет выбор на будущее — как у команд
    assert db.get_chat_search_mode_db(GROUP) == "tavily" and q.answers[0][1] is False


def test_activity_preset_by_admin_and_bool_toggle(env):
    press(env, "st:v:a:35", uid=CHAT_ADMIN)
    assert db.get_activity_percent(GROUP) == 35
    q = press(env, "st:v:a:35", uid=MEMBER)
    assert q.answers[0][1] is True and db.get_activity_percent(GROUP) == 35
    press(env, "st:v:re:0", uid=CHAT_ADMIN)
    assert db.get_chat_row(GROUP)["daily_review_enabled"] == 0
    press(env, "st:v:re:1", uid=CHAT_ADMIN)
    assert db.get_chat_row(GROUP)["daily_review_enabled"] == 1


def test_apply_failure_without_probe_is_alert_not_edit(env):
    q = press(env, "st:v:re:1", chat_id=-100999, uid=BOT_ADMIN)   # чат неизвестен боту — _apply_review_enabled отказывает
    assert q.answers[0][1] is True and "не известен" in q.answers[0][0] and q.edits == []


def test_who_changed_line_in_group_only(env):
    press(env, "st:v:m:neon_g", uid=MEMBER)
    text, _ = bot.settings_main_screen(chat_obj(GROUP))
    assert "Изменил(а): User3 — Модель чата → " in text
    press(env, "st:v:m:neon_g", chat_id=PRIVATE, uid=PRIVATE)
    ptext, _ = bot.settings_main_screen(chat_obj(PRIVATE))
    assert "Изменил(а)" not in ptext


def test_private_user_changes_own_settings(env):
    q = press(env, "st:v:s:haiku", chat_id=PRIVATE, uid=PRIVATE)
    assert db.get_chat_search_mode_db(PRIVATE) == "haiku" and q.answers[0][1] is False


# ---------- закрытый просмотр (автоигнор) ----------
def test_hidden_view_section_member_denied_message_untouched(env):
    q = press(env, "st:s:autoignore", uid=MEMBER)
    assert q.edits == [] and q.answers[0][1] is True and "админов" in q.answers[0][0]


def test_hidden_view_section_admin_sees_data_only_in_alert(env):
    db.set_autoignore_enabled(GROUP, True)
    q = press(env, "st:s:autoignore", uid=CHAT_ADMIN)
    assert len(q.edits) == 1 and "Сейчас:" not in q.edits[0][0]
    assert q.answers == [("Автоигнор: вкл.", True)]


def test_autoignore_toggle_admin_only(env):
    q = press(env, "st:v:ai:0", uid=MEMBER)
    assert q.answers[0][1] is True
    press(env, "st:v:ai:0", uid=CHAT_ADMIN)
    assert db.get_autoignore_enabled(GROUP) is False


# ---------- закрыть, пополнить, /settings ----------
def test_close_deletes_menu_message(env):
    bot._settings_menu[GROUP] = 10
    q = press(env, "st:x")
    assert env.bot.deleted == [(GROUP, 10)] and GROUP not in bot._settings_menu and q.answers == [(None, False)]


def test_close_without_delete_rights_leaves_note(env):
    env.bot.delete_fails = True
    q = press(env, "st:x")
    assert q.edits == [("Настройки закрыты", None)]


def test_pay_button_opens_common_pay_menu(env, monkeypatch):
    called = []

    async def fake_send(context, chat, reply):
        called.append(chat.id)
        await reply("меню пакетов", reply_markup=None)
    monkeypatch.setattr(bot, "_send_pay_menu", fake_send)
    press(env, "st:pay")
    assert called == [GROUP] and env.bot.sent[0][:2] == (GROUP, "меню пакетов")


def test_cmd_settings_sends_and_replaces_previous_menu(env):
    sent = []

    async def reply_text(text, reply_markup=None):
        sent.append((text, reply_markup))
        return SimpleNamespace(message_id=100 + len(sent))
    upd = SimpleNamespace(effective_chat=chat_obj(GROUP), effective_message=SimpleNamespace(reply_text=reply_text))
    ctx = SimpleNamespace(bot=env.bot)
    run(bot.cmd_settings(upd, ctx))
    run(bot.cmd_settings(upd, ctx))
    assert len(sent) == 2 and bot._settings_menu[GROUP] == 102
    assert env.bot.deleted == [(GROUP, 101)]                      # одно меню на чат
    btns = flat(sent[0][1])
    assert btns[-2].text == "📱 Приложение" and btns[-2].url.startswith("https://t.me/testbot?startapp=")
    assert btns[-1].text == "✖ Закрыть"


def test_menu_without_miniapp_has_no_app_button(env, monkeypatch):
    monkeypatch.setattr(bot, "MINIAPP_PUBLIC_URL", "")
    _, markup = bot.settings_main_screen(chat_obj(GROUP))
    assert "📱 Приложение" not in texts(markup)


# ---------- меню — только интерфейс над реестром ----------
def test_menu_code_has_no_own_rules_or_writes():
    src = inspect.getsource(bot.on_settings_button)
    for name in ("is_chat_admin(", "db.set_", "db.clear_", "can_change(", "is_admin("):
        assert name not in src, f"меню не должно само решать права/писать: {name}"
    assert "check_setting_rights(" in src and "apply_setting(" in src


def test_command_and_menu_share_rights_builder():
    assert "check_setting_rights(" in inspect.getsource(bot._check_change)


def test_telegram_admin_lookup_only_when_needed(env):
    press(env, "st:v:s:haiku", uid=MEMBER)                        # search_mode: who=anyone → без запроса к Telegram
    assert env.asked == []
    press(env, "st:v:a:5", uid=MEMBER)                            # activity: chat_admin → один запрос
    assert env.asked == [MEMBER]


# ---------- справка ----------
def test_help_short_and_all(monkeypatch):
    sent = []

    async def reply_text(t):
        sent.append(t)
    monkeypatch.setattr(bot, "is_admin", lambda uid: uid == BOT_ADMIN)
    msg = SimpleNamespace(reply_text=reply_text)
    run(bot.cmd_help(SimpleNamespace(effective_user=SimpleNamespace(id=MEMBER), message=msg), SimpleNamespace(args=[])))
    assert len(sent) == 1
    short = sent[0]
    for cmd in ("/start", "/help", "/settings", "/pay", "/cost", "/imagine", "/search"):
        assert cmd in short
    assert "/memory" not in short and "/review_on" not in short and "Админ-команды" not in short
    assert "Все команды — /help all. Модели, картинки, характер, поиск, обзор и активность удобнее менять в /settings." in short
    sent.clear()
    run(bot.cmd_help(SimpleNamespace(effective_user=SimpleNamespace(id=BOT_ADMIN), message=msg), SimpleNamespace(args=[])))
    assert "Админ-команды — /help all" in sent[0] and "/dedup_auto" not in sent[0]
    sent.clear()
    run(bot.cmd_help(SimpleNamespace(effective_user=SimpleNamespace(id=MEMBER), message=msg), SimpleNamespace(args=["ALL"])))
    full = "\n".join(sent)
    assert "/settings" in full and "/memory" in full and "/review_on" in full and "удобнее в /settings" in full
    assert "/dedup_auto" not in full
    sent.clear()
    run(bot.cmd_help(SimpleNamespace(effective_user=SimpleNamespace(id=BOT_ADMIN), message=msg), SimpleNamespace(args=["all"])))
    assert "/dedup_auto" in "\n".join(sent)


# ---------- «✓» у характера обзора ----------
def test_review_persona_check_on_as_chat_until_own_set(env):
    _, markup = bot.settings_section_screen(chat_obj(GROUP), "review")
    marked = [b.text for b in flat(markup) if b.callback_data.startswith("st:v:rp:") and b.text.startswith("✓")]
    assert marked == ["✓ Как у чата"]
    press(env, "st:v:rp:toxic", uid=CHAT_ADMIN)
    _, markup = bot.settings_section_screen(chat_obj(GROUP), "review")
    marked = [b.text for b in flat(markup) if b.callback_data.startswith("st:v:rp:") and b.text.startswith("✓")]
    assert marked == ["✓ " + bot.PERSONAS["toxic"]["label"]]
    press(env, "st:v:rp:off", uid=CHAT_ADMIN)
    _, markup = bot.settings_section_screen(chat_obj(GROUP), "review")
    assert [b.text for b in flat(markup) if b.callback_data.startswith("st:v:rp:") and b.text.startswith("✓")] == ["✓ Как у чата"]
