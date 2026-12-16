"""Поиск в ветке фото (инцидент 2026-12-16, «Москвичи»: с v3.5.0 реплай на чужое фото и вопрос следом за своим фото уходят в ветку
фото, где поиска не было). Без сети."""
import asyncio
import inspect
import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

SRC = [("bfm.ru", "https://bfm.ru/a"), ("rg.ru", "https://rg.ru/b")]


class _Msg:
    def __init__(self):
        self.sent = []

    async def reply_text(self, text, **kw):
        self.sent.append((text, kw))
        return SimpleNamespace(message_id=77)


def _run_finish(monkeypatch, *, answer, history_note, sources):
    saved = []
    monkeypatch.setattr(bot.db, "save_group_message", lambda *a, **k: saved.append(a[3]) or 1)
    monkeypatch.setattr(bot.db, "set_group_tg_id", lambda *a, **k: None)
    monkeypatch.setattr(bot, "context_bot_id", 1, raising=False)
    msg = _Msg()
    update = SimpleNamespace(message=msg, effective_user=SimpleNamespace(first_name="Р", username="r"))
    asyncio.run(bot._finish_media_answer(update, SimpleNamespace(), chat_id=-100, user_id=5, is_group=True, answer=answer,
                                         history_user_text="[Фото] вопрос", request_text="вопрос",
                                         history_note=history_note, sources=sources))
    return saved, msg.sent


def test_note_photo_only_without_search():
    assert bot.photo_history_note("", []) == "(смотрела на фото)"


def test_note_photo_and_search():
    assert bot.photo_history_note("результаты", SRC) == "(смотрела на фото)\n(по поиску: bfm.ru, rg.ru)"


def test_finish_sends_sources_line_and_history_has_both_notes(monkeypatch):
    saved, sent = _run_finish(monkeypatch, answer="Москва отдаёт около 60%.",
                              history_note=bot.photo_history_note("результаты", SRC), sources=SRC)
    assert saved == ["Москва отдаёт около 60%.\n(смотрела на фото)\n(по поиску: bfm.ru, rg.ru)"]
    assert len(sent) == 1
    text, kw = sent[0]
    assert text.startswith("Москва отдаёт около 60%.\n\n🔗 ") and "bfm.ru" in text and "по поиску" not in text
    assert kw["link_preview_options"].is_disabled


def test_finish_without_sources_unchanged(monkeypatch):
    saved, sent = _run_finish(monkeypatch, answer="Кот.", history_note=bot.photo_history_note(), sources=None)
    assert saved == ["Кот.\n(смотрела на фото)"]
    assert sent == [("Кот.", {"parse_mode": "Markdown"})]


def test_both_notes_leaked_are_stripped():
    text, cut = bot.strip_leaked_service_note("Ответ.\n(смотрела на фото)\n(по поиску: bfm.ru)")
    assert text == "Ответ." and cut


def test_photo_branch_calls_search_with_user_text_only():
    src = inspect.getsource(bot.handle_message)
    branch = src[src.index("# --- Handle photo/image ---"):src.index("# Check for draw request")]
    assert "search_with_provider(" in branch
    assert "request_q != default_q" in branch          # фото без текста — без поиска
    assert "search_query=ph_sq, search_results=ph_sr" in branch
    assert "sources=ph_sources" in branch
