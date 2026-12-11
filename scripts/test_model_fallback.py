"""Юнит-тесты фолбэка (ТЗ no-anthropic, lite-gone, pool-gone; docs/claude/model-fallback.md). С 2026-12-11 — только нативная полоса Google.

Без сети: клиент подменён. Запуск из корня репозитория:
    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_model_fallback.py -q
"""
import asyncio
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
os.environ.setdefault("CLAUDE_DISABLED", "0")   # эти тесты — про живой Claude (хотфикс 2026-10-28)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import api_errors  # noqa: E402

# bot.py при импорте создаёт /app/data (путь контейнера) — вне контейнера подавляем только это.
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir


def make_exc(status: int, text: str = "boom", body=None):
    req = httpx.Request("POST", "http://pool/v1/messages")
    resp = httpx.Response(status, request=req, json=body or {"error": {"message": text}})
    cls = {400: anthropic.BadRequestError, 401: anthropic.AuthenticationError, 403: anthropic.PermissionDeniedError,
           404: anthropic.NotFoundError, 429: anthropic.RateLimitError}.get(status)
    if cls is None:
        cls = anthropic.InternalServerError if status >= 500 else anthropic.APIStatusError
    return cls(text, response=resp, body=body)


def ok_response(model: str):
    return SimpleNamespace(model=model, content=[SimpleNamespace(type="text", text="ok")], stop_reason="end_turn",
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5))


@pytest.mark.parametrize("exc,expected", [
    (make_exc(500), True), (make_exc(529), True), (make_exc(503), True), (make_exc(429), True),
    (anthropic.APIConnectionError(request=httpx.Request("POST", "http://x")), True),
    (make_exc(404), True),
    (make_exc(403, "no available channel for model"), True),
    (make_exc(401, "upstream subscription expired"), True),
    (make_exc(401, "invalid x-api-key"), False),
    (make_exc(403, "forbidden"), False),
    (make_exc(402, "insufficient balance"), False),
    (make_exc(400, "prompt is too long: 300000 tokens"), False),
    (make_exc(400, "bad param"), False),
    (make_exc(422, "unprocessable"), False),
    (make_exc(400, "Gemini models are currently unavailable on this service. Retrying will not help; do not retry "
                   "this request and use another model."), True),     # пул выключил Gemini, 2026-11-19
])
def test_should_fallback(exc, expected):
    assert api_errors.should_fallback(exc) is expected


def test_should_fallback_midstream_error():
    exc = anthropic.APIStatusError("x", response=httpx.Response(200, request=httpx.Request("POST", "http://x")),
                                   body={"error": {"type": "overloaded_error"}})
    assert api_errors.should_fallback(exc) is True


# 2026-12-11 (ТЗ pool-gone): пула нет — модели чата и звенья цепочек только нативные Google.
FLASH_G, ARGON_G, NEON_G = (bot.MODELS[k]["id"] for k in ("flash_g", "argon_g", "neon_g"))
LITE = bot.MODELS["lite"]["id"]
SOL = "gpt-6.1-sol"     # «чужой» id: цены старых строк usage_log
UNAVAILABLE = "Gemini models are currently unavailable on this service. Retrying will not help; use another model."


def test_fallback_kwargs_strips_and_copies():
    system = [{"type": "text", "text": "s", "cache_control": {"type": "ephemeral"}}]
    messages = [{"role": "user", "content": [{"type": "text", "text": "hi", "cache_control": {"type": "ephemeral"}}]}]
    kw = dict(model=ARGON_G, system=system, messages=messages, max_tokens=100 + bot._headroom(ARGON_G),
              thinking={"type": "adaptive"}, output_config={"effort": "low"}, tools=[{"type": "web_search"}])
    out = bot.kwargs_for_model(kw, LITE)
    assert out["model"] == LITE
    assert out["max_tokens"] == 100 + bot._headroom(LITE)       # запас Argon (4000) заменён запасом Lite (1000)
    assert not {"thinking", "output_config", "tools"} & out.keys()
    assert "cache_control" not in str(out["system"]) + str(out["messages"])
    assert "cache_control" in str(system) and "cache_control" in str(messages) and "thinking" in kw  # оригиналы целы


