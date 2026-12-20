"""Экран «Память» мини-приложения (issue #29, docs/claude/miniapp.md). Без сети, во временной SQLite.

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_miniapp_memory.py -q
"""
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
import db  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
Path.mkdir = _orig_mkdir

TOKEN = "123456:TEST-FAKE-TOKEN"
ADMIN, CHAT_ADMIN, ANN, BOB = 1, 2, 3, 4
G1, G2, G_UNKNOWN = -1001000000001, -1001000000002, -1001999999999
SECRET = "СЕКРЕТ-ФАКТ"


def auth(user_id):
    fields = {"auth_date": str(int(time.time())), "query_id": "AAH",
              "user": json.dumps({"id": user_id, "first_name": "Тест"}, ensure_ascii=False)}
    dcs = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    return {"Authorization": "tma " + urlencode({**fields, "hash": hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()})}


def fact_id(text):
    c = db.get_conn()
    try:
        return c.execute("SELECT id FROM memory WHERE fact = ?", (text,)).fetchone()[0]
    finally:
        c.close()


def facts():
    c = db.get_conn()
    try:
        return sorted(r[0] for r in c.execute("SELECT fact FROM memory"))
    finally:
        c.close()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    c = db.get_conn()
    for g, n, banned in ((G1, "Группа 1", 0), (G2, "Бан", 1)):
        c.execute("INSERT INTO allowed_chats (chat_id, name, status, banned) VALUES (?, ?, 'approved', ?)", (g, n, banned))
    c.commit()
    c.close()
    for uid, name in ((ADMIN, "Админ"), (CHAT_ADMIN, "Админ чата"), (ANN, "Анна"), (BOB, "Боб")):
        db.get_or_create_user(uid, f"u{uid}", name)
    db.add_chat_manager(G1, CHAT_ADMIN, ADMIN)
    db.add_memory_facts(ANN, ["анна в группе", "анна вторая"], "group", G1)
    db.add_memory_facts(ANN, ["анна временное"], "group", G1, tier="medium", expires_at=int(time.time()) + 86400)
    db.add_memory_facts(ANN, ["анна просроченное"], "group", G1, tier="medium", expires_at=int(time.time()) - 10)
    db.add_memory_facts(ANN, ["анна в личке"], "private", None)
    db.add_memory_facts(ANN, ["анна в другой группе"], "group", G2)
    db.add_memory_facts(BOB, ["боб в группе"], "group", G1)
    db.apply_profile_ops([("set", ANN, "group", G1, "city", "Гамбург"), ("set", ANN, "private", 0, "city", "Берлин")])
    monkeypatch.setattr(bot, "TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(bot, "is_admin", lambda uid: uid == ADMIN)
    bot._ma_cache.clear()
    return TestClient(bot.build_miniapp())


def card(env, chat=G1, uid=ANN, **kw):
    return env.get(f"/api/memory/{chat}/users/{uid}", headers=auth(ADMIN), **kw)


# ---------- доступ ----------

def _memory_routes(app):
    out = []
    for r in app.routes:
        if r.path.startswith("/api/memory"):
            path = re.sub(r"\{chat_id\}", str(G1), r.path)
            path = re.sub(r"\{target_id\}", str(ANN), path).replace("{field}", "city")
            if "{fact_id}" in path:
                path = path.replace("{fact_id}", str(fact_id("анна в группе")))
            out += [(m, path) for m in r.methods]
    return out


@pytest.mark.parametrize("uid", [CHAT_ADMIN, ANN, 999])
def test_every_memory_route_is_bot_admin_only(env, uid):
    """Перебор ВСЕХ маршрутов /api/memory — новый эндпоинт без проверки этот тест уронит. Тело и без тела: 403 раньше разбора."""
    routes = _memory_routes(env.app)
    assert len(routes) == 7
    before = facts(), db.get_profile(ANN, "group", G1)
    for method, path in routes:
        for kw in ({}, {"json": {"text": "x", "value": "x"}}, {"content": b"{broken"}):
            r = env.request(method, path, headers=auth(uid), **kw)
            assert r.status_code == 403, (method, path, kw)
            assert "анна" not in r.text and "Гамбург" not in r.text
        assert env.request(method, path).status_code == 401
    assert (facts(), db.get_profile(ANN, "group", G1)) == before


def test_bot_functions_check_admin_too(env):
    import asyncio
    for coro in (bot._ma_memory_chats(CHAT_ADMIN), bot._ma_memory_users(CHAT_ADMIN, G1), bot._ma_memory_card(CHAT_ADMIN, G1, ANN, 0),
                 bot._ma_memory_fact_delete(CHAT_ADMIN, G1, ANN, 1), bot._ma_memory_profile_set(CHAT_ADMIN, G1, ANN, "city", "x")):
        with pytest.raises(bot.MiniappError) as e:
            asyncio.run(coro)
        assert e.value.status == 403


def test_flag_in_chat_list(env, monkeypatch):
    assert env.get("/api/chats", headers=auth(ANN)).json()["can_view_memory"] is False

    async def chats(uid):
        return []
    monkeypatch.setattr(bot, "_ma_chats", chats)
    assert env.get("/api/chats", headers=auth(ADMIN)).json()["can_view_memory"] is True


# ---------- чтение ----------

def test_chats_and_users(env):
    d = env.get("/api/memory/chats", headers=auth(ADMIN)).json()
    assert [(c["id"], c["banned"]) for c in d["chats"]] == [(0, False), (G2, True), (G1, False)]
    u = env.get(f"/api/memory/{G1}/users", headers=auth(ADMIN)).json()["users"]
    assert u == [{"user_id": ANN, "name": "Анна", "facts": 3}, {"user_id": BOB, "name": "Боб", "facts": 1}]
    p = env.get("/api/memory/0/users", headers=auth(ADMIN)).json()["users"]
    assert p == [{"user_id": ANN, "name": "Анна", "facts": 1}]


def test_user_with_profile_only_is_listed(env):
    db.apply_profile_ops([("set", BOB, "private", 0, "city", "Киль")])
    p = env.get("/api/memory/0/users", headers=auth(ADMIN)).json()["users"]
    assert {"user_id": BOB, "name": "Боб", "facts": 0} in p


def test_card_scopes(env):
    db.add_profile_proposals(ANN, "group", G1, [{"field": "profession", "value": "врач"}])
    d = card(env).json()
    assert sorted(f["text"] for f in d["facts"]) == sorted(["анна вторая", "анна временное", "анна в группе"]) and d["total"] == 3
    medium = next(f for f in d["facts"] if f["tier"] == "medium")
    assert medium["expires"] and medium["created"]
    assert [f["key"] for f in d["profile"]] == list(db.PROFILE_FIELDS)
    assert next(f for f in d["profile"] if f["key"] == "city")["value"] == "Гамбург"
    assert [(p["label"], p["value"]) for p in d["pending"]] == [(db.PROFILE_LABELS["profession"], "врач")]
    pr = card(env, chat=0).json()      # личка: только личные строки и личный профиль
    assert [f["text"] for f in pr["facts"]] == ["анна в личке"] and pr["pending"] == []
    assert next(f for f in pr["profile"] if f["key"] == "city")["value"] == "Берлин"


def test_card_paging_unknown_and_errors(env, monkeypatch):
    monkeypatch.setattr(bot, "MEMORY_PAGE", 2)
    first, rest = card(env).json(), card(env, params={"offset": 2}).json()
    assert len(first["facts"]) == 2 and len(rest["facts"]) == 1 and rest["total"] == 3
    assert not {f["id"] for f in first["facts"]} & {f["id"] for f in rest["facts"]}
    unknown = card(env, uid=777).json()
    assert unknown["user"]["known"] is False and unknown["facts"] == [] and unknown["total"] == 0
    assert card(env, chat=G_UNKNOWN).status_code == 404
    assert card(env, chat=5).status_code == 404
    assert card(env, uid=-5).status_code == 400
    assert card(env, uid=2 ** 70).status_code == 400
    assert card(env, params={"offset": 10 ** 30}).status_code == 200


# ---------- правка фактов ----------

def furl(text, chat=G1, uid=ANN):
    return f"/api/memory/{chat}/users/{uid}/facts/{fact_id(text)}"


def test_fact_delete_one_only(env, caplog):
    url = furl("анна в группе")
    with caplog.at_level(logging.INFO, logger="bot"):
        assert env.delete(url, headers=auth(ADMIN)).status_code == 200
    assert "анна в группе" not in facts() and len(facts()) == 6
    assert env.delete(url, headers=auth(ADMIN)).status_code == 404
    line = [r.getMessage() for r in caplog.records if "miniapp memory" in r.getMessage()]
    assert len(line) == 1 and f"target={ANN}" in line[0] and f"by uid={ADMIN}" in line[0] and "fact delete id=" in line[0]
    assert "анна" not in caplog.text


@pytest.mark.parametrize("chat,uid", [(0, ANN), (G2, ANN), (G1, BOB)])
def test_fact_outside_scope_untouched(env, chat, uid):
    before = facts()
    url = furl("анна в группе", chat, uid)
    assert env.delete(url, headers=auth(ADMIN)).status_code == 404
    assert env.post(url, json={"text": "подмена"}, headers=auth(ADMIN)).status_code == 404
    assert facts() == before


def test_fact_edit_resets_dedup_mark_of_that_group_only(env, caplog):
    now = int(time.time())
    keys = [(ANN, "group", G1, "long"), (ANN, "group", G1, "medium"), (ANN, "private", None, "long"), (BOB, "group", G1, "long")]
    for k in keys:
        db.dedup_state_put(*k, now, 3, 3, "ok")
    fid = fact_id("анна в группе")
    c = db.get_conn()
    before = dict(c.execute("SELECT * FROM memory WHERE id = ?", (fid,)).fetchone())
    c.close()
    with caplog.at_level(logging.INFO, logger="bot"):
        r = env.post(furl("анна в группе"), json={"text": f"  {SECRET}\n  новая строка "}, headers=auth(ADMIN))
    assert r.status_code == 200 and r.json()["text"] == f"{SECRET} новая строка"
    c = db.get_conn()
    after = dict(c.execute("SELECT * FROM memory WHERE id = ?", (fid,)).fetchone())
    marks = {(m["user_id"], m["context"], m["chat_key"], m["tier"]) for m in c.execute("SELECT * FROM memory_dedup_state")}
    c.close()
    assert after == {**before, "fact": f"{SECRET} новая строка"}
    assert marks == {(ANN, "group", G1, "medium"), (ANN, "private", 0, "long"), (BOB, "group", G1, "long")}
    assert "fact edit id=" in caplog.text and SECRET not in caplog.text


@pytest.mark.parametrize("body", [{"text": "   "}, {"text": "я" * 501}, {"text": 5}, {}, ["x"]])
def test_fact_edit_bad_input(env, body):
    before = facts()
    assert env.post(furl("анна в группе"), json=body, headers=auth(ADMIN)).status_code == 400
    assert facts() == before


def test_lone_surrogate_rejected(env):
    r = env.post(furl("анна в группе"), content=b'{"text": "\\ud800"}', headers=auth(ADMIN))
    assert r.status_code == 400


# ---------- правка профиля ----------

def purl(field="city", chat=G1, uid=ANN):
    return f"/api/memory/{chat}/users/{uid}/profile/{field}"


def test_profile_set_and_clear(env, monkeypatch, caplog):
    seen = []
    real = db.apply_profile_ops
    monkeypatch.setattr(db, "apply_profile_ops", lambda ops, by=None, **kw: seen.append((ops, by)) or real(ops, by=by, **kw))
    with caplog.at_level(logging.INFO, logger="bot"):
        assert env.post(purl(), json={"value": f"{SECRET}"}, headers=auth(ADMIN)).status_code == 200
        assert db.get_profile(ANN, "group", G1)["city"] == SECRET
        assert env.delete(purl(), headers=auth(ADMIN)).status_code == 200
    assert "city" not in db.get_profile(ANN, "group", G1)
    assert db.get_profile(ANN, "private", 0)["city"] == "Берлин"
    assert seen == [([("set", ANN, "group", G1, "city", SECRET)], ADMIN), ([("delete", ANN, "group", G1, "city")], ADMIN)]
    assert "profile set field=city" in caplog.text and "profile delete field=city" in caplog.text and SECRET not in caplog.text
    assert env.delete(purl(), headers=auth(ADMIN)).status_code == 404
    assert env.post(purl(chat=0), json={"value": "Бремен"}, headers=auth(ADMIN)).status_code == 200
    assert db.get_profile(ANN, "private", 0)["city"] == "Бремен"


def test_profile_limits_are_refusals_with_text(env):
    r = env.post(purl("hobbies"), json={"value": "я" * (db.PROFILE_LIST_VALUE_MAX + 1)}, headers=auth(ADMIN))
    assert r.status_code == 409 and "переполнено" in r.json()["message"] and "hobbies" not in db.get_profile(ANN, "group", G1)
    before = db.get_profile(ANN, "group", G1).get("city")
    r = env.post(purl("city"), json={"value": "я" * (db.PROFILE_VALUE_MAX + 1)}, headers=auth(ADMIN))
    assert r.status_code == 409 and "переполнено" in r.json()["message"] and db.get_profile(ANN, "group", G1).get("city") == before
    for f in ("name", "nicknames", "profession", "hobbies", "family", "communication"):
        env.post(purl(f), json={"value": "я" * db.PROFILE_VALUE_MAX}, headers=auth(ADMIN))
    r = env.post(purl("gender"), json={"value": "я" * db.PROFILE_VALUE_MAX}, headers=auth(ADMIN))
    assert r.status_code == 409 and str(db.PROFILE_TOTAL_MAX) in r.json()["message"]
    assert sum(map(len, db.get_profile(ANN, "group", G1).values())) <= db.PROFILE_TOTAL_MAX


def test_profile_bad_input(env):
    assert env.post(purl("birth_year"), json={"value": "давно"}, headers=auth(ADMIN)).status_code == 409
    assert env.post(purl("password"), json={"value": "x"}, headers=auth(ADMIN)).status_code == 404
    assert env.delete(purl("password"), headers=auth(ADMIN)).status_code == 404
    assert env.post(purl(uid=777), json={"value": "x"}, headers=auth(ADMIN)).status_code == 404
    assert env.post(purl(), json={"value": None}, headers=auth(ADMIN)).status_code == 400
    assert db.get_profile(ANN, "group", G1) == {"city": "Гамбург"}


def test_no_bulk_delete(env):
    assert env.delete(f"/api/memory/{G1}/users/{ANN}", headers=auth(ADMIN)).status_code == 405
    assert env.delete(f"/api/memory/{G1}/users/{ANN}/facts", headers=auth(ADMIN)).status_code == 404


# ---------- правка во время дедупа ----------

def test_dedup_apply_skips_group_edited_after_snapshot(env):
    """Дедуп снял строки, админ исправил факт, дедуп применяет старое слияние — правка не должна пропасть."""
    import dedup_memory as dm
    ids = [fact_id("анна в группе"), fact_id("анна вторая")]
    res = dm.GroupResult(key=dm.GroupKey(ANN, "group", G1, "long"), row_ids=ids, facts_before=["анна в группе", "анна вторая"],
                         facts_after=["слитое"], expires_at=None, status="ok", facts_model=["слитое"])
    assert env.post(furl("анна в группе"), json={"text": "исправлено"}, headers=auth(ADMIN)).status_code == 200
    c = db.get_conn()
    rep = dm.apply_results(c, [res])
    c.close()
    assert rep.applied == [] and "изменены" in rep.skipped[0][1]
    assert "исправлено" in facts() and "слитое" not in facts()
