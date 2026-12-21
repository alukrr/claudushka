"""Юнит-тесты реестра моделей после ухода с Anthropic (ТЗ no-anthropic), пропажи Flash-Lite (ТЗ lite-gone) и закрытия пула (ТЗ pool-gone,
2026-12-11): только нативная полоса Google, free без выбора и без картинок, заглушки команд, миграции chat_models. Без сети. Запуск из корня:
    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_gemini_models.py -q
"""
import asyncio
import os
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_model_fallback import make_exc  # noqa: E402  (импортирует и bot)
import bot  # noqa: E402
import db  # noqa: E402

ARGON_G, NEON_G, HELIUM, LITE = (bot.MODELS[k]["id"] for k in ("argon_g", "neon_g", "helium", "lite"))
HAIKU = bot.MODELS["haiku"]["id"]
# id убранных моделей — только строки старых данных (миграции, usage_log)
CARBON, NEON, LUNA, HYDROGEN = "gemini-4-carbon", "gemini-4-neon", "gpt-6-luna", "gemini-4-hydrogen"
FLASH, ARGON = "gemini-3.8-flash", "gemini-4-argon"
LITE_OLD = "gemini-3.1-flash-lite"   # убрана пулом 2026-11-14


def run(coro):
    return asyncio.run(coro)


def test_registry_google_native_and_claude_haiku():
    assert set(bot.MODELS) == {"haiku", "sonnet", "opus", "argon_g", "neon_g", "helium", "lite"}
    assert bot.SERVICE_MODELS == {}                                       # служебная Hydrogen пула убрана
    for key in ("argon_g", "neon_g", "helium", "lite"):
        m = bot.MODELS[key]
        assert m["native"] and m["lane"] == "google" and m["provider"] == "gemini" and m["id"].startswith("google-direct/")
        assert bot.dialog_params(m["id"]) == {} and bot.aux_params(m["id"]) == {}
        assert bot.out_tokens(m["id"], 4096) == 4096 + m["thinking_headroom"]
        assert "thinking_budget" not in m
    h = bot.MODELS["haiku"]
    assert h["id"] == "claude-haiku-5-5" and h["lane"] == "anthropic" and h["provider"] == "anthropic" and "chat_selectable" not in h
    assert (h["in"], h["out"]) == (0.10, 0.50) and h["tier_threshold"] == 100_000 and h["tier_mult"] == 5.0 and h["thinking_headroom"] == 4000
    assert bot.aux_params(HAIKU) == {"thinking": {"type": "disabled"}, "output_config": {"effort": "low"}}
    assert bot.dialog_params(HAIKU) == {"thinking": {"type": "adaptive"}, "output_config": {"effort": bot.HAIKU_DIALOG_EFFORT}}
    assert bot.DEFAULT_MODEL_KEY == "haiku" and bot.DEFAULT_MODEL_ID == HAIKU
    assert bot.PAID_DEFAULT_MODEL_KEY == "argon_g" and bot.MODELS[bot.PAID_DEFAULT_MODEL_KEY]["id"] == ARGON_G
    assert bot.FREE_MODEL_KEYS == ("haiku",) and HAIKU in bot._CHAT_MODEL_IDS      # Haiku — модель free и (с v3.1.0) на выбор в платном чате
    assert bot.DAILY_REVIEW_MODEL_ID == ARGON_G
    assert bot.FALLBACK_CHAINS[bot.DAILY_REVIEW_MODEL_ID][0] == NEON_G
    assert bot.DEDUP_AUTO_MODEL_ID == HELIUM and bot.FORGET_PICK_MODEL_ID == ARGON_G
    assert bot.model_provider("claude-opus-5-5") == "anthropic" and bot.model_provider(LITE_OLD) == "gemini"
    assert not {ARGON_G, NEON_G, HELIUM, LITE} & bot.LEGACY_PRICES.keys()   # одна цена на строку


