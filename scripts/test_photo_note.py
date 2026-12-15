"""Пометка «(смотрела на фото)» в истории и вопрос про фото реплаем/следом (ТЗ docs/claude/tz-photo-note.md, инцидент 2026-12-15). Без сети."""
import asyncio
import logging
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

NOTE = "(смотрела на фото)"


# --- Часть A: пометка в истории ----------------------------------------------------------------------------------

class _Msg:
    def __init__(self):
        self.sent = []

    async def reply_text(self, text, **kw):
        self.sent.append(text)
        return SimpleNamespace(message_id=77)


def _run_finish(monkeypatch, *, is_group, answer, history_note=NOTE):
    saved = {"group": [], "private": []}
    monkeypatch.setattr(bot.db, "save_group_message", lambda *a, **k: saved["group"].append(a[3]) or 1)
    monkeypatch.setattr(bot.db, "save_message", lambda uid, role, text, **k: saved["private"].append((role, text)))
    monkeypatch.setattr(bot.db, "set_group_tg_id", lambda *a, **k: None)
    monkeypatch.setattr(bot, "_maybe_extract_private_memory", lambda *a, **k: None)
    monkeypatch.setattr(bot, "context_bot_id", 1, raising=False)
    msg = _Msg()
    update = SimpleNamespace(message=msg, effective_user=SimpleNamespace(first_name="Р", username="r"))
    asyncio.run(bot._finish_media_answer(update, SimpleNamespace(), chat_id=-100, user_id=5, is_group=is_group, answer=answer,
                                         history_user_text="[Фото] вопрос", request_text="вопрос", history_note=history_note))
    return saved, msg.sent


def test_group_history_has_note_telegram_does_not(monkeypatch):
    saved, sent = _run_finish(monkeypatch, is_group=True, answer="Десять и десять.")
    assert saved["group"] == [f"Десять и десять.\n{NOTE}"]
    assert sent == ["Десять и десять."]


def test_private_history_has_note_telegram_does_not(monkeypatch):
    saved, sent = _run_finish(monkeypatch, is_group=False, answer="Десять и десять.")
    assert ("assistant", f"Десять и десять.\n{NOTE}") in saved["private"]
    assert sent == ["Десять и десять."]


def test_no_note_by_default(monkeypatch):
    saved, _ = _run_finish(monkeypatch, is_group=True, answer="Привет", history_note="")
    assert saved["group"] == ["Привет"]


def test_no_note_without_text(monkeypatch):
    # ответ — только рисование: текста нет, строку в группе пишет _draw_and_send, пометки нет
    async def fake_draw(*a, **k):
        return True
    monkeypatch.setattr(bot, "_draw_and_send", fake_draw)
    saved, _ = _run_finish(monkeypatch, is_group=True, answer="[[DRAW: a cat]]")
    assert saved["group"] == []


@pytest.mark.parametrize("raw, expected", [
    (f"Ответ про фото.\n{NOTE}", "Ответ про фото."),
    (f"Ответ про фото. {NOTE}", "Ответ про фото."),
    (f"{NOTE}\nОтвет про фото.", "Ответ про фото."),
    (f"{NOTE} Ответ про фото.", "Ответ про фото."),
    (f"Ответ.\n(по поиску: rg.ru)\n{NOTE}", "Ответ."),
    ("Ответ.\n(по поиску: rg.ru)", "Ответ."),
    ("В середине (смотрела на фото) текста", "В середине (смотрела на фото) текста"),
])
def test_leaked_note_stripped(raw, expected):
    assert bot.strip_leaked_service_note(raw)[0] == expected


def test_leak_logs_one_warning(caplog):
    with caplog.at_level(logging.WARNING, logger=bot.logger.name):
        text, leaked = bot.strip_leaked_service_note(f"Ответ.\n{NOTE}")
    assert text == "Ответ." and leaked
    assert len([r for r in caplog.records if "пометки" in r.getMessage()]) == 1


def test_core_rules_mention_note_and_stay_static():
    rules = bot._core_rules()
    assert NOTE in rules and "Такую пометку сама не пиши" in rules
    assert rules == bot._core_rules()   # статично: без изменчивых данных


def test_search_note_unaffected():
    assert bot.search_history_note("результаты", None) == "(по поиску)"
    assert bot.with_history_note("a", "(b)") == "a\n(b)"


# --- Часть B: выбор источника фото -------------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _clean_recent():
    bot._recent_photos.clear()
    yield
    bot._recent_photos.clear()


def _pick(**kw):
    base = dict(is_text_message=True, user_text="сколько котов на картинке?", msg_ts=1000.0)
    base.update(kw)
    return bot.pick_photo_source(**base)


