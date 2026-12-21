"""Нативная полоса Google (feat/google-native): модели argon_g / flash_g / lite напрямую через generateContent.
Без сети. docs/claude/models-and-costs.md → «Нативная полоса Google»."""
import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import anthropic
import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import api_errors  # noqa: E402
import bot  # noqa: E402

ARGON_G, HELIUM, LITE = "google-direct/gemini-4-argon", "google-direct/gemini-helium", "google-direct/gemini-3.1-flash-lite"
HI = [{"role": "user", "content": "hi"}]


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Resp:
    def __init__(self, status, data=None, text=""):
        self.status_code, self._data, self.text = status, data, text

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


def ok(text="Привет!", **meta):
    return Resp(200, {"candidates": [{"content": {"parts": [{"text": "думаю", "thought": True}, {"text": text}]},
                                      "finishReason": "STOP"}],
                      "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 50, "thoughtsTokenCount": 200,
                                        "cachedContentTokenCount": 400, **meta}})


def err(status):
    return Resp(status, {"error": {"message": "nope"}})


@pytest.fixture
def net(monkeypatch):
    calls, answers = [], []
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "gkey")
    monkeypatch.setattr(bot.time, "sleep", lambda s: None)

    def post(url, **k):
        calls.append((url, k))
        r = answers.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(bot.http_requests, "post", post)
    return calls, answers


def test_registry_and_prices():
    assert [bot.MODELS[k]["id"] for k in ("argon_g", "helium", "lite")] == [ARGON_G, HELIUM, LITE]
    assert all(bot.is_native_model(m) for m in (ARGON_G, HELIUM, LITE))
    assert not bot.is_native_model("gemini-4-argon") and not bot.is_native_model("gpt-6-luna") and not bot.is_native_model(None)
    a = bot.MODELS["argon_g"]
    assert (a["in"], a["out"]) == pytest.approx((2.0, 10.0))                      # ЛИСТ Google; наценка +10% — PRICE_MARKUP при записи (Часть 2)
    assert (bot.MODELS["helium"]["in"], bot.MODELS["helium"]["out"]) == pytest.approx((1.5, 7.5))   # Helium (2026-12-18, вместо Flash): $1.5/$7.5
    assert (bot.MODELS["lite"]["in"], bot.MODELS["lite"]["out"]) == pytest.approx((0.25, 1.5))
    assert bot.PRICE_MARKUP == pytest.approx(1.10) and not hasattr(bot, "_gprice") and not hasattr(bot, "GOOGLE_NATIVE_MARKUP")
    d0 = datetime(2026, 11, 30, tzinfo=bot.BERLIN_TZ)                      # до ступени Argon (с 2026-12-01 — $4/$20)
    assert bot.display_price(a, d0) == pytest.approx((2.2, 11.0)) and bot.display_price(bot.MODELS["lite"]) == pytest.approx((0.275, 1.65))
    assert bot.model_provider(ARGON_G) == "gemini"
    assert bot.FREE_MODEL_KEYS == ("haiku",) and bot.DEFAULT_MODEL_ID == bot.MODELS["haiku"]["id"]   # free и служебные вызовы — Haiku (Часть 2)
    assert not any(k in bot.FREE_MODEL_KEYS for k in ("argon_g", "helium", "lite"))
    assert set(bot.MODELS) == {"haiku", "sonnet", "opus", "argon_g", "neon_g", "helium", "lite"}   # модели пула из реестра убраны


def test_neon_g_native_and_price():
    n = bot.MODELS["neon_g"]
    assert n["id"] == "google-direct/gemini-4-neon" and n["api_model"] == "gemini-4-neon" and bot.is_native_model(n["id"])
    assert (n["in"], n["out"]) == pytest.approx((3.0, 15.0))                      # лист Google 3/15
    assert "price_steps" not in n and bot.effective_price(n) == pytest.approx((3.0, 15.0)) and bot.display_price(n) == pytest.approx((3.3, 16.5))
    assert "neon_g" not in bot.FREE_MODEL_KEYS


