"""Claude Opus 5.6 и Sonnet 5.6 — модели платного чата (v3.13.0, docs/claude/tz-claude-56.md): реестр и цены, параметры вызова, повтор при
съеденном рассуждениями лимите, цепочки и отказ, команды. Без сети.

    TELEGRAM_BOT_TOKEN=x python -m pytest scripts/test_claude_56.py -q
"""
import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

HAIKU, SONNET, OPUS, ARGON, NEON, LITE = (bot.MODELS[k]["id"] for k in ("haiku", "sonnet", "opus", "argon_g", "neon_g", "lite"))
HI = [{"role": "user", "content": "hi"}]
ADAPTIVE = {"type": "adaptive"}


def run(coro):
    return asyncio.run(coro)


def resp(model, text="ok", stop="end_turn", thinking=0):
    return SimpleNamespace(model=model, content=[SimpleNamespace(type="text", text=text)] if text else [], stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5,
                                                 output_tokens_details=SimpleNamespace(thinking_tokens=thinking)))


# --- реестр и цены ----------------------------------------------------------------------------------------------

def test_registry():
    assert (SONNET, OPUS) == ("claude-sonnet-5-6", "claude-opus-5-6")
    assert list(bot.MODELS)[:3] == ["haiku", "sonnet", "opus"]                      # в /models группа Claude идёт подряд
    for key, price in (("sonnet", (2.0, 10.0)), ("opus", (4.0, 20.0))):
        m = bot.MODELS[key]
        assert (m["in"], m["out"]) == price and m["lane"] == "anthropic" and m["provider"] == "anthropic"
        assert m["thinking_always"] and m["effort"] and m["context"] == 1_000_000 and m["exhausted_retry_level"] == "low"
        assert "tier_threshold" not in m and "restricted" not in m and m["thinking_headroom"] == 8000
    assert bot.display_price(bot.MODELS["opus"]) == pytest.approx((4.4, 22.0))
    assert bot.display_price(bot.MODELS["sonnet"]) == pytest.approx((2.2, 11.0))
    assert bot.DEFAULT_MODEL_ID == HAIKU and bot.PAID_DEFAULT_MODEL_KEY == "argon_g" and bot.FREE_MODEL_KEYS == ("haiku",)


@pytest.mark.parametrize("model,p_in,p_out", [(SONNET, 2.0, 10.0), (OPUS, 4.0, 20.0)])
def test_cost_with_cache_and_no_long_prompt_tier(model, p_in, p_out):
    cost = bot.calc_llm_cost(model, 1_000_000, 1_000_000, cache_write_5m=1_000_000, cache_write_1h=1_000_000, cache_read=1_000_000)
    assert cost == pytest.approx(p_in * (1 + 1.25 + 2.0 + 0.05) + p_out)
    assert bot.calc_llm_cost(model, 150_000, 0) == pytest.approx(0.15 * p_in)


def test_max_tokens_stay_below_sdk_nonstreaming_limit():
    """SDK без явного timeout отклоняет нестриминговый запрос с max_tokens > 21333 (ожидаемое время > 10 мин).
    Самый большой видимый бюджет ответа моделью чата — 4096 (диалог, документ); режим разработчика передаёт свой timeout; обзоры идут на Argon."""
    assert bot.out_tokens(OPUS, 4096) <= 128_000 // 6


# --- параметры вызова -------------------------------------------------------------------------------------------

def test_aux_and_dialog_params(monkeypatch):
    monkeypatch.setattr(bot, "CLAUDE_DIALOG_EFFORT", "high")
    monkeypatch.setattr(bot, "HAIKU_DIALOG_EFFORT", "low")
    for m in (SONNET, OPUS):
        assert bot.aux_params(m) == {"thinking": ADAPTIVE, "output_config": {"effort": "low"}}     # disabled у 5.6 → 400
        assert bot.dialog_params(m) == {"thinking": ADAPTIVE, "output_config": {"effort": "high"}}
    assert bot.aux_params(HAIKU)["thinking"] == {"type": "disabled"}
    assert bot.dialog_params(HAIKU)["output_config"] == {"effort": "low"}


@pytest.mark.parametrize("env,expected", [(None, "medium"), ("high", "high"), (" LOW ", "low"), ("max", "medium")])
def test_claude_dialog_effort_env(env, expected):
    import subprocess
    e = {**os.environ, "PYTHONPATH": str(Path(bot.__file__).parent)}
    e.pop("CLAUDE_DIALOG_EFFORT", None)
    if env is not None:
        e["CLAUDE_DIALOG_EFFORT"] = env
    code = ("from pathlib import Path\n_m = Path.mkdir\n"
            "Path.mkdir = lambda s, *a, **k: None if s.as_posix() == '/app/data' else _m(s, *a, **k)\n"
            "import bot\nprint(bot.CLAUDE_DIALOG_EFFORT)")
    out = subprocess.run([sys.executable, "-c", code], env=e, capture_output=True, text=True, check=True)
    assert out.stdout.strip().splitlines()[-1] == expected


