"""Пачка картинок — один ответ (ТЗ docs/claude/tz-photo-album.md, инцидент 2026-12-17, «Москвичи»). Без сети."""
import asyncio
import base64
import inspect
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

GROUP, PRIV = -1001, 55


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    bot._photo_albums.clear()
    monkeypatch.setattr(bot, "PHOTO_ALBUM_WAIT_SEC", 0.05)
    monkeypatch.setattr(bot, "PHOTO_ALBUM_GATE_WAIT_SEC", 0.5)
    yield
    for st in list(bot._photo_albums.values()):
        if st.get("task"):
            st["task"].cancel()
    bot._photo_albums.clear()


# --- чистые функции ----------------------------------------------------------------------------------------------

def _ps(w, h, fid):
    return SimpleNamespace(width=w, height=h, file_id=fid)


def test_pick_album_photo():
    sizes = [_ps(90, 60, "s"), _ps(320, 213, "m"), _ps(800, 533, "x"), _ps(1280, 853, "y"), _ps(2560, 1706, "z")]
    assert bot.pick_album_photo(sizes).file_id == "y"                      # самый большой ≤ 1600
    assert bot.pick_album_photo([_ps(2000, 1000, "a"), _ps(4000, 2000, "b")]).file_id == "a"   # нет подходящих — самый маленький
    assert bot.pick_album_photo([]) is None


def test_photo_batch_key():
    assert bot.photo_batch_key(-1, 5, "777", True, False) == (-1, "mg", "777")
    assert bot.photo_batch_key(-1, 5, None, False, False) == (-1, "burst", 5)      # без подписи открывает серию
    assert bot.photo_batch_key(-1, 5, None, True, False) is None                   # с подписью вне серии — сразу
    assert bot.photo_batch_key(-1, 5, None, True, True) == (-1, "burst", 5)        # серия открыта — дописывается


def test_parse_album_descriptions():
    assert bot.parse_album_descriptions("1. Кот\n2. Собака\n3) Рыба", 3) == ["Кот", "Собака", "Рыба"]
    assert bot.parse_album_descriptions("1. Кот\n2. Собака", 3) == ["Кот", "Собака", None]
    assert bot.parse_album_descriptions("1. Кот на\nдиване\n2. Пёс", 2) == ["Кот на диване", "Пёс"]
    assert bot.parse_album_descriptions("1. a\n7. лишняя\n2. b", 2) == ["a", "b"]
    assert bot.parse_album_descriptions("мусор без номеров", 2) == [None, None]
    assert bot.parse_album_descriptions("", 2) == [None, None]
    assert bot.parse_album_descriptions("Скриншот чата", 1) == ["Скриншот чата"]
    assert bot.parse_album_descriptions("1. Скриншот чата", 1) == ["Скриншот чата"]


def test_album_row_text():
    assert bot.album_row_text(2, 3, "кот", "подп") == "[Фото 2/3: кот] подп"
    assert bot.album_row_text(1, 1, "кот", "") == "[Фото: кот]"
    assert bot.album_row_text(2, 3, None, "подп") == "[Фото] подп"


def test_ru_pictures_and_question():
    assert [bot.ru_pictures(n) for n in (2, 5, 11, 21, 10)] == ["2 картинки", "5 картинок", "11 картинок", "21 картинка", "10 картинок"]
    q = bot.album_question("что тут?", 3, 3)
    assert q.startswith("что тут?\n(3 картинки одним альбомом") and "показаны" not in q
    assert "(показаны 2 из 3)" in bot.album_question("что тут?", 3, 2)


def test_trim_album_images():
    imgs = ["a" * 10, "b" * 10, "c" * 10]
    assert bot.trim_album_images(imgs, 25) == imgs[:2]
    assert bot.trim_album_images(imgs, 5) == imgs[:1]            # хотя бы одна остаётся
    assert bot.trim_album_images(imgs, 100) == imgs


def test_strip_trigger_for_album(monkeypatch):
    monkeypatch.setattr(bot, "bot_username", "bot", raising=False)
    assert bot.strip_trigger_for_album(["", "что тут?", ""], True) == "что тут?"
    assert bot.strip_trigger_for_album(["", "", ""], True) == ""
    assert bot.strip_trigger_for_album(["а", "б"], False) == "а б"


