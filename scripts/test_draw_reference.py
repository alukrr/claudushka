"""Юнит-тесты рисования по фото-референсу (v3.7.0, ТЗ docs/claude/tz-draw-reference.md, issue #15). Без сети: http_requests.post подменён.
Запуск из корня:
    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_draw_reference.py -q
"""
import asyncio
import base64
import os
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
Path.mkdir = _orig_mkdir

IMG = b"\xff\xd8fake-jpeg"
REF = ("image/jpeg", base64.b64encode(b"\xff\xd8reference").decode())


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body, self.headers = status, body, {}

    def json(self):
        return self._body


def gem_ok():
    return Resp(200, {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/jpeg",
                                                                              "data": base64.b64encode(IMG).decode()}}]}}],
                      "usageMetadata": {"promptTokenCount": 300, "thoughtsTokenCount": 10}})


@pytest.fixture
def net(monkeypatch):
    state = {"queue": [], "calls": []}

    def post(url, json=None, headers=None, timeout=None):
        state["calls"].append({"url": url, "json": json})
        return state["queue"].pop(0)
    monkeypatch.setattr(bot.http_requests, "post", post)
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "g-test")
    monkeypatch.setattr(bot, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(bot, "FAL_KEY", "fal-test")
    return state


def photo(fid):
    return NS(file_id=fid)


def msg(photo_ids=(), reply=None):
    return NS(photo=[photo(f) for f in photo_ids], reply_to_message=reply, document=None, animation=None)


def reply_msg(photo_ids=(), doc=None, sticker=None, animation=None):
    return NS(photo=[photo(f) for f in photo_ids], document=doc, sticker=sticker, animation=animation)


def doc(fid, mime, size):
    return NS(file_id=fid, mime_type=mime, file_size=size)


# ---------- реестр ----------

def test_registry_ref_images_only_banana():
    P = bot.IMAGE_PROVIDERS
    assert all(P[k].get("ref_images") for k in ("banana3", "banana", "bananapro"))
    assert not any(P[k].get("ref_images") for k in ("sunburst", "flare", "flux2", "qwen"))
    assert bot.image_supports_refs("banana3") and not bot.image_supports_refs("flux2")
    assert not bot.image_supports_refs(None) and not bot.image_supports_refs("nope")


# ---------- pick_draw_refs ----------

def test_pick_own_photo_takes_largest():
    assert bot.pick_draw_refs(msg(["small", "big"])) == [("big", "image/jpeg")]


def test_pick_own_photo_beats_reply():
    m = msg(["own"], reply=reply_msg(["other"]))
    assert bot.pick_draw_refs(m) == [("own", "image/jpeg")]


def test_pick_album_capped_at_three():
    ids = [f"a{i}" for i in range(5)]
    assert bot.pick_draw_refs(msg(), album_file_ids=ids) == [(f"a{i}", "image/jpeg") for i in range(3)]


def test_pick_reply_to_human_photo_and_bot_photo():
    assert bot.pick_draw_refs(msg(reply=reply_msg(["p1", "p2"]))) == [("p2", "image/jpeg")]   # чужое/ботово фото — без разницы


def test_pick_reply_to_image_document_size_limit():
    ok = msg(reply=reply_msg(doc=doc("d1", "image/png", bot.DRAW_REF_DOC_MAX_BYTES)))
    big = msg(reply=reply_msg(doc=doc("d2", "image/png", bot.DRAW_REF_DOC_MAX_BYTES + 1)))
    unknown = msg(reply=reply_msg(doc=doc("d3", "image/png", None)))
    assert bot.pick_draw_refs(ok) == [("d1", "image/png")]
    assert bot.pick_draw_refs(big) == [] and bot.pick_draw_refs(unknown) == []


def test_pick_reply_document_wrong_mime_sticker_gif_none():
    assert bot.pick_draw_refs(msg(reply=reply_msg(doc=doc("t", "text/plain", 10)))) == []
    assert bot.pick_draw_refs(msg(reply=reply_msg(doc=doc("g", "image/gif", 10)))) == []
    assert bot.pick_draw_refs(msg(reply=reply_msg(sticker=NS(file_id="s")))) == []
    # GIF в Telegram зеркалится в document — с animation референсом не считается
    assert bot.pick_draw_refs(msg(reply=reply_msg(doc=doc("a", "image/png", 10), animation=NS(file_id="a")))) == []


def test_pick_no_reply_is_empty():
    assert bot.pick_draw_refs(msg()) == []


def test_pick_has_no_recent_source():
    # «вопрос следом» (recent) референс не даёт: у функции нет такого входа, а сообщение без фото и без реплая пусто
    import inspect
    assert "recent" not in inspect.signature(bot.pick_draw_refs).parameters
    assert bot.pick_draw_refs(msg()) == []


# ---------- лимит размера ----------

def test_trim_refs_b64_limit_keeps_one_of_two_big():
    big = "A" * 7_000_000
    assert bot.trim_draw_refs([("image/jpeg", big), ("image/jpeg", big)]) == [("image/jpeg", big)]


def test_trim_refs_count_and_first_always_kept():
    refs = [("image/jpeg", "x")] * 5
    assert len(bot.trim_draw_refs(refs)) == bot.DRAW_REF_MAX
    huge = [("image/jpeg", "A" * (bot.DRAW_REF_MAX_B64 + 1))]
    assert bot.trim_draw_refs(huge) == huge


# ---------- _try_gemini_image ----------

def test_gemini_with_refs_parts_order_and_prefix(net):
    net["queue"] = [gem_ok()]
    refs = [REF, ("image/png", "QUJD")]
    image, err, label, info = run(bot._try_gemini_image("make it night", provider_key="banana3", size="1K", refs=refs))
    assert image == IMG
    parts = net["calls"][0]["json"]["contents"][0]["parts"]
    assert parts[0] == {"inline_data": {"mime_type": "image/jpeg", "data": REF[1]}}
    assert parts[1] == {"inline_data": {"mime_type": "image/png", "data": "QUJD"}}
    assert parts[2] == {"text": bot.DRAW_REF_PREFIX + "make it night"} and len(parts) == 3
    assert "A picture of" not in parts[2]["text"]


def test_gemini_without_refs_payload_byte_identical(net):
    net["queue"] = [gem_ok(), gem_ok()]
    run(bot._try_gemini_image("a cat", provider_key="banana3", size="1K"))
    run(bot._try_gemini_image("a cat", provider_key="banana3", size="1K", refs=[]))
    p1, p2 = (c["json"] for c in net["calls"])
    assert p1 == p2
    assert p1["contents"] == [{"parts": [{"text": "A picture of a cat"}]}]


# ---------- generate_image_with_error ----------

def test_generate_refusal_retries_with_same_refs(monkeypatch):
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: "banana3")
    seen = []

    async def fake_try(prompt, *, provider_key, size, refs=None):
        seen.append((prompt, refs))
        if len(seen) == 1:
            return None, "__REFUSAL__", None, None
        return IMG, None, "Nano Banana 3", {"size": size, "ext": "jpg", "cost": 0.04, "prompt_tokens": 300, "thoughts": 0}

    async def fake_rewrite(p):
        return "softer " + p
    monkeypatch.setattr(bot, "_try_gemini_image", fake_try)
    monkeypatch.setattr(bot, "_rewrite_prompt", fake_rewrite)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: None)
    image, err, *_ = run(bot.generate_image_with_error("scary", 5, refs=[REF]))
    assert image == IMG and seen == [("scary", [REF]), ("softer scary", [REF])]


