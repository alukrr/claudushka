"""x-session-id у вызовов пула (issue #35, docs/claude/prompt-cache.md → «Неявный кэш Gemini у пула»).

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_pool_session_id.py -q
"""
import asyncio
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

CARBON, NEON = bot.MODELS["carbon"]["id"], bot.MODELS["neon"]["id"]
LUNA = bot.MODELS["luna"]["id"]
CHAT = -1001234567890
USER = 987654321


class FakeSdk:
    def __init__(self):
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(model=kw["model"], content=[SimpleNamespace(type="text", text="ok")], stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(bot, "POOL_SESSION_SALT", "test-salt")
    monkeypatch.setattr(bot, "_track_response", lambda *a, **k: None)
    monkeypatch.setattr(bot, "_fallback_until", {})
    tok = bot.usage_ctx.set((CHAT, "group", USER))
    yield
    bot.usage_ctx.reset(tok)


def test_header_on_pool_call_not_on_google(monkeypatch):
    sdk = FakeSdk()
    bot._messages_create(sdk, {"model": CARBON, "max_tokens": 10, "messages": []})
    assert re.fullmatch(r"[0-9a-f]{16}", sdk.calls[0]["extra_headers"]["x-session-id"])
    native_calls = []
    monkeypatch.setattr(bot, "google_native_create", lambda **kw: native_calls.append(kw) or "g")
    assert bot._messages_create(sdk, {"model": "google-direct/gemini-4-neon", "messages": []}) == "g"
    assert "extra_headers" not in native_calls[0] and len(sdk.calls) == 1


def test_value_stable_per_chat_and_lane_and_contains_no_ids():
    a = bot.pool_session_id(CHAT, "dialog")
    assert a == bot.pool_session_id(CHAT, "dialog")                      # стабильно: кэш срабатывает со второго запроса
    assert a != bot.pool_session_id(CHAT, "should_search")               # диалог и служебка разведены
    assert a != bot.pool_session_id(CHAT - 1, "dialog")                  # чаты разведены
    assert bot.pool_session_id(CHAT, "dialog_fallback") == a             # звено фолбэка — та же полоса
    for v in (a, bot.pool_session_id(USER, "dialog"), bot.pool_session_id(None, "aux")):
        assert len(v) == 16 and str(abs(CHAT)) not in v and str(USER) not in v and "claudushka" not in v
    old = bot.POOL_SESSION_SALT
    bot.POOL_SESSION_SALT = "другая-соль"
    try:
        assert bot.pool_session_id(CHAT, "dialog") != a                  # соль влияет: без неё id не восстановить перебором
    finally:
        bot.POOL_SESSION_SALT = old


def test_activity_shares_dialog_session_other_lanes_do_not():
    d = bot.pool_session_id(CHAT, "dialog")
    assert bot.pool_session_id(CHAT, "activity") == d == bot.pool_session_id(CHAT, "activity_fallback")
    assert bot.pool_session_id(CHAT, "/review") != d and bot.pool_session_id(CHAT, "should_search") != d
    assert bot.pool_session_id(CHAT + 1, "activity") != d


def test_no_salt_falls_back_to_token_derived_key(monkeypatch):
    monkeypatch.setattr(bot, "POOL_SESSION_SALT", "")
    v = bot.pool_session_id(CHAT, "dialog")
    assert len(v) == 16 and v == bot.pool_session_id(CHAT, "dialog") and bot.TELEGRAM_BOT_TOKEN not in v


def test_chat_comes_from_usage_ctx_not_from_caller():
    sdk = FakeSdk()
    bot._messages_create(sdk, {"model": CARBON, "messages": []})
    first = sdk.calls[0]["extra_headers"]["x-session-id"]
    tok = bot.usage_ctx.set((CHAT - 5, "group", USER))
    try:
        bot._messages_create(sdk, {"model": CARBON, "messages": []})
    finally:
        bot.usage_ctx.reset(tok)
    assert sdk.calls[1]["extra_headers"]["x-session-id"] != first
    tok = bot.usage_ctx.set(None)
    try:
        bot._messages_create(sdk, {"model": CARBON, "messages": []})      # джоб без чата — не падает
    finally:
        bot.usage_ctx.reset(tok)
    assert len(sdk.calls[2]["extra_headers"]["x-session-id"]) == 16


def test_call_claude_dialog_and_sync_create_aux_get_different_sessions(monkeypatch):
    sdk = FakeSdk()
    monkeypatch.setattr(bot, "client_noretry", sdk)
    monkeypatch.setattr(bot, "client", sdk)
    asyncio.run(bot.call_claude(None, CHAT, label="диалог", usage_label="dialog", model=CARBON, max_tokens=300, system="s", messages=[]))
    asyncio.run(bot.call_claude(None, CHAT, label="диалог", usage_label="dialog", model=CARBON, max_tokens=300, system="s", messages=[]))
    bot.sync_create(label="should_search", model=LUNA, max_tokens=300, system="s2", messages=[])
    bot.sync_create(label="extract_memory", model=LUNA, max_tokens=300, system="s3", messages=[])
    sids = [c["extra_headers"]["x-session-id"] for c in sdk.calls]
    assert sids[0] == sids[1] and len({sids[0], sids[2], sids[3]}) == 3
    assert sids[0] == bot.pool_session_id(CHAT, "dialog") and sids[2] == bot.pool_session_id(CHAT, "should_search")
    assert bot.pool_lane.get() == "aux"                                     # контекст после вызова возвращён


def test_fallback_link_keeps_same_header(monkeypatch):
    """Carbon 529 → Neon пула: заголовок тот же (полоса та же), у Neon он безвреден."""
    import anthropic
    import httpx2
    sdk = FakeSdk()
    orig = sdk._create

    def create(**kw):
        if kw["model"] == CARBON:
            sdk.calls.append(kw)
            raise anthropic.APIStatusError("x", response=httpx2.Response(529, request=httpx2.Request("POST", "http://x")), body=None)
        return orig(**kw)
    sdk.messages = SimpleNamespace(create=create)
    monkeypatch.setattr(bot, "client", sdk)
    monkeypatch.setattr(bot, "_fire", lambda c: c.close())
    monkeypatch.setattr(bot, "FALLBACK_PRIMARY_DELAYS", (0,))
    bot.sync_create(label="dialog", model=CARBON, max_tokens=300, system="s", messages=[])
    heads = {c["model"]: c["extra_headers"]["x-session-id"] for c in sdk.calls}
    assert heads[CARBON] == heads[NEON]


def test_single_place_sets_the_header():
    """Заголовок ставит только _messages_create: других вызовов SDK пула в bot.py нет (claude_search — Claude API, не пул)."""
    src = (Path(bot.__file__)).read_text(encoding="utf-8")
    assert src.count('"x-session-id"') == 1
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#") and '"""' not in l)
    fn = code[code.index("def _messages_create"):]
    fn = fn[:fn.index("\n\n\n")]
    assert code.count("sdk_client.messages.create(") == fn.count("sdk_client.messages.create(") == 2   # с заголовком и без (флаг POOL_SESSION_ID=0)
    assert "client_noretry.messages.create(" not in code and " client.messages.create(**" not in code


def test_flag_off_sends_no_header(monkeypatch):
    """POOL_SESSION_ID=0 — заголовка нет (A/B на стенде, откат), по умолчанию включён."""
    monkeypatch.setattr(bot, "POOL_SESSION_ID", False)
    sdk = FakeSdk()
    bot._messages_create(sdk, {"model": CARBON, "messages": []})
    assert "extra_headers" not in sdk.calls[0]
    monkeypatch.setattr(bot, "POOL_SESSION_ID", True)
    bot._messages_create(sdk, {"model": CARBON, "messages": []})
    assert "x-session-id" in sdk.calls[1]["extra_headers"]
    assert bot.POOL_SESSION_ID in (True, False) and os.environ.get("POOL_SESSION_ID", "1") != "0"   # дефолт в окружении тестов — включён
