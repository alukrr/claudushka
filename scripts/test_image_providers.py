"""Юнит-тесты новых провайдеров картинок (feat/image-providers, v3.3.0): Nano Banana 3 (Google) и GPT Image 2.6 Sunburst/Flare
(напрямую в OpenAI, backend "openai"). Без сети: http_requests.post подменён. Запуск из корня:
    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_image_providers.py -q
"""
import asyncio
import base64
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

IMG = b"\xff\xd8fake-jpeg"
OK_USAGE = {"input_tokens": 30, "input_tokens_details": {"image_tokens": 0, "text_tokens": 30}, "output_tokens": 1449}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def ok_body(usage=None):
    return {"data": [{"b64_json": base64.b64encode(IMG).decode()}], "usage": usage or OK_USAGE}


def err_body(status, code, message="boom"):
    return Resp(status, {"error": {"code": code, "message": message}})


@pytest.fixture
def net(monkeypatch):
    """Очередь ответов http_requests.post; calls — что реально отправили."""
    state = {"queue": [], "calls": []}

    def post(url, json=None, headers=None, timeout=None):
        state["calls"].append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        item = state["queue"].pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    monkeypatch.setattr(bot.http_requests, "post", post)
    monkeypatch.setattr(bot, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(bot, "OPENAI_IMAGE_RETRY_DELAY", 0)
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "g-test")
    alerts = []

    async def fake_notify(text):
        alerts.append(text)
    monkeypatch.setattr(bot, "notify_admins", fake_notify)
    monkeypatch.setattr(bot, "_last_openai_alert", {})
    state["alerts"] = alerts
    return state


# ---------- реестр ----------

def test_registry_new_providers():
    P = bot.IMAGE_PROVIDERS
    assert P["banana3"]["backend"] == "gemini" and P["banana3"]["model_id"] == "gemini-nano-banana-3"
    assert P["sunburst"]["backend"] == "openai" and P["sunburst"]["model_id"] == "gpt-image-2.6-sunburst"
    assert P["flare"]["backend"] == "openai" and P["flare"]["model_id"] == "gpt-image-2.6-flare"
    assert [P[k]["cmds"] for k in ("banana3", "sunburst", "flare")] == [["banana3"], ["sunburst"], ["flare"]]
    assert not any(P[k].get("restricted") for k in ("banana3", "sunburst", "flare"))
    cmds = [c for m in P.values() for c in m["cmds"]]
    assert len(cmds) == len(set(cmds))
    assert not set(cmds) & {"gptimage", "gpt25f", "gpt25s"}      # остались заглушками пула


def test_prices_present_for_every_provider():
    for k, m in bot.IMAGE_PROVIDERS.items():
        table = bot.GEMINI_IMAGE_PRICING if m["backend"] == "gemini" else bot.OPENAI_IMAGE_PRICING
        assert m["model_id"] in table, k


def test_openai_cost_from_usage():
    # замер 2026-12-13: 30 токенов текста + 1449 токенов картинки; $5/1M текст, $30/1M картинка
    assert bot.openai_image_cost("gpt-image-2.6-sunburst", OK_USAGE) == pytest.approx((30 * 5 + 1449 * 30) / 1e6)
    img_in = {"input_tokens": 1030, "input_tokens_details": {"image_tokens": 1000, "text_tokens": 30}, "output_tokens": 100}
    assert bot.openai_image_cost("gpt-image-2.6-flare", img_in) == pytest.approx((30 * 5 + 1000 * 8 + 100 * 30) / 1e6)
    assert bot.openai_image_cost("gpt-image-2.6-flare", {}) == 0


def test_price_text_includes_markup():
    t = bot.image_price_text("sunburst")
    assert t == "$0.048 (2K — $0.097)"
    assert bot.image_price_text("flare") == t
    assert bot.image_price_text("banana3") == bot.image_price_text("banana")


def test_banana3_thinking_medium_like_21():
    assert bot._gemini_thinking_level(bot.BANANA3_MODEL) == bot.BANANA_THINKING_LEVEL
    assert bot._gemini_thinking_level(bot.BANANA_DEFAULT_MODEL) == bot.BANANA_THINKING_LEVEL
    if bot.BANANA_THINKING_LEVEL == "medium":
        assert bot._gemini_thinking_level("gemini-3.1-flash-image") == "minimal"


