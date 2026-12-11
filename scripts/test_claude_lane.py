"""Полоса Claude API (Часть 2 ТЗ pool-gone, docs/claude/tz-pool-gone.md): `claude_api_create`, метка полосы на исключениях, кошелёк Claude Console,
наценка +10% один раз. Без сети.

    TELEGRAM_BOT_TOKEN=x python -m pytest scripts/test_claude_lane.py -q
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import api_errors  # noqa: E402
import bot  # noqa: E402
import db  # noqa: E402
Path.mkdir = _orig_mkdir

HAIKU = bot.MODELS["haiku"]["id"]
HI = [{"role": "user", "content": "hi"}]


def sdk_exc(status: int, text: str = "boom"):
    resp = httpx.Response(status, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"), json={"error": {"message": text}})
    cls = {400: anthropic.BadRequestError, 401: anthropic.AuthenticationError, 429: anthropic.RateLimitError}.get(status)
    return (cls or (anthropic.InternalServerError if status >= 500 else anthropic.APIStatusError))(text, response=resp, body={"error": {"message": text}})


class FakeClient:
    def __init__(self, result=None, exc=None):
        self.calls, self.result, self.exc = [], result, exc
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.result


@pytest.fixture
def lane(monkeypatch):
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "key")
    noretry, retry = FakeClient(result="ok0"), FakeClient(result="ok1")
    monkeypatch.setattr(bot, "claude_client_noretry", noretry)
    monkeypatch.setattr(bot, "claude_client", retry)
    return noretry, retry


def test_client_goes_to_claude_api_not_pool():
    assert bot.CLAUDE_API_BASE_URL == "https://api.anthropic.com" and str(bot.claude_client.base_url).rstrip("/") == "https://api.anthropic.com"
    assert not any(hasattr(bot, n) for n in ("client", "client_noretry", "POOL_BASE_URL", "pool_session_id", "pool_lane", "thinking_budget"))


def test_retries_choose_client_and_params_pass_through(lane):
    noretry, retry = lane
    kw = dict(model=HAIKU, max_tokens=10, system=[{"type": "text", "text": "s", "cache_control": {"type": "ephemeral"}}], messages=HI,
              thinking={"type": "adaptive"}, output_config={"effort": "low"})
    assert bot.claude_api_create(retries=0, **kw) == "ok0" and bot.claude_api_create(retries=1, **kw) == "ok1"
    assert noretry.calls == [kw] and retry.calls == [kw]            # cache_control, thinking, output_config уходят как есть


def test_errors_are_tagged_with_lane(lane, monkeypatch):
    noretry, _ = lane
    noretry.exc = sdk_exc(529, "overloaded")
    with pytest.raises(anthropic.APIStatusError) as e:
        bot.claude_api_create(retries=0, model=HAIKU, max_tokens=5, messages=HI)
    assert api_errors.is_claude_api_error(e.value) and e.value.status_code == 529 and api_errors.should_fallback(e.value) is True
    noretry.exc = anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))
    with pytest.raises(anthropic.APIConnectionError) as e:
        bot.claude_api_create(retries=0, model=HAIKU, max_tokens=5, messages=HI)
    assert api_errors.is_claude_api_error(e.value) and api_errors.fallback_reason(e.value)[0] == "claude_down"


def test_no_key_is_401_tagged_and_falls_back(monkeypatch):
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "")
    with pytest.raises(anthropic.AuthenticationError) as e:
        bot.claude_api_create(retries=0, model=HAIKU, max_tokens=5, messages=HI)
    assert api_errors.is_claude_api_error(e.value) and api_errors.should_fallback(e.value) is True
    assert api_errors.fallback_reason(e.value)[0] == "claude_key"


def test_refusal_is_returned_not_raised(lane):
    noretry, _ = lane
    noretry.result = SimpleNamespace(model=HAIKU, content=[], stop_reason="refusal", usage=SimpleNamespace(input_tokens=1, output_tokens=0))
    assert bot.claude_api_create(retries=0, model=HAIKU, max_tokens=5, messages=HI).stop_reason == "refusal"


def test_balance_markers():
    def tagged(status, text):
        e = sdk_exc(status, text)
        e.lane = api_errors.CLAUDE_LANE
        return e
    assert api_errors.is_claude_balance(tagged(402, "x"))
    assert api_errors.is_claude_balance(tagged(400, "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing to upgrade or purchase credits."))
    assert api_errors.is_claude_balance(tagged(400, "You have reached your specified API usage limits. You will regain access on 2026-12-01 at 00:00 UTC."))
    assert not api_errors.is_claude_balance(tagged(400, "messages: at least one message is required"))
    assert not api_errors.is_claude_balance(sdk_exc(400, "credit balance is too low"))      # без метки полосы — не наш кошелёк
    assert api_errors.user_message(tagged(400, "credit balance is too low")).startswith("Деньги на API кончились")
    assert "пул" not in api_errors.user_message(sdk_exc(404)).lower()


def test_markup_is_applied_once_at_record(monkeypatch):
    rows = []
    monkeypatch.setattr(bot.db, "record_usage", lambda *a, **k: rows.append(a) or False)
    monkeypatch.setattr(bot, "chat_tier", lambda c: "paid")
    token = bot.usage_ctx.set((5, "private", 5))
    r = SimpleNamespace(model=HAIKU, content=[], stop_reason="end_turn",
                        usage=SimpleNamespace(input_tokens=1_000_000, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0, cache_creation=None))
    # 1M токенов входа — выше порога 100k: ставка ×5 ($0.50), наценка ×1.10 — один раз
    try:
        bot._track_response(HAIKU, r, "dialog")
    finally:
        bot.usage_ctx.reset(token)                      # контекст чата — глобальное состояние: не оставлять соседним тестам
    assert rows[0][6] == pytest.approx(0.50 * 1.10)
    assert bot.PRICE_MARKUP == pytest.approx(1.10)
    # цена, которую видит пользователь, — лист × наценка; лист хранится БЕЗ наценки
    assert bot.display_price(bot.MODELS["haiku"]) == pytest.approx((0.11, 0.55)) and bot.MODELS["haiku"]["in"] == 0.10
    assert bot.image_price_text("banana") == "$0.03696 (2K — $0.05544)"


def test_paid_default_and_free_keep_lanes():
    assert bot.model_lane(HAIKU) == "anthropic" and bot.model_lane(bot.MODELS["argon_g"]["id"]) == "google" and bot.model_lane("gpt-6-luna") is None
    assert bot.lane_ready(HAIKU) == bool(bot.CLAUDE_API_KEY) and bot.is_native_model(HAIKU) is False


def test_haiku_parameters_come_from_one_place():
    """Параметры thinking/effort для Claude ставит ТОЛЬКО kwargs_for_model/aux_params/dialog_params: вызывающий на Google их не знает."""
    assert bot.aux_params(bot.MODELS["lite"]["id"]) == {} and bot.dialog_params(bot.MODELS["argon_g"]["id"]) == {}
    out = bot.kwargs_for_model(dict(model=bot.MODELS["lite"]["id"], max_tokens=100, messages=HI), HAIKU)
    assert out["thinking"] == {"type": "adaptive"} and out["output_config"]["effort"] in ("low", "medium", "high")
    kw = dict(model=HAIKU, max_tokens=10, messages=HI, thinking={"type": "disabled"}, output_config={"effort": "low"}, temperature=0.7)
    assert bot.kwargs_for_model(kw, HAIKU)["thinking"] == {"type": "disabled"} and "temperature" not in bot.kwargs_for_model(kw, HAIKU)
