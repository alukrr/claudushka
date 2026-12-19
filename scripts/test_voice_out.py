"""Голос на выход (v3.12.0, ТЗ docs/claude/tz-voice-reply.md): tts_text, маркер [[VOICE]], voice_decision, подпись, пометка истории, цены TTS,
цепочка Flash → Flash-Lite, ffmpeg, отправка и откат на текст, /say, настройка voice_reply. Без сети: Google и Telegram подменены.
(Файл НЕ test_voice_reply.py — такой уже есть: обращение голосовым реплаем на бота.)

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_voice_out.py -q
"""
import asyncio
import base64
import io
import math
import os
import shutil
import struct
import sys
import wave
from datetime import datetime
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

BOT_ID = 4242


def run(coro):
    return asyncio.run(coro)


def sine_wav(seconds=1.0, rate=24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(int(rate * seconds))))
    return buf.getvalue()


# ---------- tts_text ----------
@pytest.mark.parametrize("src,want", [
    ("**Привет**, _мир_!", "Привет, мир!"),
    ("Смотри [тут](https://example.com/a?b=1) и дальше", "Смотри тут и дальше"),
    ("Сайт https://example.com/path?x=1 и www.example.org ок", "Сайт и ок"),
    ("Класс 😀 вот 🎉👍 так ❤️", "Класс вот так"),
    ("# Заголовок\n> цитата\n- пункт\n`код`", "Заголовок цитата пункт код"),
    ("snake_case слово", "snake_case слово"),
    ("  много   \n\n пробелов  ", "много пробелов"),
    ("", ""),
    ("😀 https://x.y 🎉", ""),
])
def test_tts_text(src, want):
    assert bot.tts_text(src) == want


# ---------- маркер ----------
@pytest.mark.parametrize("src,text,wants", [
    ("[[VOICE]] Привет", "Привет", True),
    ("[VOICE] Привет", "Привет", True),
    ("Привет [[voice]] мир", "Привет мир", True),
    ("Привет\n\n[[ VOICE ]]", "Привет", True),
    ("Просто текст про голос", "Просто текст про голос", False),
    ("[[DRAW: cat]]", "[[DRAW: cat]]", False),
])
def test_extract_voice_marker(src, text, wants):
    assert bot._extract_voice_marker(src) == (text, wants)


def test_marker_stripped_silently_by_leak_filter():
    out, _ = bot.strip_leaked_service_note("Держи [[VOICE]] ответ")
    assert "VOICE" not in out and "Держи" in out


# ---------- voice_decision ----------
def dec(**kw):
    base = dict(tier="paid", mode="ask", marker=False, voice_input=False, tts="Привет", has_code=False, has_files=False, has_draw=False)
    base.update(kw)
    return bot.voice_decision(**base)


def test_decision_matrix():
    assert dec(marker=True) == (True, "ok")
    assert dec(marker=True, mode="mirror") == (True, "ok")
    assert dec(voice_input=True, mode="mirror") == (True, "ok")
    assert dec(voice_input=True, mode="ask")[0] is False          # голосовое на входе в ask — без маркера текстом
    assert dec()[0] is False and dec(mode="mirror")[0] is False   # нет повода
    assert dec(marker=True, tier="free") == (False, "free")
    assert dec(marker=True, mode="off") == (False, "off")
    assert dec(voice_input=True, mode="mirror", tier="free")[0] is False
    assert dec(marker=True, has_draw=True) == (False, "draw")
    assert dec(marker=True, has_files=True) == (False, "files")
    assert dec(marker=True, has_code=True) == (False, "code")
    assert dec(marker=True, tts="") == (False, "length")
    assert dec(marker=True, tts="а" * bot.VOICE_MAX_CHARS)[0] is True
    assert dec(marker=True, tts="а" * (bot.VOICE_MAX_CHARS + 1)) == (False, "length")


# ---------- подпись ----------
def test_caption_escapes_and_wraps():
    cap, src = bot.voice_caption("a < b & c > d")
    assert cap == "<blockquote expandable>a &lt; b &amp; c &gt; d</blockquote>" and src is False


def test_caption_truncated_to_limit_without_broken_entity():
    cap, _ = bot.voice_caption("&" * 2000)
    assert len(cap) <= bot.VOICE_CAPTION_MAX and "…</blockquote>" in cap
    body = cap[len("<blockquote expandable>"):-len("</blockquote>")]
    assert body.replace("&amp;", "").replace("…", "") == ""     # только целые сущности


def test_caption_sources_inside_if_fit_else_separate():
    s = '🔗 <a href="https://x.y">x.y</a>'
    cap, inside = bot.voice_caption("коротко", s)
    assert inside and cap.endswith(s) and len(cap) <= 1024
    cap2, inside2 = bot.voice_caption("а" * 2000, s)
    assert not inside2 and s not in cap2 and len(cap2) <= 1024