def test_price_steps_by_date():
    a, h = bot.MODELS["argon_g"], bot.MODELS["helium"]
    tz = bot.BERLIN_TZ
    assert bot.effective_price(a, datetime(2026, 11, 30, 23, 59, tzinfo=tz)) == pytest.approx((2.0, 10.0))
    assert bot.effective_price(a, datetime(2026, 12, 1, 0, 0, tzinfo=tz)) == pytest.approx((4.0, 20.0))
    assert "price_steps" not in h and bot.effective_price(h, datetime(2026, 12, 31, tzinfo=tz)) == bot.effective_price(h, datetime(2027, 1, 1, tzinfo=tz)) == pytest.approx((1.5, 7.5))
    assert bot.display_price(h) == pytest.approx((1.65, 8.25))                                         # лист × 1.10
    assert bot.display_price(a, datetime(2026, 12, 2, tzinfo=tz)) == pytest.approx((4.4, 22.0))       # пользователь видит лист × 1.10
    assert bot.effective_price(bot.price_meta("gemini-4-carbon")) == (4.0, 20.0)  # у убранных моделей пула ступеней нет (LEGACY_PRICES)


def test_fallback_chains_google_and_claude():
    # Часть 2: звено Claude — запас каждой модели Google
    HAIKU = bot.MODELS["haiku"]["id"]
    assert bot.FALLBACK_CHAINS[ARGON_G] == ("google-direct/gemini-4-neon", HAIKU)
    assert bot.FALLBACK_CHAINS[HELIUM] == (LITE, HAIKU)
    assert bot.FALLBACK_CHAINS[LITE] == (HAIKU,)
    assert all(bot.model_lane(m) in ("google", "anthropic") for chain in bot.FALLBACK_CHAINS.values() for m in chain)


def test_payload_conversion():
    kw = {"model": ARGON_G, "max_tokens": 5000, "temperature": 0.7,
          "system": [{"type": "text", "text": "Ты Клодушка."}, {"type": "text", "text": "Правила."}],
          "messages": [
              {"role": "user", "content": "Привет"},
              {"role": "user", "content": [{"type": "text", "text": "ещё"}]},
              {"role": "assistant", "content": "Ну привет."},
              {"role": "assistant", "content": ""},
              {"role": "user", "content": [
                  {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}},
                  {"type": "text", "text": "Что тут?"}, {"type": "tool_result", "content": "x"}]}]}
    p = bot.google_native_payload(kw)
    assert p["systemInstruction"] == {"parts": [{"text": "Ты Клодушка.\n\nПравила."}]}
    assert [c["role"] for c in p["contents"]] == ["user", "model", "user"]    # соседние одной роли склеены, пустая выброшена
    assert p["contents"][0]["parts"] == [{"text": "Привет"}, {"text": "ещё"}]
    assert p["contents"][2]["parts"] == [{"inline_data": {"mime_type": "image/png", "data": "QUJD"}}, {"text": "Что тут?"}]
    assert p["generationConfig"] == {"maxOutputTokens": 5000, "temperature": 0.7}
    assert "systemInstruction" not in bot.google_native_payload({"messages": HI})


def test_create_ok_response_shape_and_usage(net):
    calls, answers = net
    answers.append(ok())
    r = bot.google_native_create(model=ARGON_G, max_tokens=100, messages=HI)
    url, k = calls[0]
    assert url.endswith("/v1beta/models/gemini-4-argon:generateContent") and url.startswith(bot.GOOGLE_API_BASE_URL)
    assert k["headers"] == {"x-goog-api-key": "gkey"} and k["timeout"] == bot.GOOGLE_NATIVE_TIMEOUT
    assert api_errors.response_text(r) == "Привет!" and r.model == ARGON_G and r.stop_reason == "end_turn"
    u = r.usage
    assert (u.input_tokens, u.output_tokens, u.cache_read_input_tokens, u.output_tokens_details.thinking_tokens) == (600, 250, 400, 200)
    assert not api_errors.was_truncated(r)


def test_track_response_bills_native_price(net, monkeypatch):
    _, answers = net
    answers.append(ok())
    rec = []
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: rec.append((a, k)))
    monkeypatch.setattr(bot, "effective_price", lambda meta, now=None: (meta["in"], meta["out"]))
    monkeypatch.setattr(bot, "PRICE_MARKUP", 1.0)                       # здесь — цена вызова без наценки (наценку добавляет _record_usage)
    r = bot.google_native_create(model=ARGON_G, messages=HI)
    bot._track_response(ARGON_G, r, "dialog")
    args, kw = rec[0]
    assert args[:3] == ("llm", ARGON_G, "dialog") and args[4:8] == (600, 250, 0, 400) and kw["thinking"] == 200
    assert args[3] == pytest.approx((600 * 2.0 + 400 * 2.0 * 0.05 + 250 * 10.0) / 1e6)


