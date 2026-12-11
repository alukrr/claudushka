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


def claude_exc(status: int, text: str = "boom"):
    e = make_exc(status, text)
    e.lane = api_errors.CLAUDE_LANE
    return e


@pytest.mark.parametrize("exc,expected", [
    # без метки полосы (обрыв, таймаут, чужое): 5xx/429/404 — да; 400/401/402/403 — нет
    (make_exc(500), True), (make_exc(529), True), (make_exc(503), True), (make_exc(429), True),
    (anthropic.APIConnectionError(request=httpx.Request("POST", "http://x")), True),
    (make_exc(404), True),
    (make_exc(401, "invalid x-api-key"), False), (make_exc(403, "forbidden"), False), (make_exc(402, "insufficient balance"), False),
    (make_exc(400, "prompt is too long: 300000 tokens"), False), (make_exc(400, "bad param"), False), (make_exc(422, "unprocessable"), False),
    # Claude API (метка lane): ключ/доступ, баланс, перегрузка — да; запрос — нет
    (claude_exc(401, "invalid x-api-key"), True), (claude_exc(403, "forbidden"), True), (claude_exc(402, "billing"), True),
    (claude_exc(400, "Your credit balance is too low to access the Anthropic API."), True),
    (claude_exc(529, "overloaded"), True), (claude_exc(400, "bad param"), False),
])
def test_should_fallback(exc, expected):
    assert api_errors.should_fallback(exc) is expected


def test_should_fallback_midstream_error():
    exc = anthropic.APIStatusError("x", response=httpx.Response(200, request=httpx.Request("POST", "http://x")),
                                   body={"error": {"type": "overloaded_error"}})
    assert api_errors.should_fallback(exc) is True


# Часть 2 ТЗ pool-gone: полосы — Google (нативная) и Claude API; модели чата и звенья цепочек — оттуда.
FLASH_G, ARGON_G, NEON_G = (bot.MODELS[k]["id"] for k in ("flash_g", "argon_g", "neon_g"))
LITE = bot.MODELS["lite"]["id"]
HAIKU = bot.MODELS["haiku"]["id"]
SOL = "gpt-6.1-sol"     # «чужой» id: цены старых строк usage_log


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
    """Первое звено: Haiku → Lite, Argon → Neon_g, Neon_g → Argon, Flash → Lite, Lite → Haiku (запас Claude — последним)."""
    first = lambda m: bot.fallback_chain(m)[0]  # noqa: E731
    assert first(HAIKU) == LITE and first(ARGON_G) == NEON_G and first(NEON_G) == ARGON_G and first(FLASH_G) == LITE and first(LITE) == HAIKU
    assert bot.fallback_chain(SOL) == [] and bot.fallback_chain("gemini-4-carbon") == [] and bot.fallback_chain("gpt-6-luna") == []
    assert bot.fallback_chain("gemini-3.1-flash-lite") == [] and bot.fallback_chain("claude-sonnet-5-5") == []
    for src, chain in bot.FALLBACK_CHAINS.items():              # у всех звеньев есть цена
        assert all(bot.price_meta(m) is not None for m in (src, *chain))


def test_no_keys_chains_are_empty(monkeypatch):
    """Без обоих ключей звеньев нет; без ключа Google Haiku остаётся единственным звеном."""
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    assert bot.fallback_chain(ARGON_G) == [HAIKU] and bot.fallback_chain(HAIKU) == []
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "")
    assert all(bot.fallback_chain(m) == [] for m in bot.FALLBACK_CHAINS)


def test_lite_to_flash_headroom_is_4000():
    """Переход Lite → Flash (Google): запас на рассуждения заменяется запасом Flash (4000 вместо 1000)."""
    assert bot._headroom(LITE) == 1000 and bot._headroom(FLASH_G) == 4000 and bot._headroom(HAIKU) == 4000
    kw = dict(model=LITE, max_tokens=bot.out_tokens(LITE, 100), system="s", messages=[])
    assert kw["max_tokens"] == 1100
    assert bot.kwargs_for_model(kw, FLASH_G)["max_tokens"] == 100 + 4000
    assert bot.kwargs_for_model(kw, FLASH_G)["model"] == FLASH_G


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bot._fallback_until.clear()
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", True)
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "test-key")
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
    """Модели из `fail` (по умолчанию — все) падают с primary_exc (если задан), остальные отвечают."""
    def __init__(self, primary_exc=None, fail=None):
        self.calls = []
        self.primary_exc = primary_exc
        self.fail = fail

    def create(self, **kw):
        self.calls.append(kw)
        failing = kw["model"] in self.fail if self.fail is not None else True
        if failing and self.primary_exc:
            raise self.primary_exc
        return ok_response(kw["model"])


def use_fake(monkeypatch, primary_exc=None, fail=None):
    fake = FakeMessages(primary_exc, fail)
    monkeypatch.setattr(bot, "google_native_create", lambda retries=0, **kw: fake.create(**kw))   # обе полосы — один фейк
    monkeypatch.setattr(bot, "claude_api_create", lambda retries=0, **kw: fake.create(**kw))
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
    """Предоплата AI Studio кончилась (402 Google): следующее звено без повторов."""
    fake = use_fake(monkeypatch, bot._google_status_error(402, "prepayment credits are depleted", "u"), fail={ARGON_G})
    r = run(dialog(ARGON_G))
    assert api_errors.response_text(r) == "ok" and [c["model"] for c in fake.calls][-1] == NEON_G