def test_fallback_first_hop():
    """Первое звено: Argon → Neon_g, Neon_g → Argon, Flash → Neon_g, Lite → Flash. Мёртвых id и пула нет."""
    first = lambda m: bot.fallback_chain(m)[0]  # noqa: E731
    assert first(ARGON_G) == NEON_G and first(NEON_G) == ARGON_G and first(FLASH_G) == NEON_G and first(LITE) == FLASH_G
    assert bot.fallback_chain(SOL) == [] and bot.fallback_chain("gemini-4-carbon") == [] and bot.fallback_chain("gpt-6-luna") == []
    assert bot.fallback_chain("gemini-3.1-flash-lite") == [] and bot.fallback_chain("claude-haiku-5-5") == []
    for src, chain in bot.FALLBACK_CHAINS.items():              # у всех звеньев есть цена
        assert all(bot.price_meta(m) is not None for m in (src, *chain))


def test_no_google_key_chains_are_empty(monkeypatch):
    """Без GEMINI_API_KEY нативных звеньев нет, а других тоже: цепочка пуста."""
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    assert all(bot.fallback_chain(m) == [] for m in bot.FALLBACK_CHAINS)


def test_lite_to_flash_headroom_is_4000():
    """Переход Lite → Flash (Google): запас на рассуждения заменяется запасом Flash (4000 вместо 1000)."""
    assert bot._headroom(LITE) == 1000 and bot._headroom(FLASH_G) == 4000
    kw = dict(model=LITE, max_tokens=bot.out_tokens(LITE, 100), system="s", messages=[])
    assert kw["max_tokens"] == 1100
    assert bot.kwargs_for_model(kw, FLASH_G)["max_tokens"] == 100 + 4000
    assert bot.kwargs_for_model(kw, FLASH_G)["model"] == FLASH_G


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bot._fallback_until.clear()
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", True)
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(bot, "_last_fallback_alert", {})
    monkeypatch.setattr(bot, "_fire", lambda coro: coro.close())
    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(api_errors, "_sleep_with_keepalive", no_sleep)
    tracked = []
    monkeypatch.setattr(bot, "_track_response", lambda model, resp, label="aux": tracked.append(model))
    yield tracked
    bot._fallback_until.clear()      # окна — глобальное состояние: не оставлять соседним тестам


class FakeMessages:
    """Модели из `fail` (по умолчанию — все нативные Google) падают с primary_exc (если задан), остальные отвечают."""
    def __init__(self, primary_exc=None, fail=None):
        self.calls = []
        self.primary_exc = primary_exc
        self.fail = fail

    def create(self, **kw):
        self.calls.append(kw)
        failing = kw["model"] in self.fail if self.fail is not None else kw["model"].startswith("google-direct/")
        if failing and self.primary_exc:
            raise self.primary_exc
        return ok_response(kw["model"])


def use_fake(monkeypatch, primary_exc=None, fail=None):
    fake = FakeMessages(primary_exc, fail)
    monkeypatch.setattr(bot, "google_native_create", lambda retries=0, **kw: fake.create(**kw))   # единственная полоса — тот же фейк
    return fake


def run(coro):
    return asyncio.run(coro)


def dialog(model, **extra):
    return bot.call_claude(None, None, label="t", model=model, max_tokens=50, system="s",
                           messages=[{"role": "user", "content": "hi"}], **extra)


def test_normal_path_no_fallback(monkeypatch, clean):
    fake = use_fake(monkeypatch)
    run(dialog(ARGON_G))
    assert [c["model"] for c in fake.calls] == [ARGON_G] and clean == [ARGON_G]


def test_5xx_falls_back_one_retry_then_next_link(monkeypatch, clean):
    fake = use_fake(monkeypatch, make_exc(529), fail={ARGON_G})
    run(dialog(ARGON_G))
    assert [c["model"] for c in fake.calls] == [ARGON_G] * 2 + [NEON_G]
    assert clean == [NEON_G]                       # учёт по фактической модели