@pytest.mark.parametrize("key", ["sunburst", "flare", "flux2", "qwen"])
def test_generate_unsupported_provider_explicit_refuses_without_http(net, monkeypatch, key):
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: key)
    image, err, provider, meta = run(bot.generate_image_with_error("draw this", 5, refs=[REF], ref_explicit=True))
    assert image is None and err == bot.DRAW_REF_UNSUPPORTED_MSG.format(label=bot.IMAGE_PROVIDERS[key]["label"])
    assert net["calls"] == []


def test_generate_unsupported_provider_not_explicit_draws_text_only(net, monkeypatch):
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: "sunburst")
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: None)
    body = {"data": [{"b64_json": base64.b64encode(IMG).decode()}],
            "usage": {"input_tokens": 30, "input_tokens_details": {"image_tokens": 0, "text_tokens": 30}, "output_tokens": 1449}}
    net["queue"] = [Resp(200, body)]
    image, err, *_ = run(bot.generate_image_with_error("a cat", 5, refs=[REF]))
    assert image == IMG and len(net["calls"]) == 1
    assert "inline_data" not in str(net["calls"][0]["json"])


def test_generate_gemini_no_refs_keeps_old_call_shape(monkeypatch):
    # без refs в _try_gemini_image не уходит новый аргумент (старые подмены и вызовы не ломаются)
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: "banana3")

    async def fake_try(prompt, *, provider_key, size):
        return IMG, None, "Nano Banana 3", {"size": size, "ext": "jpg", "cost": 0.04, "prompt_tokens": 26, "thoughts": 0}
    monkeypatch.setattr(bot, "_try_gemini_image", fake_try)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: None)
    image, *_ = run(bot.generate_image_with_error("a cat", 5))
    assert image == IMG