def test_max_tokens_marks_truncated(net):
    _, answers = net
    answers.append(Resp(200, {"candidates": [{"content": {"parts": [{"text": "обрыв"}]}, "finishReason": "MAX_TOKENS"}]}))
    r = bot.google_native_create(model=LITE, messages=HI)
    assert r.stop_reason == "max_tokens" and api_errors.was_truncated(r)


@pytest.mark.parametrize("data", [
    {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}},
    {"candidates": [{"finishReason": "SAFETY"}]},
])
def test_safety_block_maps_to_existing_flow(net, data):
    _, answers = net
    answers.append(Resp(200, data))
    with pytest.raises(anthropic.BadRequestError) as e:
        bot.google_native_create(model=ARGON_G, messages=HI)
    assert api_errors.is_safety_block(e.value) and not api_errors.should_fallback(e.value)


@pytest.mark.parametrize("status,cls,fallback", [
    (429, anthropic.RateLimitError, True), (503, anthropic.APIStatusError, True), (404, anthropic.NotFoundError, True),
    (400, anthropic.BadRequestError, False), (403, anthropic.PermissionDeniedError, True),   # 403 Google — ключ/биллинг, всегда повод (issue #5)
])
def test_http_errors_are_sdk_errors(net, status, cls, fallback):
    _, answers = net
    answers.append(err(status))
    with pytest.raises(cls) as e:
        bot.google_native_create(model=HELIUM, messages=HI)
    assert e.value.status_code == status and api_errors.should_fallback(e.value) is fallback


def test_prompt_too_long_and_network_and_no_key(net, monkeypatch):
    calls, answers = net
    answers.append(Resp(400, {"error": {"message": "The input token count (1200000) exceeds the maximum number of tokens allowed"}}))
    with pytest.raises(anthropic.BadRequestError) as e:
        bot.google_native_create(model=ARGON_G, messages=HI)
    assert api_errors.is_prompt_too_long(e.value)
    answers.append(bot.http_requests.Timeout("t"))
    with pytest.raises(anthropic.APITimeoutError) as e:
        bot.google_native_create(model=ARGON_G, messages=HI)
    assert api_errors.should_fallback(e.value)
    answers.append(RuntimeError("dns"))
    with pytest.raises(anthropic.APIConnectionError):
        bot.google_native_create(model=ARGON_G, messages=HI)
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "")
    n = len(calls)
    with pytest.raises(anthropic.AuthenticationError):
        bot.google_native_create(model=ARGON_G, messages=HI)
    assert len(calls) == n                                   # без ключа в сеть не ходим


def test_retries_inside_call(net):
    calls, answers = net
    answers.extend([err(429), ok("со второй")])
    r = bot.google_native_create(retries=1, model=LITE, messages=HI)
    assert api_errors.response_text(r) == "со второй" and len(calls) == 2
    answers.append(err(429))
    with pytest.raises(anthropic.RateLimitError):
        bot.google_native_create(retries=0, model=LITE, messages=HI)


def test_dispatch_by_lane(net, monkeypatch):
    calls, answers = net
    answers.append(ok())
    r = bot._messages_create(bot.claude_client_noretry, {"model": ARGON_G, "messages": HI})
    assert r.model == ARGON_G and len(calls) == 1
    # полоса Claude — не Google (ни одного запроса generateContent)
    claude = []
    monkeypatch.setattr(bot, "claude_api_create", lambda retries=0, **kw: claude.append(kw) or "claude")
    assert bot._messages_create(bot.claude_client_noretry, {"model": "claude-haiku-5-5", "messages": HI}) == "claude" and len(calls) == 1 and len(claude) == 1
    # модель без полосы (убрана вместе с пулом) — громкая ошибка, запроса нет
    for dead in ("gemini-4-argon", "gemini-4-carbon", "gpt-6-luna", None):
        with pytest.raises(RuntimeError):
            bot._messages_create(bot.claude_client_noretry, {"model": dead, "messages": []})
    assert len(calls) == 1 and len(claude) == 1