# ---------- OpenAI: запрос и разбор ----------

def test_openai_success_request_and_info(net):
    net["queue"] = [Resp(200, ok_body())]
    image, error, label, info = run(bot._try_openai_image("A cat", provider_key="sunburst"))
    assert image == IMG and error is None and label == "GPT Image 2.6 Sunburst"
    call = net["calls"][0]
    assert call["url"] == bot.OPENAI_IMAGE_URL and call["headers"] == {"Authorization": "Bearer sk-test"}
    assert call["json"] == {"model": "gpt-image-2.6-sunburst", "prompt": "A cat", "size": "1024x1024", "quality": "medium",
                            "n": 1, "output_format": "jpeg", "moderation": bot.OPENAI_IMAGE_MODERATION}
    assert info["size"] == "1K" and info["ext"] == "jpg" and info["prompt_tokens"] == 30 and info["out_tokens"] == 1449
    assert info["cost"] == pytest.approx(bot.openai_image_cost("gpt-image-2.6-sunburst", OK_USAGE))


def test_openai_2k_size(net):
    net["queue"] = [Resp(200, ok_body())]
    run(bot._try_openai_image("A cat", provider_key="flare", size="2K"))
    assert net["calls"][0]["json"]["size"] == "2048x2048" and net["calls"][0]["json"]["model"] == "gpt-image-2.6-flare"


def test_openai_no_key_is_silent_none(net, monkeypatch):
    monkeypatch.setattr(bot, "OPENAI_API_KEY", "")
    assert run(bot._try_openai_image("A cat", provider_key="flare")) == (None, None, None, None)
    assert net["calls"] == []


def test_openai_moderation_block_is_refusal(net):
    net["queue"] = [err_body(400, "moderation_blocked")]
    assert run(bot._try_openai_image("x", provider_key="flare")) == (None, "__REFUSAL__", None, None)
    assert net["alerts"] == []


def test_openai_rate_limit_retries_then_ok(net):
    net["queue"] = [err_body(429, "rate_limit_exceeded"), Resp(200, ok_body())]
    image, error, *_ = run(bot._try_openai_image("x", provider_key="flare"))
    assert image == IMG and len(net["calls"]) == 2


def test_openai_rate_limit_twice_is_busy_message(net):
    net["queue"] = [err_body(429, "rate_limit_exceeded"), err_body(503, "")]
    image, error, *_ = run(bot._try_openai_image("x", provider_key="flare"))
    assert image is None and "перегружен" in error and net["alerts"] == []


def test_openai_account_problem_alerts_admin_with_cooldown(net):
    net["queue"] = [err_body(429, "insufficient_quota", "You exceeded your current quota"),
                    err_body(429, "insufficient_quota", "You exceeded your current quota"), err_body(401, "invalid_api_key")]
    for _ in range(3):
        image, error, *_ = run(bot._try_openai_image("x", provider_key="flare"))
        assert image is None and "недоступен" in error and "quota" not in error     # сырой текст поставщика пользователю не уходит
    # одна и та же причина — один алерт за кулдаун; другая причина (ключ) — отдельный
    assert len(net["alerts"]) == 2 and "insufficient_quota" in net["alerts"][0] and "invalid_api_key" in net["alerts"][1]
    assert len(net["calls"]) == 3


def test_openai_error_text_never_carries_key_fragment(net):
    net["queue"] = [err_body(401, "invalid_api_key", "Incorrect API key provided: sk-proj-ab*********wxyz. You can find your API key at https://x")]
    run(bot._try_openai_image("x", provider_key="flare"))
    assert net["alerts"] and "sk-proj" not in net["alerts"][0] and "wxyz" not in net["alerts"][0] and "sk-…" in net["alerts"][0]


def test_openai_timeout_not_retried(net):
    import requests
    net["queue"] = [requests.Timeout("slow")]
    image, error, *_ = run(bot._try_openai_image("x", provider_key="flare"))
    assert image is None and "Сетевая" in error and len(net["calls"]) == 1


