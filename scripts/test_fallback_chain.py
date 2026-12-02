"""Цепочка фолбэка до двух переходов (issue #5, docs/claude/tz-fallback-chain.md). Без сети: `_messages_create` подменён.

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_fallback_chain.py -q
"""
import asyncio
import inspect
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import api_errors  # noqa: E402

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

# 2026-12-02 (issue #32): пул убрал Flash и Argon — цепочки строятся от Carbon, Neon, Luna, Hydrogen и нативных полос Google.
LUNA, CARBON, NEON = (bot.MODELS[k]["id"] for k in ("luna", "carbon", "neon"))
HYDROGEN = bot.SERVICE_MODELS["hydrogen"]["id"]
FLASH_G, ARGON_G = (bot.MODELS[k]["id"] for k in ("flash_g", "argon_g"))
NEON_G = bot.MODELS["neon_g"]["id"]
TERRA, SOL = "gpt-6.1-terra", "gpt-6.1-sol"
LITE = "google-direct/gemini-3.1-flash-lite"
URL = "https://generativelanguage.googleapis.com/v1beta/models/x:generateContent"


def pool_exc(status: int, text: str = "boom"):
    resp = httpx.Response(status, request=httpx.Request("POST", "http://pool/v1/messages"), json={"error": {"message": text}})
    cls = {400: anthropic.BadRequestError, 401: anthropic.AuthenticationError, 403: anthropic.PermissionDeniedError,
           404: anthropic.NotFoundError, 429: anthropic.RateLimitError}.get(status)
    cls = cls or (anthropic.InternalServerError if status >= 500 else anthropic.APIStatusError)
    return cls(text, response=resp, body={"error": {"message": text}})


def goog_exc(status: int, text: str = "boom"):
    return bot._google_status_error(status, text, URL)


def ok_response(model: str):
    return SimpleNamespace(model=model, content=[SimpleNamespace(type="text", text="ok")], stop_reason="end_turn",
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5))


# ---------------------------------------------------------------- fallback_chain (чистая)
TABLE = {
    CARBON: [NEON, SOL], NEON: [NEON_G, SOL], LUNA: [FLASH_G, HYDROGEN], HYDROGEN: [NEON, TERRA],
    FLASH_G: [NEON, TERRA], ARGON_G: [NEON, SOL], NEON_G: [NEON, SOL], LITE: [NEON, TERRA],
}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bot._fallback_until.clear()
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", True)
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(bot, "_last_fallback_alert", {})
    alerts = []
    monkeypatch.setattr(bot, "notify_admins", lambda text: alerts.append(text))
    monkeypatch.setattr(bot, "_fire", lambda x: None)

    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(api_errors, "_sleep_with_keepalive", no_sleep)
    monkeypatch.setattr(bot, "_track_response", lambda model, resp, label="aux": None)
    yield alerts
    bot._fallback_until.clear()      # липкие окна — глобальное состояние: не оставлять соседним тестам (Luna → Flash у Google)


def test_chain_table():
    for model, chain in TABLE.items():
        assert bot.fallback_chain(model) == chain, model
        assert len(chain) <= 2 and bot.FALLBACK_CHAINS[model] == tuple(chain)
    assert bot.fallback_chain(TERRA) == [] and bot.fallback_chain(SOL) == [] and bot.fallback_chain("") == []
    assert bot.fallback_chain("claude-haiku-5-5") == [] and bot.fallback_chain("gemini-9-nonexistent") == []


def test_chain_gpt_is_always_last_and_never_for_luna():
    for model, chain in bot.FALLBACK_CHAINS.items():
        gpt = [i for i, m in enumerate(chain) if bot.model_provider(m) == "openai"]
        assert gpt in ([], [len(chain) - 1]), model       # GPT — только последним звеном
    assert not any(bot.model_provider(m) == "openai" for m in bot.FALLBACK_CHAINS[LUNA])   # у Luna GPT-фолбэка нет