def test_google_402_goes_to_next_link_without_pause(monkeypatch, clean):
    """Предоплата AI Studio кончилась (402 Google): следующее звено (тот же кошелёк — в проде повторит то же; в тесте звено отвечает)."""
    fake = use_fake(monkeypatch, bot._google_status_error(402, "prepayment credits are depleted", "u"), fail={ARGON_G})
    r = run(dialog(ARGON_G))
    assert api_errors.response_text(r) == "ok" and [c["model"] for c in fake.calls][-1] == NEON_G


def test_pool_style_400_model_off_still_switches(monkeypatch, clean):
    """400 «модель выключена, бери другую» — повод для фолбэка без повтора (api_errors.is_model_unavailable; полезно и для Google)."""
    fake = use_fake(monkeypatch, make_exc(400, UNAVAILABLE), fail={ARGON_G})
    r = run(dialog(ARGON_G))
    assert api_errors.response_text(r) == "ok"
    assert [c["model"] for c in fake.calls] == [ARGON_G, NEON_G]
    assert clean == [NEON_G] and bot._fallback_plan(ARGON_G)[0] == NEON_G


def test_sync_create_next_link(monkeypatch, clean):
    fake = use_fake(monkeypatch, make_exc(400, UNAVAILABLE), fail={NEON_G})
    r = bot.sync_create(label="x", model=NEON_G, max_tokens=4030, system="s", messages=[{"role": "user", "content": "x"}])
    assert api_errors.response_text(r) == "ok" and fake.calls[-1]["model"] == ARGON_G and clean == [ARGON_G]


@pytest.mark.parametrize("model,target", [(ARGON_G, NEON_G), (NEON_G, ARGON_G), (FLASH_G, NEON_G), (LITE, FLASH_G)])
def test_each_model_goes_to_its_pair(monkeypatch, model, target):
    fake = use_fake(monkeypatch, make_exc(500), fail={model})
    run(dialog(model))
    assert fake.calls[-1]["model"] == target


def test_lite_down_answers_via_flash_with_flash_headroom(monkeypatch, clean):
    fake = use_fake(monkeypatch, make_exc(404), fail={LITE})
    r = run(bot.call_claude(None, None, label="t", model=LITE, max_tokens=bot.out_tokens(LITE, 50), system="s",
                            messages=[{"role": "user", "content": "hi"}]))
    assert api_errors.response_text(r) == "ok"
    assert fake.calls[-1]["model"] == FLASH_G and fake.calls[-1]["max_tokens"] == 50 + 4000
    assert clean == [FLASH_G]
    assert bot._fallback_plan(LITE)[0] == FLASH_G and bot._fallback_plan(ARGON_G)[0] == ARGON_G


def test_flash_chain_ends_on_lite(monkeypatch):
    """Flash и Neon лежат вместе: второе звено цепочки — Lite (Flash → Neon_g → Lite)."""
    fake = use_fake(monkeypatch, make_exc(500), fail={FLASH_G, NEON_G})
    r = run(dialog(FLASH_G))
    assert api_errors.response_text(r) == "ok" and fake.calls[-1]["model"] == LITE
    fake = use_fake(monkeypatch, make_exc(500), fail={FLASH_G, NEON_G, LITE})   # лежат все три — ошибка последнего звена
    bot._fallback_until.clear()
    with pytest.raises(anthropic.APIStatusError):
        run(dialog(FLASH_G))
    assert {c["model"] for c in fake.calls} == {FLASH_G, NEON_G, LITE}


def test_sticky_window_then_return(monkeypatch):
    fake = use_fake(monkeypatch, make_exc(529), fail={ARGON_G})
    run(dialog(ARGON_G))
    fake.calls.clear()
    run(dialog(ARGON_G))                               # окно открыто: основную модель не трогаем вообще
    assert [c["model"] for c in fake.calls] == [NEON_G]
    bot._fallback_until[ARGON_G] = time.monotonic() - 1   # окно истекло
    fake.calls.clear()
    fake.primary_exc = None
    run(dialog(ARGON_G))
    assert [c["model"] for c in fake.calls] == [ARGON_G]


def test_sticky_is_per_model(monkeypatch):
    use_fake(monkeypatch, make_exc(529), fail={ARGON_G})
    run(dialog(ARGON_G))
    assert bot._fallback_plan(FLASH_G)[0] == FLASH_G


