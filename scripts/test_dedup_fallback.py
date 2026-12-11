"""Дедупликация без пула (2026-12-11, ТЗ pool-gone): только нативные модели Google, собственного фолбэка нет. Без сети.

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python3 -m pytest scripts/test_dedup_fallback.py -q
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import dedup_memory as dm  # noqa: E402

UNAVAILABLE = ("Gemini models are currently unavailable on this service. Retrying will not help; do not retry "
               "this request and use another model.")


def make_exc(status, text):
    req = httpx.Request("POST", "http://pool/v1/messages")
    resp = httpx.Response(status, request=req, json={"error": {"message": text}})
    cls = {400: anthropic.BadRequestError}.get(status, anthropic.InternalServerError)
    return cls(text, response=resp, body={"error": {"message": text}})


def ok_resp(model, facts):
    import json
    return SimpleNamespace(model=model, stop_reason="end_turn",
                           content=[SimpleNamespace(type="text", text=json.dumps({"facts": facts}, ensure_ascii=False))],
                           usage=SimpleNamespace(input_tokens=100, output_tokens=50, cache_creation_input_tokens=0,
                                                 cache_read_input_tokens=0, cache_creation=None))


class FakeClient:
    def __init__(self, exc=None):
        self.calls, self.exc = [], exc
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw["model"])
        if self.exc:
            raise self.exc
        return ok_resp(kw["model"], ["Любит котов"])


@pytest.fixture
def native(monkeypatch):
    calls = []
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(dm, "_native_create", lambda **kw: calls.append(kw["model"]) or ok_resp(kw["model"], ["Любит котов"]))
    return calls


def groups(n=2):
    return [dm.Group(dm.GroupKey(i, "private", None, "long"), [10 * i, 10 * i + 1],
                     ["Любит котов", "Обожает котов"], None) for i in range(1, n + 1)]


FLASH = "google-direct/gemini-3.8-flash"
NEON = "google-direct/gemini-4-neon"


def test_aliases_and_prices():
    assert dm.MODEL_ALIASES == {"flash_g": FLASH, "argon_g": "google-direct/gemini-4-argon", "neon_g": NEON,
                                "lite": "google-direct/gemini-3.1-flash-lite"}
    assert dm.NATIVE_ALIASES == dm.MODEL_ALIASES
    assert dm.NATIVE_FALLBACK == {}                                      # пары через пул убраны
    for mid in dm.MODEL_ALIASES.values():
        assert mid in dm.PRICING and dm.is_native(mid) and mid in dm.THINKING_HEADROOM and mid in dm.THINKING_EST


def test_native_model_chosen_directly(native):
    client = FakeClient()
    res = list(dm.run_llm(groups(1), NEON, client))
    assert res[0].status == "ok" and client.calls == [] and native == [NEON]
    assert res[0].model_used == NEON


def test_google_error_is_error_without_fallback(native, monkeypatch):
    """Ошибка Google — ошибка группы (подмены другой моделью нет): прогон идёт дальше, группа не применяется."""
    def boom(**kw):
        raise make_exc(503, "overloaded")
    monkeypatch.setattr(dm, "_native_create", boom)
    res = list(dm.run_llm(groups(2), FLASH, FakeClient(), state={}))
    assert [r.status for r in res] == ["error", "error"]


@pytest.mark.parametrize("model", ["gpt-6-luna", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon"])
def test_pool_models_are_refused(native, model):
    """Не нативная модель: пула нет — группа в ошибку, вызова в Google нет."""
    res = list(dm.run_llm(groups(1), model, FakeClient(make_exc(503, "down")), state={}))
    assert res[0].status == "error" and native == []


def test_make_client_needs_google_key_not_pool_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "pool-key")
    with pytest.raises(dm.DedupEnvError) as e:
        dm.make_client()
    assert "GEMINI_API_KEY" in str(e.value) and "ANTHROPIC" not in str(e.value)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    client = dm.make_client()                                            # ключ пула не нужен
    with pytest.raises(dm.DedupEnvError):
        client.messages.create(model="gemini-4-neon")


def test_run_file_name_has_no_slash(tmp_path):
    """id нативной модели содержит «/»: журнал прогона не должен молча теряться (путь в несуществующий подкаталог)."""
    res = dm.GroupResult(dm.GroupKey(1, "private", None, "long"), [1, 2], ["a", "b"], ["a"], None, "ok")
    path = dm.save_run(FLASH, [res], runs_dir=tmp_path / "runs")
    assert path is not None and path.exists() and path.parent == tmp_path / "runs" and "/" not in path.name
    assert "google-direct_gemini-3.8-flash" in path.name