# --- состояние: регистрация, таймер, сброс -----------------------------------------------------------------------

def _upd(mid, *, group=True, uid=7, caption="", mgid="mg1", fid=None):
    msg = SimpleNamespace(message_id=mid, caption=caption or None, media_group_id=mgid, photo=[_ps(90, 90, "s"), _ps(800, 800, fid or f"f{mid}")],
                          sent=[], date=None)

    async def reply_text(text, **kw):
        msg.sent.append(text)
        return SimpleNamespace(message_id=900 + mid)
    msg.reply_text = reply_text
    return SimpleNamespace(message=msg, effective_user=SimpleNamespace(id=uid, first_name="Р", username="r"),
                           effective_chat=SimpleNamespace(id=GROUP if group else PRIV, type="supergroup" if group else "private"))


class _Rec:
    def __init__(self, monkeypatch, describe_text="1. кот\n2. пёс\n3. рыба"):
        self.describe, self.answers, self.edits, self.ctx = [], [], [], []
        self.downloads = []

        async def fake_dl(context, file_id):
            self.downloads.append(file_id)
            if file_id == "bad":
                raise RuntimeError("tg down")
            return file_id.encode()

        async def fake_describe(images, hint, max_tokens=250):
            self.describe.append((images, hint, max_tokens))
            return describe_text

        async def fake_answer(update, context, **kw):
            self.answers.append((update, kw))
            self.ctx.append(bot.usage_ctx.get())

        monkeypatch.setattr(bot, "_download_telegram_file", fake_dl)
        monkeypatch.setattr(bot, "_describe_media", fake_describe)
        monkeypatch.setattr(bot, "_answer_photos", fake_answer)
        monkeypatch.setattr(bot.db, "edit_group_message", lambda chat, mid, content: self.edits.append((chat, mid, content)) or True)


def _handler_add(key, upd, *, group=True, addressed=True, gated=False, anchor_if_ok=True, fp=""):
    """Как handle_message: регистрация → если якоря нет и элемент адресован — он становится якорем."""
    ctx = SimpleNamespace(bot=SimpleNamespace())
    already = bot._photo_album_add(key, upd, ctx, is_group=group, media_gated=gated, fp=fp, sender="Р", addressed=addressed)
    if already:
        return True
    if addressed and anchor_if_ok:
        assert bot._photo_album_set_anchor(key, upd, ctx, fp)
    return False


def test_group_album_one_answer_one_describe(monkeypatch):
    rec = _Rec(monkeypatch)
    key = (GROUP, "mg", "mg1")

    async def main():
        bot.usage_ctx.set(None)
        assert _handler_add(key, _upd(1, caption="Клодушка, оцени")) is False       # первый — якорь, прошёл гейты
        assert _handler_add(key, _upd(2)) is True                                    # дальше — выход до гейтов
        assert _handler_add(key, _upd(3)) is True
        await asyncio.sleep(0.4)

    asyncio.run(main())
    assert len(rec.answers) == 1 and len(rec.describe) == 1
    upd, kw = rec.answers[0]
    assert upd.message.message_id == 1                                               # реплай на якорь
    assert len(kw["images_b64"]) == 3 and kw["album_total"] == 3
    assert kw["images_b64"][0] == base64.b64encode(b"f1").decode()
    assert len(rec.describe[0][0]) == 3 and rec.describe[0][2] > 250
    assert rec.edits == [(GROUP, 1, "[Фото 1/3: кот] Клодушка, оцени"), (GROUP, 2, "[Фото 2/3: пёс]"), (GROUP, 3, "[Фото 3/3: рыба]")]
    assert rec.ctx == [(GROUP, "group", 7)]                                          # usage_ctx фоновой задачи — чат пачки
    assert not bot._photo_albums


def test_unaddressed_album_only_describes(monkeypatch):
    rec = _Rec(monkeypatch, "1. a\n2. b")

    async def main():
        key = (GROUP, "mg1")
        for mid in (1, 2):
            assert _handler_add((GROUP, "mg", "mg1"), _upd(mid), addressed=False) is False
        await asyncio.sleep(0.3)

    asyncio.run(main())
    assert rec.answers == [] and len(rec.describe) == 1 and len(rec.edits) == 2