def test_openai_other_400_is_human_text(net):
    net["queue"] = [err_body(400, "invalid_value", "Invalid size 'foo'")]
    image, error, *_ = run(bot._try_openai_image("x", provider_key="flare"))
    assert image is None and "foo" not in error and len(net["calls"]) == 1


def test_openai_garbage_200(net):
    net["queue"] = [Resp(200, {"data": []})]
    image, error, *_ = run(bot._try_openai_image("x", provider_key="flare"))
    assert image is None and "некорректный" in error


# ---------- маршрутизация generate_image_with_error ----------

def test_generate_routes_openai_and_records_out_tokens(monkeypatch):
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: "sunburst")
    seen, recorded = {}, []

    async def fake_try(prompt, *, provider_key, size):
        seen.update(prompt=prompt, provider_key=provider_key, size=size)
        return IMG, None, "GPT Image 2.6 Sunburst", {"size": size, "ext": "jpg", "cost": 0.0436, "prompt_tokens": 30,
                                                      "thoughts": 0, "out_tokens": 1449}
    monkeypatch.setattr(bot, "_try_openai_image", fake_try)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: recorded.append((a, k)))
    image, err, provider, meta = run(bot.generate_image_with_error("a cat", 5, size="2K"))
    assert image == IMG and err is None and meta == {"size": "2K", "ext": "jpg"}
    assert seen == {"prompt": "a cat", "provider_key": "sunburst", "size": "2K"}
    (args, kwargs), = recorded
    assert args[:3] == ("image", "sunburst", "image_2k") and kwargs["out"] == 1449 and kwargs["inp"] == 30 and kwargs["thinking"] == 0


def test_generate_gemini_record_unchanged(monkeypatch):
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: "banana3")
    recorded = []

    async def fake_try(prompt, *, provider_key, size):
        assert provider_key == "banana3"
        return IMG, None, "Nano Banana 3", {"size": size, "ext": "jpg", "cost": 0.04, "prompt_tokens": 26, "thoughts": 467}
    monkeypatch.setattr(bot, "_try_gemini_image", fake_try)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: recorded.append((a, k)))
    run(bot.generate_image_with_error("a cat", 5))
    (args, kwargs), = recorded
    assert args[:3] == ("image", "banana3", "image") and kwargs["out"] == 467 and kwargs["thinking"] == 467


def test_generate_openai_refusal_rewrites_once(monkeypatch):
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: "flare")
    prompts = []

    async def fake_try(prompt, *, provider_key, size):
        prompts.append(prompt)
        if len(prompts) == 1:
            return None, "__REFUSAL__", None, None
        return IMG, None, "GPT Image 2.6 Flare", {"size": size, "ext": "jpg", "cost": 0.04, "prompt_tokens": 30, "thoughts": 0, "out_tokens": 1449}

    async def fake_rewrite(p):
        return "A softer " + p
    monkeypatch.setattr(bot, "_try_openai_image", fake_try)
    monkeypatch.setattr(bot, "_rewrite_prompt", fake_rewrite)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: None)
    image, err, *_ = run(bot.generate_image_with_error("scary", 5))
    assert image == IMG and prompts == ["scary", "A softer scary"]


def test_generate_free_still_blocked(monkeypatch):
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: None)
    image, err, *_ = run(bot.generate_image_with_error("a cat", 5))
    assert image is None and err == bot.FREE_NO_IMAGES_MSG


def test_banana3_request_goes_to_its_model(net):
    body = {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(IMG).decode()}}]}}],
            "usageMetadata": {"promptTokenCount": 26, "thoughtsTokenCount": 467}}
    net["queue"] = [Resp(200, body)]
    image, error, label, info = run(bot._try_gemini_image("A cat", provider_key="banana3", size="2K"))
    assert image == IMG and label == "Nano Banana 3" and info["size"] == "2K"
    assert net["calls"][0]["url"].endswith("/models/gemini-nano-banana-3:generateContent")
    assert net["calls"][0]["json"]["generationConfig"]["imageConfig"] == {"imageSize": "2K"}
    assert info["cost"] == pytest.approx(0.0504 + (467 * 7.5 + 26 * 1.5) / 1e6)
