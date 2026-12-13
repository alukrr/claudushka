"""Юнит-тесты цитаты реплики бота в reply_context (fix/reply-to-bot, docs/claude/group-chat.md).

Без сети. Запуск из корня репозитория:
    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_reply_to_bot.py -q
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir


def test_short_quote_kept_whole():
    q = bot._bot_reply_quote("Москва — столица России.")
    assert q == "(это твоё собственное сообщение) Москва — столица России."


def test_long_quote_capped_by_size():
    q = bot._bot_reply_quote("а" * 5000)
    body = q.removeprefix("(это твоё собственное сообщение) ")
    assert len(body) == bot.BOT_REPLY_QUOTE_CHARS + 1   # + «…»
    assert body.endswith("…")


def test_whitespace_collapsed():
    assert bot._bot_reply_quote("раз\n\n  два\tтри").endswith(" раз два три")


def test_no_draw_wording():
    # инцидент 2026-09-08: пометки не должны начинаться с «нарисовала» и т.п. — модель копирует формат
    assert "нарисова" not in bot._bot_reply_quote("текст")


def test_service_block_carries_quote():
    sb = bot.service_block(reply_context=bot._bot_reply_quote("вчерашний ответ"))
    assert "твоё собственное сообщение" in sb and "вчерашний ответ" in sb


# --- Реплай с цитатой (message.quote): отвечают на выделенный фрагмент длинного сообщения ---

class _Q:
    def __init__(self, text):
        self.text = text


class _M:
    def __init__(self, quote=None):
        self.quote = quote


def test_fragment_absent_without_quote():
    assert bot._reply_quote_fragment(_M()) == ""
    assert bot._reply_quote_fragment(_M(_Q(None))) == ""
    assert bot._reply_quote_fragment(object()) == ""


def test_fragment_whitespace_and_cap():
    assert bot._reply_quote_fragment(_M(_Q("раз\n  два"))) == "раз два"
    frag = bot._reply_quote_fragment(_M(_Q("б" * 5000)))
    assert len(frag) == bot.REPLY_QUOTE_FRAGMENT_CHARS + 1 and frag.endswith("…")


def test_quoted_context_from_middle_of_long_bot_message():
    long_text = "Вступление. " + "пункт " * 400 + "ГЛАВНЫЙ ТЕЗИС про налоги. " + "хвост " * 100
    ctx = bot._quoted_reply_context(long_text, "ГЛАВНЫЙ ТЕЗИС про налоги.", own=True)
    assert "твоё собственное сообщение" in ctx and "ГЛАВНЫЙ ТЕЗИС про налоги." in ctx
    assert "сообщение начинается так: Вступление." in ctx
    assert len(ctx) < 400   # ограничено по размеру, а не весь текст


def test_quoted_context_from_start_has_no_head():
    ctx = bot._quoted_reply_context("Москва — столица. Дальше длинный текст.", "Москва — столица.", own=False)
    assert "начинается так" not in ctx and "твоё собственное" not in ctx
    assert "ответ именно на этот фрагмент" in ctx and "Москва — столица." in ctx


def test_quoted_context_no_draw_wording():
    assert "нарисова" not in bot._quoted_reply_context("текст текст", "текст", own=True)


def test_service_block_carries_fragment():
    ctx = bot._quoted_reply_context("начало. важная мысль. конец", "важная мысль.", own=True)
    assert "важная мысль." in bot.service_block(reply_context=ctx)