def test_removed_pool_models_keep_label_and_price():
    """Строки usage_log на убранных моделях пула (Carbon, Neon, Hydrogen, Luna, GPT, Flash-Lite): подпись и цена из LEGACY_PRICES."""
    for mid, label, price in ((CARBON, "Gemini 4 Carbon", (4.0, 20.0)), (NEON, "Gemini 4 Neon", (3.0, 15.0)),
                              (HYDROGEN, "Gemini 4 Hydrogen", (1.5, 7.5)), (LUNA, "GPT-6 Luna", (0.10, 0.50)),
                              ("gpt-6.1-sol", "GPT-6.1 Sol", (2.0, 10.0)), ("gpt-6.1-terra", "GPT-6.1 Terra", (1.0, 5.0)),
                              (LITE_OLD, "Gemini 3.1 Flash-Lite", (0.25, 1.50))):
        meta = bot.price_meta(mid)
        assert meta["label"] == label and (meta["in"], meta["out"]) == price, mid
        assert mid not in bot._MODELS_BY_ID and not bot.is_native_model(mid)       # выбрать и вызвать их нельзя
        assert bot.calc_llm_cost(mid, 1_000_000, 1_000_000) == pytest.approx(price[0] + price[1])


def test_luna_price_and_cache_legacy():
    assert bot.calc_llm_cost(LUNA, 1_000_000, 1_000_000, cache_read=1_000_000) == pytest.approx(0.10 + 0.50 + 0.01)


def test_calc_cost_gpt_cache_read():
    cost = bot.calc_llm_cost("gpt-6.1-terra", 1_000_000, 0, cache_read=1_000_000)
    assert cost == pytest.approx(1.0 + 0.05)


def test_get_chat_model(monkeypatch):
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")
    monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d=None: NEON_G)    # платный выбор в free не влияет
    assert bot.get_chat_model(1) == HAIKU
    monkeypatch.setattr(bot, "chat_tier", lambda c: "paid")
    assert bot.get_chat_model(1) == NEON_G
    monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d=None: HAIKU)       # выбранная в платном чате Haiku — действует
    assert bot.get_chat_model(1) == HAIKU
    for dead in ("claude-sonnet-5-5", FLASH, "google-direct/gemini-3.8-flash", ARGON, CARBON, NEON, LUNA, HYDROGEN):   # не из реестра / убраны — дефолт платного (Argon у Google)
        monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d=None, dead=dead: dead)
        assert bot.get_chat_model(1) == ARGON_G, dead
    monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d=None: d)
    assert bot.get_chat_model(1) == ARGON_G


class Msg:
    def __init__(self):
        self.sent = []

    async def reply_text(self, text, **k):
        self.sent.append(text)


def make_update(user_id=5):
    m = Msg()
    return SimpleNamespace(effective_user=SimpleNamespace(id=user_id), effective_message=m,
                           effective_chat=SimpleNamespace(id=user_id, type="private")), m


def test_set_model_free_flow(monkeypatch):
    """free (не админ): Haiku — «и так на ней», остальные — отказ «в платном режиме»; в chat_models ничего не пишем."""
    writes = []
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")
    monkeypatch.setattr(bot, "is_admin", lambda c: False)
    monkeypatch.setattr(bot.db, "set_chat_model_db", lambda c, m: writes.append(m))
    ctx = SimpleNamespace(args=[], bot=None)
    upd, m = make_update()
    run(bot._set_chat_model(upd, ctx, "haiku"))
    assert "и так" in m.sent[-1] and "Haiku" in m.sent[-1] and writes == []
    run(bot._set_chat_model(upd, ctx, "lite"))
    assert "платном режиме" in m.sent[-1] and "Flash-Lite" in m.sent[-1] and writes == []
    run(bot._set_chat_model(upd, ctx, "argon_g"))
    assert "платном режиме" in m.sent[-1] and writes == []


def _paid_setup(monkeypatch, writes, probe):
    monkeypatch.setattr(bot, "chat_tier", lambda c: "paid")
    monkeypatch.setattr(bot, "is_admin", lambda c: False)
    monkeypatch.setattr(bot.db, "set_chat_model_db", lambda c, m: writes.append(m))
    monkeypatch.setattr(bot, "_chat_display", lambda u, c: (True, "этот диалог"))
    monkeypatch.setattr(bot, "_probe_model", probe)


def test_set_model_paid_probe_failure_does_not_write(monkeypatch):
    writes = []

    async def probe(*a, **k):
        raise make_exc(529)
    _paid_setup(monkeypatch, writes, probe)
    upd, m = make_update()
    run(bot._set_chat_model(upd, SimpleNamespace(args=[], bot=None), "neon_g"))
    assert writes == [] and "недоступна" in m.sent[-1]


def test_set_model_paid_writes(monkeypatch):
    writes = []

    async def probe(*a, **k):
        return None
    _paid_setup(monkeypatch, writes, probe)
    upd, m = make_update()
    run(bot._set_chat_model(upd, SimpleNamespace(args=[], bot=None), "neon_g"))
    assert writes == [NEON_G]


