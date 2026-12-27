"""Ветки фото, альбома и файла получают историю чата и сообщение, на которое ответили (инцидент 2026-12-27, XDNet: бот отрицал
собственную реплику про Москву, потому что запрос с картинкой уходил без истории). Без сети."""
import asyncio
import inspect
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

GROUP, UID = -1001, 7
MOSCOW = "Плюсовая, говоришь? А я вот по Москве смотрела: в декабре днём около -1…-4."
ASK = "А причем тут Москва, бабуля, речь про Гамбург"
IMG = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "i1"}}]


def _rows(*items):
    return [{"id": i, "sender": "Клодушка" if b else "Яdmin", "user_id": None if b else UID, "text": t, "is_bot": b,
             "ts": time.time(), "tg_id": i} for i, (b, t) in enumerate(items, 1)]


@pytest.fixture
def env(monkeypatch):
    st = {"rows": _rows((False, "Да какая зима"), (True, MOSCOW), (False, f"[Фото: прогноз] {ASK}")), "calls": [], "search": [],
          "errors": [], "finish": [], "answer": "Ответ."}
    bot._HISTORY_ANCHORS.clear()

    async def call(context, chat_id, **kw):
        st["calls"].append(kw)
        if st["errors"]:
            raise st["errors"].pop(0)
        return SimpleNamespace()

    async def search(*a, **k):
        st["search"].append(a)
        return "", "", []

    async def finish(update, context, **kw):
        st["finish"].append(kw)

    async def typing(*a, **k):
        return None

    for name, val in {
        "call_claude": call, "search_with_provider": search, "_finish_media_answer": finish, "_typing": typing,
        "search_provider_for": lambda *a: "tavily", "get_chat_model": lambda c: "m", "dialog_params": lambda m: {},
        "out_tokens": lambda m, n: n, "build_system": lambda *a, **k: "sys", "system_chars": lambda s: 3,
        "_speaker_card": lambda *a, **k: "", "chat_tier": lambda c: "free", "get_chat_image_provider": lambda c: None,
        "self_models_note": lambda *a, **k: "", "_count_reply": lambda *a: None, "response_text": lambda r: st["answer"],
        "_safety_strike": lambda *a: None,
    }.items():
        monkeypatch.setattr(bot, name, val)
    monkeypatch.setattr(bot.db, "get_group_transcript", lambda chat, limit, **k: st["rows"][-limit:])
    monkeypatch.setattr(bot.db, "get_reactions_for", lambda *a: {})
    monkeypatch.setattr(bot.db, "get_profile", lambda *a: {})
    return st


def _upd(chat_id=GROUP):
    return SimpleNamespace(message=SimpleNamespace(message_id=3, reply_text=None), effective_user=SimpleNamespace(id=UID, first_name="Яdmin"),
                           effective_chat=SimpleNamespace(id=chat_id, type="supergroup" if chat_id < 0 else "private"))


def _photo(chat_id=GROUP, **kw):
    asyncio.run(bot._answer_photos(_upd(chat_id), SimpleNamespace(bot=None), images_b64=["i1"], user_text=ASK, fp="", **kw))


def _text(messages):
    return bot._messages_plain_text(messages)


def _bad_request(text):
    resp = httpx.Response(400, request=httpx.Request("POST", "http://t/"), json={"error": {"message": text}})
    return bot.anthropic.BadRequestError(text, response=resp, body={"error": {"message": text}})


def test_incident_photo_reply_sees_own_message_and_quote(env):
    quote = bot._bot_reply_quote(MOSCOW)
    _photo(reply_context=quote)
    msgs = env["calls"][0]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert MOSCOW in _text([msgs[1]])                                    # собственная реплика — в истории
    last = msgs[-1]["content"]
    assert [b["type"] for b in last] == ["text", "text", "image", "text"]   # служебный блок, реплики, картинка, вопрос
    assert last[0]["text"].startswith(bot.SERVICE_MARK)
    assert ASK in last[-1]["text"] and last[-1]["text"].endswith(f"[в ответ на сообщение: «{quote}»]")
    assert env["search"][0][5] == quote                                  # решение «искать?» тоже видит цитату


