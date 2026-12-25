"""Бот называет свою модель текста и рисования верно (жалобы 2026-12-25: «я Claude» на Gemini). Без сети."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

ARGON, NEON, HAIKU = (bot.MODELS[k]["id"] for k in ("argon_g", "neon_g", "haiku"))


def _chat(monkeypatch, tier="paid", model=ARGON, provider="banana3"):
    monkeypatch.setattr(bot, "chat_tier", lambda c: tier)
    monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d: model)
    monkeypatch.setattr(bot.db, "get_chat_image_provider_db", lambda c: provider)


def test_public_names():
    assert bot.model_public_name(ARGON) == "Gemini 4 Argon от Google"
    assert bot.model_public_name(HAIKU) == "Claude Haiku 5.5 от Anthropic"
    names = [bot.model_public_name(m["id"]) for m in bot.MODELS.values()]
    assert len(set(names)) == len(names)
    assert all(("Claude" in n) == (m["provider"] == "anthropic") for n, m in zip(names, bot.MODELS.values()))


@pytest.mark.parametrize("key", list(bot.IMAGE_PROVIDERS))
def test_note_paid(monkeypatch, key):
    _chat(monkeypatch, provider=key)
    note = bot.self_models_note(-1)
    assert "Gemini 4 Argon от Google" in note and "Claude" not in note
    assert f"Картинки сейчас рисует: {bot.IMAGE_PROVIDERS[key]['label']}" in note
    assert note in bot.service_block(self_note=note)
    assert "рисует" not in bot.self_models_note(-1, images=False)


def test_note_free(monkeypatch):
    _chat(monkeypatch, tier="free")
    assert bot.self_models_note(-1) == "Модель текста сейчас: Claude Haiku 5.5 от Anthropic."


def test_system_is_static_and_does_not_claim_claude():
    for persona in bot.PERSONAS:
        for group in (False, True):
            t = bot._persona_text(persona, group)
            assert "сердце — Claude" not in t and "НЕ обязана знать" not in t
            assert "Модель текста сейчас" in t and "Картинки сейчас рисует" in t   # правило ссылается на строки хвоста
            assert "Модель текста сейчас: " not in t                               # самой модели в system нет — кэш префикса


def _kwargs(user_text="привет"):
    block = bot.service_block(self_note=bot.self_model_line(ARGON))
    msgs = bot.with_service_block([{"role": "user", "content": bot.self_model_line(ARGON)}, {"role": "assistant", "content": "ок"},
                                   {"role": "user", "content": user_text}], block)
    return {"model": ARGON, "max_tokens": 5000, "messages": msgs}


def test_fallback_swaps_only_service_line():
    kw = _kwargs(user_text=bot.self_model_line(ARGON))
    out = bot.kwargs_for_model(kw, NEON)
    last = out["messages"][-1]["content"]
    assert bot.self_model_line(NEON) in last[0]["text"] and bot.self_model_line(ARGON) not in last[0]["text"]
    assert last[1]["text"] == bot.self_model_line(ARGON)            # слова пользователя не тронуты
    assert out["messages"][0]["content"] == bot.self_model_line(ARGON)
    assert bot.self_model_line(ARGON) in kw["messages"][-1]["content"][0]["text"]   # исходный словарь не меняется
    same = bot.kwargs_for_model(kw, ARGON)
    assert bot.self_model_line(ARGON) in same["messages"][-1]["content"][0]["text"]


def test_fallback_without_note_is_untouched():
    msgs = [{"role": "user", "content": "привет"}]
    assert bot._swap_self_model(msgs, ARGON, NEON) is msgs
    assert bot._swap_self_model([], ARGON, NEON) == []


def test_chain_end_to_end(monkeypatch):
    """Argon упал → Neon упал → Haiku отвечает: в запрос каждого звена ушло ЕГО имя."""
    seen = []

    async def retry(fn, **k):
        kw = fn()
        seen.append((kw["model"], kw["messages"][-1]["content"][0]["text"]))
        if kw["model"] != HAIKU:
            raise bot._google_status_error(503, "down", "http://x")
        return type("R", (), {"stop_reason": "end_turn"})()

    monkeypatch.setattr(bot.api_errors, "call_with_retry", retry)
    monkeypatch.setattr(bot, "lane_ready", lambda m: True)
    monkeypatch.setattr(bot, "_enter_fallback", lambda *a, **k: None)
    bot._fallback_until.clear()
    _, used = asyncio.run(bot._call_with_fallback(_kwargs(), lambda kw: (lambda: kw), label="диалог", keepalive=None))
    assert used == HAIKU and [m for m, _ in seen] == [ARGON, NEON, HAIKU]
    for m, text in seen:
        assert text.count("Модель текста сейчас") == 1 and bot.self_model_line(m) in text


@pytest.mark.parametrize("answer", ["Сейчас я пишу на Gemini 4 Argon от Google, а рисую через Nano Banana Pro.",
                                    "Моя модель текста сейчас — Claude Haiku 5.5 от Anthropic."])
def test_honest_answer_is_not_filtered(answer):
    assert not bot.looks_like_meta_refusal(answer) and not bot.looks_like_leaked_reasoning(answer)
    assert bot.strip_leaked_service_note(answer)[0] == answer