# ---------- service_block ----------

def test_service_block_draw_ref_line_in_tail():
    t = bot.service_block(draw_ref=True)
    assert "К рисованию будет приложена картинка, на которую ответил пользователь" in t
    assert "[[DRAW: …]]" in t and "а не описывай её заново" in t
    assert "из сообщения пользователя" in bot.service_block(draw_ref="photo")
    both = bot.service_block(draw_intent=True, draw_ref=True)
    assert "Пользователь явно просит нарисовать" in both and "будет приложена" in both
    both = bot.service_block(image_reply=True, draw_ref=True)
    assert "ответил на картинку, которую отправила ты" in both and "будет приложена" in both


def test_service_block_draw_ref_absent_by_default_and_with_no_draw():
    assert "будет приложена" not in bot.service_block()
    assert "будет приложена" not in bot.service_block(no_draw=True, draw_ref=True)


# ---------- подпись ----------

def test_photo_caption_by_ref_mark_and_limit():
    assert bot._photo_caption("a cat", None, "Nano Banana 3", by_ref=True).endswith("Модель: Nano Banana 3 · по фото")
    assert "по фото" not in bot._photo_caption("a cat", None, "Nano Banana 3")
    long = bot._photo_caption("x" * 3000, "Автор", "Nano Banana 3", by_ref=True)
    assert bot._utf16_len(long) <= bot.TG_CAPTION_LIMIT and long.endswith("по фото")


# ---------- _draw_and_send ----------

class FakeMsg:
    def __init__(self):
        self.texts, self.sent = [], []

    async def reply_text(self, t, **k):
        self.texts.append(t)
        return NS(message_id=1)

    async def reply_photo(self, photo=None, caption=None, **k):
        self.sent.append(caption)
        return NS(message_id=2)


def make_update():
    m = FakeMsg()
    return NS(message=m, effective_message=m, effective_user=NS(id=7, first_name="A", username="a")), m