def test_media_gated_no_describe(monkeypatch):
    rec = _Rec(monkeypatch)

    async def main():
        _handler_add((GROUP, "mg", "mg1"), _upd(1), gated=True)
        _handler_add((GROUP, "mg", "mg1"), _upd(2), gated=True)
        await asyncio.sleep(0.3)

    asyncio.run(main())
    assert len(rec.answers) == 1 and rec.describe == [] and rec.edits == []


def test_private_album_one_answer_no_rows(monkeypatch):
    rec = _Rec(monkeypatch)

    async def main():
        bot.usage_ctx.set(None)
        key = (PRIV, "mg", "mg1")
        _handler_add(key, _upd(1, group=False), group=False)
        assert _handler_add(key, _upd(2, group=False), group=False) is True
        await asyncio.sleep(0.3)

    asyncio.run(main())
    assert len(rec.answers) == 1 and rec.describe == [] and rec.edits == []
    assert rec.ctx == [(PRIV, "private", 7)]


def test_timer_restarts_on_each_element(monkeypatch):
    rec = _Rec(monkeypatch)
    monkeypatch.setattr(bot, "PHOTO_ALBUM_WAIT_SEC", 0.2)
    key = (GROUP, "mg", "mg1")

    async def main():
        _handler_add(key, _upd(1))
        for mid in (2, 3, 4):
            await asyncio.sleep(0.12)           # < 0.2: таймер ещё не сработал, каждый элемент его перезапускает
            assert rec.answers == []
            _handler_add(key, _upd(mid))
        await asyncio.sleep(0.5)

    asyncio.run(main())
    assert len(rec.answers) == 1 and len(rec.answers[0][1]["images_b64"]) == 4


def test_full_album_flushes_at_tenth_and_late_element_opens_new(monkeypatch):
    rec = _Rec(monkeypatch, "")
    monkeypatch.setattr(bot, "PHOTO_ALBUM_WAIT_SEC", 5.0)    # таймер не должен понадобиться для первых 10
    key = (GROUP, "mg", "mg1")

    async def main():
        _handler_add(key, _upd(1))
        for mid in range(2, 11):
            assert _handler_add(key, _upd(mid)) is True
        assert key not in bot._photo_albums                    # 10-й сбросил запись сразу
        await asyncio.sleep(0.1)
        assert len(rec.answers) == 1 and len(rec.answers[0][1]["images_b64"]) == 10
        assert _handler_add(key, _upd(11)) is False            # опоздавший открывает новую запись — свой якорь, свой ответ
        assert key in bot._photo_albums
        bot._photo_albums[key]["task"].cancel()

    asyncio.run(main())


def test_full_album_without_anchor_waits_for_timer_and_next_opens_new(monkeypatch):
    rec = _Rec(monkeypatch, "")
    monkeypatch.setattr(bot, "PHOTO_ALBUM_WAIT_SEC", 5.0)
    key = (GROUP, "mg", "mg1")

    async def main():
        for mid in range(1, 11):
            _handler_add(key, _upd(mid), addressed=False)
        assert len(bot._photo_albums[key]["items"]) == 10      # якоря нет — ждём таймер
        _handler_add(key, _upd(11), addressed=False)           # 11-й вытесняет полную запись в сброс и открывает новую
        await asyncio.sleep(0.1)
        assert len(bot._photo_albums[key]["items"]) == 1
        bot._photo_albums[key]["task"].cancel()

    asyncio.run(main())
    assert rec.answers == [] and len(rec.describe) == 1


def test_gating_handler_is_awaited_by_flush(monkeypatch):
    """Хендлер адресованного фото ещё проходит гейты (якоря нет), а таймер уже истёк — сброс ждёт якоря, а не отвечает пустотой."""
    rec = _Rec(monkeypatch, "1. a")
    key = (GROUP, "mg", "mg1")

    async def main():
        ctx = SimpleNamespace(bot=SimpleNamespace())
        upd = _upd(1)
        bot._photo_album_add(key, upd, ctx, is_group=True, media_gated=False, fp="", sender="Р", addressed=True)
        await asyncio.sleep(0.15)                              # таймер 0.05 истёк, гейты «ещё идут»
        assert rec.answers == [] and key in bot._photo_albums
        assert bot._photo_album_set_anchor(key, upd, ctx, "")
        await asyncio.sleep(0.3)

    asyncio.run(main())
    assert len(rec.answers) == 1 and rec.answers[0][0].message.message_id == 1