def test_own_photo_wins():
    assert _pick(own_file_id="own1", is_text_message=False, reply_photo_file_id="r1", recent=("p", 990.0)) == ("own", "own1")


def test_reply_to_human_photo():
    assert _pick(reply_photo_file_id="r1", has_reply=True) == ("reply", "r1")


def test_reply_to_bot_photo_is_old_logic():
    assert _pick(reply_photo_file_id="r1", reply_from_bot=True, has_reply=True, recent=("p", 990.0)) is None


def test_recent_photo_followup():
    assert _pick(recent=("p1", 900.0)) == ("recent", "p1")                     # 100 с
    assert _pick(recent=("p1", 820.0)) == ("recent", "p1")                     # ровно 180 с


def test_recent_photo_expired():
    assert _pick(recent=("p1", 819.0)) is None                                 # 181 с
    assert _pick(recent=("p1", 1200.0)) is None                                # «из будущего»


def test_no_recent_photo():
    assert _pick() is None


def test_recent_not_used_for_reply_to_other_message():
    assert _pick(recent=("p1", 990.0), has_reply=True) is None


def test_draw_request_not_photo_branch():
    assert _pick(user_text='нарисуй "кота в шляпе"', recent=("p1", 990.0)) is None
    assert _pick(user_text="нарисуй кота", reply_photo_file_id="r1", has_reply=True) is None


def test_non_text_message_not_photo_branch():
    assert _pick(is_text_message=False, reply_photo_file_id="r1", has_reply=True) is None
    assert _pick(is_text_message=False, recent=("p1", 990.0)) is None


# --- запись/сброс _recent_photos ---------------------------------------------------------------------------------

def test_touch_photo_then_text_same_person():
    assert bot.recent_photo_touch(-1, 5, photo_file_id="p1", msg_ts=900.0) is None
    prev = bot.recent_photo_touch(-1, 5, msg_ts=950.0)          # вопрос: видит фото...
    assert prev == ("p1", 900.0)
    assert (-1, 5) not in bot._recent_photos                      # ...и запись сброшена


def test_touch_other_message_in_between_resets():
    bot.recent_photo_touch(-1, 5, photo_file_id="p1", msg_ts=900.0)
    bot.recent_photo_touch(-1, 5, msg_ts=910.0)                  # другое сообщение этого человека
    assert bot.recent_photo_touch(-1, 5, msg_ts=920.0) is None   # вопрос уже не видит фото


def test_touch_other_person_and_other_chat_isolated():
    bot.recent_photo_touch(-1, 5, photo_file_id="p1", msg_ts=900.0)
    assert bot.recent_photo_touch(-1, 6, msg_ts=910.0) is None   # другой человек не видит чужое фото
    assert bot.recent_photo_touch(-2, 5, msg_ts=910.0) is None   # другой чат
    assert bot.recent_photo_touch(-1, 5, msg_ts=920.0) == ("p1", 900.0)   # и ничего не сбросил у автора


def test_touch_second_photo_replaces_first():
    bot.recent_photo_touch(-1, 5, photo_file_id="p1", msg_ts=900.0)
    prev = bot.recent_photo_touch(-1, 5, photo_file_id="p2", msg_ts=910.0)
    assert prev == ("p1", 900.0)
    assert bot._recent_photos[(-1, 5)] == ("p2", 910.0)


def test_recent_photos_size_limited(monkeypatch):
    monkeypatch.setattr(bot, "RECENT_PHOTOS_MAX", 3)
    for uid in range(10):
        bot.recent_photo_touch(-1, uid, photo_file_id=f"p{uid}", msg_ts=1.0)
    assert len(bot._recent_photos) == 3
    assert list(bot._recent_photos) == [(-1, 7), (-1, 8), (-1, 9)]   # старые выкинуты


def test_end_to_end_followup_scenario():
    """Фото без подписи → вопрос через минуту: источник recent; вопрос через 4 минуты — нет."""
    bot.recent_photo_touch(-1, 5, photo_file_id="p1", msg_ts=1000.0)
    prev = bot.recent_photo_touch(-1, 5, msg_ts=1060.0)
    assert bot.pick_photo_source(is_text_message=True, user_text="сколько?", recent=prev, msg_ts=1060.0) == ("recent", "p1")
    bot.recent_photo_touch(-1, 5, photo_file_id="p2", msg_ts=2000.0)
    prev = bot.recent_photo_touch(-1, 5, msg_ts=2240.0)
    assert bot.pick_photo_source(is_text_message=True, user_text="сколько?", recent=prev, msg_ts=2240.0) is None