def test_fable_is_a_stub():
    upd, m = make_update()
    run(bot.cmd_claude_gone(upd, None))
    assert "Fable" in m.sent[0] and "/haiku" in m.sent[0] and "/argon" in m.sent[0] and "/lite" in m.sent[0] and "/carbon" not in m.sent[0]


def test_pool_gone_commands_stubs_and_neon_switches(monkeypatch):
    """/carbon /luna — заглушки без записи; /neon → neon_g с пояснением; /gptimage /flare /sunburst — заглушки про картинки."""
    upd, m = make_update()
    seen = []

    async def fake_set(update, context, key, note=""):
        seen.append((key, bool(note)))
    monkeypatch.setattr(bot, "_set_chat_model", fake_set)
    run(bot.cmd_pool_model_gone(upd, None))
    assert "больше недоступна" in m.sent[-1] and "/argon" in m.sent[-1] and seen == []
    run(bot.cmd_pool_image_gone(upd, None))
    assert "/banana" in m.sent[-1] and "бесплатном рисования нет" in m.sent[-1] and seen == []
    for fn in (bot.cmd_neon, bot.cmd_argon, bot.cmd_flash):
        run(fn(upd, None))
    run(bot.cmd_lite(upd, None))
    run(bot.cmd_argon_g(upd, None))
    run(bot.cmd_flash_g(upd, None))
    run(bot.cmd_neon_g(upd, None))
    run(bot.cmd_helium(upd, None))
    assert seen == [("neon_g", True), ("argon_g", True), ("helium", True), ("lite", False), ("argon_g", False),
                    ("helium", True), ("neon_g", False), ("helium", False)]   # /flash и /flash_g выбирают Helium с пояснением, /helium — без
    assert not hasattr(bot, "cmd_carbon") and not hasattr(bot, "cmd_luna")
    src = Path(bot.__file__).read_text(encoding="utf-8")
    assert 'CommandHandler(["carbon", "luna"], cmd_pool_model_gone)' in src
    assert 'CommandHandler(["gptimage", "gpt25f", "gpt25s"], cmd_pool_image_gone)' in src


@pytest.mark.parametrize("cmd,key,mid", [("cmd_flash", "helium", "google-direct/gemini-helium"),
                                         ("cmd_flash_g", "helium", "google-direct/gemini-helium"),
                                         ("cmd_argon", "argon_g", "google-direct/gemini-4-argon"),
                                         ("cmd_neon", "neon_g", "google-direct/gemini-4-neon")])
def test_gone_pool_commands_select_google_model_with_note(monkeypatch, cmd, key, mid):
    """/flash, /argon и /neon: пула нет — команда выбирает ту же модель у Google и говорит об этом одной строкой."""
    writes = []

    async def probe(*a, **k):
        return None
    _paid_setup(monkeypatch, writes, probe)
    upd, m = make_update()
    run(getattr(bot, cmd)(upd, SimpleNamespace(args=[], bot=None)))
    assert writes == [mid]
    if key == "helium":    # Flash заменён Helium (2026-12-18)
        assert "Flash убран" in m.sent[-1] and "Helium" in m.sent[-1]
    else:
        assert "Пул закрылся" in m.sent[-1] and "Google напрямую" in m.sent[-1]
    assert bot.MODELS[key]["id"] == mid


def test_removed_models_are_not_selectable_in_chat():
    choices = dict(bot.SETTINGS["model"].choices(0))
    assert set(choices) == {"haiku", "sonnet", "opus", "argon_g", "neon_g", "helium", "lite"}
    assert bot.SETTINGS["model"].validate("haiku") is None and bot.SETTINGS["model"].validate("fable") is not None
    for dead in ("carbon", "neon", "luna", "hydrogen"):
        assert bot.SETTINGS["model"].validate(dead) is not None


def test_every_selectable_model_is_probed_in_paid_chat(monkeypatch):
    """В платном чате пробный запрос перед записью — у ВСЕХ моделей, Haiku тоже; в free пробы нет."""
    writes, probes = [], []

    async def probe(*a, **k):
        probes.append(a)
    _paid_setup(monkeypatch, writes, probe)
    upd, m = make_update()
    run(bot._set_chat_model(upd, SimpleNamespace(args=[], bot=None), "lite"))
    assert writes == [LITE] and len(probes) == 1
    run(bot._set_chat_model(upd, SimpleNamespace(args=[], bot=None), "neon_g"))
    assert writes == [LITE, NEON_G] and len(probes) == 2
    run(bot._set_chat_model(upd, SimpleNamespace(args=[], bot=None), "haiku"))
    assert writes[-1] == HAIKU and len(probes) == 3 and probes[-1][-1] == HAIKU