def test_set_anchor_false_when_entry_gone():
    assert bot._photo_album_set_anchor((GROUP, "mg", "none"), _upd(1), SimpleNamespace(), "") is False


def test_download_failure_drops_only_that_photo(monkeypatch):
    rec = _Rec(monkeypatch, "1. a\n2. b")
    key = (GROUP, "mg", "mg1")

    async def main():
        _handler_add(key, _upd(1, fid="f1"))
        _handler_add(key, _upd(2, fid="bad"))
        _handler_add(key, _upd(3, fid="f3"))
        await asyncio.sleep(0.4)

    asyncio.run(main())
    assert len(rec.answers) == 1 and len(rec.answers[0][1]["images_b64"]) == 2 and rec.answers[0][1]["album_total"] == 3
    assert [e[1] for e in rec.edits] == [1, 3] and rec.edits[1][2].startswith("[Фото 3/3: b]")   # нумерация по месту в альбоме


def test_size_limit_marks_shown(monkeypatch):
    rec = _Rec(monkeypatch, "")
    monkeypatch.setattr(bot, "PHOTO_ALBUM_MAX_B64", 10)
    monkeypatch.setattr(bot, "trim_album_images", lambda imgs, max_b64=10: imgs[:2])
    key = (GROUP, "mg", "mg1")

    async def main():
        for mid in (1, 2, 3):
            _handler_add(key, _upd(mid))
        await asyncio.sleep(0.4)

    asyncio.run(main())
    kw = rec.answers[0][1]
    assert len(kw["images_b64"]) == 2 and kw["album_total"] == 3


def test_all_downloads_fail_replies_error_to_anchor(monkeypatch):
    rec = _Rec(monkeypatch)
    key = (GROUP, "mg", "mg1")
    upd = _upd(1, fid="bad")

    async def main():
        _handler_add(key, upd)
        await asyncio.sleep(0.3)

    asyncio.run(main())
    assert rec.answers == [] and len(upd.message.sent) == 1


def test_state_size_limited(monkeypatch):
    monkeypatch.setattr(bot, "PHOTO_ALBUM_STATE_MAX", 3)
    monkeypatch.setattr(bot, "PHOTO_ALBUM_WAIT_SEC", 60)

    async def main():
        for i in range(6):
            bot._photo_album_add((GROUP, "mg", str(i)), _upd(i, mgid=str(i)), SimpleNamespace(), is_group=True, media_gated=True,
                                 fp="", sender="Р", addressed=False)
        assert list(bot._photo_albums) == [(GROUP, "mg", "3"), (GROUP, "mg", "4"), (GROUP, "mg", "5")]
        for st in bot._photo_albums.values():
            st["task"].cancel()

    asyncio.run(main())


# --- общий хелпер ответа -----------------------------------------------------------------------------------------