def test_chain_without_google_key_skips_native(monkeypatch):
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    assert bot.fallback_chain(NEON) == [SOL] and bot.fallback_chain(CARBON) == [NEON, SOL]
    assert bot.fallback_chain(LUNA) == [HYDROGEN] and bot.fallback_chain(ARGON_G) == [NEON, SOL]
    assert not any(bot.is_native_model(m) for chain in map(bot.fallback_chain, bot.FALLBACK_CHAINS) for m in chain)


def test_chain_disabled_and_max_hops(monkeypatch):
    assert bot.fallback_chain(ARGON_G, max_hops=1) == [NEON] and bot.fallback_chain(ARGON_G, max_hops=0) == []
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", False)
    assert all(bot.fallback_chain(m) == [] for m in bot.FALLBACK_CHAINS)


# ---------------------------------------------------------------- should_fallback по поставщику
@pytest.mark.parametrize("exc,next_model,expected", [
    # Google напрямую: 401/403/429 — всегда
    (goog_exc(401, "GEMINI_API_KEY не задан"), None, True),
    (goog_exc(403, "Permission denied on the service."), None, True),
    (goog_exc(429, "prepayment credits are depleted"), None, True),
    (goog_exc(503, "overloaded"), None, True),
    # Google 400: только с признаком ключа/биллинга (живой ответ 2026-11-25 на неверный ключ — 400)
    (goog_exc(400, "API key not valid. Please pass a valid API key."), None, True),
    (goog_exc(400, "Please enable billing for this project"), None, True),
    (goog_exc(400, "Invalid JSON payload received. Unknown name"), None, False),
    (goog_exc(400, f"{api_errors.PROMPT_TOO_LONG_MARKER}: The input token count exceeds the maximum"), None, False),
    (goog_exc(400, f"{api_errors.SAFETY_BLOCK_MARKER} (Google: SAFETY)"), None, False),
    # пул: 401/403 без признаков — ключ, не повод (как раньше); с признаками апстрима — повод
    (pool_exc(403, "forbidden"), None, False),
    (pool_exc(401, "invalid x-api-key"), None, False),
    (pool_exc(403, "no available channel"), None, True),
    # 402 пула — повод, только если следующее звено у Google (свой кошелёк)
    (pool_exc(402, "insufficient balance"), NEON_G, True),
    (pool_exc(402, "insufficient balance"), ARGON_G, True),
    (pool_exc(402, "insufficient balance"), TERRA, False),
    (pool_exc(402, "insufficient balance"), None, False),
    # остальное — как было
    (pool_exc(500), None, True), (pool_exc(404), None, True), (pool_exc(429), None, True),
    (pool_exc(400, "bad param"), None, False), (pool_exc(400, "prompt is too long: 9"), None, False),
    (pool_exc(400, "Gemini models are currently unavailable on this service. use another model."), None, True),
])
def test_should_fallback_by_provider(exc, next_model, expected):
    assert api_errors.should_fallback(exc, next_model=next_model) is expected


def test_should_fallback_old_signature_still_works():
    assert api_errors.should_fallback(pool_exc(529)) is True       # один аргумент (dedup_memory.create_with_fallback)


def test_fallback_reason_keys():
    r = api_errors.fallback_reason
    assert r(goog_exc(429, "x"))[0] == "google_quota" and "кончились деньги или квота (HTTP 429)" in r(goog_exc(429, "x"))[1]
    assert r(goog_exc(403, "x"))[0] == "google_key" and r(goog_exc(400, "API key not valid"))[0] == "google_key"
    assert r(goog_exc(503, "x"))[0] == "google_down"
    assert r(pool_exc(402, "insufficient balance")) == ("pool_balance", "пул: кончился баланс (402)")
    assert r(pool_exc(400, "Gemini models are currently unavailable. use another model"))[0] == "pool_model_off"
    assert r(pool_exc(404))[0] == "pool_model_off"
    assert r(pool_exc(502))[0] == "pool_down" and "502" in r(pool_exc(502))[1]
    timeout = anthropic.APITimeoutError(request=httpx.Request("POST", "http://x"))
    assert r(timeout, google=True)[0] == "google_down" and r(timeout, google=False)[0] == "pool_down"