def test_models_listing_google_only(monkeypatch):
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")
    monkeypatch.setattr(bot, "is_admin", lambda c: False)
    monkeypatch.setattr(bot, "_chat_display", lambda u, c: (True, "этот диалог"))
    monkeypatch.setattr(bot.db, "get_chat_model_db", lambda c, d=None: None)
    upd, m = make_update()
    run(bot.cmd_models(upd, SimpleNamespace(args=[], bot=None)))
    text = m.sent[0]
    assert text.index("Gemini напрямую у Google") < text.index("/argon_g") < text.index("/neon_g") < text.index("/helium") < text.index("/lite")
    assert "▸ /haiku" in text and "Haiku 5.5" in text.splitlines()[0] and "▸ /lite" not in text and "$0.275/$1.65" in text and "$0.11/$0.55" in text
    assert text.index("Claude напрямую") < text.index("/haiku") < text.index("Gemini напрямую у Google")
    for gone in ("/carbon", "/luna", "/gptimage", "hydrogen", "gpt (", "через пул"):
        assert gone not in text.lower(), gone
    assert "только Claude Haiku 5.5" in text and "картинок нет" in text


def test_help_texts_have_no_dead_models():
    for text in (bot.USER_HELP, bot.ADMIN_HELP):
        assert "/argon_g" in text and "/helium" in text and "/lite" in text and "/neon_g" in text
        assert "Gemini 3.8 Flash напрямую" not in text
    assert "haiku → lite → helium" in bot.ADMIN_HELP and "argon_g → neon_g → haiku" in bot.ADMIN_HELP
    for text in (bot.USER_HELP, bot.ADMIN_HELP):
        assert "GPT-6 Luna (единственная" not in text and "Gemini 4 Carbon —" not in text
        assert "/gptimage" not in text.replace("/gptimage /gpt25f /gpt25s", "")     # убранные команды — только в строке про «больше нет»
    assert "Claude Haiku" in bot.TIER_FREE_MSG and "без картинок" in bot.TIER_FREE_MSG and "GPT" not in bot.TIER_FREE_MSG