def test_kwargs_opus_to_haiku_gets_haiku_params():
    kw = dict(model=OPUS, max_tokens=bot.out_tokens(OPUS, 100), messages=HI, **bot.dialog_params(OPUS))
    out = bot.kwargs_for_model(kw, HAIKU)
    assert out["output_config"] == {"effort": bot.HAIKU_DIALOG_EFFORT} and out["max_tokens"] == bot.out_tokens(HAIKU, 100)


def test_kwargs_haiku_aux_to_opus_drops_disabled_and_sampling():
    kw = dict(model=HAIKU, max_tokens=100, messages=HI, temperature=0.5, top_p=0.9, top_k=3, **bot.aux_params())
    out = bot.kwargs_for_model(kw, OPUS)
    assert out["thinking"] == ADAPTIVE and out["output_config"] == {"effort": bot.CLAUDE_DIALOG_EFFORT}
    assert not {"temperature", "top_p", "top_k", "thinking_level"} & out.keys()


def test_kwargs_argon_to_sonnet_and_back():
    kw = dict(model=ARGON, max_tokens=bot.out_tokens(ARGON, 100), messages=HI, thinking_level="low")
    out = bot.kwargs_for_model(kw, SONNET)
    assert out["thinking"] == ADAPTIVE and out["output_config"] == {"effort": bot.CLAUDE_DIALOG_EFFORT} and "thinking_level" not in out
    back = bot.kwargs_for_model(dict(model=SONNET, max_tokens=9000, messages=HI, **bot.dialog_params(SONNET)), NEON)
    assert not {"thinking", "output_config", "thinking_level"} & back.keys()


def test_kwargs_own_thinking_level_becomes_effort():
    kw = dict(model=OPUS, max_tokens=9000, messages=HI, thinking_level="low", **bot.dialog_params(OPUS))
    out = bot.kwargs_for_model(kw, OPUS)
    assert out["output_config"] == {"effort": "low"} and "thinking_level" not in out and out["thinking"] == ADAPTIVE
    assert bot.kwargs_for_model(out, OPUS) == out                                  # base → звено той же модели: effort не теряется
    assert kw["output_config"] == {"effort": bot.CLAUDE_DIALOG_EFFORT}             # исходный словарь не меняется


def test_long_prompt_is_trimmed_only_for_haiku():
    messages = [{"role": "user" if i % 2 == 0 else "assistant", "content": "я" * 30_000} for i in range(11)]
    kw = dict(model=OPUS, max_tokens=9000, messages=messages)
    assert bot.estimate_prompt_tokens(None, messages) > bot.CLAUDE_TIER_GUARD_TOKENS
    for m in (OPUS, SONNET):
        assert bot.kwargs_for_model({**kw, "model": m}, m)["messages"] == messages
    assert len(bot.kwargs_for_model(kw, HAIKU)["messages"]) < len(messages)


# --- повтор при съеденном лимите --------------------------------------------------------------------------------

@pytest.fixture
def lane(monkeypatch):
    calls, answers, tracked = [], [], []
    bot._fallback_until.clear()
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", True)
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "key")
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "gkey")
    monkeypatch.setattr(bot, "_track_response", lambda m, r, label="aux": tracked.append((m, label)))

    def claude(*, retries=0, **kw):
        calls.append(kw)
        return answers.pop(0)

    def google(*, retries=0, **kw):
        calls.append(kw)
        return resp(kw["model"])
    monkeypatch.setattr(bot, "claude_api_create", claude)
    monkeypatch.setattr(bot, "google_native_create", google)
    yield calls, answers, tracked
    bot._fallback_until.clear()


def _call(model, **params):
    return run(bot.call_claude(None, None, label="диалог chat=1", usage_label="dialog", model=model,
                               max_tokens=bot.out_tokens(model, 4096), messages=HI, **params))


@pytest.mark.parametrize("model", [SONNET, OPUS])
def test_exhausted_limit_retries_once_with_effort_low(lane, model, caplog):
    calls, answers, tracked = lane
    answers += [resp(model, "", "max_tokens", 12096), resp(model, "", "max_tokens", 12096)]
    assert bot.response_text(_call(model, **bot.dialog_params(model))) == ""
    assert len(calls) == 2 and calls[0]["output_config"] == {"effort": bot.CLAUDE_DIALOG_EFFORT}
    assert calls[1]["output_config"] == {"effort": "low"} and calls[1]["thinking"] == ADAPTIVE and "thinking_level" not in calls[1]
    assert calls[1]["max_tokens"] == calls[0]["max_tokens"] and tracked == [(model, "dialog"), (model, "dialog")]
    assert "повтор с effort=low" in caplog.text and "thinkingLevel" not in caplog.text


def test_no_retry_when_effort_already_low(lane):
    calls, answers, _ = lane
    answers += [resp(OPUS, "", "max_tokens", 12096)]
    _call(OPUS, **bot.aux_params(OPUS))
    assert len(calls) == 1


