"""Цепочка фолбэка до двух переходов (issue #5, docs/claude/tz-fallback-chain.md). Без сети: `_messages_create` подменён.

    С 2026-12-11 (ТЗ pool-gone) цепочки — только нативная полоса Google; пул закрыт. Ошибки пула (pool_exc) остаются в таблицах api_errors.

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

# Часть 2 ТЗ pool-gone: цепочки межпровайдерные — Google (нативная полоса) ↔ Claude Haiku 5.5 (Claude API).
ARGON_G, HELIUM = (bot.MODELS[k]["id"] for k in ("argon_g", "helium"))
HAIKU = bot.MODELS["haiku"]["id"]
NEON_G = bot.MODELS["neon_g"]["id"]
LITE = bot.MODELS["lite"]["id"]
SOL = "gpt-6.1-sol"          # только как «чужой» id для таблиц api_errors (пула нет)
URL = "https://generativelanguage.googleapis.com/v1beta/models/x:generateContent"


def pool_exc(status: int, text: str = "boom"):
    resp = httpx.Response(status, request=httpx.Request("POST", "http://pool/v1/messages"), json={"error": {"message": text}})
    cls = {400: anthropic.BadRequestError, 401: anthropic.AuthenticationError, 403: anthropic.PermissionDeniedError,
           404: anthropic.NotFoundError, 429: anthropic.RateLimitError}.get(status)
    cls = cls or (anthropic.InternalServerError if status >= 500 else anthropic.APIStatusError)
    return cls(text, response=resp, body={"error": {"message": text}})


def goog_exc(status: int, text: str = "boom"):
    return bot._google_status_error(status, text, URL)


def claude_exc(status: int, text: str = "boom"):
    """Ошибка полосы Claude API: настоящий класс SDK + метка lane, которую ставит bot.claude_api_create."""
    e = pool_exc(status, text)
    e.lane = api_errors.CLAUDE_LANE
    return e


def ok_response(model: str):
    return SimpleNamespace(model=model, content=[SimpleNamespace(type="text", text="ok")], stop_reason="end_turn",
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5))


# ---------------------------------------------------------------- fallback_chain (чистая)
TABLE = {
    ARGON_G: [NEON_G, HAIKU], NEON_G: [ARGON_G, HAIKU], HELIUM: [LITE, HAIKU], LITE: [HAIKU], HAIKU: [LITE, HELIUM],
}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bot._fallback_until.clear()
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", True)
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "test-key")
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
    assert bot.fallback_chain(SOL) == [] and bot.fallback_chain("") == []
    assert bot.fallback_chain("claude-sonnet-5-5") == [] and bot.fallback_chain("gemini-9-nonexistent") == []


def test_chains_are_two_lanes_google_and_claude():
    """Полос две: нативная Google и Claude API; в цепочках — только модели из реестра с известной полосой, без повторов и самоссылок."""
    for model, chain in bot.FALLBACK_CHAINS.items():
        assert bot.model_lane(model) in ("google", "anthropic") and all(bot.model_lane(m) in ("google", "anthropic") for m in chain), (model, chain)
        assert model not in chain and len(set(chain)) == len(chain)
    # Haiku — запас в цепочке каждой модели Google (межпровайдерный фолбэк), Google — запас Haiku
    assert all(HAIKU in chain for m, chain in bot.FALLBACK_CHAINS.items() if m != HAIKU)
    assert set(bot.FALLBACK_CHAINS[HAIKU]) <= {LITE, HELIUM}


def test_chain_skips_links_without_their_lane_key(monkeypatch):
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    assert bot.fallback_chain(HAIKU) == [] and bot.fallback_chain(ARGON_G) == [HAIKU] and bot.fallback_chain(LITE) == [HAIKU]
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "")
    assert bot.fallback_chain(ARGON_G) == [NEON_G] and bot.fallback_chain(LITE) == [] and bot.fallback_chain(HAIKU) == [LITE, HELIUM]
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    assert all(bot.fallback_chain(m) == [] for m in bot.FALLBACK_CHAINS)


def test_chain_disabled_and_max_hops(monkeypatch):
    assert bot.fallback_chain(ARGON_G, max_hops=1) == [NEON_G] and bot.fallback_chain(ARGON_G, max_hops=0) == []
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
    # Claude API (метка lane): деньги — 402 и 400 с маркером баланса/лимита; ключ/доступ/модель; перегрузка и сеть; прочие 400 — нет
    (claude_exc(402, "billing_error: payment"), None, True),
    (claude_exc(400, "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing"), None, True),
    (claude_exc(400, "You have reached your specified API usage limits. You will regain access on 2026-12-01"), None, True),
    (claude_exc(400, "workspace spend limit reached"), None, True),
    (claude_exc(401, "invalid x-api-key"), None, True), (claude_exc(403, "forbidden"), None, True), (claude_exc(404, "model"), None, True),
    (claude_exc(429), None, True), (claude_exc(500), None, True), (claude_exc(529, "overloaded"), None, True),
    (claude_exc(400, "bad param"), None, False), (claude_exc(422, "unprocessable"), None, False),
    (claude_exc(400, "prompt is too long: 220000 tokens > 200000 maximum"), None, False),
    (claude_exc(400, f"{api_errors.SAFETY_BLOCK_MARKER}"), None, False),
    # без метки полосы (обрыв, таймаут, чужое): 5xx/429/404 — да; 400 и «голые» 401/402/403 — нет
    (pool_exc(500), None, True), (pool_exc(404), None, True), (pool_exc(429), None, True),
    (pool_exc(403, "forbidden"), None, False), (pool_exc(401, "invalid x-api-key"), None, False), (pool_exc(402, "x"), SOL, False),
    (pool_exc(400, "bad param"), None, False), (pool_exc(400, "prompt is too long: 9"), None, False),
])
def test_should_fallback_by_provider(exc, next_model, expected):
    assert api_errors.should_fallback(exc, next_model=next_model) is expected


def test_should_fallback_old_signature_still_works():
    assert api_errors.should_fallback(pool_exc(529)) is True       # один аргумент (dedup_memory.create_with_fallback)


def test_fallback_reason_keys():
    r = api_errors.fallback_reason
    assert r(goog_exc(429, "x"))[0] == "google_quota" and "кончились деньги или квота (HTTP 429)" in r(goog_exc(429, "x"))[1]
    assert r(goog_exc(403, "x"))[0] == "google_key" and r(goog_exc(400, "API key not valid"))[0] == "google_key"
    assert r(goog_exc(503, "x"))[0] == "google_down" and r(goog_exc(402, "x"))[0] == "google_balance"
    # Claude: каждая причина называет кошелёк/поставщика (алерт админу: «Claude Console» / «Google AI Studio»)
    assert r(claude_exc(402, "x"))[0] == "claude_balance" and "Claude Console" in r(claude_exc(402, "x"))[1]
    assert r(claude_exc(400, "Your credit balance is too low"))[0] == "claude_balance"
    # ссылка на пополнение — только у «кончились деньги», и своего кошелька
    hint = api_errors.fallback_topup_hint
    assert hint("google_balance") == "\nПополнить: https://aistudio.google.com/billing"
    assert hint("claude_balance") == "\nПополнить: https://platform.claude.com/spending/billing"
    assert all(hint(k) == "" for k in ("google_quota", "google_key", "google_down", "claude_key", "claude_quota", "claude_down", "other_down"))
    assert r(claude_exc(401, "x"))[0] == "claude_key" and r(claude_exc(429, "x"))[0] == "claude_quota"
    assert r(claude_exc(529, "x"))[0] == "claude_down" and "529" in r(claude_exc(529, "x"))[1]
    assert "AI Studio" in r(goog_exc(402, "x"))[1]
    assert r(pool_exc(502))[0] == "other_down"
    timeout = anthropic.APITimeoutError(request=httpx.Request("POST", "http://x"))
    assert r(timeout, google=True)[0] == "google_down" and r(timeout, lane="anthropic")[0] == "claude_down" and r(timeout)[0] == "other_down"
    assert r(bot._ClaudeRefusal(), lane="anthropic")[0] == "claude_refusal"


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
    "primary down → link1": (ARGON_G, {ARGON_G: [goog_exc(503)]}),
    "primary and link1 down → Claude": (ARGON_G, {ARGON_G: [goog_exc(429, "quota")], NEON_G: [goog_exc(503)]}),
    "all three down → last error": (ARGON_G, {ARGON_G: [goog_exc(500)], NEON_G: [goog_exc(503)], HAIKU: [claude_exc(502)]}),
    "402 prepay → next link answers": (ARGON_G, {ARGON_G: [goog_exc(402, "prepayment credits are depleted")]}),
    "402 prepay on first two → Claude": (ARGON_G, {ARGON_G: [goog_exc(402, "x")], NEON_G: [goog_exc(402, "x")]}),
    "Google key → next link answers": (NEON_G, {NEON_G: [goog_exc(400, "API key not valid")]}),
    "400 request: no fallback": (ARGON_G, {ARGON_G: [goog_exc(400, "bad param")]}),
    "prompt too long: no fallback": (ARGON_G, {ARGON_G: [goog_exc(400, f"{api_errors.PROMPT_TOO_LONG_MARKER}: x")]}),
    "haiku 529 → lite": (HAIKU, {HAIKU: [claude_exc(529, "overloaded")]}),
    "haiku credit balance → lite": (HAIKU, {HAIKU: [claude_exc(400, "Your credit balance is too low to access the Anthropic API")]}),
    "haiku 401 key → lite": (HAIKU, {HAIKU: [claude_exc(401, "invalid x-api-key")]}),
    "haiku 400 request: no fallback": (HAIKU, {HAIKU: [claude_exc(400, "bad param")]}),
    "haiku and lite down → flash": (HAIKU, {HAIKU: [claude_exc(500)], LITE: [goog_exc(503)]}),
    "flash chain": (HELIUM, {HELIUM: [goog_exc(429, "x")], LITE: [goog_exc(503)]}),
    "lite chain": (LITE, {LITE: [goog_exc(500)]}),
    "lite and haiku down": (LITE, {LITE: [goog_exc(500)], HAIKU: [claude_exc(503)]}),
}


# (результат, звенья по порядку без повторов) — оба ключа заданы (autouse-фикстура)
EXPECT = {
    "primary down → link1": (("ok", NEON_G), [ARGON_G, NEON_G]),
    "primary and link1 down → Claude": (("ok", HAIKU), [ARGON_G, NEON_G, HAIKU]),
    "all three down → last error": (("err", 502), [ARGON_G, NEON_G, HAIKU]),
    "402 prepay → next link answers": (("ok", NEON_G), [ARGON_G, NEON_G]),
    "402 prepay on first two → Claude": (("ok", HAIKU), [ARGON_G, NEON_G, HAIKU]),
    "Google key → next link answers": (("ok", ARGON_G), [NEON_G, ARGON_G]),
    "400 request: no fallback": (("err", 400), [ARGON_G]),
    "prompt too long: no fallback": (("err", 400), [ARGON_G]),
    "haiku 529 → lite": (("ok", LITE), [HAIKU, LITE]),
    "haiku credit balance → lite": (("ok", LITE), [HAIKU, LITE]),
    "haiku 401 key → lite": (("ok", LITE), [HAIKU, LITE]),
    "haiku 400 request: no fallback": (("err", 400), [HAIKU]),
    "haiku and lite down → flash": (("ok", HELIUM), [HAIKU, LITE, HELIUM]),
    "flash chain": (("ok", HAIKU), [HELIUM, LITE, HAIKU]),
    "lite chain": (("ok", HAIKU), [LITE, HAIKU]),
    "lite and haiku down": (("err", 503), [LITE, HAIKU]),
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
    fake = install(monkeypatch, {ARGON_G: [goog_exc(503)]})
    assert call(ARGON_G).model == NEON_G
    assert squash(fake.calls) == [ARGON_G, NEON_G] and ARGON_G in bot._fallback_until


@BOTH
def test_two_hops_end_on_third_link(monkeypatch, call, clean):
    fake = install(monkeypatch, {ARGON_G: [goog_exc(503)], NEON_G: [goog_exc(429, "quota")]})
    assert call(ARGON_G).model == HAIKU
    assert squash(fake.calls) == [ARGON_G, NEON_G, HAIKU]
    assert {ARGON_G, NEON_G} <= set(bot._fallback_until)
    # алерты: причина в тексте, второй переход — отдельной строкой
    assert any("Google не отвечает" in t and NEON_G in t for t in clean), clean
    assert any(t.startswith("⚠️ " + ARGON_G + " и " + NEON_G + " не отвечают") and "Google: кончились деньги или квота (HTTP 429)" in t
               and HAIKU in t for t in clean), clean


@BOTH
def test_all_down_raises_last_links_error(monkeypatch, call):
    install(monkeypatch, {ARGON_G: [goog_exc(500)], NEON_G: [goog_exc(503)], HAIKU: [claude_exc(502)]})
    with pytest.raises(anthropic.APIStatusError) as e:
        call(ARGON_G)
    assert e.value.status_code == 502                 # ошибка ПОСЛЕДНЕГО звена → reply_api_error


@BOTH
def test_sticky_window_of_link_is_skipped_without_call(monkeypatch, call):
    fake = install(monkeypatch, {ARGON_G: [goog_exc(503)]})
    bot._fallback_until[NEON_G] = bot.time.monotonic() + 100        # первое звено недавно падало
    assert call(ARGON_G).model == HAIKU
    assert NEON_G not in fake.calls and squash(fake.calls) == [ARGON_G, HAIKU]


@BOTH
def test_primary_in_window_goes_straight_to_first_live_link(monkeypatch, call):
    fake = install(monkeypatch, {})
    bot._fallback_until[ARGON_G] = bot.time.monotonic() + 100
    assert call(ARGON_G).model == NEON_G and fake.calls == [NEON_G]
    fake.calls.clear()
    bot._fallback_until[NEON_G] = bot.time.monotonic() + 100
    assert call(ARGON_G).model == HAIKU and fake.calls == [HAIKU]


@BOTH
def test_all_windows_open_still_tries_last_link(monkeypatch, call):
    fake = install(monkeypatch, {})
    for m in (ARGON_G, NEON_G, HAIKU):
        bot._fallback_until[m] = bot.time.monotonic() + 100
    assert call(ARGON_G).model == HAIKU and fake.calls == [HAIKU]


@BOTH
def test_expired_window_returns_to_primary(monkeypatch, call):
    fake = install(monkeypatch, {})
    bot._fallback_until[ARGON_G] = bot.time.monotonic() - 1
    assert call(ARGON_G).model == ARGON_G and fake.calls == [ARGON_G]


@BOTH
def test_max_hops_one_stops_after_first_link(monkeypatch, call):
    """Дневной обзор и автодедуп: один переход. Лежат основная и первое звено — ошибка, третье звено не зовём."""
    fake = install(monkeypatch, {ARGON_G: [goog_exc(429, "x")], NEON_G: [goog_exc(500)]})
    with pytest.raises(anthropic.APIStatusError):
        call(ARGON_G, max_hops=1)
    assert HAIKU not in fake.calls
    bot._fallback_until.clear()
    fake = install(monkeypatch, {ARGON_G: [goog_exc(429, "x")]})
    assert call(ARGON_G, max_hops=1).model == NEON_G


def test_daily_review_and_dedup_call_with_one_hop():
    assert "max_hops=1" in inspect.getsource(bot.daily_chat_review)
    assert "max_hops=1" in inspect.getsource(bot._DedupClientShim)


def test_fallback_false_means_no_chain(monkeypatch):
    fake = install(monkeypatch, {ARGON_G: [goog_exc(503)]})
    with pytest.raises(anthropic.APIStatusError):
        call_async(ARGON_G, fallback=False)
    assert set(fake.calls) == {ARGON_G} and len(fake.calls) == len(api_errors.RETRY_DELAYS) + 1


def test_disabled_flag_keeps_old_ladder(monkeypatch):
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", False)
    fake = install(monkeypatch, {ARGON_G: [goog_exc(503)]})
    with pytest.raises(anthropic.APIStatusError):
        call_async(ARGON_G)
    assert set(fake.calls) == {ARGON_G} and len(fake.calls) == len(api_errors.RETRY_DELAYS) + 1


def test_unknown_model_is_loud_error_not_silent_request(monkeypatch):
    """Модель без полосы (убранные id, хвост старых chat_models): `_messages_create` — исключение и запись в лог, а не тихий запрос куда-то."""
    called = []
    monkeypatch.setattr(bot, "google_native_create", lambda **kw: called.append(("g", kw)))
    monkeypatch.setattr(bot, "claude_api_create", lambda **kw: called.append(("c", kw)))
    for dead in ("gemini-4-carbon", "gpt-6-luna", "gemini-4-neon", None):
        with pytest.raises(RuntimeError):
            bot._messages_create(bot.claude_client_noretry, {"model": dead, "max_tokens": 5, "messages": []})
    assert called == []
    bot._messages_create(bot.claude_client_noretry, {"model": ARGON_G, "max_tokens": 5, "messages": []})
    bot._messages_create(bot.claude_client_noretry, {"model": HAIKU, "max_tokens": 5, "messages": []})
    assert [c[0] for c in called] == ["g", "c"] and called[0][1]["retries"] == 0 and called[1][1]["retries"] == 0
    bot._messages_create(bot.claude_client, {"model": HAIKU, "max_tokens": 5, "messages": []})
    assert called[2][1]["retries"] == 1                       # служебный путь — клиент с SDK-ретраями


# ---------------------------------------------------------------- ретраи и число запросов
def test_retry_ladder_primary_and_middle_one_retry_last_full(monkeypatch):
    fake = install(monkeypatch, {ARGON_G: [goog_exc(503)], NEON_G: [goog_exc(503)], HAIKU: [claude_exc(502)]})
    with pytest.raises(anthropic.APIStatusError):
        call_async(ARGON_G)
    n = lambda m: fake.calls.count(m)  # noqa: E731
    assert (n(ARGON_G), n(NEON_G), n(HAIKU)) == (2, 2, len(api_errors.RETRY_DELAYS) + 1) == (2, 2, 4)
    assert len(fake.calls) == 8                       # потолок HTTP-запросов на один вызов без safety-повтора


def test_single_live_link_gets_full_ladder(monkeypatch):
    fake = install(monkeypatch, {LITE: [goog_exc(502)], HAIKU: [claude_exc(502)]})
    for m in (LITE,):
        bot._fallback_until[m] = 0
    with pytest.raises(anthropic.APIStatusError):
        call_async(LITE, max_hops=0)
    assert len(fake.calls) == 4                       # без цепочки — как раньше, полная лестница


def test_dialog_call_safety_retry_worst_case_is_nine_requests(monkeypatch):
    """_dialog_call: первый запрос и один повтор без истории при safety-блоке. Худший случай — 9 HTTP-запросов."""
    # 1-й вызов: Argon 503 ×2 → Neon 503 ×2 → Flash отвечает safety-блоком (1) = 5 запросов;
    # повтор без истории: Argon и Neon в липких окнах → остаётся Flash, он всегда 502: полная лестница 4 = 9.
    fake = install(monkeypatch, {ARGON_G: [goog_exc(503)], NEON_G: [goog_exc(503)],
                                 HAIKU: [claude_exc(400, api_errors.SAFETY_BLOCK_MARKER), claude_exc(502)]})
    msgs = [{"role": "user", "content": "hi"}]
    with pytest.raises(anthropic.APIStatusError):
        asyncio.run(bot._dialog_call(None, 1, 1, False, retry_messages=lambda: msgs,
                                     model=ARGON_G, max_tokens=50, system="s", messages=msgs))
    assert len(fake.calls) == 9, fake.calls
    assert squash(fake.calls) == [ARGON_G, NEON_G, HAIKU]


# ---------------------------------------------------------------- алерты: причина и кулдаун по причине
def test_alert_has_reason_and_cooldown_is_per_reason(monkeypatch, clean):
    install(monkeypatch, {ARGON_G: [goog_exc(429, "x")]})
    call_async(ARGON_G)
    assert len(clean) == 1 and "Google: кончились деньги или квота (HTTP 429)" in clean[0] and NEON_G in clean[0]
    # та же причина, окно открыто снова, но кулдаун не прошёл → второго алерта нет
    bot._fallback_until.clear()
    call_async(ARGON_G)
    assert len(clean) == 1
    # другая причина (Google лёг) → алерт приходит, «Google без денег» её не глушит
    bot._fallback_until.clear()
    install(monkeypatch, {ARGON_G: [goog_exc(503)]})
    call_async(ARGON_G)
    assert len(clean) == 2 and "Google не отвечает" in clean[1]
    # и ещё одна: кончилась предоплата AI Studio (402)
    bot._fallback_until.clear()
    install(monkeypatch, {ARGON_G: [goog_exc(402, "prepayment credits are depleted")]})
    call_async(ARGON_G)
    assert len(clean) == 3 and "кончилась предоплата AI Studio" in clean[2]
    assert clean[2].endswith("\nПополнить: https://aistudio.google.com/billing")   # ссылка на пополнение — только у 402
    assert "aistudio.google.com" not in clean[0] and "aistudio.google.com" not in clean[1]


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
    """Haiku (служебка: thinking disabled + effort low, запас 4000) → Lite (запас 1000, параметры Claude сняты) → Flash (4000);
    Google-основная → Claude-звено получает ДИАЛОГОВЫЕ параметры Haiku и свой запас."""
    seen = {}

    def create(sdk, kw):
        seen.setdefault(kw["model"], kw)
        if kw["model"] in (HAIKU, LITE):
            raise (claude_exc(529) if kw["model"] == HAIKU else goog_exc(500))
        return ok_response(kw["model"])

    monkeypatch.setattr(bot, "_messages_create", create)
    r = bot.sync_create(label="t", model=HAIKU, max_tokens=bot.out_tokens(HAIKU, 30), system="s", messages=[], **bot.aux_params(HAIKU))
    assert r.model == HELIUM
    assert seen[HAIKU]["max_tokens"] == 30 + 4000 and seen[HAIKU]["thinking"] == {"type": "disabled"} and seen[HAIKU]["output_config"] == {"effort": "low"}
    assert seen[LITE]["max_tokens"] == 30 + 1000 and seen[HELIUM]["max_tokens"] == 30 + 4000
    assert not ({"thinking", "output_config"} & (seen[LITE].keys() | seen[HELIUM].keys()))
    # Google → Claude: у основной модели Google параметров нет, на звене Claude ставятся диалоговые
    seen.clear()

    def create2(sdk, kw):
        seen.setdefault(kw["model"], kw)
        if kw["model"] != HAIKU:
            raise goog_exc(500)
        return ok_response(HAIKU)

    monkeypatch.setattr(bot, "_messages_create", create2)
    bot._fallback_until.clear()
    r = bot.sync_create(label="t", model=LITE, max_tokens=bot.out_tokens(LITE, 30), system="s", messages=[])
    assert r.model == HAIKU
    assert seen[HAIKU]["max_tokens"] == 30 + 4000 and seen[HAIKU]["thinking"] == {"type": "adaptive"} and seen[HAIKU]["output_config"] == {"effort": bot.HAIKU_DIALOG_EFFORT}


def test_claude_keeps_cache_control_google_strips_it():
    system = [{"type": "text", "text": "s", "cache_control": {"type": "ephemeral"}}]
    messages = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": [{"type": "text", "text": "a", "cache_control": {"type": "ephemeral"}}]},
                {"role": "user", "content": "q"}]
    kw = dict(model=HAIKU, system=system, messages=messages, max_tokens=100, temperature=0.3, top_p=0.9, tools=[{"x": 1}], **bot.dialog_params(HAIKU))
    to_claude = bot.kwargs_for_model(kw, HAIKU)
    assert "cache_control" in str(to_claude["system"]) and "cache_control" in str(to_claude["messages"])
    assert not {"temperature", "top_p", "top_k", "tools", "tool_choice"} & to_claude.keys()     # Haiku 5.5: не дефолтный sampling → 400
    to_google = bot.kwargs_for_model(kw, LITE)
    assert "cache_control" not in str(to_google["system"]) + str(to_google["messages"]) and not {"thinking", "output_config"} & to_google.keys()
    assert to_google["temperature"] == 0.3                       # sampling Google понимает; исходник цел
    assert "cache_control" in str(system) and kw["temperature"] == 0.3


def test_refusal_goes_to_next_link_once_without_window_and_alert(monkeypatch, clean):
    """Отказ Haiku (stop_reason=refusal) — не сбой поставщика: один переход на Google, без липкого окна и алерта; отказ учтён отдельной строкой."""
    tracked = []
    monkeypatch.setattr(bot, "_track_response", lambda model, resp, label="aux": tracked.append((model, label)))
    refusal = SimpleNamespace(model=HAIKU, content=[], stop_reason="refusal", usage=SimpleNamespace(input_tokens=10, output_tokens=0))
    calls = []

    def create(sdk, kw):
        calls.append(kw["model"])
        return refusal if kw["model"] == HAIKU else ok_response(kw["model"])

    monkeypatch.setattr(bot, "_messages_create", create)
    for call in (call_async, call_sync):
        calls.clear()
        tracked.clear()
        r = call(HAIKU)
        assert r.model == LITE and calls == [HAIKU, LITE]
        assert (HAIKU, "t_refused") in tracked and (LITE, "t_fallback") in tracked
        assert HAIKU not in bot._fallback_until and clean == []           # окна и алерта нет: следующий запрос снова идёт на Haiku
    # без фолбэка отказ возвращается как есть (вызывающий скажет «отказалась отвечать»)
    assert call_async(HAIKU, fallback=False).stop_reason == "refusal"


def test_google_primary_refusal_is_not_treated_as_claude_refusal(monkeypatch):
    resp = SimpleNamespace(model=ARGON_G, content=[], stop_reason="refusal", usage=SimpleNamespace(input_tokens=1, output_tokens=0))
    calls = []
    monkeypatch.setattr(bot, "_messages_create", lambda sdk, kw: (calls.append(kw["model"]), resp)[1])
    assert call_sync(ARGON_G).stop_reason == "refusal" and calls == [ARGON_G]


def test_tier_guard_trims_history_before_100k_tokens(caplog):
    big = "я" * 60_000                               # ≈ 27k токенов оценки
    msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": big} for i in range(9)] + [{"role": "user", "content": "вопрос"}]
    kw = dict(model=HAIKU, system="s", max_tokens=50, messages=msgs)
    assert bot.estimate_prompt_tokens("s", msgs) > bot.CLAUDE_TIER_GUARD_TOKENS
    with caplog.at_level("WARNING"):
        out = bot.kwargs_for_model(kw, HAIKU)
    assert bot.estimate_prompt_tokens("s", out["messages"]) <= bot.CLAUDE_TIER_GUARD_TOKENS
    assert out["messages"][-1]["content"] == "вопрос" and out["messages"][0]["role"] == "user" and len(out["messages"]) < len(msgs)
    assert "claude_tier_guard" in caplog.text and "отброшено" in caplog.text
    assert len(kw["messages"]) == 10                 # исходник не тронут
    # короткий промпт и Google-звено не трогаются
    small = dict(model=HAIKU, system="s", max_tokens=50, messages=[{"role": "user", "content": "привет"}])
    assert bot.kwargs_for_model(small, HAIKU)["messages"] == small["messages"]
    assert bot.kwargs_for_model(kw, LITE)["messages"] == msgs


def test_tier_cost_all_rates_x5_above_100k():
    c = bot.calc_llm_cost
    assert c(HAIKU, 1_000_000, 1_000_000) == pytest.approx(0.10 * 5 + 0.50 * 5)       # 1M токенов входа — выше порога: все ставки ×5
    assert c(HAIKU, 100_000, 0) == pytest.approx(0.01)                      # ровно 100 000 — нижняя ставка
    assert c(HAIKU, 100_001, 0) == pytest.approx(100_001 / 1e6 * 0.50)      # выше — ×5
    assert c(HAIKU, 50_000, 10_000, cache_write_5m=30_000, cache_read=30_000) == pytest.approx(     # 110k всего: все ставки ×5, множители кэша те же
        (50_000 * 0.5 + 30_000 * 0.5 * 1.25 + 30_000 * 0.5 * 0.1 + 10_000 * 2.5) / 1e6)
    assert c(HAIKU, 10_000, 1_000, cache_read=60_000) == pytest.approx((10_000 * 0.1 + 60_000 * 0.1 * 0.1 + 1_000 * 0.5) / 1e6)   # 70k — нижняя ставка
    assert c(HAIKU, 1000, 1000) == pytest.approx(1000 / 1e6 * 0.10 + 1000 / 1e6 * 0.50)


def test_chains_have_no_dead_ids():
    """Ни одна цепочка не ведёт на убранные id: пул закрыт (2026-12-11), в ключах и звеньях только нативные Google; у каждого звена есть цена."""
    dead = {"gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen", "gpt-6-luna", "gpt-6.1-sol", "gpt-6.1-terra",
            "gemini-3.8-flash", "gemini-4-argon", "gemini-3.1-flash-lite"}   # голые id пула / убранные
    assert HAIKU not in dead
    for model, chain in bot.FALLBACK_CHAINS.items():
        assert model not in dead and not (set(chain) & dead), (model, chain)
        for m in chain:
            assert bot.price_meta(m) is not None, m          # у каждого звена есть цена (usage_log считает по фактической)


def test_paid_default_is_argon_google():
    assert bot.MODELS[bot.PAID_DEFAULT_MODEL_KEY]["id"] == ARGON_G
    assert bot.fallback_chain(ARGON_G) == [NEON_G, HAIKU]
    assert bot.DEFAULT_MODEL_ID == HAIKU and bot.FREE_MODEL_KEYS == ("haiku",) and "chat_selectable" not in bot.MODELS["haiku"]