def test_migration_chat_models_and_search_mode():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE schema_migrations (name TEXT PRIMARY KEY, applied_at INTEGER);
        CREATE TABLE chat_models (chat_id INTEGER PRIMARY KEY, model TEXT NOT NULL);
        CREATE TABLE chat_search_mode (chat_id INTEGER PRIMARY KEY, mode TEXT NOT NULL);
    """)
    rows = [(1, "claude-haiku-5-5"), (2, "claude-sonnet-5-5"), (3, "claude-opus-5-5"), (4, "claude-fable-5-1"),
            (5, "gemini-4-argon")]
    conn.executemany("INSERT INTO chat_models VALUES (?, ?)", rows)
    conn.executemany("INSERT INTO chat_search_mode VALUES (?, ?)", [(1, "claude"), (2, "gpt"), (3, "auto")])
    conn.commit()
    conn.isolation_level = None   # _run_once сам делает BEGIN IMMEDIATE / commit
    db._run_once(conn, "no_anthropic_models", db._mig_no_anthropic)
    db._run_once(conn, "no_anthropic_models", db._mig_no_anthropic)    # идемпотентно
    got = dict(conn.execute("SELECT chat_id, model FROM chat_models").fetchall())
    assert got == {1: LITE_OLD, 2: FLASH, 3: ARGON, 4: ARGON, 5: ARGON}   # id Flash-Lite в миграции заморожен
    modes = dict(conn.execute("SELECT chat_id, mode FROM chat_search_mode").fetchall())
    assert modes == {1: "auto", 2: "gpt", 3: "auto"}


def test_migration_lite_gone_idempotent_on_temp_db(tmp_path):
    """lite_gone: точное сравнение, чужие строки не трогает, повторный запуск ничего не меняет; цепочка с no_anthropic."""
    conn = sqlite3.connect(str(tmp_path / "t.db"))
    conn.executescript("""
        CREATE TABLE schema_migrations (name TEXT PRIMARY KEY, applied_at INTEGER);
        CREATE TABLE chat_models (chat_id INTEGER PRIMARY KEY, model TEXT NOT NULL);
        CREATE TABLE chat_search_mode (chat_id INTEGER PRIMARY KEY, mode TEXT NOT NULL);
    """)
    conn.executemany("INSERT INTO chat_models VALUES (?, ?)", [
        (1, LITE_OLD), (2, "gemini-3.8-flash"), (3, "gemini-4-argon"), (4, "gemini-3.1-flash-lite-x"),
        (5, "claude-haiku-5-5"), (6, "gpt-6-luna")])
    conn.commit()
    conn.isolation_level = None
    db._run_once(conn, "no_anthropic_models", db._mig_no_anthropic)      # бывшие Haiku → id Flash-Lite…
    db._run_once(conn, "lite_gone", db._mig_lite_gone)                    # …и сразу дальше → Luna
    first = dict(conn.execute("SELECT chat_id, model FROM chat_models").fetchall())
    assert first == {1: "gpt-6-luna", 2: FLASH, 3: ARGON, 4: "gemini-3.1-flash-lite-x", 5: "gpt-6-luna", 6: "gpt-6-luna"}
    conn.execute("INSERT INTO chat_models VALUES (7, ?)", (LITE_OLD,))
    db._run_once(conn, "lite_gone", db._mig_lite_gone)                    # маркер есть — второй раз не выполняется
    assert conn.execute("SELECT model FROM chat_models WHERE chat_id = 7").fetchone()[0] == LITE_OLD
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations WHERE name = 'lite_gone'").fetchone()[0] == 1
    db._mig_lite_gone(conn)                                               # и сама функция идемпотентна
    assert dict(conn.execute("SELECT chat_id, model FROM chat_models").fetchall())[1] == "gpt-6-luna"
    conn.close()


def _chain_db(tmp_path, rows, images=(), modes=()):
    conn = sqlite3.connect(str(tmp_path / "t.db"))
    conn.executescript("""
        CREATE TABLE schema_migrations (name TEXT PRIMARY KEY, applied_at INTEGER);
        CREATE TABLE chat_models (chat_id INTEGER PRIMARY KEY, model TEXT NOT NULL);
        CREATE TABLE chat_search_mode (chat_id INTEGER PRIMARY KEY, mode TEXT NOT NULL);
        CREATE TABLE chat_image_provider (chat_id INTEGER PRIMARY KEY, provider TEXT NOT NULL);
    """)
    conn.executemany("INSERT INTO chat_models VALUES (?, ?)", rows)
    conn.executemany("INSERT INTO chat_image_provider VALUES (?, ?)", images)
    conn.executemany("INSERT INTO chat_search_mode VALUES (?, ?)", modes)
    conn.commit()
    conn.isolation_level = None
    return conn


def test_migration_flash_argon_gone(tmp_path):
    """flash_argon_gone (issue #32): Flash → Carbon, Argon → Argon у Google; точное сравнение, чужое не трогает, идемпотентна. Дальше pool_gone."""
    conn = _chain_db(tmp_path, [
        (1, FLASH), (2, ARGON), (3, "gemini-3.8-flash-x"), (4, "gemini-4-neon"), (5, "google-direct/gemini-3.8-flash"),
        (6, "claude-sonnet-5-5"), (7, "claude-opus-5-5"), (8, "gpt-6-luna")])
    db._run_once(conn, "no_anthropic_models", db._mig_no_anthropic)      # бывшие Sonnet/Opus → Flash/Argon…
    db._run_once(conn, "lite_gone", db._mig_lite_gone)
    db._run_once(conn, "flash_argon_gone", db._mig_flash_argon_gone)      # …и дальше → Carbon / Argon у Google
    got = dict(conn.execute("SELECT chat_id, model FROM chat_models").fetchall())
    assert got == {1: CARBON, 2: "google-direct/gemini-4-argon", 3: "gemini-3.8-flash-x", 4: "gemini-4-neon",
                   5: "google-direct/gemini-3.8-flash", 6: CARBON, 7: "google-direct/gemini-4-argon", 8: "gpt-6-luna"}
    conn.execute("INSERT INTO chat_models VALUES (9, ?)", (FLASH,))
    db._run_once(conn, "flash_argon_gone", db._mig_flash_argon_gone)      # маркер есть — второй раз не выполняется
    assert conn.execute("SELECT model FROM chat_models WHERE chat_id = 9").fetchone()[0] == FLASH
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations WHERE name = 'flash_argon_gone'").fetchone()[0] == 1
    db._mig_flash_argon_gone(conn)                                        # и сама функция идемпотентна
    assert dict(conn.execute("SELECT chat_id, model FROM chat_models").fetchall())[1] == CARBON
    conn.close()


def test_migration_pool_gone(tmp_path):
    """pool_gone (ТЗ pool-gone, 2026-12-11): модели пула → нативные Google, провайдеры картинок пула удаляются, поиск gpt → auto;
    точное сравнение, чужое не трогает, строго после flash_argon_gone, маркер и идемпотентность."""
    conn = _chain_db(tmp_path,
                     [(1, CARBON), (2, NEON), (3, LUNA), (4, HYDROGEN), (5, "google-direct/gemini-4-argon"), (6, "google-direct/gemini-3.8-flash"),
                      (7, "gemini-4-neon-x"), (8, "google-direct/gemini-3.1-flash-lite"), (9, FLASH), (10, "claude-opus-5-5")],
                     images=[(1, "gpt"), (2, "flare"), (3, "sunburst"), (4, "banana"), (5, "bananapro")],
                     modes=[(1, "gpt"), (2, "auto"), (3, "tavily"), (4, "haiku")])
    for name, fn in (("no_anthropic_models", db._mig_no_anthropic), ("lite_gone", db._mig_lite_gone),
                     ("flash_argon_gone", db._mig_flash_argon_gone), ("pool_gone", db._mig_pool_gone)):
        db._run_once(conn, name, fn)
    models = dict(conn.execute("SELECT chat_id, model FROM chat_models").fetchall())
    assert models == {1: "google-direct/gemini-4-argon", 2: "google-direct/gemini-4-neon", 3: "google-direct/gemini-3.1-flash-lite",
                      4: "google-direct/gemini-4-argon", 5: "google-direct/gemini-4-argon", 6: "google-direct/gemini-3.8-flash",
                      7: "gemini-4-neon-x", 8: "google-direct/gemini-3.1-flash-lite",
                      9: "google-direct/gemini-4-argon", 10: "google-direct/gemini-4-argon"}   # 9: Flash → Carbon (flash_argon_gone) → Argon (pool_gone)
    assert dict(conn.execute("SELECT chat_id, provider FROM chat_image_provider").fetchall()) == {4: "banana", 5: "bananapro"}
    assert dict(conn.execute("SELECT chat_id, mode FROM chat_search_mode").fetchall()) == {1: "auto", 2: "auto", 3: "tavily", 4: "haiku"}
    assert [r[0] for r in conn.execute("SELECT name FROM schema_migrations ORDER BY applied_at, rowid")][-2:] == ["flash_argon_gone", "pool_gone"]
    conn.execute("INSERT INTO chat_models VALUES (11, ?)", (CARBON,))
    db._run_once(conn, "pool_gone", db._mig_pool_gone)                    # маркер есть — второй раз не выполняется
    assert conn.execute("SELECT model FROM chat_models WHERE chat_id = 11").fetchone()[0] == CARBON
    db._mig_pool_gone(conn)                                               # и сама функция идемпотентна
    assert conn.execute("SELECT model FROM chat_models WHERE chat_id = 11").fetchone()[0] == "google-direct/gemini-4-argon"
    conn.close()


def test_pool_gone_is_registered_after_flash_argon_gone():
    src = Path(db.__file__).read_text(encoding="utf-8")
    assert src.index('_run_once(conn, "flash_argon_gone"') < src.index('_run_once(conn, "pool_gone"')


def test_migrated_rows_are_valid_chat_models():
    """Куда мигрируют строки, то модель чата: get_chat_model их принимает (а не падает на дефолт молча)."""
    assert "google-direct/gemini-4-argon" in bot._CHAT_MODEL_IDS and "google-direct/gemini-4-neon" in bot._CHAT_MODEL_IDS
    assert "google-direct/gemini-3.1-flash-lite" in bot._CHAT_MODEL_IDS
    for dead in (CARBON, NEON, LUNA, HYDROGEN, FLASH, ARGON):
        assert dead not in bot._CHAT_MODEL_IDS


def test_old_pool_rows_keep_price_and_label():
    """Строки usage_log на Flash/Argon пула (до 2026-12-01) — цена и подпись из LEGACY_PRICES (ступени Google те же)."""
    from datetime import datetime
    flash, argon = bot.price_meta(FLASH), bot.price_meta(ARGON)
    assert flash["label"] == "Gemini 3.8 Flash" and argon["label"] == "Gemini 4 Argon"
    assert bot.effective_price(flash, datetime(2026, 11, 30, tzinfo=bot.BERLIN_TZ)) == (0.75, 3.75)
    assert bot.effective_price(argon, datetime(2026, 11, 30, tzinfo=bot.BERLIN_TZ)) == (2.0, 10.0)
    assert bot.effective_price(argon, datetime(2026, 12, 2, tzinfo=bot.BERLIN_TZ)) == (4.0, 20.0)
    assert FLASH not in bot._MODELS_BY_ID and ARGON not in bot._MODELS_BY_ID and not bot.is_native_model(FLASH)


def test_init_db_runs_pool_gone_and_default_is_lite(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fresh.db")
    db.init_db()
    conn = sqlite3.connect(str(tmp_path / "fresh.db"))
    assert conn.execute("SELECT 1 FROM schema_migrations WHERE name = 'pool_gone'").fetchone()
    assert "DEFAULT 'google-direct/gemini-3.1-flash-lite'" in conn.execute("SELECT sql FROM sqlite_master WHERE name = 'chat_models'").fetchone()[0]
    conn.close()
    db.init_db()                                                           # повторный старт — без ошибок


# ---------- free: рисования нет (решение Алексея 2026-12-11) ----------
def test_free_has_no_image_provider_and_paid_keeps_choice(monkeypatch):
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")
    assert bot.get_chat_image_provider(1) is None
    monkeypatch.setattr(bot, "chat_tier", lambda c: "paid")
    monkeypatch.setattr(bot.db, "get_chat_image_provider_db", lambda c: "gpt")          # провайдер пула из старой БД — дефолт платного (flare/sunburst с 2026-12-13 снова живые: GPT Image 2.6 напрямую)
    assert bot.get_chat_image_provider(1) == bot.db.DEFAULT_IMAGE_PROVIDER == "banana3"   # с 2026-12-14 дефолт — Nano Banana 3
    monkeypatch.setattr(bot.db, "get_chat_image_provider_db", lambda c: "bananapro")
    assert bot.get_chat_image_provider(1) == "bananapro"
    assert set(bot.IMAGE_PROVIDERS) == {"banana", "bananapro", "banana3", "sunburst", "flare", "flux2", "qwen"}


def test_free_image_blocked_explicit_replies_silent_does_not(monkeypatch):
    upd, m = make_update()
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")
    assert run(bot._image_limit_blocked(upd, 5, False, 5)) is True
    assert m.sent == [bot.FREE_NO_IMAGES_MSG] and "платном" in m.sent[0] and "/pay" in m.sent[0]
    assert run(bot._image_limit_blocked(upd, 5, False, 5, silent=True)) is True and len(m.sent) == 1
    monkeypatch.setattr(bot, "chat_tier", lambda c: "paid")
    assert run(bot._image_limit_blocked(upd, 5, False, 5)) is False and len(m.sent) == 1


def test_generate_image_in_free_never_calls_provider(monkeypatch):
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")

    async def boom(*a, **k):
        raise AssertionError("провайдер картинок вызван в free")
    monkeypatch.setattr(bot, "_try_gemini_image", boom)
    image, err, provider, meta = run(bot.generate_image_with_error("a cat", 5))
    assert image is None and err == bot.FREE_NO_IMAGES_MSG and provider is None


def test_draw_in_free_stops_before_translate_and_generation(monkeypatch):
    """_draw_and_send (литерал в кавычках, /imagine, маркер): free — отказ до перевода промпта и генерации; маркер молча."""
    monkeypatch.setattr(bot, "chat_tier", lambda c: "free")

    async def boom(*a, **k):
        raise AssertionError("вызов модели/генератора в free")
    monkeypatch.setattr(bot, "aux_create", boom)
    monkeypatch.setattr(bot, "generate_image_with_error", boom)
    upd, m = make_update()
    upd.message = SimpleNamespace(chat_id=5, message_id=1)
    assert run(bot._draw_and_send(upd, SimpleNamespace(bot=None), 5, False, "кот", author="A")) is False
    assert m.sent == [bot.FREE_NO_IMAGES_MSG]
    assert run(bot._draw_and_send(upd, SimpleNamespace(bot=None), 5, False, "кот", en_prompt="a cat", silent_limit=True)) is False
    assert len(m.sent) == 1                                                # спонтанный маркер — без слов


def test_no_draw_note_only_in_service_block_tail():
    note_free = bot.service_block(no_draw=True)
    assert "рисовать картинки ты не можешь" in note_free and "[[DRAW]]" in note_free and note_free.startswith(bot.SERVICE_MARK)
    # intent и image_reply в free перекрыты пометкой; в paid пометки нет
    assert "явно просит нарисовать" not in bot.service_block(no_draw=True, draw_intent=True)
    assert "не можешь" not in bot.service_block() and "явно просит нарисовать" in bot.service_block(draw_intent=True)
    # в system пометки нет (инвариант кэша префикса)
    assert "рисовать картинки ты не можешь" not in bot._core_rules() and "рисовать картинки ты не можешь" not in bot.CORE_IDENTITY


def test_audio_transcript_drops_thought_parts():
    parts = [{"text": "Сначала подумаю, что тут сказано.", "thought": True},
             {"text": " Привет, "}, {"text": "как дела?"}, {"text": "ещё размышление", "thought": True}]
    assert bot._audio_text_from_parts(parts) == "Привет, как дела?"
    assert bot._audio_text_from_parts([{"text": "рассуждение", "thought": True}]) == ""
    assert bot._audio_text_from_parts([]) == ""
    assert bot._audio_text_from_parts([{"text": "без флага", "thought": False}]) == "без флага"


def test_transcribe_skips_thoughts_end_to_end(monkeypatch):
    class Resp:
        status_code = 200

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "думаю", "thought": True}, {"text": "Привет!"}]}}],
                    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2, "thoughtsTokenCount": 5}}
    urls = []
    monkeypatch.setattr(bot, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(bot.http_requests, "post", lambda url, **k: urls.append(url) or Resp())
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: None)
    assert run(bot._transcribe_audio_gemini(b"x", "audio/ogg")) == "Привет!"
    assert bot.GEMINI_AUDIO_DIRECT_MODEL in urls[0] and urls[0].startswith(bot.GOOGLE_API_BASE_URL)