def test_history_prefix_is_the_same_as_in_text_dialog(env):
    """Префикс байт в байт как у текстовой ветки — общий кэш."""
    _photo()
    text = bot.mark_cache_tail(bot.with_service_block(bot.build_group_messages(GROUP), "x"))
    assert env["calls"][0]["messages"][:-1] == text[:-1]
    assert "cache_control" in env["calls"][0]["messages"][1]["content"][-1]


def test_group_last_row_is_bot_adds_user_turn(env):
    env["rows"] = _rows((False, "[Фото]"), (True, "Ответ другому"))
    _photo()
    msgs = env["calls"][0]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert [b["type"] for b in msgs[-1]["content"]] == ["text", "text", "image", "text"]   # служебный, заглушка «(…)», картинка, вопрос


def test_private_photo_has_thread(env, monkeypatch):
    monkeypatch.setattr(bot, "private_history", lambda u: [{"role": "user", "content": "привет"}, {"role": "assistant", "content": MOSCOW}])
    _photo(UID)
    msgs = env["calls"][0]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[-1]["content"][-1]["text"] == ASK                        # в личке вопрос без групповой пометки


@pytest.mark.parametrize("text", ["blocked by provider safety policy", "prompt is too long: 250000 tokens"])
def test_retry_without_history(env, text):
    env["errors"] = [_bad_request(text)]
    _photo(reply_context="цитата")
    assert len(env["calls"]) == 2 and len(env["finish"]) == 1
    retry = env["calls"][1]["messages"]
    assert len(retry) == 1 and MOSCOW not in _text(retry)
    assert [b["type"] for b in retry[0]["content"]] == ["text", "image", "text"] and "цитата" in _text(retry)


def test_other_bad_request_is_not_retried(env, monkeypatch):
    errs = []

    async def reply_api_error(*a, **k):
        errs.append(a)
    monkeypatch.setattr(bot.api_errors, "reply_api_error", reply_api_error)
    env["errors"] = [_bad_request("invalid image")]
    _photo()
    assert len(env["calls"]) == 1 and len(errs) == 1 and env["finish"] == []


def test_namesake_suffix_not_in_answer(env):
    env["rows"] = _rows((False, "а"), (True, "б"), (False, "[Фото]"))
    env["rows"][0].update(user_id=1234567)
    env["answer"] = "Яdmin#4567, это Гамбург."
    _photo()
    assert env["finish"][0]["answer"] == "Яdmin, это Гамбург."


def test_album_anchor_carries_reply_context():
    key = (GROUP, "mg", "t")
    bot._photo_albums[key] = {"items": [], "anchor": None, "context": None, "fp": "", "gating": True}
    try:
        assert bot._photo_album_set_anchor(key, _upd(), None, "", "цитата")
        assert bot._photo_albums[key]["reply_context"] == "цитата"
    finally:
        bot._photo_albums.pop(key, None)
    assert 'reply_context=st.get("reply_context", "")' in inspect.getsource(bot._photo_album_run)


def test_handler_passes_context_to_all_media_branches():
    src = inspect.getsource(bot.handle_message)
    assert "_photo_album_set_anchor(_pa_key, update, context, _fp, reply_context)" in src
    assert 'reply_context=reply_context if photo_src_kind == "own" else ""' in src
    doc = src[src.index("# --- Handle document/file ---"):src.index("# --- Handle photo/image ---")]
    assert "media_dialog_messages(" in doc and "media_question(_fp + question, reply_context" in doc and "_media_dialog_call(" in doc


def test_document_history_and_content_at_the_end(env):
    msgs = bot.media_dialog_messages([{"type": "text", "text": "ФАЙЛ"}], user_id=UID, chat_id=GROUP, is_group=True)
    assert MOSCOW in _text(msgs) and msgs[-1]["content"][-1]["text"] == "ФАЙЛ"