def _patch_answer_deps(monkeypatch):
    calls = {"claude": [], "finish": []}

    async def fake_typing(*a, **k):
        return None

    async def fake_call_claude(context, chat_id, **kw):
        calls["claude"].append(kw)
        return SimpleNamespace()

    async def fake_finish(update, context, **kw):
        calls["finish"].append(kw)

    async def fake_search(*a, **k):
        calls.setdefault("search", []).append(a)
        return "", "", []

    monkeypatch.setattr(bot, "_typing", fake_typing)
    monkeypatch.setattr(bot, "call_claude", fake_call_claude)
    monkeypatch.setattr(bot, "_finish_media_answer", fake_finish)
    monkeypatch.setattr(bot, "search_with_provider", fake_search)
    monkeypatch.setattr(bot, "search_provider_for", lambda *a: "tavily")
    monkeypatch.setattr(bot, "get_chat_model", lambda c: "argon_g")
    monkeypatch.setattr(bot, "dialog_params", lambda m: {})
    monkeypatch.setattr(bot, "out_tokens", lambda m, n: n)
    monkeypatch.setattr(bot, "build_system", lambda *a, **k: "sys")
    monkeypatch.setattr(bot, "build_group_messages", lambda *a, **k: [])          # история — в test_media_history.py
    monkeypatch.setattr(bot, "private_history", lambda u: [])
    monkeypatch.setattr(bot, "system_chars", lambda s: 3)
    monkeypatch.setattr(bot, "_speaker_card", lambda *a, **k: "")
    monkeypatch.setattr(bot, "chat_tier", lambda c: "paid")
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: "banana3")
    monkeypatch.setattr(bot, "with_service_block", lambda m, sb: m)
    monkeypatch.setattr(bot, "service_block", lambda **k: "")
    monkeypatch.setattr(bot, "_count_reply", lambda *a, **k: calls.setdefault("count", []).append(a))
    monkeypatch.setattr(bot, "response_text", lambda r: "Ответ.")
    monkeypatch.setattr(bot, "strip_trigger", lambda t: t)
    return calls