def test_dedup_uses_google_native_only():
    import dedup_memory as dm
    assert "luna" not in dm.MODEL_ALIASES and "hydrogen" not in dm.MODEL_ALIASES and set(dm.MODEL_ALIASES) == {"helium", "argon_g", "neon_g", "lite"}


def test_default_photo_question_follows_user_language(monkeypatch):
    rows = [{"role": "user", "content": "اريد ترجمه صوره"}, {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "[Фото] Что на этом изображении? Опиши подробно."}]
    monkeypatch.setattr(bot.db, "get_conversation", lambda u, n: rows)
    q = bot._default_photo_question(1, False)
    assert "اريد ترجمه صوره" in q and "не по-русски" in q
    assert bot._default_photo_question(1, True) == bot.PHOTO_DEFAULT_QUESTION          # группа — без изменений
    rows[0]["content"] = "Привет, как дела"
    assert bot._default_photo_question(1, False) == bot.PHOTO_DEFAULT_QUESTION          # русский — как раньше
    monkeypatch.setattr(bot.db, "get_conversation", lambda u, n: [])
    assert bot._default_photo_question(1, False) == bot.PHOTO_DEFAULT_QUESTION


def test_migration_flash_to_helium():
    """flash_to_helium (2026-12-18): чаты на Flash у Google переезжают на Helium; точное сравнение, чужое не трогает, идемпотентна."""
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE schema_migrations (name TEXT PRIMARY KEY, applied_at INTEGER);
        CREATE TABLE chat_models (chat_id INTEGER PRIMARY KEY, model TEXT NOT NULL);
    """)
    conn.executemany("INSERT INTO chat_models VALUES (?, ?)", [
        (1, "google-direct/gemini-3.8-flash"), (2, "google-direct/gemini-3.8-flash-x"), (3, "google-direct/gemini-4-argon"),
        (4, "google-direct/gemini-3.1-flash-lite"), (5, "claude-haiku-5-5"), (6, "gemini-3.8-flash")])
    conn.commit()
    conn.isolation_level = None
    db._run_once(conn, "flash_to_helium", db._mig_flash_to_helium)
    got = dict(conn.execute("SELECT chat_id, model FROM chat_models").fetchall())
    assert got == {1: "google-direct/gemini-helium", 2: "google-direct/gemini-3.8-flash-x", 3: "google-direct/gemini-4-argon",
                   4: "google-direct/gemini-3.1-flash-lite", 5: "claude-haiku-5-5", 6: "gemini-3.8-flash"}
    conn.execute("INSERT INTO chat_models VALUES (7, 'google-direct/gemini-3.8-flash')")
    db._run_once(conn, "flash_to_helium", db._mig_flash_to_helium)               # второй раз не запускается
    assert conn.execute("SELECT model FROM chat_models WHERE chat_id = 7").fetchone()[0] == "google-direct/gemini-3.8-flash"