@pytest.mark.parametrize("exc", [make_exc(400, "prompt is too long: 9"), make_exc(401, "invalid key")])
def test_no_fallback_for_400_key(monkeypatch, exc):
    fake = use_fake(monkeypatch, exc, fail={ARGON_G})
    with pytest.raises(anthropic.APIStatusError):
        run(dialog(ARGON_G))
    assert all(c["model"] == ARGON_G for c in fake.calls)
    assert not bot._fallback_until


def test_disabled(monkeypatch):
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", False)
    fake = use_fake(monkeypatch, make_exc(529), fail={ARGON_G})
    with pytest.raises(anthropic.APIStatusError):
        run(dialog(ARGON_G))
    assert len(fake.calls) == len(api_errors.RETRY_DELAYS) + 1     # старая лестница ретраев


def test_probe_never_falls_back(monkeypatch):
    fake = use_fake(monkeypatch, make_exc(404), fail={ARGON_G})
    with pytest.raises(anthropic.NotFoundError):
        run(bot._probe_model(None, 1, ARGON_G))
    assert all(c["model"] == ARGON_G for c in fake.calls)


def test_sync_create_fallback(monkeypatch, clean):
    assert bot.DEFAULT_MODEL_ID == LITE            # служебные вызовы — Lite; её пара — Flash у Google
    fake = use_fake(monkeypatch, make_exc(500), fail={LITE})
    r = bot.sync_create(label="x", model=bot.DEFAULT_MODEL_ID, max_tokens=30 + 1000, system="s",
                        messages=[{"role": "user", "content": "x"}], thinking={"type": "disabled"},
                        output_config={"effort": "low"})
    assert api_errors.response_text(r) == "ok"
    assert fake.calls[-1]["model"] == FLASH_G and "thinking" not in fake.calls[-1]
    assert fake.calls[-1]["max_tokens"] == 30 + bot._headroom(FLASH_G) == 4030
    assert clean == [FLASH_G]


def test_prices_present():
    for m in list(bot.FALLBACK_CHAINS) + [x for chain in bot.FALLBACK_CHAINS.values() for x in chain]:
        assert bot.price_meta(m) is not None
    assert bot._billed_model(SOL, SimpleNamespace(model=SOL)) == SOL
    # старые строки usage_log (пул, Claude) по-прежнему имеют подпись и цену
    for old, label in (("claude-haiku-5-5", "Haiku 5.5"), ("claude-fable-5-1", "Fable 5.1"), ("gemini-4-carbon", "Gemini 4 Carbon"),
                       ("gemini-4-neon", "Gemini 4 Neon"), ("gemini-4-hydrogen", "Gemini 4 Hydrogen"), ("gpt-6-luna", "GPT-6 Luna")):
        assert bot.price_meta(old)["label"] == label, old
    assert bot.calc_llm_cost("gpt-6-luna", 1_000_000, 0) == pytest.approx(0.10)
    assert bot.calc_llm_cost("gemini-4-carbon", 1_000_000, 1_000_000) == pytest.approx(24.0)


def test_dedup_pricing_matches_bot():
    """dedup_memory.PRICING — ручная копия MODELS из bot.py (общего модуля нет): расхождение цен/запаса — падение. С 2026-12-11 — только нативные."""
    import dedup_memory as dm
    native = [m for m in bot.MODELS.values() if m.get("native")]
    assert set(dm.MODEL_ALIASES.values()) == {m["id"] for m in native}           # дедуп знает ровно нативные модели бота
    assert set(dm.MODEL_ALIASES) == set(k for k, m in bot.MODELS.items() if m.get("native"))   # и под теми же короткими именами
    assert dm.NATIVE_FALLBACK == {}                                               # собственного фолбэка нет
    for m in native:
        assert dm.PRICING[m["id"]] == pytest.approx((m["in"], m["out"], m["cache_read_mult"], m["cache_write_5m_mult"],
                                                     m["cache_write_1h_mult"])), m["id"]
        assert dm.THINKING_HEADROOM[m["id"]] >= m["thinking_headroom"]            # дедуп: запас больше или равен (большие группы)