def test_answer_photos_album_single_call_with_all_images(monkeypatch, caplog):
    calls = _patch_answer_deps(monkeypatch)
    upd = _upd(1)
    with caplog.at_level(logging.INFO, logger=bot.logger.name):
        asyncio.run(bot._answer_photos(upd, SimpleNamespace(bot=None), images_b64=["i1", "i2", "i3"], user_text="", fp="", album_total=3))
    assert len(calls["claude"]) == 1 and len(calls["finish"]) == 1 and len(calls["count"]) == 1
    content = calls["claude"][0]["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "image", "image", "text"]
    assert bot.PHOTO_ALBUM_DEFAULT_QUESTION in content[-1]["text"] and "3 картинки одним альбомом" in content[-1]["text"]
    assert calls["finish"][0]["history_user_text"] == f"[Альбом: 3 фото] {bot.PHOTO_ALBUM_DEFAULT_QUESTION}"
    assert calls["search"] if "search" in calls else True
    assert any("kind=photo_batch n=3" in r.getMessage() for r in caplog.records)
    assert not any("kind=photo src=" in r.getMessage() for r in caplog.records)


def test_answer_photos_single_unchanged(monkeypatch, caplog):
    calls = _patch_answer_deps(monkeypatch)
    upd = _upd(1, group=True, mgid=None)
    with caplog.at_level(logging.INFO, logger=bot.logger.name):
        asyncio.run(bot._answer_photos(upd, SimpleNamespace(bot=None), images_b64=["i1"], user_text="", fp="",
                                       photo_src_kind="recent", photo_src_caption="подп"))
    content = calls["claude"][0]["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "text"]
    assert content[-1]["text"].endswith(f"\n{bot.PHOTO_DEFAULT_QUESTION}\n(подпись к фото: подп)")
    assert calls["finish"][0]["history_user_text"] == f"[Фото] {bot.PHOTO_DEFAULT_QUESTION}\n(подпись к фото: подп)"
    assert any("kind=photo src=recent" in r.getMessage() for r in caplog.records)
    assert "search" not in calls                                                     # фото без текста — без поиска


def test_answer_photos_album_with_caption_searches_and_uses_caption(monkeypatch):
    calls = _patch_answer_deps(monkeypatch)
    asyncio.run(bot._answer_photos(_upd(1), SimpleNamespace(bot=None), images_b64=["i1", "i2"], user_text="сколько налог?", fp="",
                                   album_total=2))
    assert len(calls["search"]) == 1 and calls["search"][0][4] == "сколько налог?"
    assert calls["claude"][0]["messages"][0]["content"][-1]["text"].split("\n", 1)[1].startswith("сколько налог?\n(2 картинки")
    assert calls["finish"][0]["history_user_text"] == "[Альбом: 2 фото] сколько налог?"


def test_answer_photos_error_replies_to_anchor(monkeypatch):
    calls = _patch_answer_deps(monkeypatch)

    async def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(bot, "call_claude", boom)
    upd = _upd(1)
    asyncio.run(bot._answer_photos(upd, SimpleNamespace(bot=None), images_b64=["i1", "i2"], user_text="", fp="", album_total=2))
    assert len(upd.message.sent) == 1 and calls["finish"] == []


# --- структура handle_message ------------------------------------------------------------------------------------

def test_handle_message_wiring():
    src = inspect.getsource(bot.handle_message)
    assert "_photo_album_add(" in src and "_photo_album_set_anchor(" in src and "photo_batch_key(" in src
    assert "_answer_photos(update, context, images_b64=[image_b64]" in src        # одиночное фото — тот же хелпер
    assert "asyncio.sleep" not in src                                              # ожидание только фоном
    assert "search_with_provider(" not in src[src.index("# --- Handle photo/image ---"):src.index("# Check for draw request")]
    reg = src.index("_photo_album_add(")
    assert reg < src.index("check_group_rate_limit") and reg < src.index("_check_message_limit")   # якорь/выход — до гейтов


# --- часть 2: вопрос следом за альбомом получает все его картинки -------------------------------------------------

@pytest.fixture
def _clean_recent():
    bot._recent_photos.clear()
    bot._recent_albums.clear()
    yield
    bot._recent_photos.clear()
    bot._recent_albums.clear()


def test_recent_album_elements_are_appended(_clean_recent):
    for i, fid in enumerate(("p1", "p2", "p3")):
        bot.recent_photo_touch(-1, 5, photo_file_id=fid, msg_ts=900.0 + i, media_group_id="g1")
    assert bot.recent_album_ids(-1, 5) == ["p1", "p2", "p3"]
    assert bot._recent_photos[(-1, 5)] == ("p3", 902.0)          # одиночная запись — последний элемент, как раньше
    assert bot.recent_album_ids(-1, 5) == ["p1", "p2", "p3"]     # чтение состояние не меняет
    prev = bot.recent_photo_touch(-1, 5, msg_ts=950.0)           # вопрос
    assert prev == ("p3", 902.0)
    assert bot.pick_photo_source(is_text_message=True, user_text="что на них?", recent=prev, msg_ts=950.0) == ("recent", "p3")
    assert bot.recent_album_ids(-1, 5) == []                      # и запись сброшена


def test_recent_album_replaced_by_other_group_or_single_photo(_clean_recent):
    bot.recent_photo_touch(-1, 5, photo_file_id="p1", msg_ts=1.0, media_group_id="g1")
    bot.recent_photo_touch(-1, 5, photo_file_id="q1", msg_ts=2.0, media_group_id="g2")
    assert bot.recent_album_ids(-1, 5) == ["q1"]
    bot.recent_photo_touch(-1, 5, photo_file_id="s1", msg_ts=3.0)                      # одиночное фото — не альбом
    assert bot.recent_album_ids(-1, 5) == [] and bot._recent_photos[(-1, 5)] == ("s1", 3.0)


def test_recent_album_isolated_and_limited(_clean_recent, monkeypatch):
    bot.recent_photo_touch(-1, 5, photo_file_id="p1", msg_ts=1.0, media_group_id="g1")
    assert bot.recent_album_ids(-1, 6) == [] and bot.recent_album_ids(-2, 5) == []
    for i in range(14):
        bot.recent_photo_touch(-1, 5, photo_file_id=f"x{i}", msg_ts=2.0 + i, media_group_id="g1")
    assert len(bot.recent_album_ids(-1, 5)) == bot.PHOTO_ALBUM_MAX
    monkeypatch.setattr(bot, "RECENT_PHOTOS_MAX", 2)
    for uid in range(5):
        bot.recent_photo_touch(-1, 100 + uid, photo_file_id="z", msg_ts=1.0, media_group_id="g")
    assert len(bot._recent_albums) == 2


def test_followup_wiring_downloads_all_album_pictures():
    src = inspect.getsource(bot.handle_message)
    assert "recent_album_ids(chat_id, user_id)" in src and "photo_src_album" in src
    assert src.index("recent_album_ids(chat_id, user_id)") < src.index("recent_photo_touch(")      # прочитать ДО сброса
    assert "album_total=max(len(_prev_recent_album" in src