@pytest.fixture
def draw_env(monkeypatch):
    env = {"downloads": [], "gen": [], "group_rows": []}

    async def fake_download(context, file_id):
        env["downloads"].append(file_id)
        return b"\xff\xd8bytes-" + file_id.encode()

    async def fake_gen(prompt, chat_id, size=None, **kw):
        env["gen"].append((prompt, kw))
        return IMG, None, "Nano Banana 3", {"size": "1K", "ext": "jpg"}

    async def fake_aux(**kw):
        env["translate_system"] = kw["system"]
        return NS()
    monkeypatch.setattr(bot, "_download_telegram_file", fake_download)
    monkeypatch.setattr(bot, "generate_image_with_error", fake_gen)
    monkeypatch.setattr(bot, "aux_create", fake_aux)
    monkeypatch.setattr(bot, "response_text", lambda r: "Edit the image: night")
    monkeypatch.setattr(bot, "react", lambda *a, **k: True)
    monkeypatch.setattr(bot, "unreact", lambda *a, **k: None)
    monkeypatch.setattr(bot, "chat_tier", lambda c: "paid")
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: env.get("provider", "banana3"))

    async def fake_keep(*a, **k):
        return None
    monkeypatch.setattr(bot, "_keep_chat_action", fake_keep)
    monkeypatch.setattr(bot.db, "save_group_message", lambda *a, **k: env["group_rows"].append((a, k)))
    monkeypatch.setattr(bot, "context_bot_id", 99, raising=False)
    env["ctx"] = NS(bot=NS())
    return env


def test_draw_with_picks_downloads_lazily_translates_for_edit_and_marks_caption(draw_env):
    upd, m = make_update()
    ok = run(bot._draw_and_send(upd, draw_env["ctx"], 5, False, "в стиле аниме", author="A",
                                ref_picks=[("f1", "image/jpeg")]))
    assert ok and draw_env["downloads"] == ["f1"]
    assert draw_env["translate_system"] == bot.DRAW_REF_TRANSLATE_SYSTEM
    prompt, kw = draw_env["gen"][0]
    assert kw["refs"] == [("image/jpeg", base64.b64encode(b"\xff\xd8bytes-f1").decode())] and kw["ref_explicit"] is True
    assert m.sent[0].endswith("Модель: Nano Banana 3 · по фото")


def test_draw_without_refs_unchanged(draw_env):
    upd, m = make_update()
    assert run(bot._draw_and_send(upd, draw_env["ctx"], 5, False, "кот", en_prompt="a cat"))
    assert draw_env["gen"] == [("a cat", {})] and draw_env["downloads"] == []
    assert "по фото" not in m.sent[0]


def test_draw_download_failure_draws_without_refs(draw_env, monkeypatch):
    async def boom(context, file_id):
        raise RuntimeError("tg down")
    monkeypatch.setattr(bot, "_download_telegram_file", boom)
    upd, m = make_update()
    assert run(bot._draw_and_send(upd, draw_env["ctx"], 5, False, "кот", ref_picks=[("f1", "image/jpeg")]))
    assert draw_env["gen"][0][1] == {} and "по фото" not in m.sent[0]
    assert draw_env["translate_system"] != bot.DRAW_REF_TRANSLATE_SYSTEM
    assert not any("tg down" in t for t in m.texts)


def test_draw_unsupported_provider_explicit_refuses_no_download_no_spend(draw_env):
    draw_env["provider"] = "flux2"
    upd, m = make_update()
    ok = run(bot._draw_and_send(upd, draw_env["ctx"], -100, True, "кот", ref_picks=[("f1", "image/jpeg")]))
    assert not ok and draw_env["downloads"] == [] and draw_env["gen"] == []
    assert m.texts == [bot.DRAW_REF_UNSUPPORTED_MSG.format(label="FLUX.2 [dev]")]
    (args, kwargs), = draw_env["group_rows"]
    assert kwargs["is_bot"] is True and args[3] == m.texts[0]


def test_draw_unsupported_provider_spontaneous_draws_text_silently(draw_env):
    draw_env["provider"] = "sunburst"
    upd, m = make_update()
    ok = run(bot._draw_and_send(upd, draw_env["ctx"], 5, False, "cat", en_prompt="a cat", silent_limit=True,
                                ref_picks=[("f1", "image/jpeg")]))
    assert ok and draw_env["downloads"] == [] and draw_env["gen"] == [("a cat", {})]
    assert m.texts == [] and "по фото" not in m.sent[0]


