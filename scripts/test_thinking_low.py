"""`thinking` с бюджетом 1024 только моделям Gemini пула (issue #34, ТЗ docs/claude/tz-thinking-low.md; замер #33).

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_thinking_low.py -q
"""
import asyncio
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
import api_errors  # noqa: E402
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

CARBON, NEON, LUNA = (bot.MODELS[k]["id"] for k in ("carbon", "neon", "luna"))
HYDROGEN = bot.SERVICE_MODELS["hydrogen"]["id"]
NATIVE = [m["id"] for m in bot.MODELS.values() if m.get("native")]
GPT = ["gpt-6.1-terra", "gpt-6.1-sol", LUNA]
TH = {"type": "enabled", "budget_tokens": 1024}
BASE = dict(max_tokens=300, system="s", messages=[{"role": "user", "content": "hi"}])


@pytest.mark.parametrize("model", [CARBON, NEON, HYDROGEN])
def test_pool_gemini_gets_budget_and_min_max_tokens(model):
    kw = bot.kwargs_for_model({"model": model, **BASE}, model)
    assert kw["thinking"] == TH and kw["max_tokens"] >= 2000 > TH["budget_tokens"]
    assert bot.thinking_budget(model) == 1024 == bot.MODELS.get("carbon", {})["thinking_budget"]


@pytest.mark.parametrize("model", GPT + NATIVE + ["gemini-3.8-flash", "gemini-4-argon", "claude-haiku-5-5", "", "unknown"])
def test_everyone_else_gets_no_thinking(model):
    kw = bot.kwargs_for_model({"model": model, "thinking": TH, **BASE}, model)
    assert "thinking" not in kw
    assert bot.thinking_budget(model) == 0


@pytest.mark.parametrize("src,dst,has", [(CARBON, NEON, True), (CARBON, "gpt-6.1-sol", False), (NEON, "google-direct/gemini-4-neon", False),
                                         (LUNA, HYDROGEN, True), (LUNA, "google-direct/gemini-3.8-flash", False), (HYDROGEN, "gpt-6.1-terra", False),
                                         ("google-direct/gemini-4-argon", NEON, True)])
def test_link_by_link_budget_follows_target_model(src, dst, has):
    base = bot.kwargs_for_model({"model": src, **BASE, "max_tokens": bot.out_tokens(src, 300)}, src)
    kw = bot.kwargs_for_model(base, dst)
    assert ("thinking" in kw) is has
    assert kw["model"] == dst
    if has:
        assert kw["thinking"] == TH and kw["max_tokens"] >= 2000


def test_chain_carbon_neon_sol_walk():
    seq = [CARBON, *bot.fallback_chain(CARBON)]
    assert seq == [CARBON, NEON, "gpt-6.1-sol"]
    kw = bot.kwargs_for_model({"model": CARBON, "max_tokens": bot.out_tokens(CARBON, 300), "system": "s", "messages": []}, CARBON)
    got = [("thinking" in bot.kwargs_for_model(kw, m)) for m in seq]
    assert got == [True, True, False]


def test_other_forbidden_params_never_leak_even_to_budget_models():
    kw = bot.kwargs_for_model({"model": CARBON, **BASE, "output_config": {"effort": "low"}, "tools": [{"type": "web_search"}],
                               "tool_choice": {"type": "auto"},
                               "system": [{"type": "text", "text": "s", "cache_control": {"type": "ephemeral"}}]}, CARBON)
    assert not {"output_config", "tools", "tool_choice"} & kw.keys() and "cache_control" not in str(kw)
    assert kw["thinking"] == TH


def test_caller_cannot_force_other_thinking():
    kw = bot.kwargs_for_model({"model": CARBON, "thinking": {"type": "enabled", "budget_tokens": 9999}, **BASE}, CARBON)
    assert kw["thinking"] == TH                      # бюджет задаёт поле модели, не вызывающий


def test_max_tokens_floor_in_all_roles():
    """Диалог, служебка (малый visible), проба, дедуп: у моделей с бюджетом max_tokens ≥ 2000."""
    for model in (CARBON, NEON, HYDROGEN):
        for visible in (1, 30, 200, 1500, 4096):
            kw = bot.kwargs_for_model({"model": model, **BASE, "max_tokens": bot.out_tokens(model, visible)}, model)
            assert kw["max_tokens"] >= 2000
    # проба (_probe_model) строит out_tokens(model, 1): без пола было бы 2001 — с полом тоже ≥ 2000
    assert bot.kwargs_for_model({"model": CARBON, **BASE, "max_tokens": 1}, CARBON)["max_tokens"] == 2000