# ---------------------------------------------------------------- обход цепочки (async и sync — один сценарий)
class Script:
    """script: {model: [exc | None, ...]} — по одному элементу на вызов этой модели; кончился список — повторять последний.
    Нет модели в script — отвечает."""
    def __init__(self, script):
        self.script = {m: list(v) for m, v in script.items()}
        self.calls = []

    def create(self, **kw):
        m = kw["model"]
        self.calls.append(m)
        steps = self.script.get(m)
        step = None
        if steps:
            step = steps.pop(0) if len(steps) > 1 else steps[0]
        if step is not None:
            raise step
        return ok_response(m)


def install(monkeypatch, script):
    fake = Script(script)
    monkeypatch.setattr(bot, "_messages_create", lambda sdk, kw: fake.create(**kw))
    return fake


def squash(models):
    out = []
    for m in models:
        if not out or out[-1] != m:
            out.append(m)
    return out


def call_async(model, **extra):
    return asyncio.run(bot.call_claude(None, None, label="t", model=model, max_tokens=50, system="s",
                                       messages=[{"role": "user", "content": "hi"}], **extra))


def call_sync(model, **extra):
    return bot.sync_create(label="t", model=model, max_tokens=50, system="s",
                           messages=[{"role": "user", "content": "hi"}], **extra)


BOTH = pytest.mark.parametrize("call", [call_async, call_sync], ids=["async", "sync"])


def outcome(monkeypatch, call, model, script, **extra):
    bot._fallback_until.clear()
    fake = install(monkeypatch, script)
    try:
        r = call(model, **extra)
        res = ("ok", r.model)
    except anthropic.APIStatusError as e:
        res = ("err", e.status_code)
    return res, squash(fake.calls), set(bot._fallback_until)


SCENARIOS = {
    "primary down → link1": (NEON, {NEON: [pool_exc(529)]}),
    "primary and link1 down → link2": (NEON, {NEON: [pool_exc(529)], NEON_G: [goog_exc(429, "quota")]}),
    "all three down → last error": (NEON, {NEON: [pool_exc(500)], NEON_G: [goog_exc(503)], SOL: [pool_exc(502)]}),
    "402 pool → Google answers": (NEON, {NEON: [pool_exc(402, "insufficient balance")]}),
    "402 pool, Google 403 → GPT": (NEON, {NEON: [pool_exc(402, "insufficient balance")], NEON_G: [goog_exc(403, "x")]}),
    "native: Google key → pool answers": (ARGON_G, {ARGON_G: [goog_exc(400, "API key not valid")]}),
    "400 request: no fallback": (NEON, {NEON: [pool_exc(400, "bad param")]}),
    "402 pool GPT-link: no fallback": (SOL, {SOL: [pool_exc(402, "insufficient balance")]}),
    "carbon 529 → neon pool": (CARBON, {CARBON: [pool_exc(529)]}),
    "carbon 404 → neon pool": (CARBON, {CARBON: [pool_exc(404)]}),
    "carbon, neon down → GPT": (CARBON, {CARBON: [pool_exc(529)], NEON: [pool_exc(503)]}),
    "neon chain": (NEON, {NEON: [pool_exc(404)], NEON_G: [goog_exc(429, "x")]}),
    "luna chain without GPT": (LUNA, {LUNA: [pool_exc(500)], FLASH_G: [goog_exc(500)], HYDROGEN: [pool_exc(503)]}),
}