def test_draw_free_refuses_before_download(draw_env, monkeypatch):
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")
    upd, m = make_update()
    ok = run(bot._draw_and_send(upd, draw_env["ctx"], 5, False, "кот", ref_picks=[("f1", "image/jpeg")]))
    assert not ok and m.texts == [bot.FREE_NO_IMAGES_MSG] and draw_env["downloads"] == [] and draw_env["gen"] == []


def test_draw_ready_refs_from_photo_branch_skip_download(draw_env):
    upd, m = make_update()
    ok = run(bot._draw_and_send(upd, draw_env["ctx"], 5, False, "x", en_prompt="edit it", refs=[REF], silent_limit=True))
    assert ok and draw_env["downloads"] == [] and draw_env["gen"][0][1]["refs"] == [REF]
    assert draw_env["gen"][0][1]["ref_explicit"] is False


# ---------- _finish_media_answer: refs доходят до _draw_and_send ----------

def test_finish_media_answer_passes_draw_refs(monkeypatch):
    calls = []

    async def fake_draw(update, context, chat_id, is_group, draw_prompt, **kw):
        calls.append(kw)
        return True
    msg = NS(reply_text=lambda *a, **k: asyncio.sleep(0, result=NS(message_id=1)))
    upd = NS(message=msg, effective_user=NS(first_name="A", username=None))
    monkeypatch.setattr(bot, "_draw_and_send", fake_draw)
    monkeypatch.setattr(bot.db, "save_group_message", lambda *a, **k: 1)
    monkeypatch.setattr(bot.db, "set_group_tg_id", lambda *a, **k: None)
    for request, silent in (('нарисуй "в стиле аниме"', False), ("что тут?", True)):
        calls.clear()
        run(bot._finish_media_answer(upd, None, chat_id=-100, user_id=7, is_group=True, answer="Ок\n[[DRAW: anime version of it]]",
                                     history_user_text="[Фото] x", request_text=request, draw_refs=[REF]))
        assert calls == [{"author": "A" if not silent else None, "silent_limit": silent, "size": None, "en_prompt": "anime version of it",
                          "refs": [REF]}]
    calls.clear()   # без draw_refs — refs=None, как раньше
    run(bot._finish_media_answer(upd, None, chat_id=-100, user_id=7, is_group=True, answer="[[DRAW: a cat]]",
                                 history_user_text="[Фото] x", request_text="что тут?"))
    assert calls[0]["refs"] is None


# ---------- reply_draw_ref_unsupported: отказ явной просьбе ДО вызова модели (ревью v3.7.0) ----------

def test_reply_draw_ref_unsupported(monkeypatch):
    sent, grp, priv = [], [], []

    async def reply_text(text, **k):
        sent.append(text)
        return NS(message_id=1)
    upd = NS(message=NS(reply_text=reply_text, message_id=42))
    monkeypatch.setattr(bot.db, "save_group_message", lambda *a, **k: grp.append(a[3]) or 1)
    monkeypatch.setattr(bot.db, "save_message", lambda uid, role, text, **k: priv.append((role, text)))
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda cid: "banana3")
    assert run(bot.reply_draw_ref_unsupported(upd, -100, True, 7)) is False and not sent
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda cid: "flux2")
    assert run(bot.reply_draw_ref_unsupported(upd, -100, True, 7)) is True
    assert sent[-1].startswith("FLUX.2 [dev] по фото") and grp == [sent[-1]] and priv == []
    assert run(bot.reply_draw_ref_unsupported(upd, 7, False, 7, "нарисуй это")) is True
    assert priv == [("user", "нарисуй это"), ("assistant", sent[-1])]