def test_sources_line_html():
    assert bot.sources_line_html([]) == ""
    out = bot.sources_line_html(["https://www.bfm.ru/a?b=1&c=2", "https://bfm.ru/z"])
    assert out.count("<a ") == 1 and "bfm.ru</a>" in out and "&amp;" in out


# ---------- пометка истории ----------
def test_history_note_and_strip():
    t = bot.with_history_note("Ответ", bot.VOICE_HISTORY_NOTE)
    assert t == "Ответ\n(ответила голосом)"
    both = bot.with_history_note("Ответ", "\n".join([bot.VOICE_HISTORY_NOTE, "(по поиску: bfm.ru)"]))
    assert bot.strip_leaked_service_note(t)[0] == "Ответ"
    assert bot.strip_leaked_service_note(both)[0] == "Ответ"
    assert bot.strip_leaked_service_note("(ответила голосом) Привет")[0] == "Привет"
    assert "ответила голосом" in bot._core_rules() and "[[VOICE]]" in bot._core_rules()


# ---------- цены ----------
def test_tts_prices_steps():
    for model, (before, after) in {"gemini-3.8-flash-tts": ((0.5, 9.0), (1.0, 18.0)),
                                   "gemini-3.8-flash-lite-tts": ((0.5, 6.0), (1.0, 12.0))}.items():
        meta = bot.TTS_PRICES[model]
        assert bot.effective_price(meta, datetime(2026, 12, 31, 12)) == before
        assert bot.effective_price(meta, datetime(2027, 1, 1, 12)) == after
        assert bot.price_meta(model)["label"].endswith("TTS")       # подпись в /cost
    assert bot._tts_cost("gemini-3.8-flash-tts", 100, 500, datetime(2026, 12, 20)) == pytest.approx((100 * 0.5 + 500 * 9) / 1e6)


# ---------- вызов Google ----------
class FakeResp:
    def __init__(self, code, body=None):
        self.status_code, self._body = code, body

    def json(self):
        return self._body


def ok_body(tokens=500, mime="audio/wav", data=None):
    return {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": mime, "data": base64.b64encode(data or sine_wav(0.2)).decode()}}]}}],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": tokens}}


@pytest.fixture()
def google(monkeypatch):
    calls, usage = [], []
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "secret-key")
    monkeypatch.setattr(bot, "GEMINI_RETRY_DELAY", 0)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: usage.append(a))
    state = {"script": []}

    def post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers))
        return state["script"].pop(0)
    monkeypatch.setattr(bot.http_requests, "post", post)
    return SimpleNamespace(calls=calls, usage=usage, script=state["script"])