# (результат, звенья по порядку без повторов) — ключ Google задан (autouse-фикстура)
EXPECT = {
    "primary down → link1": (("ok", NEON_G), [NEON, NEON_G]),
    "primary and link1 down → link2": (("ok", SOL), [NEON, NEON_G, SOL]),
    "all three down → last error": (("err", 502), [NEON, NEON_G, SOL]),
    "402 pool → Google answers": (("ok", NEON_G), [NEON, NEON_G]),
    "402 pool, Google 403 → GPT": (("ok", SOL), [NEON, NEON_G, SOL]),
    "native: Google key → pool answers": (("ok", NEON), [ARGON_G, NEON]),
    "400 request: no fallback": (("err", 400), [NEON]),
    "402 pool GPT-link: no fallback": (("err", 402), [SOL]),
    "carbon 529 → neon pool": (("ok", NEON), [CARBON, NEON]),
    "carbon 404 → neon pool": (("ok", NEON), [CARBON, NEON]),
    "carbon, neon down → GPT": (("ok", SOL), [CARBON, NEON, SOL]),
    "neon chain": (("ok", SOL), [NEON, NEON_G, SOL]),
    "luna chain without GPT": (("err", 503), [LUNA, FLASH_G, HYDROGEN]),
}


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_async_and_sync_walk_the_chain_identically(monkeypatch, name):
    model, script = SCENARIOS[name]
    a = outcome(monkeypatch, call_async, model, script)
    s = outcome(monkeypatch, call_sync, model, script)
    assert a == s, (name, a, s)
    assert (a[0], a[1]) == EXPECT[name], (name, a)


@BOTH
def test_primary_down_first_link_answers(monkeypatch, call):
    fake = install(monkeypatch, {NEON: [pool_exc(529)]})
    assert call(NEON).model == NEON_G
    assert squash(fake.calls) == [NEON, NEON_G] and NEON in bot._fallback_until


@BOTH
def test_two_hops_end_on_gpt(monkeypatch, call, clean):
    fake = install(monkeypatch, {NEON: [pool_exc(529)], NEON_G: [goog_exc(429, "quota")]})
    assert call(NEON).model == SOL
    assert squash(fake.calls) == [NEON, NEON_G, SOL]
    assert {NEON, NEON_G} <= set(bot._fallback_until)
    # алерты: причина в тексте, второй переход — отдельной строкой
    assert any("пул не отвечает" in t and NEON_G in t for t in clean), clean
    assert any(t.startswith("⚠️ " + NEON + " и " + NEON_G + " не отвечают") and "Google: кончились деньги или квота (HTTP 429)" in t
               and SOL in t for t in clean), clean


@BOTH
def test_all_down_raises_last_links_error(monkeypatch, call):
    install(monkeypatch, {NEON: [pool_exc(500)], NEON_G: [goog_exc(503)], SOL: [pool_exc(502)]})
    with pytest.raises(anthropic.APIStatusError) as e:
        call(NEON)
    assert e.value.status_code == 502                 # ошибка ПОСЛЕДНЕГО звена → reply_api_error


@BOTH
def test_sticky_window_of_link_is_skipped_without_call(monkeypatch, call):
    fake = install(monkeypatch, {NEON: [pool_exc(529)]})
    bot._fallback_until[NEON_G] = bot.time.monotonic() + 100        # первое звено недавно падало
    assert call(NEON).model == SOL
    assert NEON_G not in fake.calls and squash(fake.calls) == [NEON, SOL]


@BOTH
def test_primary_in_window_goes_straight_to_first_live_link(monkeypatch, call):
    fake = install(monkeypatch, {})
    bot._fallback_until[NEON] = bot.time.monotonic() + 100
    assert call(NEON).model == NEON_G and fake.calls == [NEON_G]
    fake.calls.clear()
    bot._fallback_until[NEON_G] = bot.time.monotonic() + 100
    assert call(NEON).model == SOL and fake.calls == [SOL]