def test_headroom_values_justified_by_measurement():
    """Замер #33: весь ответ с thinking 96–734 токенов (Carbon/Hydrogen/Neon); запас 2000 — ×2.7 к максимуму; не ниже совета пула."""
    for m in (CARBON, NEON, HYDROGEN):
        assert bot._headroom(m) == 2000 >= 2000


def test_empty_thinking_block_does_not_break_text_parsing():
    """Сырой ответ пула (замер #33): content = [thinking с пустым текстом, text] и порядок [thinking, text, thinking]."""
    raw1 = SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="", signature=""), SimpleNamespace(type="text", text="Париж.")])
    raw2 = SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=" Привет "),
                                    SimpleNamespace(type="thinking", thinking="")])
    only = SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="")])
    assert api_errors.response_text(raw1) == "Париж." and api_errors.response_text(raw2) == "Привет"
    assert api_errors.response_text(only) == ""


def test_sdk_parses_thinking_block_from_pool_json():
    """anthropic 1.7.0 разбирает ответ пула с пустым thinking-блоком, response_text берёт только текст."""
    import anthropic
    from anthropic.types import Message
    j = {"id": "m", "type": "message", "role": "assistant", "model": CARBON, "stop_reason": "end_turn", "stop_sequence": None,
         "content": [{"type": "thinking", "thinking": "", "signature": ""}, {"type": "text", "text": "Париж."}],
         "usage": {"input_tokens": 52, "output_tokens": 8}}
    msg = Message.model_validate(j)
    assert [b.type for b in msg.content] == ["thinking", "text"] and api_errors.response_text(msg) == "Париж."


def test_sync_create_sends_thinking_only_to_gemini_pool_links(monkeypatch):
    """sync_create (служебка, автодедуп): Luna → Flash у Google → Hydrogen; Hydrogen получает thinking, остальные — нет."""
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", True)
    monkeypatch.setattr(bot, "_fallback_until", {})
    monkeypatch.setattr(bot, "_fire", lambda c: c.close())
    monkeypatch.setattr(bot, "_track_response", lambda *a, **k: None)
    seen = []

    import httpx2

    def fake(sdk, kw):
        seen.append((kw["model"], kw.get("thinking"), kw["max_tokens"]))
        if kw["model"] != HYDROGEN:
            raise bot.anthropic.APIStatusError("x", response=httpx2.Response(500, request=httpx2.Request("POST", "http://x")), body=None)
        return SimpleNamespace(model=HYDROGEN, content=[], stop_reason="end_turn", usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    monkeypatch.setattr(bot, "_messages_create", fake)
    bot.sync_create(label="t", model=LUNA, max_tokens=bot.out_tokens(LUNA, 30), system="s", messages=[])
    by = {m: (th, mt) for m, th, mt in seen}
    assert by[LUNA][0] is None and by["google-direct/gemini-3.8-flash"][0] is None
    assert by[HYDROGEN][0] == TH and by[HYDROGEN][1] >= 2000


def test_dedup_core_uses_bot_kwargs_for_cli_path(monkeypatch):
    """dedup_memory (CLI, свой клиент): параметры — через bot.kwargs_for_model (одно место), Hydrogen получает thinking."""
    import dedup_memory as dm
    calls = []

    class C:
        class messages:
            @staticmethod
            def create(**kw):
                calls.append(kw)
                return SimpleNamespace()
    dm.create_with_fallback(C, HYDROGEN, {}, max_tokens=8192 + dm.THINKING_HEADROOM[HYDROGEN], system="s", messages=[])
    assert calls[0]["thinking"] == TH and calls[0]["max_tokens"] == 8192 + 3000
    calls.clear()
    dm.create_with_fallback(C, "gpt-6-luna", {}, max_tokens=8192 + 2000, system="s", messages=[])
    assert "thinking" not in calls[0]
    calls.clear()
    dm.create_with_fallback(C, HYDROGEN, {"no_fallback": True}, max_tokens=11192, system="s", messages=[])   # из бота: thinking ставит sync_create
    assert "thinking" not in calls[0]


def test_dedup_output_ceiling_covers_measured_max():
    """Потолок выхода дедупа (Hydrogen): 8192 + запас ≥ 2× наблюдаемого максимума с thinking (5163 токенов на 109 фактах, замер #33)."""
    import dedup_memory as dm
    assert dm.MAX_OUT_TOKENS + dm.THINKING_HEADROOM[HYDROGEN] >= 2 * 5163 - 1000