def test_tts_payload_style_only_in_metadata(google):
    google.script.append(FakeResp(200, ok_body()))
    audio, mime, meta, model = run(bot._tts_gemini("Привет", "тепло"))
    url, payload, headers = google.calls[0]
    assert model == bot.TTS_MODEL and url.endswith(f"/models/{bot.TTS_MODEL}:generateContent") and headers == {"x-goog-api-key": "secret-key"}
    part = payload["contents"][0]["parts"][0]
    assert part["text"] == "Привет" and part["speech_metadata"] == {"style": "тепло"}
    assert payload["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert payload["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Aoede"
    assert mime == "audio/wav" and audio[:4] == b"RIFF"
    assert google.usage and google.usage[0][:3] == ("llm", bot.TTS_MODEL, "tts")


def test_tts_no_style_no_metadata(google):
    google.script.append(FakeResp(200, ok_body()))
    run(bot._tts_gemini("Привет", ""))
    assert "speech_metadata" not in google.calls[0][1]["contents"][0]["parts"][0]


def test_tts_falls_back_to_lite_after_retry(google):
    google.script += [FakeResp(503), FakeResp(500), FakeResp(200, ok_body())]
    got = run(bot._tts_gemini("Привет"))
    assert got[3] == bot.TTS_FALLBACK_MODEL
    assert [c[0].split("/models/")[1].split(":")[0] for c in google.calls] == [bot.TTS_MODEL, bot.TTS_MODEL, bot.TTS_FALLBACK_MODEL]


def test_tts_both_fail_returns_none_and_no_key(google, monkeypatch):
    google.script += [FakeResp(400), FakeResp(403)]
    assert run(bot._tts_gemini("Привет")) is None
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    assert run(bot._tts_gemini("Привет")) is None


def test_tts_200_without_audio_is_billed_and_falls_through(google):
    google.script += [FakeResp(200, {"candidates": [{"content": {"parts": [{"text": "нет"}]}}], "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 0}}),
                      FakeResp(200, ok_body())]
    assert run(bot._tts_gemini("Привет"))[3] == bot.TTS_FALLBACK_MODEL
    assert [u[1] for u in google.usage] == [bot.TTS_MODEL, bot.TTS_FALLBACK_MODEL]


def test_usage_cost_uses_effective_price(google, monkeypatch):
    google.script.append(FakeResp(200, ok_body(tokens=1000)))
    run(bot._tts_gemini("Привет"))
    _kind, model, label, cost, inp, out = google.usage[0][:6]
    assert (label, inp, out) == ("tts", 12, 1000)
    assert cost == pytest.approx(bot._tts_cost(model, 12, 1000))


# ---------- ffmpeg ----------
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="нет ffmpeg")
def test_to_ogg_opus_wav_and_pcm():
    wav = sine_wav(1.5)
    ogg, dur = bot._to_ogg_opus(wav, "audio/wav")
    assert ogg[:4] == b"OggS" and len(ogg) > 500 and dur == pytest.approx(1.5, abs=0.01)
    pcm = wav[44:]
    ogg2, dur2 = bot._to_ogg_opus(pcm, "audio/L16;codec=pcm;rate=24000")
    assert ogg2[:4] == b"OggS" and dur2 == pytest.approx(1.5, abs=0.01)


def test_to_ogg_opus_without_ffmpeg_warns_once(monkeypatch, caplog):
    import subprocess

    def boom(*a, **k):
        raise FileNotFoundError("ffmpeg")
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(bot, "_ffmpeg_missing_warned", False)
    with caplog.at_level("WARNING"):
        assert bot._to_ogg_opus(b"x", "audio/wav") is None
        assert bot._to_ogg_opus(b"x", "audio/wav") is None
    assert sum("ffmpeg не найден" in r.message for r in caplog.records) == 1


# ---------- отправка и откат ----------
class FakeMessage:
    def __init__(self, fail=None, reply=None):
        self.voices, self.texts, self.fail = [], [], fail
        self.reply_to_message, self.message_id = reply, 9

    async def reply_voice(self, **kw):
        if self.fail:
            raise self.fail
        self.voices.append(kw)
        return SimpleNamespace(message_id=77)

    async def reply_text(self, text, **kw):
        self.texts.append(text)
        return SimpleNamespace(message_id=78)


class FakeBot:
    def __init__(self):
        self.actions = []

    async def send_chat_action(self, chat_id, action):
        self.actions.append(action)


def make_ctx():
    return SimpleNamespace(bot=FakeBot(), args=[])


def patch_voice(monkeypatch, result=(b"OGG", 2.4)):
    async def fake(text, style=""):
        fake.args = (text, style)
        return result
    monkeypatch.setattr(bot, "_make_voice", fake)
    monkeypatch.setattr(bot, "persona_voice_style", lambda cid: "тепло")
    return fake


def test_send_voice_ok_caption_duration_and_action(monkeypatch):
    fake = patch_voice(monkeypatch)
    msg, ctx = FakeMessage(), make_ctx()
    out = run(bot._send_voice_reply(SimpleNamespace(message=msg), ctx, -100, "**Привет** <b>", ["https://bfm.ru/a"]))
    assert out.message_id == 77 and fake.args == ("Привет <b", "тепло")
    kw = msg.voices[0]
    assert kw["parse_mode"] == "HTML" and kw["duration"] == 2 and kw["caption"].startswith("<blockquote expandable>")
    assert "&lt;b&gt;" in kw["caption"] and "bfm.ru" in kw["caption"] and not msg.texts
    assert ctx.bot.actions == ["record_voice"]


def test_send_voice_sources_separate_when_not_fit(monkeypatch):
    patch_voice(monkeypatch)
    msg = FakeMessage()
    run(bot._send_voice_reply(SimpleNamespace(message=msg), make_ctx(), -100, "а" * 600 + " б" * 300, ["https://bfm.ru/a"]))
    assert msg.voices and msg.texts and "bfm.ru" in msg.texts[0] and "bfm.ru" not in msg.voices[0]["caption"]


def test_send_voice_falls_back_none_on_every_failure(monkeypatch):
    from telegram.error import BadRequest
    patch_voice(monkeypatch, result=None)       # TTS/ffmpeg не дали аудио
    assert run(bot._send_voice_reply(SimpleNamespace(message=FakeMessage()), make_ctx(), -100, "Привет")) is None
    patch_voice(monkeypatch)
    msg = FakeMessage(fail=BadRequest("VOICE_MESSAGES_FORBIDDEN"))
    assert run(bot._send_voice_reply(SimpleNamespace(message=msg), make_ctx(), -100, "Привет")) is None
    assert run(bot._send_voice_reply(SimpleNamespace(message=FakeMessage()), make_ctx(), -100, "😀")) is None   # нечего озвучивать


# ---------- /say ----------
def say(monkeypatch, *, reply, tier="paid", mode="ask", voice=(b"OGG", 1.0)):
    patch_voice(monkeypatch, result=voice)
    monkeypatch.setattr(bot, "context_bot_id", BOT_ID)
    monkeypatch.setattr(bot, "chat_tier", lambda cid: tier)
    monkeypatch.setattr(bot.db, "get_chat_voice_mode", lambda cid: mode)
    msg = FakeMessage(reply=reply)
    run(bot.cmd_say(SimpleNamespace(effective_message=msg, effective_chat=SimpleNamespace(id=-100)), make_ctx()))
    return msg


def bot_reply(text="Привет, мир"):
    return SimpleNamespace(from_user=SimpleNamespace(id=BOT_ID), text=text, caption=None, message_id=5)


def test_say_voices_bot_reply_only(monkeypatch):
    m = say(monkeypatch, reply=bot_reply("Привет\n🔗 bfm.ru"))
    assert m.voices and not m.texts
    assert say(monkeypatch, reply=SimpleNamespace(from_user=SimpleNamespace(id=1), text="чужое", caption=None, message_id=5)).texts == [bot.VOICE_SAY_USAGE]
    assert say(monkeypatch, reply=None).texts == [bot.VOICE_SAY_USAGE]


def test_say_refusals(monkeypatch):
    assert say(monkeypatch, reply=bot_reply(), tier="free").texts == [bot.VOICE_FREE_MSG]
    assert say(monkeypatch, reply=bot_reply(), mode="off").texts == [bot.VOICE_OFF_MSG]
    m = say(monkeypatch, reply=bot_reply("а" * (bot.VOICE_MAX_CHARS + 1)))
    assert m.texts == [bot.VOICE_TOO_LONG_MSG] and not m.voices
    assert say(monkeypatch, reply=bot_reply(), voice=None).texts == [bot.VOICE_FAILED_MSG]


# ---------- service_block, персоны ----------
def test_service_block_no_voice_only_in_tail():
    assert "[[VOICE]]" not in bot.service_block()
    assert "бесплатный режим: голосом ты не отвечаешь" in bot.service_block(no_voice=True)
    assert bot.VOICE_ASK_RE.search("скажи голосом пожалуйста") and bot.VOICE_ASK_RE.search("Озвучь это") and bot.VOICE_ASK_RE.search("запиши голосовое")
    assert not bot.VOICE_ASK_RE.search("какой у тебя голос на входе в метро? нет, просто привет")


def test_cost_label_name():
    assert bot.USAGE_LABEL_NAMES["tts"] == "Голос (ответ)"
    assert bot._usage_model_label("llm", bot.TTS_MODEL) == "Gemini 3.8 Flash TTS"


def test_persona_voice_styles():
    for key, meta in bot.PERSONAS.items():
        assert 0 < len(meta["voice_style"]) <= 150, key


# ---------- настройка ----------
@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    return tmp_path


def cc(value=None, *, bot_admin=False, chat_admin=False, target=-100, tier="paid"):
    return bot.can_change("voice_reply", actor_id=1, is_bot_admin=bot_admin, is_chat_admin=chat_admin, target_chat_id=target,
                          in_target_chat=True, tier=tier, value=value)


def test_voice_setting_rights_and_storage(env):
    assert db.get_chat_voice_mode(-100) == "ask"          # нет строки — ask
    assert cc("mirror")[0] is False                       # не админ в группе
    assert cc("mirror", chat_admin=True)[0] is True
    assert cc("mirror", target=555)[0] is True            # личка — сам
    ok, why = cc("mirror", tier="free", chat_admin=True)
    assert ok is False and why == bot.VOICE_FREE_MSG
    assert cc("mirror", tier="free", bot_admin=True)[0] is False   # free_policy=deny — и админу бота
    assert cc("loud", chat_admin=True)[0] is False        # неверное значение
    assert cc(None)[0] is True                            # посмотреть можно всем
    assert run(bot.apply_setting("voice_reply", -100, "mirror")) == (True, "")
    assert db.get_chat_voice_mode(-100) == "mirror"
    assert run(bot.apply_setting("voice_reply", -100, "loud"))[0] is False
    assert db.get_chat_voice_mode(-100) == "mirror"


def test_menu_section_present():
    assert any(sec[0] == "voice" and sec[3] == ("voice_reply",) for sec in bot.SETTINGS_MENU)
    assert bot.MENU_KEY_CODES["voice_reply"] == "v"