@BOTH
def test_all_windows_open_still_tries_last_link(monkeypatch, call):
    fake = install(monkeypatch, {})
    for m in (NEON, NEON_G, SOL):
        bot._fallback_until[m] = bot.time.monotonic() + 100
    assert call(NEON).model == SOL and fake.calls == [SOL]


@BOTH
def test_expired_window_returns_to_primary(monkeypatch, call):
    fake = install(monkeypatch, {})
    bot._fallback_until[NEON] = bot.time.monotonic() - 1
    assert call(NEON).model == NEON and fake.calls == [NEON]


@BOTH
def test_max_hops_one_keeps_gpt_out(monkeypatch, call):
    """Дневной обзор: Argon у Google → Argon пула, GPT в цепочку не входит. Лежат оба — ошибка, не GPT."""
    fake = install(monkeypatch, {ARGON_G: [goog_exc(429, "x")], NEON: [pool_exc(500)]})
    with pytest.raises(anthropic.APIStatusError):
        call(ARGON_G, max_hops=1)
    assert SOL not in fake.calls
    bot._fallback_until.clear()
    fake = install(monkeypatch, {ARGON_G: [goog_exc(429, "x")]})
    assert call(ARGON_G, max_hops=1).model == NEON


def test_daily_review_and_dedup_call_with_one_hop():
    assert "max_hops=1" in inspect.getsource(bot.daily_chat_review)
    assert "max_hops=1" in inspect.getsource(bot._DedupClientShim)


def test_fallback_false_means_no_chain(monkeypatch):
    fake = install(monkeypatch, {NEON: [pool_exc(500)]})
    with pytest.raises(anthropic.APIStatusError):
        call_async(NEON, fallback=False)
    assert set(fake.calls) == {NEON} and len(fake.calls) == len(api_errors.RETRY_DELAYS) + 1


def test_disabled_flag_keeps_old_ladder(monkeypatch):
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", False)
    fake = install(monkeypatch, {NEON: [pool_exc(529)]})
    with pytest.raises(anthropic.APIStatusError):
        call_async(NEON)
    assert set(fake.calls) == {NEON} and len(fake.calls) == len(api_errors.RETRY_DELAYS) + 1


# ---------------------------------------------------------------- ретраи и число запросов
def test_retry_ladder_primary_and_middle_one_retry_last_full(monkeypatch):
    fake = install(monkeypatch, {NEON: [pool_exc(529)], NEON_G: [goog_exc(503)], SOL: [pool_exc(502)]})
    with pytest.raises(anthropic.APIStatusError):
        call_async(NEON)
    n = lambda m: fake.calls.count(m)  # noqa: E731
    assert (n(NEON), n(NEON_G), n(SOL)) == (2, 2, len(api_errors.RETRY_DELAYS) + 1) == (2, 2, 4)
    assert len(fake.calls) == 8                       # потолок HTTP-запросов на один вызов без safety-повтора


def test_single_live_link_gets_full_ladder(monkeypatch):
    fake = install(monkeypatch, {SOL: [pool_exc(502)]})
    with pytest.raises(anthropic.APIStatusError):
        call_async(SOL)
    assert len(fake.calls) == 4                       # без цепочки — как раньше, полная лестница


def test_dialog_call_safety_retry_worst_case_is_nine_requests(monkeypatch):
    """_dialog_call: первый запрос и один повтор без истории при safety-блоке. Худший случай — 9 HTTP-запросов."""
    # 1-й вызов: Flash пула 500 ×2 → Flash у Google 500 ×2 → Terra отвечает safety-блоком (1) = 5 запросов;
    # повтор без истории: Flash и Google в липких окнах → остаётся Terra, она всегда 500: полная лестница 4 = 9.
    fake = install(monkeypatch, {NEON: [pool_exc(500)], NEON_G: [goog_exc(503)],
                                 SOL: [pool_exc(400, api_errors.SAFETY_BLOCK_MARKER), pool_exc(502)]})
    msgs = [{"role": "user", "content": "hi"}]
    with pytest.raises(anthropic.APIStatusError):
        asyncio.run(bot._dialog_call(None, 1, 1, False, retry_messages=lambda: msgs,
                                     model=NEON, max_tokens=50, system="s", messages=msgs))
    assert len(fake.calls) == 9, fake.calls
    assert squash(fake.calls) == [NEON, NEON_G, SOL]