def test_call_claude_native_then_next_google_link(net, monkeypatch):
    """Argon у Google не отвечает (429 дважды) → Neon у Google, метка dialog_fallback, модель в учёте — Neon."""
    calls, answers = net
    answers.extend([err(429), err(429), ok("из Neon")])
    monkeypatch.setattr(bot, "_fallback_until", {})
    monkeypatch.setattr(bot, "_fire", lambda coro: coro.close())
    monkeypatch.setattr(bot, "FALLBACK_PRIMARY_DELAYS", (0,))
    rec = []
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: rec.append(a))
    r = run(bot.call_claude(None, None, label="диалог", usage_label="dialog", model=ARGON_G,
                            max_tokens=bot.out_tokens(ARGON_G, 1000), messages=HI))
    assert api_errors.response_text(r) == "из Neon" and len(calls) == 3
    assert "gemini-4-argon" in calls[0][0] and "gemini-4-neon" in calls[2][0]
    assert rec[0][1:3] == ("google-direct/gemini-4-neon", "dialog_fallback")


def test_legacy_pool_prices_keep_google_steps():
    """Убранные пулом Flash и Argon (LEGACY_PRICES — цены старых строк usage_log): ступени у них те же, что у нативных (обе записи — лист Google, наценка +10% отдельно)."""
    tz = bot.BERLIN_TZ
    a = bot.price_meta("gemini-4-argon")
    flash_ids = ("gemini-3.8-flash", "google-direct/gemini-3.8-flash")   # голый id пула и id нативной полосы (убрана из выбора 2026-12-18)
    assert "google-direct/gemini-3.8-flash" not in bot._MODELS_BY_ID and not bot.is_native_model("google-direct/gemini-3.8-flash")
    assert bot.effective_price(a, datetime(2026, 11, 30, 23, 59, tzinfo=tz)) == pytest.approx((2.0, 10.0))
    assert bot.effective_price(a, datetime(2026, 12, 1, tzinfo=tz)) == pytest.approx((4.0, 20.0))
    for fid in flash_ids:    # старые строки usage_log на Flash — цена и подпись остаются, со ступенью 2027-01-01
        f = bot.price_meta(fid)
        assert f["label"].startswith("Gemini 3.8 Flash")
        assert bot.effective_price(f, datetime(2026, 12, 31, tzinfo=tz)) == pytest.approx((0.75, 3.75))
        assert bot.effective_price(f, datetime(2027, 1, 1, tzinfo=tz)) == pytest.approx((1.5, 7.5))
    (d1, i1, o1), = bot.price_meta("gemini-4-argon")["price_steps"]                 # ступень пула = ступень нативной без наценки
    (d2, i2, o2), = bot.MODELS["argon_g"]["price_steps"]
    assert d1 == d2 and i2 == pytest.approx(i1) and o2 == pytest.approx(o1)


def test_payload_thinking_level_only_for_models_that_have_it():
    """Helium (2026-12-18): generationConfig.thinkingConfig.thinkingLevel из поля модели `thinking_level`; у остальных моделей — как раньше
    (без thinkingConfig). Уровень берётся по kwargs["model"], то есть у звена фолбэка — свой."""
    msgs = [{"role": "user", "content": "Привет"}]
    assert bot.MODELS["helium"]["thinking_level"] == "low"
    p = bot.google_native_payload({"model": HELIUM, "max_tokens": 1000, "messages": msgs})
    assert p["generationConfig"] == {"maxOutputTokens": 1000, "thinkingConfig": {"thinkingLevel": "low"}}
    for other in (ARGON_G, LITE, bot.MODELS["neon_g"]["id"], "google-direct/gemini-3.8-flash", None):
        p = bot.google_native_payload({"model": other, "max_tokens": 1000, "messages": msgs})
        assert "thinkingConfig" not in p["generationConfig"], other
    # без max_tokens уровень всё равно шлём:
    assert bot.google_native_payload({"model": HELIUM, "messages": msgs})["generationConfig"] == {"thinkingConfig": {"thinkingLevel": "low"}}


def test_helium_request_carries_thinking_level_and_url(net):
    """Живой путь google_native_create: URL — gemini-helium, в теле — thinkingLevel low (замер 2026-12-18: high в ~4 раза дороже без выигрыша)."""
    calls, answers = net
    answers.append(ok("Привет"))
    r = bot.google_native_create(model=HELIUM, max_tokens=500, messages=[{"role": "user", "content": "x"}])
    assert api_errors.response_text(r) == "Привет" and len(calls) == 1
    assert calls[0][0].endswith("/models/gemini-helium:generateContent")