# --- цепочки и отказ --------------------------------------------------------------------------------------------

def test_chains(monkeypatch):
    monkeypatch.setattr(bot, "FALLBACK_ENABLED", True)
    monkeypatch.setattr(bot, "CLAUDE_API_KEY", "key")
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "gkey")
    assert bot.fallback_chain(OPUS) == [ARGON, HAIKU] and bot.fallback_chain(SONNET) == [NEON, HAIKU]
    assert all(OPUS not in c and SONNET not in c for c in bot.FALLBACK_CHAINS.values())   # на дорогой Claude никто не переключается


@pytest.mark.parametrize("model,nxt", [(OPUS, ARGON), (SONNET, NEON)])
def test_refusal_goes_to_google(lane, model, nxt):
    calls, answers, tracked = lane
    answers += [resp(model, "", "refusal")]
    r = _call(model, **bot.dialog_params(model))
    assert r.model == nxt and [c["model"] for c in calls] == [model, nxt]
    assert not {"thinking", "output_config"} & calls[1].keys()
    assert tracked == [(model, "dialog_refused"), (nxt, "dialog_fallback")] and not bot._fallback_until


# --- команды и тариф --------------------------------------------------------------------------------------------

class Msg:
    def __init__(self):
        self.sent = []

    async def reply_text(self, text, **k):
        self.sent.append(text)


def make_update():
    m = Msg()
    return SimpleNamespace(effective_user=SimpleNamespace(id=5), effective_message=m,
                           effective_chat=SimpleNamespace(id=5, type="private")), m


def _setup(monkeypatch, tier):
    writes, probes = [], []

    async def probe(*a, **k):
        probes.append(a[-1])
    monkeypatch.setattr(bot, "chat_tier", lambda c: tier)
    monkeypatch.setattr(bot, "is_admin", lambda c: False)
    monkeypatch.setattr(bot.db, "set_chat_model_db", lambda c, m: writes.append(m))
    monkeypatch.setattr(bot, "_chat_display", lambda u, c: (True, "этот диалог"))
    monkeypatch.setattr(bot, "_probe_model", probe)
    return writes, probes


@pytest.mark.parametrize("cmd,model,label", [("cmd_opus", OPUS, "Opus 5.6"), ("cmd_sonnet", SONNET, "Sonnet 5.6")])
def test_commands_select_model_in_paid_chat(monkeypatch, cmd, model, label):
    writes, probes = _setup(monkeypatch, "paid")
    upd, m = make_update()
    run(getattr(bot, cmd)(upd, SimpleNamespace(args=[], bot=None)))
    assert writes == [model] and probes == [model] and label in m.sent[-1]
    monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d=None: model)
    assert bot.get_chat_model(5) == model


@pytest.mark.parametrize("cmd,model", [("cmd_opus", OPUS), ("cmd_sonnet", SONNET)])
def test_free_chat_cannot_select(monkeypatch, cmd, model):
    writes, probes = _setup(monkeypatch, "free")
    upd, m = make_update()
    run(getattr(bot, cmd)(upd, SimpleNamespace(args=[], bot=None)))
    assert writes == [] and probes == [] and "платном режиме" in m.sent[-1]
    monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d=None: model)
    assert bot.get_chat_model(5) == HAIKU


def test_fable_stub_and_registration_and_help():
    upd, m = make_update()
    run(bot.cmd_claude_gone(upd, None))
    assert "Fable" in m.sent[0] and "/opus" in m.sent[0] and "/sonnet" in m.sent[0] and "/haiku" in m.sent[0]
    src = Path(bot.__file__).read_text(encoding="utf-8")
    for line in ('CommandHandler("opus", cmd_opus)', 'CommandHandler("sonnet", cmd_sonnet)', 'CommandHandler("fable", cmd_claude_gone)'):
        assert line in src
    assert "/opus" in bot.USER_HELP and "$4.4/$22" in bot.ADMIN_HELP and "$2.2/$11" in bot.ADMIN_HELP
    assert "opus → argon_g → haiku" in bot.ADMIN_HELP and "sonnet → neon_g → haiku" in bot.ADMIN_HELP
    assert "/opus" in bot.SETTINGS["model"].cmd and bot.SETTINGS["model"].validate("opus") is None


def test_models_listing(monkeypatch):
    _setup(monkeypatch, "paid")
    monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d=None: OPUS)
    monkeypatch.setattr(bot, "_tier_label", lambda c: "платный")
    monkeypatch.setattr(bot, "_search_status_line", lambda c: "")
    monkeypatch.setattr(bot, "get_chat_image_provider", lambda c: None)
    upd, m = make_update()
    run(bot.cmd_models(upd, SimpleNamespace(args=[], bot=None)))
    text = m.sent[0]
    assert text.index("Claude напрямую") < text.index("/haiku") < text.index("/sonnet") < text.index("/opus") < text.index("Gemini напрямую")
    assert "▸ /opus" in text and "$4.4/$22" in text and "$2.2/$11" in text