# ---------------------------------------------------------------- алерты: причина и кулдаун по причине
def test_alert_has_reason_and_cooldown_is_per_reason(monkeypatch, clean):
    install(monkeypatch, {ARGON_G: [goog_exc(429, "x")]})
    call_async(ARGON_G)
    assert len(clean) == 1 and "Google: кончились деньги или квота (HTTP 429)" in clean[0] and NEON in clean[0]
    # та же причина, окно открыто снова, но кулдаун не прошёл → второго алерта нет
    bot._fallback_until.clear()
    call_async(ARGON_G)
    assert len(clean) == 1
    # другая причина (пул лёг) → алерт приходит, «Google без денег» её не глушит
    bot._fallback_until.clear()
    install(monkeypatch, {NEON: [pool_exc(402, "insufficient balance")]})
    call_async(NEON)
    assert len(clean) == 2 and "пул: кончился баланс (402)" in clean[1]
    # и ещё одна: пул выключил модель
    bot._fallback_until.clear()
    install(monkeypatch, {NEON: [pool_exc(400, "Gemini models are currently unavailable. use another model")]})
    call_async(NEON)
    assert len(clean) == 3 and "пул выключил модель" in clean[2]


def test_alert_repeats_after_cooldown(monkeypatch, clean):
    install(monkeypatch, {ARGON_G: [goog_exc(429, "x")]})
    call_async(ARGON_G)
    bot._fallback_until.clear()
    for k in bot._last_fallback_alert:
        bot._last_fallback_alert[k] -= bot.FALLBACK_ALERT_COOLDOWN + 1
    call_async(ARGON_G)
    assert len(clean) == 2


# ---------------------------------------------------------------- параметры звена
def test_kwargs_for_every_link_derive_from_primary(monkeypatch):
    """max_tokens под звено считается от ОСНОВНОЙ модели: Luna (запас 2000) → Flash у Google (4000) → Hydrogen пула (4000)."""
    seen = {}
    monkeypatch.setattr(bot, "_messages_create", lambda sdk, kw: (seen.setdefault(kw["model"], kw), (_ for _ in ()).throw(pool_exc(500)))[1]
                        if kw["model"] != HYDROGEN else ok_response(HYDROGEN))
    r = bot.sync_create(label="t", model=LUNA, max_tokens=bot.out_tokens(LUNA, 30), system="s",
                        messages=[], thinking={"type": "disabled"})
    assert r.model == HYDROGEN
    assert seen[LUNA]["max_tokens"] == 30 + 2000 and seen[FLASH_G]["max_tokens"] == 30 + 4000


def test_chains_have_no_dead_ids():
    """Ни одна цепочка не ведёт на убранные пулом id (Flash и Argon пула, 2026-12-01) — основные, звенья и ключи."""
    dead = {"gemini-3.8-flash", "gemini-4-argon", "gemini-3.1-flash-lite"}
    for model, chain in bot.FALLBACK_CHAINS.items():
        assert model not in dead and not (set(chain) & dead), (model, chain)
        for m in chain:
            assert bot.price_meta(m) is not None, m          # у каждого звена есть цена (usage_log считает по фактической)


def test_carbon_default_chain_has_neon_first_and_gpt_last():
    assert bot.MODELS[bot.PAID_DEFAULT_MODEL_KEY]["id"] == CARBON
    assert bot.fallback_chain(CARBON) == [NEON, SOL]
    assert not bot.is_native_model(NEON)     # 404/529 Carbon → Neon ТОГО ЖЕ пула; у Google Carbon в боте нет