def test_claude_balance_goes_to_google_and_names_wallet(monkeypatch, clean):
    """Баланс Claude Console кончился (400 «credit balance is too low»): ответ даёт Google; алерт админу называет кошелёк Claude Console."""
    alerts = []
    monkeypatch.setattr(bot, "notify_admins", lambda text: alerts.append(text))
    monkeypatch.setattr(bot, "_fire", lambda x: None)
    fake = use_fake(monkeypatch, claude_exc(400, "Your credit balance is too low to access the Anthropic API."), fail={HAIKU})
    r = run(dialog(HAIKU))
    assert api_errors.response_text(r) == "ok" and [c["model"] for c in fake.calls][-1] == LITE and clean == [LITE]
    assert [c["model"] for c in fake.calls].count(HAIKU) == 1      # деньги кончились: повторов нет
    assert len(alerts) == 1 and "Claude Console" in alerts[0] and HAIKU in alerts[0] and LITE in alerts[0]


def test_sync_create_next_link(monkeypatch, clean):
    fake = use_fake(monkeypatch, make_exc(529), fail={NEON_G})
    r = bot.sync_create(label="x", model=NEON_G, max_tokens=4030, system="s", messages=[{"role": "user", "content": "x"}])
    assert api_errors.response_text(r) == "ok" and fake.calls[-1]["model"] == ARGON_G and clean == [ARGON_G]


@pytest.mark.parametrize("model,target", [(HAIKU, LITE), (ARGON_G, NEON_G), (NEON_G, ARGON_G), (FLASH_G, LITE), (LITE, HAIKU)])
def test_each_model_goes_to_its_pair(monkeypatch, model, target):
    fake = use_fake(monkeypatch, make_exc(500), fail={model})
    run(dialog(model))
    assert fake.calls[-1]["model"] == target


def test_haiku_down_answers_via_lite_with_lite_headroom(monkeypatch, clean):
    fake = use_fake(monkeypatch, claude_exc(404), fail={HAIKU})
    r = run(bot.call_claude(None, None, label="t", model=HAIKU, max_tokens=bot.out_tokens(HAIKU, 50), system="s",
                            messages=[{"role": "user", "content": "hi"}], **bot.aux_params(HAIKU)))
    assert api_errors.response_text(r) == "ok"
    assert fake.calls[-1]["model"] == LITE and fake.calls[-1]["max_tokens"] == 50 + 1000 and "thinking" not in fake.calls[-1]
    assert clean == [LITE]
    assert bot._fallback_plan(HAIKU)[0] == LITE and bot._fallback_plan(ARGON_G)[0] == ARGON_G


def test_haiku_chain_ends_on_flash(monkeypatch):
    """Haiku и Lite лежат вместе: второе звено цепочки — Flash (Haiku → Lite → Flash)."""
    fake = use_fake(monkeypatch, make_exc(500), fail={HAIKU, LITE})
    r = run(dialog(HAIKU))
    assert api_errors.response_text(r) == "ok" and fake.calls[-1]["model"] == FLASH_G
    fake = use_fake(monkeypatch, make_exc(500), fail={HAIKU, LITE, FLASH_G})   # лежат все три — ошибка последнего звена
    bot._fallback_until.clear()
    with pytest.raises(anthropic.APIStatusError):
        run(dialog(HAIKU))
    assert {c["model"] for c in fake.calls} == {HAIKU, LITE, FLASH_G}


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
def test_no_fallback_for_400_untagged_key(monkeypatch, exc):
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
    assert bot.DEFAULT_MODEL_ID == HAIKU            # служебные вызовы — Haiku; её первое звено — Lite у Google
    fake = use_fake(monkeypatch, claude_exc(500), fail={HAIKU})
    r = bot.sync_create(label="x", model=bot.DEFAULT_MODEL_ID, max_tokens=30 + 4000, system="s",
                        messages=[{"role": "user", "content": "x"}], **bot.aux_params())
    assert api_errors.response_text(r) == "ok"
    assert fake.calls[-1]["model"] == LITE and "thinking" not in fake.calls[-1] and "output_config" not in fake.calls[-1]
    assert fake.calls[-1]["max_tokens"] == 30 + bot._headroom(LITE) == 1030
    assert clean == [LITE]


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
    """dedup_memory.PRICING — ручная копия MODELS из bot.py (общего модуля нет): расхождение цен/запаса — падение. Только нативные Google,
    лист без наценки (наценку добавляет usage_log бота)."""
    import dedup_memory as dm
    native = [m for m in bot.MODELS.values() if m.get("native")]
    assert set(dm.MODEL_ALIASES.values()) == {m["id"] for m in native}           # дедуп знает ровно нативные модели бота
    assert set(dm.MODEL_ALIASES) == set(k for k, m in bot.MODELS.items() if m.get("native"))   # и под теми же короткими именами
    assert dm.NATIVE_FALLBACK == {}                                               # собственного фолбэка нет
    for m in native:
        assert dm.PRICING[m["id"]] == pytest.approx((m["in"], m["out"], m["cache_read_mult"], m["cache_write_5m_mult"],
                                                     m["cache_write_1h_mult"])), m["id"]
        assert dm.THINKING_HEADROOM[m["id"]] >= m["thinking_headroom"]            # дедуп: запас больше или равен (большие группы)
