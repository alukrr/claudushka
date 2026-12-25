import json
import math
import re
import sqlite3
import time
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

DB_PATH = Path("/app/data/claudushka.db")

# Дефолтный провайдер картинок для ПЛАТНЫХ чатов, никогда не выбиравших провайдера
# (ТЗ v0.10, docs/claude/billing.md). С 2026-12-14 — Nano Banana 3 (та же цена, что у 2.1; миграция banana3_default).
# В бесплатных чатах рисования нет (с 2026-12-11) —
# это решает bot.get_chat_image_provider по тарифу (None), а не эта константа. Строка в
# chat_image_provider появляется только после явной команды.
DEFAULT_IMAGE_PROVIDER = "banana3"

# Баланс ниже порога считается нулевым (тариф free). Порог, а не «> 0», чтобы пыль от
# float-сложений (1e-9) не оставляла чат в платном режиме на один лишний вызов.
PAID_MIN_BALANCE = 0.0001


def get_conn() -> sqlite3.Connection:
    # timeout=30: параллельные апдейты (to_thread-пул) ждут друг друга на записи, а не падают «database is locked» (дефолт 5 с)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# Значения на момент однократной миграции — заморожены; живой конфиг — bot.py.
_MIG_BONUS_GROUP = 10.0
_MIG_BONUS_PRIVATE = 5.0


def _run_once(conn: sqlite3.Connection, name: str, fn) -> None:
    """Однократная миграция данных: маркер в schema_migrations, откат при ошибке."""
    if conn.execute("SELECT 1 FROM schema_migrations WHERE name = ?", (name,)).fetchone():
        return
    try:
        conn.execute("BEGIN IMMEDIATE")
        fn(conn)
        conn.execute("INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)",
                     (name, int(time.time())))
        conn.commit()
        logger.info(f"Migration applied: {name}")
    except Exception:
        conn.rollback()
        logger.exception(f"Migration FAILED (повторится при следующем старте): {name}")


def _mig_access(conn: sqlite3.Connection) -> None:
    """Очистка бан-листа и рефералов (ТЗ v0.10, п.10.2). Роли banned/referral и статус
    rejected остаются валидными значениями CHECK, но больше никем не выставляются."""
    conn.execute("UPDATE allowed_chats SET status = 'pending' WHERE status = 'rejected'")
    conn.execute("UPDATE users SET role = 'street' WHERE role = 'banned'")
    conn.execute("UPDATE users SET role = 'premium', verified = 1 WHERE role = 'referral'")


def _mig_no_anthropic(conn: sqlite3.Connection) -> None:
    """2026-10-28 (ТЗ no-anthropic): пул закрыл Claude. Выбор модели чата переезжает на Gemini, режим поиска claude →
    auto. Идентификаторы заморожены на момент миграции (живой реестр — bot.MODELS). chat_free_model больше не
    читается (в free единственная модель — lite): строки не трогаем. Обратного пути нет. Счётчики — в лог."""
    for old, new in (("LIKE 'claude-haiku-%'", "gemini-3.1-flash-lite"),
                     ("LIKE 'claude-sonnet-%'", "gemini-3.8-flash"),
                     ("LIKE 'claude-opus-%'", "gemini-4-argon"),
                     ("LIKE 'claude-fable-%'", "gemini-4-argon")):
        n = conn.execute(f"UPDATE chat_models SET model = ? WHERE model {old}", (new,)).rowcount
        logger.info(f"no_anthropic: chat_models {old} -> {new}: {n}")
    n = conn.execute("UPDATE chat_search_mode SET mode = 'auto' WHERE mode = 'claude'").rowcount
    logger.info(f"no_anthropic: chat_search_mode claude -> auto: {n}")


def _mig_lite_gone(conn: sqlite3.Connection) -> None:
    """2026-11-14 (ТЗ lite-gone): пул убрал gemini-3.1-flash-lite — выбор «/lite» в chat_models переезжает на gpt-6-luna
    (без миграции get_chat_model молча отдал бы такому чату Flash, в 7 раз дороже). Точное сравнение; идентификаторы заморожены
    на момент миграции. Обратного пути нет. Счётчик — в лог."""
    n = conn.execute("UPDATE chat_models SET model = 'gpt-6-luna' WHERE model = 'gemini-3.1-flash-lite'").rowcount
    logger.info(f"lite_gone: chat_models gemini-3.1-flash-lite -> gpt-6-luna: {n}")


def _mig_flash_argon_gone(conn: sqlite3.Connection) -> None:
    """2026-12-02 (issue #32): пул убрал gemini-3.8-flash и gemini-4-argon (404 с 2026-12-01). Flash выбирали в основном как «дефолт» —
    такие чаты переезжают на дефолт платного режима gemini-4-carbon (решение Алексея); явно выбранный Argon сохраняем —
    та же модель у Google (google-direct/gemini-4-argon). Точное сравнение; идентификаторы заморожены на момент миграции;
    строго ПОСЛЕ no_anthropic (тот пишет id Flash/Argon для бывших Sonnet/Opus). Обратного пути нет. Счётчики — в лог."""
    for old, new in (("gemini-3.8-flash", "gemini-4-carbon"), ("gemini-4-argon", "google-direct/gemini-4-argon")):
        n = conn.execute("UPDATE chat_models SET model = ? WHERE model = ?", (new, old)).rowcount
        logger.info(f"flash_argon_gone: chat_models {old} -> {new}: {n}")


def _mig_pool_gone(conn: sqlite3.Connection) -> None:
    """2026-12-11 (ТЗ pool-gone): пул apitoken закрылся — Gemini пула мёртв, GPT пула отключится. chat_models: Carbon → Argon у Google,
    Neon пула → Neon у Google, Luna → Flash-Lite у Google (выбор платного чата), Hydrogen → Argon у Google. chat_image_provider: провайдеры
    пула gpt/flare/sunburst удаляются (чат получит дефолт платного режима). chat_search_mode: gpt → auto. Точное сравнение; идентификаторы
    заморожены на момент миграции; строго ПОСЛЕ flash_argon_gone (тот пишет gemini-4-carbon бывшим Flash). Обратного пути нет. Счётчики — в лог."""
    for old, new in (("gemini-4-carbon", "google-direct/gemini-4-argon"),
                     ("gemini-4-neon", "google-direct/gemini-4-neon"),
                     ("gpt-6-luna", "google-direct/gemini-3.1-flash-lite"),
                     ("gemini-4-hydrogen", "google-direct/gemini-4-argon")):
        n = conn.execute("UPDATE chat_models SET model = ? WHERE model = ?", (new, old)).rowcount
        logger.info(f"pool_gone: chat_models {old} -> {new}: {n}")
    n = conn.execute("DELETE FROM chat_image_provider WHERE provider IN ('gpt', 'flare', 'sunburst')").rowcount
    logger.info(f"pool_gone: chat_image_provider gpt/flare/sunburst удалено: {n}")
    n = conn.execute("UPDATE chat_search_mode SET mode = 'auto' WHERE mode = 'gpt'").rowcount
    logger.info(f"pool_gone: chat_search_mode gpt -> auto: {n}")


def _mig_banana3_default(conn: sqlite3.Connection) -> None:
    """2026-12-14: дефолт картинок платного режима — Nano Banana 3 (цена как у 2.1, решение Алексея «везде замена, если стоит одинаково»).
    chat_image_provider: banana (Nano Banana 2.1) → banana3. Точное сравнение; `/banana` после миграции по-прежнему можно выбрать явно. Счётчик — в лог."""
    n = conn.execute("UPDATE chat_image_provider SET provider = 'banana3' WHERE provider = 'banana'").rowcount
    logger.info(f"banana3_default: chat_image_provider banana -> banana3: {n}")


def _mig_flash_to_helium(conn: sqlite3.Connection) -> None:
    """2026-12-18: Flash 3.8 у Google убран из выбора, везде заменён Gemini Helium (решение Алексея; цена Helium = цена Flash с 2027-01-01).
    chat_models: google-direct/gemini-3.8-flash → google-direct/gemini-helium. Точное сравнение; идентификаторы заморожены на момент
    миграции. Обратного пути нет (`/flash` и `/flash_g` теперь тоже выбирают Helium). Счётчик — в лог."""
    n = conn.execute("UPDATE chat_models SET model = 'google-direct/gemini-helium' WHERE model = 'google-direct/gemini-3.8-flash'").rowcount
    logger.info(f"flash_to_helium: chat_models google-direct/gemini-3.8-flash -> google-direct/gemini-helium: {n}")


def _mig_weekly_review_flag(conn: sqlite3.Connection) -> None:
    """v3.9.0: недельный обзор наследует выбор дневного — кто выключил дневной (/review_off), не получит недельный молча.
    Новые чаты после миграции получают DEFAULT 1."""
    n = conn.execute("UPDATE allowed_chats SET weekly_review_enabled = daily_review_enabled").rowcount
    logger.info(f"weekly_review_flag: allowed_chats.weekly_review_enabled скопирован с daily_review_enabled: {n}")


def _mig_defaults(conn: sqlite3.Connection) -> None:
    """Старые глобальные дефолты (haiku / gpt) писались явными строками — без их удаления
    платные чаты остались бы на Haiku/GPT вместо нового дефолта Sonnet/banana."""
    conn.execute("DELETE FROM chat_models WHERE model = 'claude-haiku-4-5-20251001'")
    conn.execute("DELETE FROM chat_image_provider WHERE provider = 'gpt'")


def _mig_starter_bonus(conn: sqlite3.Connection) -> None:
    """Стартовый бонус проверенным (approved-группы, admin/premium) с активностью за 30 дней.
    Остальные проверенные получат его при первом новом сообщении (bot.py)."""
    now = int(time.time())
    cutoff = now - 30 * 86400
    groups = conn.execute(
        "SELECT chat_id FROM allowed_chats WHERE status = 'approved' AND chat_id < 0 AND EXISTS "
        "(SELECT 1 FROM group_messages g WHERE g.chat_id = allowed_chats.chat_id AND g.timestamp >= ?)",
        (cutoff,)).fetchall()
    users = conn.execute(
        "SELECT telegram_id FROM users WHERE role IN ('admin', 'premium') AND EXISTS "
        "(SELECT 1 FROM conversations c WHERE c.user_id = users.telegram_id AND c.timestamp >= ?)",
        (cutoff,)).fetchall()
    for row, amount in [(r, _MIG_BONUS_GROUP) for r in groups] + [(r, _MIG_BONUS_PRIVATE) for r in users]:
        _grant_bonus_conn(conn, row[0], amount)


def _grant_bonus_conn(conn: sqlite3.Connection, chat_id: int, amount: float) -> bool:
    """Выдаёт стартовый бонус так, чтобы ЧИСТАЯ сумма строк kind='bonus' по чату (с учётом отзыва — отрицательных строк) не превышала `amount`:
    пишет разницу до полного бонуса, если чистая сумма меньше. Чат с полным (или большим — бонусы $10/$5 до 2026-11-10 не пересчитываются)
    бонусом ничего не получает — как раньше; чат с отозванным бонусом (возврат единственного платежа) получает отозванную часть, истраченная
    повторно не дарится. True — выдано сейчас. Вызывающий держит транзакцию."""
    net = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM chat_credits WHERE chat_id = ? AND kind = 'bonus'", (chat_id,)).fetchone()[0]
    deficit = round(amount - net, 8)
    if deficit <= 1e-9:
        return False
    conn.execute(
        "INSERT INTO chat_credits (ts, chat_id, amount, kind, note, by_user) VALUES (?, ?, ?, 'bonus', 'starter', NULL)",
        (int(time.time()), chat_id, deficit))
    return True


def init_db():
    conn = get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            telegram_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            role TEXT DEFAULT 'street' CHECK(role IN ('admin','premium','referral','street','banned')),
            referred_by INTEGER,
            referral_code TEXT UNIQUE,
            verified INTEGER DEFAULT 0,
            daily_messages INTEGER DEFAULT 0,
            daily_reset TEXT,
            created_at INTEGER,
            last_active INTEGER
        );

        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            timestamp INTEGER NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(telegram_id)
        );

        CREATE TABLE IF NOT EXISTS memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            fact TEXT NOT NULL,
            context TEXT NOT NULL DEFAULT 'private',
            chat_id INTEGER,
            created_at INTEGER NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(telegram_id)
        );

        CREATE TABLE IF NOT EXISTS group_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            user_id INTEGER,
            sender_name TEXT,
            content TEXT NOT NULL,
            is_bot INTEGER NOT NULL DEFAULT 0,
            timestamp INTEGER NOT NULL
        );

        -- v2.25.0: эмодзи-реакции людей (и свои реакции бота, user_id = id бота) на сообщения группы; чистится вместе с group_messages
        CREATE TABLE IF NOT EXISTS message_reactions (
            chat_id INTEGER NOT NULL,
            tg_message_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            sender_name TEXT,
            emoji TEXT NOT NULL,
            ts INTEGER NOT NULL,
            PRIMARY KEY (chat_id, tg_message_id, user_id, emoji)
        );

        CREATE TABLE IF NOT EXISTS allowed_chats (
            chat_id INTEGER PRIMARY KEY,
            name TEXT,
            status TEXT DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
            requested_by INTEGER,
            approved_by INTEGER,
            created_at INTEGER,
            approved_at INTEGER,
            daily_review_enabled INTEGER NOT NULL DEFAULT 1,
            weekly_review_enabled INTEGER NOT NULL DEFAULT 1,
            activity_percent INTEGER NOT NULL DEFAULT 0,
            autoignore_enabled INTEGER NOT NULL DEFAULT 1,
            reactions_enabled INTEGER NOT NULL DEFAULT 1
        );

        -- v3.9.0: дневные выжимки для недельного обзора (docs/claude/daily-review.md → «Недельный обзор»).
        -- day — дата КОНЦА окна по Берлину; topics — JSON тем (формат REVIEW_CHUNK_SYSTEM), stats — JSON счётчиков.
        CREATE TABLE IF NOT EXISTS review_digests (
            chat_id    INTEGER NOT NULL,
            day        TEXT    NOT NULL,
            since_ts   INTEGER NOT NULL,
            until_ts   INTEGER NOT NULL,
            human_msgs INTEGER NOT NULL,
            topics     TEXT    NOT NULL,
            stats      TEXT    NOT NULL,
            source     TEXT    NOT NULL,
            created_at INTEGER NOT NULL,
            PRIMARY KEY (chat_id, day)
        );

        CREATE TABLE IF NOT EXISTS chat_ignores (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            level INTEGER NOT NULL DEFAULT 0,
            ignored_until INTEGER,
            last_strike_ts INTEGER,
            PRIMARY KEY (chat_id, user_id)
        );

        -- ручной игнор (/ignore): бессрочный; отдельно от chat_ignores — лестница автоигнора свои строки перезаписывает и сбрасывает
        CREATE TABLE IF NOT EXISTS chat_blocked_users (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            added_by INTEGER,
            added_at INTEGER,
            PRIMARY KEY (chat_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS chat_managers (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            added_by INTEGER,
            added_at INTEGER,
            PRIMARY KEY (chat_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS wa_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            timestamp INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS wa_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT NOT NULL,
            fact TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chat_models (
            chat_id INTEGER PRIMARY KEY,
            model TEXT NOT NULL DEFAULT 'google-direct/gemini-3.1-flash-lite'
        );

        CREATE TABLE IF NOT EXISTS chat_search_mode (
            chat_id INTEGER PRIMARY KEY,
            mode TEXT NOT NULL DEFAULT 'auto'
        );

        CREATE TABLE IF NOT EXISTS chat_voice_mode (
            chat_id INTEGER PRIMARY KEY,
            mode TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chat_bot_names (
            chat_id INTEGER PRIMARY KEY,
            names TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chat_image_provider (
            chat_id INTEGER PRIMARY KEY,
            provider TEXT NOT NULL DEFAULT 'banana3'
        );

        CREATE TABLE IF NOT EXISTS chat_persona (
            chat_id INTEGER PRIMARY KEY,
            persona TEXT NOT NULL DEFAULT 'classic'
        );

        CREATE TABLE IF NOT EXISTS chat_review_persona (
            chat_id INTEGER PRIMARY KEY,
            persona TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dev_mode (
            user_id INTEGER PRIMARY KEY,
            enabled INTEGER NOT NULL,
            updated_ts INTEGER
        );

        CREATE TABLE IF NOT EXISTS dev_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            ts INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_dev_messages_user ON dev_messages (user_id, id);

        CREATE TABLE IF NOT EXISTS usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            chat_id INTEGER,
            chat_type TEXT,
            user_id INTEGER,
            kind TEXT NOT NULL,
            model TEXT,
            label TEXT,
            input INTEGER DEFAULT 0,
            output INTEGER DEFAULT 0,
            cache_write INTEGER DEFAULT 0,
            cache_read INTEGER DEFAULT 0,
            thinking INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL,
            billed INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS chat_credits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            kind TEXT NOT NULL,
            note TEXT,
            by_user INTEGER
        );

        -- Пополнения через Telegram Stars (feat/stars-topup, docs/claude/billing.md → «Пополнение Stars»).
        -- charge_id — telegram_payment_charge_id: PRIMARY KEY = идемпотентность (повтор апдейта не зачисляет дважды).
        CREATE TABLE IF NOT EXISTS star_payments (
            charge_id TEXT PRIMARY KEY,
            ts INTEGER NOT NULL,
            payer_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            stars INTEGER NOT NULL,
            usd REAL NOT NULL,
            rate REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'paid',
            refunded_ts INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_star_payments_chat_ts ON star_payments(chat_id, ts);

        -- Рассылка админа бота (feat/broadcast, docs/claude/broadcast.md). broadcasts — что слали, broadcast_log — кому и чем кончилось:
        -- строки status='pending' создаются сразу на всех получателей, поэтому /broadcast resume после рестарта дошлёт только им.
        CREATE TABLE IF NOT EXISTS broadcasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            admin_id INTEGER NOT NULL,
            src_chat_id INTEGER NOT NULL,
            src_message_id INTEGER NOT NULL,
            mode TEXT NOT NULL DEFAULT 'active',
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'running',
            finished_ts INTEGER
        );
        CREATE TABLE IF NOT EXISTS broadcast_log (
            broadcast_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            ts INTEGER,
            PRIMARY KEY (broadcast_id, chat_id)
        );

        -- Автодедупликация памяти (docs/claude/memory.md → «Автоматическая дедупликация»): когда группа фактов проверена в последний раз.
        -- chat_key = COALESCE(memory.chat_id, 0): личные факты (chat_id NULL) — 0. Чистится вместе с памятью человека (clear_memory, forget_apply).
        CREATE TABLE IF NOT EXISTS memory_dedup_state (
            user_id INTEGER NOT NULL,
            context TEXT NOT NULL,
            chat_key INTEGER NOT NULL,
            tier TEXT NOT NULL,
            checked_at INTEGER NOT NULL,
            facts_before INTEGER NOT NULL,
            facts_after INTEGER NOT NULL,
            status TEXT NOT NULL,
            cost_usd REAL,
            PRIMARY KEY (user_id, context, chat_key, tier)
        );

        CREATE TABLE IF NOT EXISTS daily_usage (
            day TEXT NOT NULL,
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            msgs INTEGER NOT NULL DEFAULT 0,
            limit_notified INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, chat_id, user_id)
        );

        -- v3.7.0: дневные счётчики активности участников группы (/stats, docs/claude/tz-activity-stats.md); day — по BERLIN_TZ, считает bot.py
        CREATE TABLE IF NOT EXISTS chat_activity_daily (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            day TEXT NOT NULL,
            msgs INTEGER NOT NULL DEFAULT 0,
            words INTEGER NOT NULL DEFAULT 0,
            media INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, day, user_id)
        );

        CREATE TABLE IF NOT EXISTS schema_migrations (
            name TEXT PRIMARY KEY,
            applied_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chat_extract_state (
            chat_id INTEGER PRIMARY KEY,
            last_extract_id INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS chat_rate_limits (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            interval_seconds INTEGER NOT NULL,
            last_ts INTEGER,
            PRIMARY KEY (chat_id, user_id)
        );

        CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id);
        CREATE INDEX IF NOT EXISTS idx_conv_ts ON conversations(user_id, timestamp);
        CREATE INDEX IF NOT EXISTS idx_memory_user ON memory(user_id);
        CREATE INDEX IF NOT EXISTS idx_group_chat ON group_messages(chat_id, timestamp);
        CREATE INDEX IF NOT EXISTS idx_usage_chat_ts ON usage_log(chat_id, ts);
        CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage_log(ts);
        -- покрывающие для баланса (SUM по chat_id без чтения таблицы)
        CREATE INDEX IF NOT EXISTS idx_usage_balance ON usage_log(chat_id, billed, cost_usd);
        CREATE INDEX IF NOT EXISTS idx_credits_balance ON chat_credits(chat_id, amount);
        CREATE INDEX IF NOT EXISTS idx_credits_chat ON chat_credits(chat_id);
        CREATE INDEX IF NOT EXISTS idx_wa_conv_phone ON wa_conversations(phone, timestamp);
        CREATE INDEX IF NOT EXISTS idx_wa_memory_phone ON wa_memory(phone);
    """)
    conn.commit()

    # Migrations for existing databases
    for migration in [
        "ALTER TABLE memory ADD COLUMN context TEXT NOT NULL DEFAULT 'private'",
        # feat/broadcast: id копии объявления в чате — по нему реплай на объявление опознаётся как «объявление админов», а не «твоё сообщение»
        "ALTER TABLE broadcast_log ADD COLUMN message_id INTEGER",
        "ALTER TABLE memory ADD COLUMN chat_id INTEGER",
        "ALTER TABLE group_messages ADD COLUMN is_bot INTEGER NOT NULL DEFAULT 0",
        # v2.1.0: hidden=1 — строка не уходит ни в один промпт (safety-блок провайдера, docs/claude/safety-unblock.md)
        "ALTER TABLE group_messages ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0",
        # v2.25.0: id сообщения Telegram у строки (реакции: сопоставить реакцию со строкой и поставить реакцию на сообщение из истории); NULL у старых строк
        "ALTER TABLE group_messages ADD COLUMN tg_message_id INTEGER",
        "CREATE INDEX IF NOT EXISTS idx_group_messages_tg ON group_messages(chat_id, tg_message_id)",
        # v2.26.0: id сообщения Telegram у реплики пользователя в личном треде (правка сообщения находит свою строку); NULL у старых строк и у ответов бота
        "ALTER TABLE conversations ADD COLUMN tg_message_id INTEGER",
        "CREATE INDEX IF NOT EXISTS idx_conversations_tg ON conversations(user_id, tg_message_id)",
        "ALTER TABLE memory ADD COLUMN tier TEXT NOT NULL DEFAULT 'long'",
        "ALTER TABLE memory ADD COLUMN expires_at INTEGER",
        # v0.9.0: чаты, залипшие на четвёртом поколении, переезжают на пятое.
        # Идемпотентно: после первого прогона строк под условие не остаётся.
        # (с 2026-10-04 — сразу на Sonnet 5.5, как и с Opus: claude-sonnet-5 из выбора убран, см. ниже)
        "UPDATE chat_models SET model='claude-sonnet-5-5' WHERE model LIKE 'claude-sonnet-4-%'",
        # (с 2026-09-23 — сразу на Opus 5.5: claude-opus-5 из выбора убран, см. ниже)
        "UPDATE chat_models SET model='claude-opus-5-5' WHERE model LIKE 'claude-opus-4-%'",
        "ALTER TABLE allowed_chats ADD COLUMN daily_review_enabled INTEGER NOT NULL DEFAULT 1",
        # v3.9.0: недельный обзор — свой флаг; существующим чатам значение копирует миграция weekly_review_flag ниже
        "ALTER TABLE allowed_chats ADD COLUMN weekly_review_enabled INTEGER NOT NULL DEFAULT 1",
        # feat/group-behavior: активность бота в группе (%) и автоигнор (docs/claude/group-chat.md).
        "ALTER TABLE allowed_chats ADD COLUMN activity_percent INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE allowed_chats ADD COLUMN autoignore_enabled INTEGER NOT NULL DEFAULT 1",
        # спонтанные эмодзи-реакции бота: выключатель /reactions
        "ALTER TABLE allowed_chats ADD COLUMN reactions_enabled INTEGER NOT NULL DEFAULT 1",
        # 2026-09-19: Fable 5 -> Fable 5.1 (пул подтверждён живым запросом). Без этой
        # миграции чаты на старой строке попадут в model_meta() фолбэк на дефолт
        # (Haiku) и /cost посчитает их по ценам Haiku, а не Fable.
        "UPDATE chat_models SET model='claude-fable-5-1' WHERE model='claude-fable-5'",
        # ТЗ v0.10: бан — отдельные колонки, не роль/статус (бан не трогает баланс и проверку).
        "ALTER TABLE allowed_chats ADD COLUMN banned INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN banned INTEGER NOT NULL DEFAULT 0",
        # 2026-09-23 (ТЗ feat/opus-5-5): Opus 5 -> Opus 5.5. chat_models — единственное
        # место, где хранится выбор модели чата, и оно же «прошлые платные настройки»:
        # free-режим эту таблицу не трогает (get_chat_model подменяет на лету). Точное
        # сравнение, не LIKE: claude-opus-5-5 и прочие строки не задеваем. usage_log —
        # история по замороженной цене, НЕ мигрируется.
        "UPDATE chat_models SET model='claude-opus-5-5' WHERE model='claude-opus-5'",
        # 2026-10-04 (ТЗ feat/sonnet-5-5): Sonnet 5 -> Sonnet 5.5, по образцу Opus выше.
        # Точное сравнение; usage_log не мигрируется (цена заморожена в cost_usd).
        "UPDATE chat_models SET model='claude-sonnet-5-5' WHERE model='claude-sonnet-5'",
        # 2026-10-09 (ТЗ feat/haiku-5-5): Haiku 4.5 -> Haiku 5.5. Явная запись Haiku в
        # chat_models — осознанный выбор платного чата (/haiku), поэтому мигрируем, а не
        # удаляем (иначе чат молча уехал бы на дорогой Sonnet). Старые дефолтные записи
        # убрала ещё _mig_defaults (billing_defaults, ТЗ v0.10) — повторять её не нужно.
        # Точное сравнение; usage_log не мигрируется (цена заморожена в cost_usd).
        "UPDATE chat_models SET model='claude-haiku-5-5' WHERE model='claude-haiku-4-5-20251001'",
        # Токены thinking (usage.output_tokens_details.thinking_tokens) — входят в output,
        # отдельно только для видимости доли thinking в расходах.
        "ALTER TABLE usage_log ADD COLUMN thinking INTEGER NOT NULL DEFAULT 0",
        # v2.20.0 (профиль v2): add|replace для предложений профиля; NULL у старых строк = умолчание поля.
        # На свежей базе таблицы ещё нет — ALTER молча падает, колонку даёт CREATE в _mig_profile.
        "ALTER TABLE profile_proposals ADD COLUMN op TEXT",
    ]:
        try:
            conn.execute(migration)
            conn.commit()
        except Exception:
            pass  # Column already exists

    _run_once(conn, "billing_access", _mig_access)
    _run_once(conn, "billing_defaults", _mig_defaults)
    _run_once(conn, "billing_starter_bonus", _mig_starter_bonus)
    _run_once(conn, "user_profile_v1", _mig_profile)
    _run_once(conn, "no_anthropic_models", _mig_no_anthropic)
    _run_once(conn, "lite_gone", _mig_lite_gone)   # строго ПОСЛЕ no_anthropic: тот пишет id Flash-Lite для бывших Haiku
    _run_once(conn, "flash_argon_gone", _mig_flash_argon_gone)   # строго ПОСЛЕ no_anthropic: тот пишет id Flash и Argon для бывших Sonnet/Opus
    _run_once(conn, "pool_gone", _mig_pool_gone)   # строго ПОСЛЕ flash_argon_gone: тот пишет gemini-4-carbon бывшим Flash
    _run_once(conn, "banana3_default", _mig_banana3_default)
    _run_once(conn, "flash_to_helium", _mig_flash_to_helium)
    _run_once(conn, "weekly_review_flag", _mig_weekly_review_flag)   # строго ПОСЛЕ ALTER колонки (список миграций выше)
    # куда переехали нерешённые предложения старого дайджеста (для ответа /profile_ok со старым номером)
    conn.execute("CREATE TABLE IF NOT EXISTS profile_digest_moves (old_id INTEGER PRIMARY KEY, new_id INTEGER NOT NULL)")
    # daily_usage нужна только за сегодня; строки старше недели — мусор.
    try:
        conn.execute("DELETE FROM daily_usage WHERE day < date('now', '-7 days')")
        conn.commit()
    except Exception:
        logger.exception("daily_usage cleanup failed")

    conn.close()
    logger.info("Database initialized")


# --- Users ---

def get_user(telegram_id: int) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)).fetchone()
    conn.close()
    if row:
        return dict(row)
    return None


def create_user(telegram_id: int, username: str = None, full_name: str = None,
                role: str = "street") -> dict:
    conn = get_conn()
    now = int(time.time())
    today = time.strftime("%Y-%m-%d")
    # referral_code/referred_by/daily_messages/daily_reset — мёртвые колонки (ТЗ v0.10):
    # таблицу не пересобирали (CHECK на role, UNIQUE на referral_code), NULL в UNIQUE безопасен.
    conn.execute(
        "INSERT OR IGNORE INTO users (telegram_id, username, full_name, role, "
        "verified, daily_messages, daily_reset, created_at, last_active) "
        "VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)",
        (telegram_id, username, full_name, role,
         1 if role in ('admin', 'premium') else 0, today, now, now)
    )
    conn.commit()
    conn.close()
    return get_user(telegram_id)


def get_or_create_user(telegram_id: int, username: str = None, full_name: str = None) -> dict:
    user = get_user(telegram_id)
    if not user:
        user = create_user(telegram_id, username, full_name)
    else:
        conn = get_conn()
        conn.execute("UPDATE users SET last_active = ?, username = COALESCE(?, username), "
                     "full_name = COALESCE(?, full_name) WHERE telegram_id = ?",
                     (int(time.time()), username, full_name, telegram_id))
        conn.commit()
        conn.close()
    return user


def set_role(telegram_id: int, role: str):
    conn = get_conn()
    conn.execute("UPDATE users SET role = ? WHERE telegram_id = ?", (role, telegram_id))
    if role in ('admin', 'premium'):
        conn.execute("UPDATE users SET verified = 1 WHERE telegram_id = ?", (telegram_id,))
    conn.commit()
    conn.close()


def set_verified(telegram_id: int, verified: bool = True):
    conn = get_conn()
    conn.execute("UPDATE users SET verified = ? WHERE telegram_id = ?", (1 if verified else 0, telegram_id))
    conn.commit()
    conn.close()


def list_users_by_role(role: str) -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM users WHERE role = ? ORDER BY created_at", (role,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_all_users() -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM users ORDER BY role, created_at").fetchall()
    conn.close()
    return [dict(r) for r in rows]


# --- Conversations ---

def save_message(user_id: int, role: str, content: str, tg_message_id: int | None = None):
    """Строка личного треда. tg_message_id — id сообщения Telegram, только у реплики пользователя (правка сообщения, v2.26.0)."""
    conn = get_conn()
    conn.execute("INSERT INTO conversations (user_id, role, content, timestamp, tg_message_id) VALUES (?, ?, ?, ?, ?)",
                 (user_id, role, content, int(time.time()), tg_message_id))
    conn.commit()
    conn.close()


def get_private_user_row(user_id: int, tg_message_id: int) -> str | None:
    """Текст реплики пользователя в личном треде по id сообщения Telegram (None — строки нет: до v2.26.0 или не записывалась)."""
    conn = get_conn()
    row = conn.execute("SELECT content FROM conversations WHERE user_id = ? AND role = 'user' AND tg_message_id = ? "
                       "ORDER BY id DESC LIMIT 1", (user_id, tg_message_id)).fetchone()
    conn.close()
    return row[0] if row else None


def edit_private_message(user_id: int, tg_message_id: int, content: str) -> bool:
    """Заменить текст реплики пользователя (правка сообщения, v2.26.0). True — строка найдена."""
    conn = get_conn()
    cur = conn.execute("UPDATE conversations SET content = ? WHERE id = ("
                       "SELECT id FROM conversations WHERE user_id = ? AND role = 'user' AND tg_message_id = ? "
                       "ORDER BY id DESC LIMIT 1)", (content, user_id, tg_message_id))
    conn.commit()
    changed = cur.rowcount > 0
    conn.close()
    return changed


def get_group_human_row(chat_id: int, tg_message_id: int) -> str | None:
    """Текст строки человека (is_bot=0) в транскрипте группы по id сообщения Telegram; None — строки нет."""
    conn = get_conn()
    row = conn.execute("SELECT content FROM group_messages WHERE chat_id = ? AND tg_message_id = ? AND is_bot = 0 "
                       "ORDER BY id DESC LIMIT 1", (chat_id, tg_message_id)).fetchone()
    conn.close()
    return row[0] if row else None


def edit_group_message(chat_id: int, tg_message_id: int, content: str) -> bool:
    """Заменить текст строки человека в транскрипте группы (правка сообщения, v2.26.0). Ищет по (chat_id, tg_message_id),
    строки бота и других чатов не трогает; hidden не меняет (скрытая остаётся скрытой). True — строка найдена."""
    conn = get_conn()
    cur = conn.execute("UPDATE group_messages SET content = ? WHERE id = ("
                       "SELECT id FROM group_messages WHERE chat_id = ? AND tg_message_id = ? AND is_bot = 0 "
                       "ORDER BY id DESC LIMIT 1)", (content, chat_id, tg_message_id))
    conn.commit()
    changed = cur.rowcount > 0
    conn.close()
    return changed


def get_conversation(user_id: int, limit: int = 40) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT role, content FROM conversations WHERE user_id = ? ORDER BY timestamp DESC LIMIT ?",
        (user_id, limit)
    ).fetchall()
    conn.close()
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def count_conversation(user_id: int) -> int:
    """Сколько реплик в личном треде (всего, без LIMIT)."""
    conn = get_conn()
    n = conn.execute("SELECT COUNT(*) FROM conversations WHERE user_id = ?", (user_id,)).fetchone()[0]
    conn.close()
    return n


def get_conversation_rows(user_id: int, limit: int) -> list[dict]:
    """Последние limit строк треда С id (старые->новые). Для окна истории шагами
    (prompt cache, docs/claude/prompt-cache.md): якорь окна — id строки, а не счёт.
    Порядок по id (вставка), а не по timestamp: пара user/assistant в одну секунду
    иначе меняется местами непредсказуемо."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, role, content FROM conversations WHERE user_id = ? ORDER BY id DESC LIMIT ?",
        (user_id, limit)
    ).fetchall()
    conn.close()
    return [{"id": r["id"], "role": r["role"], "content": r["content"]} for r in reversed(rows)]


def backfill_threads() -> list[dict]:
    """Личные треды для первичной обработки памяти (docs/claude/tz-private-memory.md, часть 2), только чтение:
    [{user_id, rows, max_id}] по возрастанию user_id."""
    conn = get_conn()
    rows = conn.execute("SELECT user_id, COUNT(*) AS n, MAX(id) AS mx FROM conversations GROUP BY user_id ORDER BY user_id").fetchall()
    conn.close()
    return [{"user_id": r["user_id"], "rows": r["n"], "max_id": r["mx"]} for r in rows]


def conversation_chunk(user_id: int, after_id: int, to_id: int, limit: int) -> list[dict]:
    """Строки треда с id в (after_id, to_id] по ВОЗРАСТАНИЮ id, не больше limit (старые → новые). Для первичной обработки памяти."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, role, content FROM conversations WHERE user_id = ? AND id > ? AND id <= ? ORDER BY id ASC LIMIT ?",
        (user_id, after_id, to_id, limit)).fetchall()
    conn.close()
    return [{"id": r["id"], "role": r["role"], "content": r["content"]} for r in rows]


def conversation_lengths(user_id: int, after_id: int, to_id: int) -> list[int]:
    """Длины (в знаках) реплик треда с id в (after_id, to_id] по ВОЗРАСТАНИЮ id — для точного `dry` первичной обработки (содержимое не читаем)."""
    conn = get_conn()
    rows = conn.execute("SELECT LENGTH(content) FROM conversations WHERE user_id = ? AND id > ? AND id <= ? ORDER BY id ASC",
                        (user_id, after_id, to_id)).fetchall()
    conn.close()
    return [r[0] or 0 for r in rows]


def usage_label_sum(label: str, chat_id: int, since_ts: int = 0) -> tuple[int, float]:
    """(число строк, сумма cost_usd) usage_log по метке на чат с момента since_ts — расход первичной обработки."""
    conn = get_conn()
    n, cost = conn.execute("SELECT COUNT(*), COALESCE(SUM(cost_usd), 0) FROM usage_log WHERE label = ? AND chat_id = ? AND ts >= ?",
                           (label, chat_id, since_ts)).fetchone()
    conn.close()
    return n, float(cost)


def dedup_state_put(user_id: int, context: str, chat_id, tier: str, checked_at: int, facts_before: int, facts_after: int,
                    status: str, cost_usd: float | None = None) -> None:
    """Отметка «группа проверена» (автодедуп). chat_id — как в memory (None для личных). Перезаписывает прежнюю."""
    conn = get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO memory_dedup_state (user_id, context, chat_key, tier, checked_at, facts_before, facts_after, "
            "status, cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, context, chat_id or 0, tier or "long", int(checked_at), int(facts_before), int(facts_after), status, cost_usd))
        conn.commit()
    finally:
        conn.close()


def dedup_due_groups(min_facts: int, min_new: int, new_ratio: float, now: int | None = None) -> list[tuple]:
    """Группы живых фактов, которые пора проверять автодедупом: [((user_id, context, chat_id|None, tier), новых, первый_раз)], по числу
    новых по убыванию. Условие: живых фактов >= min_facts И (отметки нет ИЛИ фактов с created_at > checked_at >= max(min_new,
    ceil(new_ratio × facts_after)) ИЛИ профиль человека (user_profile.updated_at) менялся после checked_at). «Живой» — как у бота при чтении:
    expires_at пуст или в будущем."""
    now = int(time.time()) if now is None else now
    conn = get_conn()
    try:
        rows = conn.execute("SELECT user_id, context, chat_id, COALESCE(tier, 'long') AS tier, created_at FROM memory "
                            "WHERE expires_at IS NULL OR expires_at > ?", (now,)).fetchall()
        state = {(r["user_id"], r["context"], r["chat_key"], r["tier"]): (r["checked_at"], r["facts_after"])
                 for r in conn.execute("SELECT user_id, context, chat_key, tier, checked_at, facts_after FROM memory_dedup_state")}
        # Профиль подтвердили/поправили ПОСЛЕ последней проверки группы → группа снова к проверке, даже если новых фактов нет:
        # дедуп сверяет факты с профилем (v2.22.0), а у давно молчащего человека новых фактов не будет. Личка в профиле — chat_id=0.
        prof_at = {(r["user_id"], r["context"], r["chat_id"]): r["at"]
                   for r in conn.execute("SELECT user_id, context, chat_id, MAX(updated_at) AS at FROM user_profile "
                                         "GROUP BY user_id, context, chat_id")}
    finally:
        conn.close()
    groups: dict = {}
    for r in rows:
        groups.setdefault((r["user_id"], r["context"], r["chat_id"], r["tier"]), []).append(r["created_at"])
    out = []
    for key, created in groups.items():
        if len(created) < min_facts:
            continue
        st = state.get((key[0], key[1], key[2] or 0, key[3]))
        if st is None:
            out.append((key, len(created), True))
            continue
        checked_at, after = st
        new = sum(1 for c in created if c > checked_at)
        profile_changed = (prof_at.get((key[0], key[1], key[2] or 0)) or 0) > checked_at
        if new >= max(min_new, math.ceil(new_ratio * after)) or profile_changed:
            out.append((key, new, False))
    out.sort(key=lambda t: (-t[1], t[0][0], t[0][1], t[0][2] or 0, t[0][3]))
    return out


def clear_conversation(user_id: int):
    conn = get_conn()
    conn.execute("DELETE FROM conversations WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()


# --- Memory ---

def get_memory(user_id: int, context: str = "private", chat_id: int = None,
               long_limit: int = None, medium_limit: int = None) -> list[str]:
    """Факты одного человека в одном контексте (личка, либо конкретный чат группы).

    long_limit/medium_limit — потолок на tier для ЭТОГО конкретного чтения; по умолчанию
    (None) — MEMORY_LONG_PER_USER/MEMORY_MEDIUM_PER_USER, те же, что кормят system-prompt
    (см. get_all_chat_memory). `/memory` передаёт побольше — MEMORY_LONG_DISPLAY/
    MEMORY_MEDIUM_DISPLAY (30/10), `/memory_full` — заведомо огромные числа (без потолка
    вообще). Без потолка по умолчанию /memory в группе для давнего активного участника
    рассыпалась на несколько сообщений вперемешку с обрывками слов посреди строки (найдено
    2026-08-31: 740 фактов на одного человека в одном чате, 34k символов — извлечение
    памяти плодит почти дубли типа "Поделился фото"/"Поделился фото в чате"/"Отправил фото
    в чат" вместо дедупа; сама гигиена дублей — отдельная открытая задача, см.
    docs/claude/open-tasks.md).
    """
    if long_limit is None:
        long_limit = MEMORY_LONG_PER_USER
    if medium_limit is None:
        medium_limit = MEMORY_MEDIUM_PER_USER
    conn = get_conn()
    now = int(time.time())
    chat_filter = "AND chat_id = ?" if (context == "group" and chat_id) else "AND chat_id IS NULL"
    params = (user_id, context) + ((chat_id,) if (context == "group" and chat_id) else ()) + (now,)
    rows = conn.execute(
        f"""
        WITH ranked AS (
            SELECT fact, created_at, COALESCE(tier, 'long') AS tier,
                   ROW_NUMBER() OVER (
                       PARTITION BY COALESCE(tier, 'long')
                       ORDER BY created_at DESC
                   ) AS rn
            FROM memory
            WHERE user_id = ? AND context = ? {chat_filter}
              AND (expires_at IS NULL OR expires_at > ?)
        )
        SELECT fact FROM ranked
        WHERE (tier = 'medium' AND rn <= ?) OR (tier != 'medium' AND rn <= ?)
        ORDER BY created_at
        """,
        params + (medium_limit, long_limit)
    ).fetchall()
    conn.close()
    return [r["fact"] for r in rows]


def add_memory_facts(user_id: int, facts: list[str], context: str = "private", chat_id: int = None,
                     tier: str = "long", expires_at: int = None):
    conn = get_conn()
    existing = set(get_memory(user_id, context, chat_id))
    now = int(time.time())
    for fact in facts:
        if fact not in existing:
            conn.execute(
                "INSERT INTO memory (user_id, fact, context, chat_id, created_at, tier, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, fact, context, chat_id, now, tier, expires_at)
            )
    conn.commit()
    conn.close()


# --- Память по строкам: экран «Память» мини-приложения (issue #29, docs/claude/miniapp.md). В промпт эти функции ничего не отдают.

MEMORY_FACT_MAX = 500       # символов в исправленном вручную факте (факт уходит в system-prompt)


def _memory_scope(context: str, chat_id) -> tuple[str, tuple]:
    """Условие области памяти: ('private', *) — личные строки (chat_id IS NULL), ('group', id) — этот чат. Остальное — ValueError."""
    if context == "private":
        return "context = 'private' AND chat_id IS NULL", ()
    if context == "group" and chat_id:
        return "context = 'group' AND chat_id = ?", (int(chat_id),)
    raise ValueError(f"memory: неизвестная область {context!r}/{chat_id!r}")


def list_memory_users(context: str, chat_id=None, limit: int = 1000) -> list[dict]:
    """Люди, о которых в этой области есть живые факты или проверенный профиль: [{user_id, name, facts}], по имени.
    Имя — последний ник в этом чате, иначе имя из users, иначе id."""
    where, args = _memory_scope(context, chat_id)
    cid = profile_chat_id(context, chat_id)
    conn = get_conn()
    try:
        counts = {r["user_id"]: r["n"] for r in conn.execute(
            f"SELECT user_id, COUNT(*) AS n FROM memory WHERE {where} AND (expires_at IS NULL OR expires_at > ?) GROUP BY user_id",
            (*args, int(time.time())))}
        for r in conn.execute("SELECT DISTINCT user_id FROM user_profile WHERE context = ? AND chat_id = ?", (context, cid)):
            counts.setdefault(r["user_id"], 0)
        out = [{"user_id": u, "name": _memory_user_name(conn, u, cid), "facts": n} for u, n in counts.items()]
    finally:
        conn.close()
    out.sort(key=lambda p: (p["name"].lower(), p["user_id"]))
    return out[:limit]


def _memory_user_name(conn, user_id: int, chat_id: int) -> str:
    row = None
    if chat_id:
        row = conn.execute("SELECT sender_name AS n FROM group_messages WHERE chat_id = ? AND user_id = ? AND sender_name IS NOT NULL "
                           "ORDER BY id DESC LIMIT 1", (chat_id, user_id)).fetchone()
    if not row:
        row = conn.execute("SELECT COALESCE(full_name, username) AS n FROM users WHERE telegram_id = ?", (user_id,)).fetchone()
    return (row["n"] if row and row["n"] else None) or str(user_id)


def memory_user_name(user_id: int, chat_id: int = 0) -> str:
    conn = get_conn()
    try:
        return _memory_user_name(conn, user_id, chat_id)
    finally:
        conn.close()


def list_memory_rows(user_id: int, context: str, chat_id=None, limit: int = 200, offset: int = 0) -> tuple[list[dict], int]:
    """(живые факты области строками [{id, fact, tier, created_at, expires_at}], новые сверху, страница; всего живых)."""
    where, args = _memory_scope(context, chat_id)
    cond = f"user_id = ? AND {where} AND (expires_at IS NULL OR expires_at > ?)"
    params = (user_id, *args, int(time.time()))
    conn = get_conn()
    try:
        total = conn.execute(f"SELECT COUNT(*) FROM memory WHERE {cond}", params).fetchone()[0]
        rows = conn.execute(f"SELECT id, fact, COALESCE(tier, 'long') AS tier, created_at, expires_at FROM memory WHERE {cond} "
                            "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?", (*params, limit, max(0, offset))).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows], total


def delete_memory_fact(fact_id: int, user_id: int, context: str, chat_id=None) -> bool:
    """Удалить ОДИН факт по id в пределах человека и области. False — такой строки там нет."""
    where, args = _memory_scope(context, chat_id)
    conn = get_conn()
    try:
        n = conn.execute(f"DELETE FROM memory WHERE id = ? AND user_id = ? AND {where}", (fact_id, user_id, *args)).rowcount
        conn.commit()
    finally:
        conn.close()
    return n > 0


def update_memory_fact(fact_id: int, user_id: int, context: str, chat_id, text: str) -> bool:
    """Заменить текст факта (дата, tier и срок прежние) и той же транзакцией снять отметку автодедупа этой группы фактов —
    следующий прогон перепроверит. False — такой строки у человека в этой области нет. Длину проверяет вызывающий (MEMORY_FACT_MAX)."""
    where, args = _memory_scope(context, chat_id)
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(f"SELECT COALESCE(tier, 'long') AS tier FROM memory WHERE id = ? AND user_id = ? AND {where}",
                               (fact_id, user_id, *args)).fetchone()
            if row is not None:
                conn.execute("UPDATE memory SET fact = ? WHERE id = ?", (text, fact_id))
                conn.execute("DELETE FROM memory_dedup_state WHERE user_id = ? AND context = ? AND chat_key = ? AND tier = ?",
                             (user_id, context, args[0] if args else 0, row["tier"]))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    finally:
        conn.close()
    return row is not None


def purge_expired_memory() -> int:
    """Удалить просроченные факты (expires_at <= now). Возвращает число удалённых строк.

    Бот и так не читает просроченное (фильтр `expires_at > now` во всех чтениях), но удалять
    его никто не удалял — таблица копила medium-мусор бесконечно (docs/claude/memory.md, TTL).
    long (expires_at IS NULL) не трогается никогда.
    """
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM memory WHERE expires_at IS NOT NULL AND expires_at <= ?",
                           (int(time.time()),))
        conn.commit()
        n = cur.rowcount
    finally:
        conn.close()
    logger.info(f"purge_expired_memory: удалено просроченных фактов: {n}")
    return n


# --- Профиль участника (docs/claude/profile.md) ---
# Подтверждённые человеком/админом значения полей + очередь предложений от модели. Профиль свой в каждом чате:
# (user_id, context, chat_id); личка — context='private', chat_id=0 (не NULL: PRIMARY KEY с NULL не держит
# уникальность). Модель только ПРЕДЛАГАЕТ (profile_proposals), в user_profile пишет админ (/profile_ok или dedup TUI).

# Порядок = порядок показа. username в профиль не дублируем — он есть в users.
PROFILE_FIELDS = ("name", "gender", "nicknames", "birth_year", "city", "profession", "hobbies", "family",
                  "communication")
PROFILE_LABELS = {
    "name": "Имя", "gender": "Пол", "nicknames": "Прозвища", "birth_year": "Год рождения",
    "city": "Город", "profession": "Профессия", "hobbies": "Увлечения", "family": "Семья",
    "communication": "Как общаться",
}
# Любой источник в system-prompt — с лимитом по РАЗМЕРУ (docs/claude/memory.md, общий инвариант).
PROFILE_VALUE_MAX = 200     # символов в одном значении однозначного поля
PROFILE_LIST_VALUE_MAX = 400  # символов в многозначном поле: список растёт дополнениями (v3.12.2, docs/claude/profile.md)
PROFILE_TOTAL_MAX = 1200    # символов значений на один профиль (не менялся — потолок на человека в промпте тот же)
PROFILE_EVIDENCE_MAX = 200
# Многозначные поля: предложение ДОПОЛНЯЕТ значение (op=add), а не заменяет (v2.20.0, docs/claude/profile.md).
PROFILE_LIST_FIELDS = ("nicknames", "hobbies", "family", "communication")


def profile_value_max(field: str) -> int:
    """Потолок длины значения поля: многозначные — PROFILE_LIST_VALUE_MAX, остальные — PROFILE_VALUE_MAX."""
    return PROFILE_LIST_VALUE_MAX if field in PROFILE_LIST_FIELDS else PROFILE_VALUE_MAX


def _mig_profile(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS user_profile (
            user_id INTEGER NOT NULL, context TEXT NOT NULL, chat_id INTEGER NOT NULL,
            field TEXT NOT NULL, value TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at INTEGER NOT NULL, updated_by INTEGER,
            PRIMARY KEY (user_id, context, chat_id, field)
        );
        CREATE TABLE IF NOT EXISTS profile_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL, context TEXT NOT NULL, chat_id INTEGER NOT NULL,
            field TEXT NOT NULL, old_value TEXT, new_value TEXT NOT NULL,
            evidence TEXT,
            created_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            digest_id INTEGER, decided_at INTEGER, decided_by INTEGER,
            op TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_profile_prop_status ON profile_proposals(status, digest_id);
        CREATE INDEX IF NOT EXISTS idx_profile_prop_user ON profile_proposals(user_id, context, chat_id, field);
    """)


def profile_chat_id(context: str, chat_id) -> int:
    return 0 if context == "private" else int(chat_id or 0)


def _clean_profile_value(field: str, value) -> str | None:
    """Чистое значение поля БЕЗ обрезки по длине или None (мусор). birth_year — ГОД (опц. «≈»), не возраст."""
    if field not in PROFILE_FIELDS or not isinstance(value, (str, int)):
        return None
    v = " ".join(str(value).split()).strip()
    if not v:
        return None
    if field == "birth_year":
        approx = v.startswith(("≈", "~"))
        digits = v.lstrip("≈~ ").strip()
        if not digits.isdigit() or not (1900 <= int(digits) <= time.localtime().tm_year):
            return None
        return ("≈" if approx else "") + digits
    return v


def normalize_profile_value(field: str, value) -> str | None:
    """Чистое значение поля или None (мусор); значение от модели режется до profile_value_max(field)."""
    v = _clean_profile_value(field, value)
    return v if v is None or field == "birth_year" else v[:profile_value_max(field)]


def _profile_items(text: str) -> list[tuple[str, str]]:
    """[(ключ для сравнения, элемент как написан)] — части по `;` и `,`; ключ без регистра и лишних пробелов."""
    out = []
    for part in re.split(r"[;,]", text or ""):
        p = " ".join(part.split())
        if p:
            out.append((p.lower(), p))
    return out


def profile_merge(current: str, item: str) -> str:
    """Склейка многозначного поля (чистая функция, без БД). current — значение сейчас, item — предложенное.

    Все элементы item уже в current -> current. item содержит все элементы current (модель дала полный список)
    -> item. Иначе current + "; " + то, чего в current нет (при полном отсутствии общего — item как написан).
    """
    cur, new = _profile_items(current), _profile_items(item)
    if not cur:
        return (item or "").strip()
    if not new:
        return current
    cur_keys, new_keys = {k for k, _ in cur}, {k for k, _ in new}
    if new_keys <= cur_keys:
        return current
    if cur_keys <= new_keys:
        return item.strip()
    if not (cur_keys & new_keys):
        return current.rstrip().rstrip(";,").rstrip() + "; " + item.strip()
    return current.rstrip().rstrip(";,").rstrip() + "; " + "; ".join(t for k, t in new if k not in cur_keys)


def profile_after_marked(current: str | None, result: str) -> str:
    """«Стало» для дайджеста/TUI: результат с пометкой «＋» перед добавленными элементами (результат склейки
    начинается с текущего значения). Без текущего или при замене — как есть; ничего нового — «(уже есть)»."""
    if not current:
        return result
    if result == current:
        return f"{current} (уже есть)"
    if result.startswith(current + "; "):
        return f"{current}; ＋{result[len(current) + 2:]}"
    return result


def profile_op(field: str, op) -> str:
    """Эффективный op: многозначное поле — add (replace только явный), остальные — всегда replace."""
    if field not in PROFILE_LIST_FIELDS:
        return "replace"
    return "replace" if op == "replace" else "add"


class _Conn:
    """with-обёртка: своё соединение закрывается, переданное снаружи — нет."""
    def __init__(self, conn=None):
        self.own = conn is None
        self.conn = get_conn() if conn is None else conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        if self.own:
            self.conn.close()


def get_profile(user_id: int, context: str, chat_id, conn=None) -> dict:
    """{field: value} в порядке PROFILE_FIELDS (только заполненные)."""
    with _Conn(conn) as c:
        rows = {r["field"]: r["value"] for r in c.execute(
            "SELECT field, value FROM user_profile WHERE user_id = ? AND context = ? AND chat_id = ?",
            (user_id, context, profile_chat_id(context, chat_id)))}
    return {f: rows[f] for f in PROFILE_FIELDS if f in rows}


def get_chat_profiles(chat_id: int, limit: int = 40, conn=None) -> list[dict]:
    """Профили участников ЭТОГО чата: [{"user_id","name","profile":{...}}]. Изоляция по chat_id."""
    with _Conn(conn) as c:
        rows = c.execute(
            """SELECT p.user_id, p.field, p.value,
                      COALESCE((SELECT gm.sender_name FROM group_messages gm
                                WHERE gm.chat_id = p.chat_id AND gm.user_id = p.user_id
                                  AND gm.sender_name IS NOT NULL ORDER BY gm.timestamp DESC LIMIT 1),
                               u.full_name, CAST(p.user_id AS TEXT)) AS name
               FROM user_profile p LEFT JOIN users u ON u.telegram_id = p.user_id
               WHERE p.context = 'group' AND p.chat_id = ? ORDER BY p.user_id""", (chat_id,)).fetchall()
    people: dict[int, dict] = {}
    for r in rows:
        people.setdefault(r["user_id"], {"user_id": r["user_id"], "name": r["name"], "raw": {}})["raw"][r["field"]] = r["value"]
    out = []
    for p in list(people.values())[:limit]:
        out.append({"user_id": p["user_id"], "name": p["name"],
                    "profile": {f: p["raw"][f] for f in PROFILE_FIELDS if f in p["raw"]}})
    return out


def get_profile_rows(user_id: int, context: str, chat_id, conn=None) -> tuple[dict, list[dict]]:
    """Для экрана «Память»: ({field: {value, source, updated_at}}, ожидающие предложения [{field, new_value, op, created_at}])."""
    cid = profile_chat_id(context, chat_id)
    with _Conn(conn) as c:
        fields = {r["field"]: {"value": r["value"], "source": r["source"], "updated_at": r["updated_at"]} for r in c.execute(
            "SELECT field, value, source, updated_at FROM user_profile WHERE user_id = ? AND context = ? AND chat_id = ?",
            (user_id, context, cid))}
        pending = [dict(r) for r in c.execute(
            "SELECT field, new_value, op, created_at FROM profile_proposals WHERE status = 'pending' AND user_id = ? AND context = ? "
            "AND chat_id = ? ORDER BY id LIMIT 100", (user_id, context, cid))]
    return fields, pending


def profile_value_error(field: str, value) -> str | None:
    """Причина, по которой значение нельзя принять из формы, или None (та же проверка длины, что в `_set_field`)."""
    v = _clean_profile_value(field, value)
    if v is None:
        return "некорректное значение"
    if len(v) > profile_value_max(field):
        return f"поле переполнено ({len(v)} знаков из {profile_value_max(field)})"
    return None


def profile_overflow(field: str, value, others_len: int = 0) -> str | None:
    """Не влезет ли значение при записи (для пометки в дайджесте и TUI заранее): «N из M знаков» / None."""
    v = _clean_profile_value(field, value)
    if v is None:
        return None
    if len(v) > profile_value_max(field):
        return f"{len(v)} знаков из {profile_value_max(field)}"
    if others_len + len(v) > PROFILE_TOTAL_MAX:
        return f"профиль {others_len + len(v)} знаков из {PROFILE_TOTAL_MAX}"
    return None


def get_pending_map(context: str, chat_id, conn=None) -> dict:
    """{user_id: {field: new_value}} — ожидающие предложения в этом чате (чтобы извлечение не предлагало то же)."""
    with _Conn(conn) as c:
        rows = c.execute(
            "SELECT user_id, field, new_value FROM profile_proposals WHERE status = 'pending' AND context = ? AND chat_id = ?",
            (context, profile_chat_id(context, chat_id))).fetchall()
    out: dict = {}
    for r in rows:
        out.setdefault(r["user_id"], {})[r["field"]] = r["new_value"]
    return out


def add_profile_proposals(user_id: int, context: str, chat_id, updates: list, conn=None) -> dict:
    """Сохранить предложения модели. -> счётчики {new, same, superseded, bad}.

    Многозначные поля (PROFILE_LIST_FIELDS) по умолчанию op=add: предложение ДОПОЛНЯЕТ значение (склейка
    `profile_merge` — при approve поверх ТЕКУЩЕГО). Все элементы уже в профиле -> same. Уже висит pending по полю ->
    не теряем: новое pending со склейкой, старое -> superseded. replace (и все однозначные поля): то же значение,
    что в профиле или в pending -> ничего; иначе новое pending, старое -> superseded. Неизвестное поле/мусор
    отбрасываются с warning.
    """
    cid = profile_chat_id(context, chat_id)
    res = {"new": 0, "same": 0, "superseded": 0, "bad": 0}
    now = int(time.time())
    with _Conn(conn) as c:
        for u in updates or []:
            if not isinstance(u, dict):
                res["bad"] += 1
                continue
            field = u.get("field")
            if field not in PROFILE_FIELDS:
                logger.warning(f"profile_updates: неизвестное поле {field!r} (uid={user_id}) — отброшено")
                res["bad"] += 1
                continue
            value = normalize_profile_value(field, u.get("value"))
            if value is None:
                res["bad"] += 1
                continue
            op = profile_op(field, u.get("op"))
            ev = u.get("evidence")
            ev = " ".join(str(ev).split())[:PROFILE_EVIDENCE_MAX] if ev else None
            cur = c.execute("SELECT value FROM user_profile WHERE user_id=? AND context=? AND chat_id=? AND field=?",
                            (user_id, context, cid, field)).fetchone()
            pend = c.execute("SELECT id, new_value, op, evidence FROM profile_proposals WHERE user_id=? AND context=? "
                             "AND chat_id=? AND field=? AND status='pending' ORDER BY id",
                             (user_id, context, cid, field)).fetchall()
            new_value, new_op = value, op
            if op == "add":
                if cur and profile_merge(cur["value"], value) == cur["value"]:
                    res["same"] += 1            # всё это в профиле уже есть
                    continue
                if pend:
                    # не теряем висящее: склейка с pending (op старого, если тот replace, иначе add)
                    last = pend[-1]
                    new_op = "replace" if profile_op(field, last["op"]) == "replace" else "add"
                    new_value = profile_merge(last["new_value"], value)
                    if new_value == last["new_value"]:
                        res["same"] += 1
                        continue
                    old_ev = last["evidence"]
                    if old_ev and ev and old_ev != ev:
                        ev = f"{old_ev[:PROFILE_EVIDENCE_MAX // 2 - 2]} / {ev[:PROFILE_EVIDENCE_MAX // 2 - 2]}"
                    else:
                        ev = ev or old_ev
            else:
                if cur and cur["value"] == value:
                    # модель подтвердила ТЕКУЩЕЕ значение — висящие предложения с другим значением устарели
                    for p in pend:
                        c.execute("UPDATE profile_proposals SET status='superseded', decided_at=? WHERE id=?", (now, p["id"]))
                        res["superseded"] += 1
                    res["same"] += 1
                    continue
                if any(p["new_value"] == value and profile_op(field, p["op"]) == "replace" for p in pend):
                    res["same"] += 1
                    continue
            for p in pend:
                c.execute("UPDATE profile_proposals SET status='superseded', decided_at=? WHERE id=?", (now, p["id"]))
                res["superseded"] += 1
            c.execute("INSERT INTO profile_proposals (user_id, context, chat_id, field, old_value, new_value, evidence, "
                      "created_at, status, op) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                      (user_id, context, cid, field, cur["value"] if cur else None, new_value, ev, now, new_op))
            res["new"] += 1
        c.commit()
    return res


def _set_field(c, user_id, context, chat_id, field, value, source, by, now) -> str | None:
    """Записать поле профиля; None — успех, иначе причина отказа. Длиннее profile_value_max(field) НЕ режем молча
    ни в одном пути (склейка approve, replace, правка админа в TUI): рвать элемент посередине нельзя — отказ.
    Значение от модели обрезается раньше, при создании предложения (normalize_profile_value)."""
    value = _clean_profile_value(field, value)
    if value is not None and len(value) > profile_value_max(field):
        return f"поле переполнено ({len(value)} знаков из {profile_value_max(field)}) — сократи в TUI"
    if value is None:
        return "некорректное значение"
    cid = profile_chat_id(context, chat_id)
    others = sum(len(r["value"]) for r in c.execute(
        "SELECT value FROM user_profile WHERE user_id=? AND context=? AND chat_id=? AND field != ?",
        (user_id, context, cid, field)))
    if others + len(value) > PROFILE_TOTAL_MAX:
        return f"профиль длиннее {PROFILE_TOTAL_MAX} символов (было бы {others + len(value)}) — сократи в TUI"
    c.execute("INSERT INTO user_profile (user_id, context, chat_id, field, value, source, updated_at, updated_by) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(user_id, context, chat_id, field) DO UPDATE SET "
              "value=excluded.value, source=excluded.source, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
              (user_id, context, cid, field, value, source, now, by))
    return None


def apply_profile_ops(ops: list, by: int | None = None, conn=None) -> dict:
    """Одна транзакция на все операции (общий путь для /profile_ok, /profile_no и dedup TUI).

    ops: ("approve", proposal_id, override_value|None) | ("reject", proposal_id) |
         ("set", user_id, context, chat_id, field, value) | ("delete", user_id, context, chat_id, field).
    approve: берёт ещё pending-предложение; source='model', а с override_value (админ поправил) — 'admin'.
    Уже решённые предложения не трогаются (-> already). -> {approved, rejected, set, deleted, already, failed:[(op, why)]}
    """
    rep = {"approved": 0, "rejected": 0, "set": 0, "deleted": 0, "already": 0, "failed": []}
    now = int(time.time())
    with _Conn(conn) as c:
        c.execute("BEGIN IMMEDIATE")
        try:
            for op in ops:
                kind = op[0]
                if kind in ("approve", "reject"):
                    p = c.execute("SELECT * FROM profile_proposals WHERE id = ?", (op[1],)).fetchone()
                    if p is None:
                        rep["failed"].append((op, "предложение не найдено"))
                        continue
                    if p["status"] != "pending":
                        rep["already"] += 1
                        continue
                    if kind == "reject":
                        c.execute("UPDATE profile_proposals SET status='rejected', decided_at=?, decided_by=? WHERE id=?",
                                  (now, by, p["id"]))
                        rep["rejected"] += 1
                        continue
                    override = op[2] if len(op) > 2 else None
                    cur = c.execute("SELECT value FROM user_profile WHERE user_id=? AND context=? AND chat_id=? "
                                    "AND field=?", (p["user_id"], p["context"], p["chat_id"], p["field"])).fetchone()
                    cur_v = cur["value"] if cur else None
                    adding = (not override) and profile_op(p["field"], p["op"]) == "add"
                    if adding:
                        # дополнение кладём поверх ТЕКУЩЕГО значения; проверку «профиль изменился» не делаем
                        final = profile_merge(cur_v or "", p["new_value"])
                        why = None if final == cur_v else _set_field(
                            c, p["user_id"], p["context"], p["chat_id"], p["field"], final, "model", by, now)
                    else:
                        if not override:
                            # профиль изменился после создания предложения (напр. админ поправил в TUI) — не затираем
                            if cur_v != p["old_value"] and cur_v != p["new_value"]:
                                rep["failed"].append((op, f"профиль изменился после предложения: было {p['old_value'] or '—'}, "
                                                          f"сейчас {cur_v or '—'}"))
                                continue
                        why = _set_field(c, p["user_id"], p["context"], p["chat_id"], p["field"],
                                         override if override else p["new_value"],
                                         "admin" if override else "model", by, now)
                    if why:
                        rep["failed"].append((op, why))
                        continue
                    c.execute("UPDATE profile_proposals SET status='approved', decided_at=?, decided_by=? WHERE id=?",
                              (now, by, p["id"]))
                    rep["approved"] += 1
                elif kind == "set":
                    _, uid, ctx, cid, field, value = op
                    why = _set_field(c, uid, ctx, cid, field, value, "admin", by, now)
                    if why:
                        rep["failed"].append((op, why))
                    else:
                        rep["set"] += 1
                elif kind == "delete":
                    _, uid, ctx, cid, field = op
                    n = c.execute("DELETE FROM user_profile WHERE user_id=? AND context=? AND chat_id=? AND field=?",
                                  (uid, ctx, profile_chat_id(ctx, cid), field)).rowcount
                    rep["deleted"] += n
                else:
                    rep["failed"].append((op, "неизвестная операция"))
            c.commit()
        except Exception:
            c.rollback()
            raise
    return rep


def create_profile_digest(conn=None) -> tuple:
    """Недельный дайджест: ВСЕ pending на момент запуска получают новый digest_id.

    Невыбранное из прошлых дайджестов переезжает в новый (напоминание раз в неделю); старые номера
    для таких строк больше не действуют. Предложения, пришедшие ПОСЛЕ, в дайджест не входят.
    -> (digest_id|None, rows) rows: [{id, user_id, user_name, context, chat_id, chat_name, field, old_value,
    new_value, evidence}] в порядке показа.
    """
    with _Conn(conn) as c:
        c.execute("BEGIN IMMEDIATE")
        try:
            did = (c.execute("SELECT COALESCE(MAX(digest_id), 0) FROM profile_proposals").fetchone()[0]) + 1
            for r in c.execute("SELECT DISTINCT digest_id FROM profile_proposals "
                               "WHERE status = 'pending' AND digest_id IS NOT NULL").fetchall():
                c.execute("INSERT OR REPLACE INTO profile_digest_moves (old_id, new_id) VALUES (?, ?)",
                          (r["digest_id"], did))
            n = c.execute("UPDATE profile_proposals SET digest_id = ? WHERE status = 'pending'", (did,)).rowcount
            c.commit()
        except Exception:
            c.rollback()
            raise
        if not n:
            return None, []
        return did, list_proposals(digest_id=did, conn=c)


def list_proposals(status: str = "pending", digest_id: int | None = None, conn=None) -> list[dict]:
    """Предложения с именами чата/человека; порядок: чаты (личка в конце) -> человек -> поле профиля."""
    where, params = ["p.status = ?"], [status]
    if digest_id is not None:
        where.append("p.digest_id = ?")
        params.append(digest_id)
    with _Conn(conn) as c:
        rows = c.execute(
            f"""SELECT p.id, p.user_id, p.context, p.chat_id, p.field, p.old_value, p.new_value, p.evidence,
                       p.created_at, p.digest_id, p.op,
                       (SELECT up.value FROM user_profile up WHERE up.user_id = p.user_id AND up.context = p.context
                           AND up.chat_id = p.chat_id AND up.field = p.field) AS current_value,
                       (SELECT COALESCE(SUM(LENGTH(o.value)), 0) FROM user_profile o WHERE o.user_id = p.user_id
                           AND o.context = p.context AND o.chat_id = p.chat_id AND o.field != p.field) AS others_len,
                       COALESCE(u.full_name, '') AS full_name, COALESCE(u.username, '') AS username,
                       COALESCE(ac.name, '') AS chat_name
                FROM profile_proposals p
                LEFT JOIN users u ON u.telegram_id = p.user_id
                LEFT JOIN allowed_chats ac ON ac.chat_id = p.chat_id AND p.context = 'group'
                WHERE {' AND '.join(where)}""", params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        nm = d["full_name"] or (f"@{d['username']}" if d["username"] else str(d["user_id"]))
        d["user_name"] = nm + (f" (@{d['username']})" if d["username"] and d["full_name"] else "")
        # что получится после approve: для add — склейка с ТЕКУЩИМ значением (op=NULL у старых строк = умолчание поля)
        d["eff_op"] = profile_op(d["field"], d["op"])
        d["result_value"] = (profile_merge(d["current_value"] or "", d["new_value"])
                             if d["eff_op"] == "add" else d["new_value"])
        # approve откажет (не влезет) — видно заранее в дайджесте и TUI, а не только в отчёте /profile_ok
        d["overflow"] = (None if d["result_value"] == d["current_value"]
                         else profile_overflow(d["field"], d["result_value"], d["others_len"] or 0))
        out.append(d)
    out.sort(key=lambda d: (d["context"] == "private", d["chat_name"] or str(d["chat_id"]), d["user_name"].lower(),
                            PROFILE_FIELDS.index(d["field"]) if d["field"] in PROFILE_FIELDS else 99, d["id"]))
    return out


def list_profiles(conn=None) -> list[dict]:
    """Все подтверждённые поля профилей с именами чата/человека (для dedup TUI)."""
    with _Conn(conn) as c:
        rows = c.execute(
            """SELECT p.user_id, p.context, p.chat_id, p.field, p.value, p.source, p.updated_at,
                      COALESCE(u.full_name, '') AS full_name, COALESCE(u.username, '') AS username,
                      COALESCE(ac.name, '') AS chat_name
               FROM user_profile p
               LEFT JOIN users u ON u.telegram_id = p.user_id
               LEFT JOIN allowed_chats ac ON ac.chat_id = p.chat_id AND p.context = 'group'""").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        nm = d["full_name"] or (f"@{d['username']}" if d["username"] else str(d["user_id"]))
        d["user_name"] = nm + (f" (@{d['username']})" if d["username"] and d["full_name"] else "")
        out.append(d)
    return out


def decide_digest(digest_id: int, approve: bool, by: int | None = None, ids: list | None = None) -> dict:
    """Решить ещё pending из дайджеста: ВСЕ (ids=None) или только перечисленные `id` строк. -> отчёт
    apply_profile_ops + "total" (строк в дайджесте) + "unknown" (ids не из этого дайджеста — не ошибка, в отчёт);
    "moved_to": M — номер устарел (нерешённые переехали в #M), ничего не сделано. Уже решённые ids -> already."""
    with _Conn() as c:
        # старый номер, чьи нерешённые предложения переехали в новый дайджест, ничего не решает
        moved, seen = digest_id, set()
        while moved not in seen:
            seen.add(moved)
            r = c.execute("SELECT new_id FROM profile_digest_moves WHERE old_id = ?", (moved,)).fetchone()
            if not r:
                break
            moved = r["new_id"]
        if moved != digest_id and c.execute(
                "SELECT 1 FROM profile_proposals WHERE digest_id = ? AND status = 'pending'", (moved,)).fetchone():
            return {"approved": 0, "rejected": 0, "set": 0, "deleted": 0, "already": 0, "failed": [],
                    "total": 1, "moved_to": moved, "unknown": []}
        rows = c.execute("SELECT id, status FROM profile_proposals WHERE digest_id = ?", (digest_id,)).fetchall()
        in_digest = {r["id"]: r["status"] for r in rows}
        if ids is None:
            chosen = list(in_digest)
            unknown = []
        else:
            chosen = [i for i in dict.fromkeys(ids) if i in in_digest]
            unknown = [i for i in dict.fromkeys(ids) if i not in in_digest]
        pend = [i for i in chosen if in_digest[i] == "pending"]
        rep = apply_profile_ops([("approve" if approve else "reject", i) for i in pend], by, conn=c) if pend else \
            {"approved": 0, "rejected": 0, "set": 0, "deleted": 0, "already": 0, "failed": []}
        rep["already"] += len(chosen) - len(pend)
        rep["total"] = len(in_digest)
        rep["unknown"] = unknown
    return rep


def clear_profile_data(user_id: int, context: str | None = None) -> None:
    """/forget: профиль и предложения человека (context=None — везде)."""
    conn = get_conn()
    for tbl in ("user_profile", "profile_proposals"):
        if context:
            conn.execute(f"DELETE FROM {tbl} WHERE user_id = ? AND context = ?", (user_id, context))
        else:
            conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()


def clear_memory(user_id: int, context: str = None):
    conn = get_conn()
    if context:
        conn.execute("DELETE FROM memory WHERE user_id = ? AND context = ?", (user_id, context))
    else:
        conn.execute("DELETE FROM memory WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM memory_dedup_state WHERE user_id = ?" + (" AND context = ?" if context else ""),
                 (user_id, context) if context else (user_id,))
    conn.commit()
    conn.close()
    clear_profile_data(user_id, context)  # профиль и предложения — часть «памяти» человека (/forget)


def _forget_where(context: str | None, chat_id) -> tuple[str, str, tuple]:
    """Условия области /forget для memory и для профиля (user_profile / profile_proposals). Первый `?` — user_id.

    context=None — «всё везде». 'private' — личные факты (chat_id IS NULL) и личный профиль (chat_id=0, не NULL: см.
    `profile_chat_id`). 'group' — этот чат."""
    if context is None:
        return "", "", ()
    if context == "private":
        return " AND context = 'private' AND chat_id IS NULL", " AND context = 'private' AND chat_id = 0", ()
    if context == "group" and chat_id is not None:
        return (" AND context = 'group' AND chat_id = ?", " AND context = 'group' AND chat_id = ?", (int(chat_id),))
    raise ValueError(f"forget: неизвестная область {context!r}/{chat_id!r}")


def forget_scope(user_id: int, context: str | None, chat_id=None) -> dict:
    """Строки области /forget целиком (для предупреждения, файла-копии и выбора «сувениров»): {memory, user_profile,
    profile_proposals} — списки dict со ВСЕМИ колонками. Только чтение."""
    mem_w, prof_w, args = _forget_where(context, chat_id)
    conn = get_conn()
    try:
        out = {"memory": [dict(r) for r in conn.execute(
            f"SELECT * FROM memory WHERE user_id = ?{mem_w} ORDER BY id", (user_id, *args))]}
        for tbl in ("user_profile", "profile_proposals"):
            out[tbl] = [dict(r) for r in conn.execute(
                f"SELECT * FROM {tbl} WHERE user_id = ?{prof_w} ORDER BY rowid", (user_id, *args))]
    finally:
        conn.close()
    return out


def forget_apply(user_id: int, context: str | None, chat_id=None, keep_ids=(), clear_thread: bool = False,
                 snapshot: dict | None = None, clear_dev: bool = False) -> int:
    """/forget: ОДНА транзакция — удаляет РОВНО то, что было в снимке `snapshot` (результат `forget_scope`, он же ушёл в
    файл-копию), кроме фактов `keep_ids`: факты по `id`, поля профиля по ключу и `updated_at`, предложения по `id`. Строки,
    появившиеся после снимка (между снимком и удалением идёт запрос к модели — секунды), остаются: их нет в копии, значит,
    стирать их нельзя. `snapshot=None` — снимок берётся тут же, в этой транзакции. Личный тред — по флагу (в копию не пишется).
    Оставленные строки не меняются (срок жизни medium прежний). Возвращает число удалённых ФАКТОВ.
    `clear_dev` — ещё и тред режима разработчика (`dev_messages`; только `/forget all`, #21; файлы workspace чистит бот).
    Инвариант «удаляешь память — чисти профиль» соблюдён здесь так же, как в `clear_memory`."""
    _forget_where(context, chat_id)   # неизвестная область — ValueError до любой записи
    keep = {int(i) for i in keep_ids}
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            snap = snapshot
            if snap is None:
                mem_w, prof_w, args = _forget_where(context, chat_id)
                snap = {"memory": [dict(r) for r in conn.execute(f"SELECT id FROM memory WHERE user_id = ?{mem_w}", (user_id, *args))],
                        "user_profile": [dict(r) for r in conn.execute(
                            f"SELECT * FROM user_profile WHERE user_id = ?{prof_w}", (user_id, *args))],
                        "profile_proposals": [dict(r) for r in conn.execute(
                            f"SELECT id FROM profile_proposals WHERE user_id = ?{prof_w}", (user_id, *args))]}
            ids = [int(r["id"]) for r in snap["memory"] if int(r["id"]) not in keep]
            n = 0
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                n += conn.execute(f"DELETE FROM memory WHERE user_id = ? AND id IN ({','.join('?' * len(chunk))})",
                                  (user_id, *chunk)).rowcount
            for r in snap["user_profile"]:
                conn.execute("DELETE FROM user_profile WHERE user_id = ? AND context = ? AND chat_id = ? AND field = ? "
                             "AND updated_at = ?", (user_id, r["context"], r["chat_id"], r["field"], r["updated_at"]))
            pids = [int(r["id"]) for r in snap["profile_proposals"]]
            for i in range(0, len(pids), 500):
                chunk = pids[i:i + 500]
                conn.execute(f"DELETE FROM profile_proposals WHERE user_id = ? AND id IN ({','.join('?' * len(chunk))})",
                             (user_id, *chunk))
            # Отметки автодедупа области: группа после /forget другая (остались «сувениры»), её история проверок не нужна.
            _mem_w, _prof_w, _args = _forget_where(context, chat_id)
            conn.execute("DELETE FROM memory_dedup_state WHERE user_id = ?" + (
                " AND context = 'private'" if context == "private" else
                " AND context = 'group' AND chat_key = ?" if context == "group" else ""),
                (user_id, *_args))
            if clear_thread:
                conn.execute("DELETE FROM conversations WHERE user_id = ?", (user_id,))
            if clear_dev:
                conn.execute("DELETE FROM dev_messages WHERE user_id = ?", (user_id,))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    finally:
        conn.close()
    return n


def forget_group_summary(user_id: int) -> tuple[int, int]:
    """(живых групповых фактов человека, в скольких чатах) — для предупреждения в личке: они /forget в личке не стирает."""
    conn = get_conn()
    try:
        r = conn.execute("SELECT COUNT(*), COUNT(DISTINCT chat_id) FROM memory WHERE user_id = ? AND context = 'group' "
                         "AND (expires_at IS NULL OR expires_at > ?)", (user_id, int(time.time()))).fetchone()
        return r[0], r[1]
    finally:
        conn.close()


def get_memory_for_private(user_id: int, long_limit: int = None, medium_limit: int = None) -> list[str]:
    """Чтение памяти для ЛИЧКИ (асимметрия секретности).

    Возвращает личные факты про человека ПЛЮС все групповые факты про него
    (узнанное в группах течёт вверх в личку). Обратного потока нет: групповое
    чтение (get_memory(context='group', chat_id)) личку не видит.
    Дедуп с сохранением порядка — один и тот же факт мог осесть и в личке, и в группе.
    Просроченные среднесрочные факты не включаются.

    long_limit/medium_limit — см. get_memory: по умолчанию (None) MEMORY_LONG_PER_USER/
    MEMORY_MEDIUM_PER_USER (то, что кормит system-prompt), `/memory` передаёт побольше,
    `/memory_full` — без потолка. Потолок по умолчанию обязателен: без него активный
    участник многих групп копит факты без ограничения — найдено 2026-08-31 у одного
    пользователя 1860 фактов, ~80k символов. Это и роняло /memory (BadRequest: Text is
    too long, лимит Telegram 4096), и молча раздувало system-prompt личных диалогов на
    КАЖДОЕ сообщение — тот же класс проблемы, что инцидент 2026-07-26, только на
    масштабе одного пользователя, а не всего чата.
    """
    if long_limit is None:
        long_limit = MEMORY_LONG_PER_USER
    if medium_limit is None:
        medium_limit = MEMORY_MEDIUM_PER_USER
    conn = get_conn()
    now = int(time.time())
    rows = conn.execute(
        """
        WITH ranked AS (
            SELECT fact, created_at, COALESCE(tier, 'long') AS tier,
                   ROW_NUMBER() OVER (
                       PARTITION BY COALESCE(tier, 'long')
                       ORDER BY created_at DESC
                   ) AS rn
            FROM memory
            WHERE user_id = ? AND context IN ('private', 'group')
              AND (expires_at IS NULL OR expires_at > ?)
        )
        SELECT fact FROM ranked
        WHERE (tier = 'medium' AND rn <= ?) OR (tier != 'medium' AND rn <= ?)
        ORDER BY created_at
        """,
        (user_id, now, medium_limit, long_limit)
    ).fetchall()
    conn.close()
    seen, out = set(), []
    for r in rows:
        if r["fact"] not in seen:
            seen.add(r["fact"])
            out.append(r["fact"])
    return out


# --- Group messages ---

# Сколько строк group_messages держим на чат. Дневной обзор берёт окно «с прошлого обзора» (~24 ч, без LIMIT по
# числу), так что в активном чате 1000 строк съедали утро ещё до обзора. docs/claude/daily-review.md.
GROUP_MESSAGES_KEEP = 3000


def save_group_message(chat_id: int, user_id: int, sender_name: str, content: str, is_bot: bool = False,
                       tg_message_id: int | None = None) -> int:
    """Строка группового транскрипта. tg_message_id — id сообщения Telegram (реакции; None — неизвестен, ставится позже
    `set_group_tg_id`). Возвращает id строки. Чистка по GROUP_MESSAGES_KEEP режет и реакции срезанных строк."""
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO group_messages (chat_id, user_id, sender_name, content, is_bot, timestamp, tg_message_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (chat_id, user_id, sender_name, content, 1 if is_bot else 0, int(time.time()), tg_message_id)
    )
    row_id = cur.lastrowid
    # Keep only last GROUP_MESSAGES_KEEP per chat
    trimmed = conn.execute("""
        DELETE FROM group_messages WHERE chat_id = ? AND id NOT IN (
            SELECT id FROM group_messages WHERE chat_id = ? ORDER BY timestamp DESC LIMIT ?
        )
    """, (chat_id, chat_id, GROUP_MESSAGES_KEEP)).rowcount
    if trimmed > 0:
        _purge_orphan_reactions(conn, chat_id)
    conn.commit()
    conn.close()
    return row_id


def _purge_orphan_reactions(conn, chat_id: int) -> None:
    """Реакции на сообщения, строк которых в group_messages больше нет (срезаны GROUP_MESSAGES_KEEP) — иначе таблица растёт без предела."""
    conn.execute(
        "DELETE FROM message_reactions WHERE chat_id = ? AND tg_message_id NOT IN "
        "(SELECT tg_message_id FROM group_messages WHERE chat_id = ? AND tg_message_id IS NOT NULL)",
        (chat_id, chat_id))


def set_group_tg_id(row_id: int | None, tg_message_id: int | None) -> None:
    """Дописать id сообщения Telegram строке, сохранённой ДО отправки (ответ бота: сначала запись, потом отправка)."""
    if not row_id or not tg_message_id:
        return
    conn = get_conn()
    conn.execute("UPDATE group_messages SET tg_message_id = ? WHERE id = ? AND tg_message_id IS NULL", (int(tg_message_id), int(row_id)))
    conn.commit()
    conn.close()


def set_user_reactions(chat_id: int, msg_id: int, user_id: int, name: str | None, emojis: list, ts: int) -> None:
    """Заменить набор реакций ОДНОГО человека на сообщении (пустой список — снял всё). Чужие реакции не трогаются."""
    conn = get_conn()
    conn.execute("DELETE FROM message_reactions WHERE chat_id = ? AND tg_message_id = ? AND user_id = ?", (chat_id, msg_id, user_id))
    for e in dict.fromkeys(emojis or ()):
        conn.execute(
            "INSERT OR REPLACE INTO message_reactions (chat_id, tg_message_id, user_id, sender_name, emoji, ts) VALUES (?, ?, ?, ?, ?, ?)",
            (chat_id, msg_id, user_id, name, e, ts))
    conn.commit()
    conn.close()


def get_reactions_for(chat_id: int, msg_ids) -> dict:
    """{tg_message_id: [{"user_id","name","emoji","ts"}, …]} по сообщениям чата (старые реакции — первыми)."""
    ids = [int(x) for x in msg_ids if x is not None]
    if not ids:
        return {}
    conn = get_conn()
    rows = conn.execute(
        f"SELECT tg_message_id, user_id, sender_name, emoji, ts FROM message_reactions WHERE chat_id = ? "
        f"AND tg_message_id IN ({','.join('?' * len(ids))}) ORDER BY ts, rowid", [chat_id, *ids]).fetchall()
    conn.close()
    out: dict = {}
    for r in rows:
        out.setdefault(r["tg_message_id"], []).append(
            {"user_id": r["user_id"], "name": r["sender_name"], "emoji": r["emoji"], "ts": r["ts"]})
    return out


def count_user_reactions_since(chat_id: int, user_id: int, since_ts: int) -> int:
    """Сколько реакций поставил пользователь (бот) в чате с момента since_ts — дневной лимит собственных реакций."""
    conn = get_conn()
    row = conn.execute("SELECT COUNT(*) AS n FROM message_reactions WHERE chat_id = ? AND user_id = ? AND ts >= ?",
                       (chat_id, user_id, int(since_ts))).fetchone()
    conn.close()
    return int(row["n"])


def get_last_user_reaction_ts(chat_id: int, user_id: int) -> int:
    """Когда пользователь (бот) последний раз ставил реакцию в чате; 0 — не ставил. Зазор между спонтанными реакциями."""
    conn = get_conn()
    row = conn.execute("SELECT MAX(ts) AS ts FROM message_reactions WHERE chat_id = ? AND user_id = ?",
                       (chat_id, user_id)).fetchone()
    conn.close()
    return int(row["ts"] or 0)


def get_last_review_ts(chat_id: int, prefix: str) -> int:
    """Время (unix) последней строки обзора в group_messages: бот (is_bot=1), текст начинается с `prefix` (REVIEW_SENT_LABEL с
    открывающей скобкой — задаёт bot.py). 0, если обзоров не было. Сравнение через substr, не LIKE (спецсимволы не шаблон);
    hidden не фильтруем — это не чтение в промпт. Кулдаун `/review` (issue #7)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT MAX(timestamp) FROM group_messages WHERE chat_id = ? AND is_bot = 1 AND substr(content, 1, length(?)) = ?",
        (chat_id, prefix, prefix)).fetchone()
    conn.close()
    return int(row[0] or 0)


def update_last_group_message(chat_id: int, user_id: int, old_content: str, new_content: str) -> bool:
    """Заменить текст ПОСЛЕДНЕЙ строки человека (is_bot=0) с точно таким содержимым — для голосового/кружочка в группе,
    где пассивное распознавание выключено: строка сохранена голой, расшифровка появилась позже (docs/claude/media.md).
    Схему не меняет; True — строка найдена."""
    conn = get_conn()
    cur = conn.execute(
        "UPDATE group_messages SET content = ? WHERE id = ("
        "SELECT id FROM group_messages WHERE chat_id = ? AND user_id = ? AND is_bot = 0 AND content = ? "
        "ORDER BY id DESC LIMIT 1)",
        (new_content, chat_id, user_id, old_content)
    )
    conn.commit()
    changed = cur.rowcount > 0
    conn.close()
    return changed


def get_group_history(chat_id: int, limit: int = 30, since_ts: int = 0) -> list[str]:
    """since_ts — брать только сообщения не старше этой метки (ежедневный обзор: с полуночи)."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT sender_name, content FROM group_messages WHERE chat_id = ? AND timestamp >= ? AND hidden = 0 "
        "ORDER BY timestamp DESC LIMIT ?",
        (chat_id, since_ts, limit)
    ).fetchall()
    conn.close()
    return [f"{r['sender_name']}: {r['content']}" for r in reversed(rows)]


def get_group_messages_range(chat_id: int, since_ts: int, until_ts: int) -> list[dict]:
    """Все сообщения чата в окне [since_ts, until_ts] по ВОЗРАСТАНИЮ времени, без LIMIT по числу
    (ограничение — по размеру, на стороне вызывающего: обзор режет текст и нарезает сессии).
    Для дневного обзора; get_group_history не заменяет (её зовут и другие)."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, sender_name, content, is_bot, timestamp, user_id FROM group_messages "
        "WHERE chat_id = ? AND timestamp >= ? AND timestamp <= ? AND hidden = 0 ORDER BY timestamp, id",
        (chat_id, since_ts, until_ts)
    ).fetchall()
    conn.close()
    return [
        {"id": r["id"], "ts": r["timestamp"], "sender": r["sender_name"], "text": r["content"],
         "is_bot": bool(r["is_bot"]), "user_id": r["user_id"]}
        for r in rows
    ]


def get_group_transcript(chat_id: int, limit: int = 40, exclude_ids=None, min_id: int | None = None) -> list[dict]:
    """Групповая история для многоголосого messages-контекста (скрытые строки hidden=1 не отдаются).
    Возвращает старые->новые: [{"id", "sender", "text", "is_bot", "ts", "user_id"}] (user_id может быть None; его читает только
    групповое извлечение памяти — extract_all_participants_memory, метки участников; остальные потребители ключ не используют).
    exclude_ids — дополнительно исключить эти id (пробы safety_scan: окно сдвигается на старые строки, как после
    реального скрытия); min_id — не брать строки с id меньше (пробы без сдвига окна)."""
    conn = get_conn()
    sql = ("SELECT id, sender_name, content, is_bot, timestamp, user_id, tg_message_id FROM group_messages "
           "WHERE chat_id = ? AND hidden = 0")
    args: list = [chat_id]
    if min_id is not None:
        sql += " AND id >= ?"
        args.append(int(min_id))
    ids = [int(x) for x in (exclude_ids or ())]
    if ids:
        sql += f" AND id NOT IN ({','.join('?' * len(ids))})"
        args.extend(ids)
    sql += " ORDER BY timestamp DESC, id DESC LIMIT ?"
    args.append(limit)
    rows = conn.execute(sql, args).fetchall()
    conn.close()
    return [
        {"id": r["id"], "sender": r["sender_name"], "text": r["content"], "is_bot": bool(r["is_bot"]),
         "ts": r["timestamp"], "user_id": r["user_id"], "tg_id": r["tg_message_id"]}
        for r in reversed(rows)
    ]


def hide_group_messages(chat_id: int, ids) -> int:
    """hidden=1 для строк ЧАТА (чужие id игнорируются). -> сколько строк скрыто. Физически строки остаются."""
    ids = [int(x) for x in ids]
    if not ids:
        return 0
    conn = get_conn()
    cur = conn.execute(
        f"UPDATE group_messages SET hidden = 1 WHERE chat_id = ? AND hidden = 0 AND id IN ({','.join('?' * len(ids))})",
        [chat_id, *ids])
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n


def unhide_group_message(chat_id: int, msg_id: int) -> bool:
    """Вернуть строку в промпты. False — такой скрытой строки в этом чате нет."""
    conn = get_conn()
    cur = conn.execute("UPDATE group_messages SET hidden = 0 WHERE chat_id = ? AND id = ? AND hidden = 1",
                       (chat_id, int(msg_id)))
    conn.commit()
    ok = cur.rowcount > 0
    conn.close()
    return ok


def list_hidden_group_messages(chat_id: int, limit: int = 20) -> list[dict]:
    """Скрытые строки чата, новые первыми. БЕЗ текста (сам текст в уведомления и логи не выводим)."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, sender_name, is_bot, timestamp, length(content) AS n FROM group_messages "
        "WHERE chat_id = ? AND hidden = 1 ORDER BY id DESC LIMIT ?", (chat_id, limit)).fetchall()
    conn.close()
    return [{"id": r["id"], "sender": r["sender_name"], "is_bot": bool(r["is_bot"]), "ts": r["timestamp"],
             "length": r["n"]} for r in rows]


def group_message_ids_with_same_content(chat_id: int, ids) -> list[int]:
    """id нескрытых строк чата, чей content ТОЧНО совпадает с content любой из `ids` (включая сами ids)."""
    ids = [int(x) for x in ids]
    if not ids:
        return []
    conn = get_conn()
    rows = conn.execute(
        "SELECT id FROM group_messages WHERE chat_id = ? AND hidden = 0 AND content IN "
        f"(SELECT content FROM group_messages WHERE chat_id = ? AND id IN ({','.join('?' * len(ids))})) ORDER BY id",
        [chat_id, chat_id, *ids]).fetchall()
    conn.close()
    return [r["id"] for r in rows]


def count_chat_messages(chat_id: int) -> int:
    """Сколько не-бот сообщений в чате — для чат-уровневого каденса извлечения памяти."""
    conn = get_conn()
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM group_messages WHERE chat_id = ? AND is_bot = 0",
        (chat_id,)
    ).fetchone()
    conn.close()
    return row["c"] if row else 0


def should_extract_chat_memory(chat_id: int, every: int) -> bool:
    """True, если в ЭТОМ чате с прошлого извлечения накопилось >= every сообщений.

    Считает строки чата новее last_extract_id, а не COUNT(*) по всему чату: подрезка
    до GROUP_MESSAGES_KEEP в save_group_message делает общий счётчик немонотонным, и проверка по
    модулю от него залипает.
    Дельту MAX(id) брать нельзя — id это глобальный AUTOINCREMENT на все чаты сразу,
    поэтому болтовня в соседней группе продвигала бы счётчик тихому чату и извлечение
    (вызов Haiku на 50 реплик) запускалось бы почти на каждом его сообщении.
    Побочный эффект: при True сразу двигает last_extract_id — повторного вызова не будет.
    """
    conn = get_conn()
    cur = conn.execute(
        "SELECT MAX(id) FROM group_messages WHERE chat_id = ?", (chat_id,)
    ).fetchone()[0] or 0
    row = conn.execute(
        "SELECT last_extract_id FROM chat_extract_state WHERE chat_id = ?", (chat_id,)
    ).fetchone()
    last_id = row[0] if row else 0
    fresh = conn.execute(
        "SELECT COUNT(*) FROM group_messages WHERE chat_id = ? AND id > ?", (chat_id, last_id)
    ).fetchone()[0]
    if fresh < every:
        conn.close()
        return False
    conn.execute(
        "INSERT INTO chat_extract_state (chat_id, last_extract_id) VALUES (?, ?) "
        "ON CONFLICT(chat_id) DO UPDATE SET last_extract_id = excluded.last_extract_id",
        (chat_id, cur)
    )
    conn.commit()
    conn.close()
    return True


MEMORY_LONG_PER_USER = 12
MEMORY_MEDIUM_PER_USER = 8

# Отдельный, более щедрый потолок для команды /memory (человек читает сам, не модель
# на каждый промпт) — 30 долгосрочных + 10 недельных, против 12+8 для system-prompt.
MEMORY_LONG_DISPLAY = 30
MEMORY_MEDIUM_DISPLAY = 10


def get_all_chat_memory(chat_id: int) -> list[dict]:
    """Актуальные факты об участниках чата, не более N на человека по каждому tier.

    Возвращает [{"name": str, "long": [str, ...], "medium": [str, ...]}].
    Берутся самые свежие. Просроченные среднесрочные не включаются. Изоляция по chat_id.
    Потолок на человека обязателен: без него старые чаты раздували system-prompt
    до сотен тысяч токенов, и Клодушка переставала отвечать.
    """
    now = int(time.time())
    conn = get_conn()
    rows = conn.execute(
        """
        WITH ranked AS (
            SELECT m.user_id, m.fact, m.created_at,
                   COALESCE(m.tier, 'long') AS tier,
                   ROW_NUMBER() OVER (
                       PARTITION BY m.user_id, COALESCE(m.tier, 'long')
                       ORDER BY m.created_at DESC
                   ) AS rn
            FROM memory m
            WHERE m.context = 'group' AND m.chat_id = ?
              AND (m.expires_at IS NULL OR m.expires_at > ?)
        )
        SELECT r.user_id, r.fact, r.tier,
               (SELECT gm.sender_name FROM group_messages gm
                WHERE gm.chat_id = ? AND gm.user_id = r.user_id AND gm.sender_name IS NOT NULL
                ORDER BY gm.timestamp DESC LIMIT 1) AS sender_name
        FROM ranked r
        WHERE (r.tier = 'medium' AND r.rn <= ?) OR (r.tier != 'medium' AND r.rn <= ?)
        ORDER BY r.user_id, r.tier, r.created_at
        """,
        (chat_id, now, chat_id, MEMORY_MEDIUM_PER_USER, MEMORY_LONG_PER_USER)
    ).fetchall()
    conn.close()
    by_user: dict[int, dict] = {}
    for r in rows:
        uid = r["user_id"]
        if uid not in by_user:
            by_user[uid] = {"name": r["sender_name"] or str(uid), "long": [], "medium": []}
        tier = r["tier"] if r["tier"] in ("long", "medium") else "long"
        by_user[uid][tier].append(r["fact"])
    return list(by_user.values())


# --- Allowed chats ---
# Статус проверки группы: approved = проверенная, pending = нет. Бан — отдельная колонка
# banned и не трогает ни статус, ни баланс (docs/claude/billing.md).

def get_chat_row(chat_id: int) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM allowed_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_group_chats() -> list[dict]:
    """Все группы бота из allowed_chats (chat_id < 0): для мини-приложения админа бота."""
    conn = get_conn()
    rows = conn.execute("SELECT chat_id, name, banned FROM allowed_chats WHERE chat_id < 0 ORDER BY name").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_user_group_chats(user_id: int) -> list[dict]:
    """Группы, которые бот знает и не забанил и где человек писал (group_messages.user_id) ИЛИ он управляющий (chat_managers):
    кандидаты для экрана 1 мини-приложения (дальше — фильтр по членству у Telegram)."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT a.chat_id, a.name, a.banned FROM allowed_chats a WHERE a.chat_id < 0 AND a.banned = 0 AND ("
        "EXISTS (SELECT 1 FROM group_messages g WHERE g.chat_id = a.chat_id AND g.user_id = ? AND g.is_bot = 0) "
        "OR EXISTS (SELECT 1 FROM chat_managers m WHERE m.chat_id = a.chat_id AND m.user_id = ?)) ORDER BY a.name",
        (user_id, user_id)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def ensure_group(chat_id: int, name: str = None, added_by: int = None) -> bool:
    """Регистрирует неизвестную группу как pending (непроверенную). Существующую строку
    не трогает (не сбрасывает approved/banned), только освежает имя. True — строка создана."""
    conn = get_conn()
    cur = conn.execute(
        "INSERT OR IGNORE INTO allowed_chats (chat_id, name, status, requested_by, created_at) "
        "VALUES (?, ?, 'pending', ?, ?)",
        (chat_id, name, added_by, int(time.time()))
    )
    created = cur.rowcount > 0
    if not created and name:
        conn.execute("UPDATE allowed_chats SET name = ? WHERE chat_id = ? AND (name IS NULL OR name != ?)",
                     (name, chat_id, name))
    conn.commit()
    conn.close()
    return created


def set_chat_status(chat_id: int, status: str, approved_by: int = None) -> bool:
    """Возвращает True, если строка чата найдена и обновлена. Если chat_id не встречался
    в allowed_chats (чат подключён до появления трекинга через handle_new_chat, либо
    строку почему-то удалили) — UPDATE молча ничего не меняет, rowcount=0. Вызывающий
    обязан это проверять и не докладывать об успехе, которого не было — см. инцидент
    2026-09-16/17 в docs/claude/incidents.md, контракт — .claude/rules/db.md."""
    conn = get_conn()
    cur = conn.execute(
        "UPDATE allowed_chats SET status = ?, approved_by = ?, approved_at = ? WHERE chat_id = ?",
        (status, approved_by, int(time.time()) if status == "approved" else None, chat_id)
    )
    conn.commit()
    updated = cur.rowcount > 0
    conn.close()
    return updated


def get_review_chats() -> list[dict]:
    """Группы-кандидаты на обзор: не забанены, включён дневной ИЛИ недельный флаг (что именно слать — решает bot.py по
    строке чата). Платность (тариф) проверяет вызывающий — баланс живёт в chat_credits/usage_log."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM allowed_chats WHERE chat_id < 0 AND banned = 0 "
        "AND (daily_review_enabled = 1 OR weekly_review_enabled = 1)"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def is_group_verified(chat_id: int) -> bool:
    """Проверенная группа = allowed_chats.status='approved'."""
    conn = get_conn()
    row = conn.execute("SELECT 1 FROM allowed_chats WHERE chat_id = ? AND status = 'approved'", (chat_id,)).fetchone()
    conn.close()
    return row is not None


def set_chat_review_enabled(chat_id: int, enabled: bool) -> bool:
    """Возвращает True, если строка чата найдена и обновлена (чат уже известен боту)."""
    conn = get_conn()
    cur = conn.execute(
        "UPDATE allowed_chats SET daily_review_enabled = ? WHERE chat_id = ?",
        (1 if enabled else 0, chat_id)
    )
    conn.commit()
    updated = cur.rowcount > 0
    conn.close()
    return updated


def set_chat_weekly_review_enabled(chat_id: int, enabled: bool) -> bool:
    """Как set_chat_review_enabled, но для недельного обзора. True — строка чата найдена."""
    conn = get_conn()
    cur = conn.execute(
        "UPDATE allowed_chats SET weekly_review_enabled = ? WHERE chat_id = ?",
        (1 if enabled else 0, chat_id)
    )
    conn.commit()
    updated = cur.rowcount > 0
    conn.close()
    return updated


# --- Review digests (недельный обзор, v3.9.0) ---

def save_review_digest(chat_id: int, day: str, since_ts: int, until_ts: int, human_msgs: int,
                       topics_json: str, stats_json: str, source: str) -> None:
    """Upsert дневной выжимки. Приоритет: 'nightly' перезаписывает что угодно, 'backfill' — только другой backfill
    (добор не должен затирать ночную выжимку, у неё темы по полному логу дня). Без бизнес-логики."""
    conn = get_conn()
    conn.execute(
        "INSERT INTO review_digests (chat_id, day, since_ts, until_ts, human_msgs, topics, stats, source, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(chat_id, day) DO UPDATE SET since_ts = excluded.since_ts, until_ts = excluded.until_ts, "
        "human_msgs = excluded.human_msgs, topics = excluded.topics, stats = excluded.stats, "
        "source = excluded.source, created_at = excluded.created_at "
        "WHERE excluded.source = 'nightly' OR review_digests.source = 'backfill'",
        (chat_id, day, int(since_ts), int(until_ts), int(human_msgs), topics_json, stats_json, source, int(time.time()))
    )
    conn.commit()
    conn.close()


def get_review_digests(chat_id: int, day_from: str, day_to: str) -> list[dict]:
    """Выжимки чата за дни [day_from, day_to] ('YYYY-MM-DD', включительно) по возрастанию day; topics/stats разобраны.
    Битый JSON в строке → пустые темы/счётчики (одна испорченная строка не валит обзор)."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM review_digests WHERE chat_id = ? AND day >= ? AND day <= ? ORDER BY day",
        (chat_id, day_from, day_to)
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        for k, empty in (("topics", []), ("stats", {})):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                d[k] = empty
        out.append(d)
    return out


def purge_review_digests(keep_days: int, today: str) -> int:
    """Удалить выжимки старше keep_days дней от `today` ('YYYY-MM-DD' — сегодня по Берлину, передаёт bot.py:
    SQLite date('now') это UTC, не используем). Остаются day >= today - keep_days."""
    from datetime import date, timedelta
    cutoff = (date.fromisoformat(today) - timedelta(days=keep_days)).isoformat()
    conn = get_conn()
    n = conn.execute("DELETE FROM review_digests WHERE day < ?", (cutoff,)).rowcount
    conn.commit()
    conn.close()
    return n


def group_messages_coverage(chat_id: int) -> tuple[int, int | None]:
    """(число строк, минимальное время) group_messages чата — ВСЕ строки, hidden не важен (это про обрезку по
    GROUP_MESSAGES_KEEP, не про промпт). Добор выжимок: покрывает ли сырая история окно целиком."""
    conn = get_conn()
    row = conn.execute("SELECT COUNT(*), MIN(timestamp) FROM group_messages WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return int(row[0] or 0), (int(row[1]) if row[1] is not None else None)


# --- Chat model settings ---

def get_chat_model_db(chat_id: int, default: str | None = None) -> str | None:
    """Сохранённый выбор модели или default, если строки нет. Эффективную модель с учётом
    тарифа (free → Luna) решает bot.get_chat_model — здесь только хранилище."""
    conn = get_conn()
    row = conn.execute("SELECT model FROM chat_models WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return row["model"] if row else default


def set_chat_model_db(chat_id: int, model: str):
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO chat_models (chat_id, model) VALUES (?, ?)",
        (chat_id, model)
    )
    conn.commit()
    conn.close()


# --- Режим поиска чата (auto | gpt | tavily), по образцу chat_image_provider ---

def get_chat_search_mode_db(chat_id: int) -> str:
    conn = get_conn()
    row = conn.execute("SELECT mode FROM chat_search_mode WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return row["mode"] if row else "auto"


def set_chat_search_mode_db(chat_id: int, mode: str):
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO chat_search_mode (chat_id, mode) VALUES (?, ?)", (chat_id, mode))
    conn.commit()
    conn.close()


# --- Голос на выход (v3.12.0, docs/claude/media.md → «Голос на выход»): режим off | ask | mirror; нет строки — ask ---

def get_chat_bot_names(chat_id: int) -> str:
    """Прозвища бота в группе строкой «Клава, Клавдия» (настройка `bot_names`); нет строки — ""."""
    conn = get_conn()
    row = conn.execute("SELECT names FROM chat_bot_names WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return row["names"] if row else ""


def set_chat_bot_names(chat_id: int, names: str):
    """Пустая строка — удалить запись."""
    conn = get_conn()
    if names:
        conn.execute("INSERT OR REPLACE INTO chat_bot_names (chat_id, names) VALUES (?, ?)", (chat_id, names))
    else:
        conn.execute("DELETE FROM chat_bot_names WHERE chat_id = ?", (chat_id,))
    conn.commit()
    conn.close()


def get_chat_voice_mode(chat_id: int) -> str:
    conn = get_conn()
    row = conn.execute("SELECT mode FROM chat_voice_mode WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return row["mode"] if row else "ask"


def set_chat_voice_mode(chat_id: int, mode: str):
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO chat_voice_mode (chat_id, mode) VALUES (?, ?)", (chat_id, mode))
    conn.commit()
    conn.close()


# --- Chat image provider settings (banana / gpt, см. IMAGE_PROVIDERS в bot.py) ---

def get_chat_image_provider_db(chat_id: int) -> str:
    """Сохранённый выбор провайдера или DEFAULT_IMAGE_PROVIDER (дефолт ПЛАТНОГО чата);
    в free bot.get_chat_image_provider всегда отдаёт gpt, не читая эту функцию."""
    conn = get_conn()
    row = conn.execute("SELECT provider FROM chat_image_provider WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return row["provider"] if row else DEFAULT_IMAGE_PROVIDER


def set_chat_image_provider_db(chat_id: int, provider: str):
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO chat_image_provider (chat_id, provider) VALUES (?, ?)",
        (chat_id, provider)
    )
    conn.commit()
    conn.close()


# --- Group rate limits (per chat_id + user_id, set by chat admins) ---
# Отсутствие строки = без ограничений. Строка есть = не чаще раза в interval_seconds.

def set_group_rate_limit(chat_id: int, user_id: int, interval_seconds: int):
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO chat_rate_limits (chat_id, user_id, interval_seconds, last_ts) VALUES (?, ?, ?, NULL)",
        (chat_id, user_id, interval_seconds)
    )
    conn.commit()
    conn.close()


def remove_group_rate_limit(chat_id: int, user_id: int = None):
    """user_id=None — снять лимиты со всех пользователей чата."""
    conn = get_conn()
    if user_id is None:
        conn.execute("DELETE FROM chat_rate_limits WHERE chat_id = ?", (chat_id,))
    else:
        conn.execute("DELETE FROM chat_rate_limits WHERE chat_id = ? AND user_id = ?", (chat_id, user_id))
    conn.commit()
    conn.close()


def get_group_rate_limit(chat_id: int, user_id: int) -> int | None:
    """Текущий лимит (в секундах) конкретного пользователя, без побочных эффектов."""
    conn = get_conn()
    row = conn.execute(
        "SELECT interval_seconds FROM chat_rate_limits WHERE chat_id = ? AND user_id = ?",
        (chat_id, user_id)
    ).fetchone()
    conn.close()
    return row["interval_seconds"] if row else None


def get_group_rate_limits(chat_id: int) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT user_id, interval_seconds FROM chat_rate_limits WHERE chat_id = ? ORDER BY user_id",
        (chat_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def check_group_rate_limit(chat_id: int, user_id: int) -> bool:
    """True — можно отвечать. False — лимит ещё не истёк, надо молча промолчать."""
    conn = get_conn()
    row = conn.execute(
        "SELECT interval_seconds, last_ts FROM chat_rate_limits WHERE chat_id = ? AND user_id = ?",
        (chat_id, user_id)
    ).fetchone()
    if row is None:
        conn.close()
        return True
    now = int(time.time())
    if row["last_ts"] is not None and now - row["last_ts"] < row["interval_seconds"]:
        conn.close()
        return False
    conn.execute(
        "UPDATE chat_rate_limits SET last_ts = ? WHERE chat_id = ? AND user_id = ?",
        (now, chat_id, user_id)
    )
    conn.commit()
    conn.close()
    return True


def get_all_chats_for_status() -> list[dict]:
    """Все группы из allowed_chats: сохранённая модель (None = не выбирали), бан, баланс —
    для команды /chats. Эффективную модель считает вызывающий по тарифу."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT ac.chat_id, ac.name, ac.status, ac.banned,
               cm.model AS model,
               COALESCE((SELECT SUM(amount) FROM chat_credits WHERE chat_id = ac.chat_id), 0)
             - COALESCE((SELECT SUM(cost_usd) FROM usage_log
                         WHERE chat_id = ac.chat_id AND billed = 1), 0) AS balance
        FROM allowed_chats ac
        LEFT JOIN chat_models cm ON cm.chat_id = ac.chat_id
        ORDER BY ac.status, ac.name
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# --- Бан (ТЗ v0.10) ---
# Отдельные колонки users.banned / allowed_chats.banned. Бан НЕ трогает ни баланс, ни
# статус проверки — разбан возвращает всё как было.

def is_user_banned(telegram_id: int) -> bool:
    conn = get_conn()
    row = conn.execute("SELECT banned FROM users WHERE telegram_id = ?", (telegram_id,)).fetchone()
    conn.close()
    return bool(row and row["banned"])


def set_user_banned(telegram_id: int, banned: bool) -> bool:
    conn = get_conn()
    cur = conn.execute("UPDATE users SET banned = ? WHERE telegram_id = ?", (1 if banned else 0, telegram_id))
    conn.commit()
    updated = cur.rowcount > 0
    conn.close()
    return updated


def is_chat_banned(chat_id: int) -> bool:
    conn = get_conn()
    row = conn.execute("SELECT banned FROM allowed_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return bool(row and row["banned"])


def set_chat_banned(chat_id: int, banned: bool) -> bool:
    conn = get_conn()
    cur = conn.execute("UPDATE allowed_chats SET banned = ? WHERE chat_id = ?", (1 if banned else 0, chat_id))
    conn.commit()
    updated = cur.rowcount > 0
    conn.close()
    return updated


# --- Кредиты и баланс (ТЗ v0.10) ---
# Баланс НЕ хранится: SUM(chat_credits.amount) - SUM(usage_log.cost_usd WHERE billed=1).
# Для личных чатов chat_id = telegram_id пользователя.

_BALANCE_SQL = (
    "SELECT COALESCE((SELECT SUM(amount) FROM chat_credits WHERE chat_id = ?), 0) "
    "- COALESCE((SELECT SUM(cost_usd) FROM usage_log WHERE chat_id = ? AND billed = 1), 0)"
)


def _balance_conn(conn: sqlite3.Connection, chat_id: int) -> float:
    return round(conn.execute(_BALANCE_SQL, (chat_id, chat_id)).fetchone()[0], 8)


def get_balance(chat_id: int) -> float:
    conn = get_conn()
    bal = _balance_conn(conn, chat_id)
    conn.close()
    return bal


def get_total_balance() -> float:
    """Сумма положительных балансов по всем чатам (для /cost админа)."""
    conn = get_conn()
    row = conn.execute("""
        SELECT COALESCE(SUM(CASE WHEN b > 0 THEN b ELSE 0 END), 0) FROM (
            SELECT chat_id, SUM(v) AS b FROM (
                SELECT chat_id, amount AS v FROM chat_credits
                UNION ALL
                SELECT chat_id, -cost_usd FROM usage_log WHERE billed = 1 AND chat_id IS NOT NULL
            ) GROUP BY chat_id
        )
    """).fetchone()
    conn.close()
    return round(row[0], 8)


def add_credit(chat_id: int, amount: float, kind: str, note: str = None, by_user: int = None) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO chat_credits (ts, chat_id, amount, kind, note, by_user) VALUES (?, ?, ?, ?, ?, ?)",
        (int(time.time()), chat_id, amount, kind, note, by_user))
    conn.commit()
    conn.close()


def topup_total(chat_id: int) -> float:
    conn = get_conn()
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM chat_credits WHERE chat_id = ? AND kind = 'topup'",
        (chat_id,)).fetchone()
    conn.close()
    return round(row[0], 8)


# --- Пополнение через Telegram Stars (feat/stars-topup) ---

def star_payment_record(charge_id: str, payer_id: int, chat_id: int, stars: int, usd: float, rate: float) -> bool:
    """Зачисление платежа Stars: строка star_payments + chat_credits (kind='topup', note='stars:<charge_id>', by_user=payer)
    в ОДНОЙ транзакции. True — зачислено сейчас, False — этот charge_id уже был (повтор апдейта: ничего не пишем)."""
    now = int(time.time())
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "INSERT OR IGNORE INTO star_payments (charge_id, ts, payer_id, chat_id, stars, usd, rate, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'paid')", (charge_id, now, payer_id, chat_id, stars, usd, rate))
        if cur.rowcount == 0:
            conn.rollback()
            return False
        conn.execute(
            "INSERT INTO chat_credits (ts, chat_id, amount, kind, note, by_user) VALUES (?, ?, ?, 'topup', ?, ?)",
            (now, chat_id, usd, f"stars:{charge_id}", payer_id))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def star_payment_get(charge_id: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM star_payments WHERE charge_id = ?", (charge_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def star_refund_begin(charge_id: str, unverify_ok: bool = True) -> tuple[str, dict | None]:
    """Первый шаг возврата, атомарно: платёж найден и в статусе paid, на балансе чата лежит не меньше возвращаемой суммы →
    отрицательный `adjust` (note='stars-refund:<charge_id>') и status='refunded'. Возвращает (код, платёж): 'ok' | 'not_found' | 'already' |
    'low_balance'.

    П4 ТЗ: если это ЕДИНСТВЕННОЕ пополнение чата (нет других paid-платежей Stars и других строк chat_credits kind='topup'), в той же транзакции
    (а) снимается проверка (группа approved → pending; личка premium → street; `unverify_ok=False` — не трогать, для админов бота) и (б) отзывается
    неистраченный остаток бонуса: min(чистый бонус, баланс после возврата) отрицательной строкой kind='bonus', note='revoke:<charge_id>'.
    В `pay` при 'ok' добавлены: single (bool), unverified (bool), bonus_revoked ($), undo (что нужно `star_refund_revert`). Второй шаг
    (refundStarPayment) делает вызывающий; отказ Telegram → `star_refund_revert(charge_id, pay["undo"])`."""
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM star_payments WHERE charge_id = ?", (charge_id,)).fetchone()
        if row is None:
            conn.rollback()
            return "not_found", None
        pay = dict(row)
        if pay["status"] != "paid":
            conn.rollback()
            return "already", pay
        chat_id = pay["chat_id"]
        balance = _balance_conn(conn, chat_id)
        if balance + 1e-9 < pay["usd"]:
            conn.rollback()
            return "low_balance", pay
        now = int(time.time())
        conn.execute("UPDATE star_payments SET status = 'refunded', refunded_ts = ? WHERE charge_id = ?", (now, charge_id))
        conn.execute(
            "INSERT INTO chat_credits (ts, chat_id, amount, kind, note, by_user) VALUES (?, ?, ?, 'adjust', ?, NULL)",
            (now, chat_id, -pay["usd"], f"stars-refund:{charge_id}"))
        other_pay = conn.execute("SELECT 1 FROM star_payments WHERE chat_id = ? AND status = 'paid' AND charge_id != ?",
                                 (chat_id, charge_id)).fetchone()
        other_topup = conn.execute("SELECT 1 FROM chat_credits WHERE chat_id = ? AND kind = 'topup' AND note IS NOT ?",
                                   (chat_id, f"stars:{charge_id}")).fetchone()
        single = other_pay is None and other_topup is None
        revoked, unverified, undo = 0.0, False, {}
        if single:
            net_bonus = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM chat_credits WHERE chat_id = ? AND kind = 'bonus'",
                                     (chat_id,)).fetchone()[0]
            revoked = round(min(max(net_bonus, 0.0), max(balance - pay["usd"], 0.0)), 8)
            if revoked > 1e-9:
                conn.execute(
                    "INSERT INTO chat_credits (ts, chat_id, amount, kind, note, by_user) VALUES (?, ?, ?, 'bonus', ?, NULL)",
                    (now, chat_id, -revoked, f"revoke:{charge_id}"))
            else:
                revoked = 0.0
            if unverify_ok:
                if chat_id < 0:
                    g = conn.execute("SELECT status, approved_by, approved_at FROM allowed_chats WHERE chat_id = ?", (chat_id,)).fetchone()
                    if g is not None and g["status"] == "approved":
                        conn.execute("UPDATE allowed_chats SET status = 'pending', approved_by = NULL, approved_at = NULL WHERE chat_id = ?", (chat_id,))
                        undo["group"] = {"status": g["status"], "approved_by": g["approved_by"], "approved_at": g["approved_at"]}
                        unverified = True
                else:
                    u = conn.execute("SELECT role, verified FROM users WHERE telegram_id = ?", (chat_id,)).fetchone()
                    if u is not None and u["role"] == "premium":
                        conn.execute("UPDATE users SET role = 'street' WHERE telegram_id = ?", (chat_id,))
                        undo["user"] = {"role": u["role"], "verified": u["verified"]}
                        unverified = True
        conn.commit()
        pay.update(single=single, unverified=unverified, bonus_revoked=revoked, undo=undo)
        return "ok", pay
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def star_refund_revert(charge_id: str, undo: dict | None = None) -> None:
    """Откат `star_refund_begin`, если Telegram отказал: платёж снова paid, строки adjust и revoke удалены, проверка возвращена (`undo` из `pay["undo"]`)."""
    undo = undo or {}
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT chat_id FROM star_payments WHERE charge_id = ?", (charge_id,)).fetchone()
        conn.execute("UPDATE star_payments SET status = 'paid', refunded_ts = NULL WHERE charge_id = ?", (charge_id,))
        conn.execute("DELETE FROM chat_credits WHERE note IN (?, ?)", (f"stars-refund:{charge_id}", f"revoke:{charge_id}"))
        if row is not None:
            if "group" in undo:
                g = undo["group"]
                conn.execute("UPDATE allowed_chats SET status = ?, approved_by = ?, approved_at = ? WHERE chat_id = ?",
                             (g["status"], g["approved_by"], g["approved_at"], row["chat_id"]))
            if "user" in undo:
                conn.execute("UPDATE users SET role = ?, verified = ? WHERE telegram_id = ?",
                             (undo["user"]["role"], undo["user"]["verified"], row["chat_id"]))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def star_payments_sum(since_ts: int, until_ts: int, chat_id: int = None) -> tuple[int, float]:
    """(звёзды, $) по платежам status='paid' за [since_ts, until_ts); chat_id=None — по всем чатам. Возвращённые не считаются."""
    sql = "SELECT COALESCE(SUM(stars), 0), COALESCE(SUM(usd), 0) FROM star_payments WHERE status = 'paid' AND ts >= ? AND ts < ?"
    params: list = [since_ts, until_ts]
    if chat_id is not None:
        sql += " AND chat_id = ?"
        params.append(chat_id)
    conn = get_conn()
    stars, usd = conn.execute(sql, params).fetchone()
    conn.close()
    return int(stars), round(usd, 8)


def has_bonus(chat_id: int) -> bool:
    conn = get_conn()
    row = conn.execute("SELECT 1 FROM chat_credits WHERE chat_id = ? AND kind = 'bonus'", (chat_id,)).fetchone()
    conn.close()
    return row is not None


def grant_starter_bonus(chat_id: int, amount: float) -> bool:
    """Идемпотентно: выдаёт только недостающее до полного `amount` (см. `_grant_bonus_conn`). True — выдан сейчас."""
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        granted = _grant_bonus_conn(conn, chat_id, amount)
        conn.commit()
        return granted
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def settle_negative_balance(chat_id: int) -> float:
    """Баланс не уходит в минус: если он <0 — пишет writeoff ровно на дефицит (note='auto').
    Возвращает сумму списания (0.0 — ничего не делали)."""
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        bal = _balance_conn(conn, chat_id)
        written = 0.0
        if bal < 0:
            written = -bal
            conn.execute(
                "INSERT INTO chat_credits (ts, chat_id, amount, kind, note, by_user) "
                "VALUES (?, ?, ?, 'writeoff', 'auto', NULL)", (int(time.time()), chat_id, written))
        conn.commit()
        return written
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --- Учёт использования (ТЗ v0.10) ---

def record_usage(chat_id: int | None, chat_type: str | None, user_id: int | None, kind: str,
                 model: str | None, label: str | None, cost_usd: float, billed: bool,
                 inp: int = 0, out: int = 0, cache_write: int = 0, cache_read: int = 0,
                 thinking: int = 0, settle: bool = True) -> bool:
    """Пишет строку usage_log. Для платной записи (billed and settle) в той же транзакции
    добивает баланс до нуля writeoff-ом, если он ушёл в минус.

    Возвращает True, если ЭТА запись перевела чат из paid во free (баланс был выше порога,
    стал ниже) — ровно один раз на переход, сообщение о переходе шлёт вызывающий."""
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        before = _balance_conn(conn, chat_id) if (billed and settle and chat_id is not None) else None
        conn.execute(
            "INSERT INTO usage_log (ts, chat_id, chat_type, user_id, kind, model, label, input, output, "
            "cache_write, cache_read, thinking, cost_usd, billed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (int(time.time()), chat_id, chat_type, user_id, kind, model, label,
             inp, out, cache_write, cache_read, thinking, cost_usd, 1 if billed else 0))
        went_free = False
        if before is not None:
            after = _balance_conn(conn, chat_id)
            if after < 0:
                conn.execute(
                    "INSERT INTO chat_credits (ts, chat_id, amount, kind, note, by_user) "
                    "VALUES (?, ?, ?, 'writeoff', 'auto', NULL)", (int(time.time()), chat_id, -after))
                after = 0.0
            went_free = before > PAID_MIN_BALANCE and after <= PAID_MIN_BALANCE
        conn.commit()
        return went_free
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def usage_count(kind: str, since_ts: int, chat_id: int, user_id: int = None, billed: bool = None) -> int:
    """Число записей usage_log с since_ts — для дневных лимитов картинок и поиска."""
    sql = "SELECT COUNT(*) FROM usage_log WHERE kind = ? AND ts >= ? AND chat_id = ?"
    params: list = [kind, since_ts, chat_id]
    if user_id is not None:
        sql += " AND user_id = ?"
        params.append(user_id)
    if billed is not None:
        sql += " AND billed = ?"
        params.append(1 if billed else 0)
    conn = get_conn()
    n = conn.execute(sql, params).fetchone()[0]
    conn.close()
    return n


_USAGE_GROUP_COLS = {"kind", "chat_type", "model", "label", "chat_id", "user_id"}


def usage_grouped(since_ts: int, until_ts: int, cols: tuple = (), *, chat_id: int = None,
                  billed: bool = None, chat_null: bool = None) -> list[dict]:
    """Сумма cost_usd (+ токены и число вызовов) по колонкам cols за [since_ts, until_ts).
    chat_null=True — только служебное (chat_id IS NULL), False — только с чатом."""
    bad = set(cols) - _USAGE_GROUP_COLS
    if bad:
        raise ValueError(f"недопустимые колонки группировки: {bad}")
    select = "".join(f"{c}, " for c in cols)
    sql = (f"SELECT {select}SUM(cost_usd) AS cost, COUNT(*) AS calls, SUM(input) AS input, "
           f"SUM(output) AS output, SUM(cache_write) AS cache_write, SUM(cache_read) AS cache_read, "
           f"SUM(thinking) AS thinking "
           f"FROM usage_log WHERE ts >= ? AND ts < ?")
    params: list = [since_ts, until_ts]
    if chat_id is not None:
        sql += " AND chat_id = ?"
        params.append(chat_id)
    if billed is not None:
        sql += " AND billed = ?"
        params.append(1 if billed else 0)
    if chat_null is True:
        sql += " AND chat_id IS NULL"
    elif chat_null is False:
        sql += " AND chat_id IS NOT NULL"
    if cols:
        sql += " GROUP BY " + ", ".join(cols)
    conn = get_conn()
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows if r["cost"] is not None]


# --- Счётчики активности участников группы (/stats, docs/claude/tz-activity-stats.md) ---

def activity_bump(day: str, chat_id: int, user_id: int, words: int, media: int) -> None:
    """Одно сообщение человека: msgs+1, words+=words, media+=media (upsert по (chat_id, day, user_id))."""
    conn = get_conn()
    conn.execute(
        "INSERT INTO chat_activity_daily (chat_id, user_id, day, msgs, words, media) VALUES (?, ?, ?, 1, ?, ?) "
        "ON CONFLICT(chat_id, day, user_id) DO UPDATE SET msgs = msgs + 1, words = words + excluded.words, "
        "media = media + excluded.media",
        (chat_id, user_id, day, int(words), int(media)))
    conn.commit()
    conn.close()


def activity_by_user(chat_id: int, day_from: str, day_to: str) -> list[dict]:
    """[{user_id, msgs, words, media}] за дни [day_from, day_to] включительно, msgs DESC, words DESC."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT user_id, SUM(msgs) AS msgs, SUM(words) AS words, SUM(media) AS media FROM chat_activity_daily "
        "WHERE chat_id = ? AND day >= ? AND day <= ? GROUP BY user_id ORDER BY msgs DESC, words DESC, user_id",
        (chat_id, day_from, day_to)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def activity_by_day(chat_id: int, day_from: str, day_to: str) -> list[dict]:
    """[{day, msgs, words}] по возрастанию дня, дни включительно."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT day, SUM(msgs) AS msgs, SUM(words) AS words FROM chat_activity_daily "
        "WHERE chat_id = ? AND day >= ? AND day <= ? GROUP BY day ORDER BY day",
        (chat_id, day_from, day_to)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def activity_first_day(chat_id: int) -> str | None:
    conn = get_conn()
    v = conn.execute("SELECT MIN(day) FROM chat_activity_daily WHERE chat_id = ?", (chat_id,)).fetchone()[0]
    conn.close()
    return v


def activity_names(chat_id: int, user_ids: list[int]) -> dict:
    """{user_id: имя}: последний sender_name человека в group_messages этого чата (is_bot=0; hidden не фильтруем — это не промпт),
    иначе users.full_name, иначе users.username, иначе None."""
    out: dict = {}
    conn = get_conn()
    for uid in user_ids:
        r = conn.execute(
            "SELECT sender_name FROM group_messages WHERE chat_id = ? AND user_id = ? AND is_bot = 0 "
            "AND sender_name IS NOT NULL AND sender_name != '' ORDER BY id DESC LIMIT 1", (chat_id, uid)).fetchone()
        name = r["sender_name"] if r else None
        if not name:
            u = conn.execute("SELECT full_name, username FROM users WHERE telegram_id = ?", (uid,)).fetchone()
            if u:
                name = u["full_name"] or u["username"] or None
        out[uid] = name
    conn.close()
    return out


def activity_seed(day_of_ts) -> None:
    """Разовый посев chat_activity_daily из group_messages (миграция `activity_seed`, `_run_once`). day_of_ts: ts -> 'YYYY-MM-DD'
    по BERLIN_TZ (живёт в bot.py, поэтому вызывается из post_init). Только is_bot=0 AND user_id IS NOT NULL. По content:
    «[Переслано…» — msgs, без слов; иная «[…» (медиа-тег) — msgs+media, без слов; иначе msgs + слова."""
    def _seed(conn: sqlite3.Connection) -> None:
        acc: dict = {}
        rows = 0
        for r in conn.execute("SELECT chat_id, user_id, content, timestamp FROM group_messages "
                              "WHERE is_bot = 0 AND user_id IS NOT NULL"):
            content = r["content"] or ""
            words = media = 0
            if content.startswith("[Переслано"):
                pass
            elif content.startswith("["):
                media = 1
            else:
                words = activity_words(content)
            a = acc.setdefault((r["chat_id"], day_of_ts(r["timestamp"]), r["user_id"]), [0, 0, 0])
            a[0] += 1
            a[1] += words
            a[2] += media
            rows += 1
        conn.executemany(
            "INSERT INTO chat_activity_daily (chat_id, user_id, day, msgs, words, media) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(chat_id, day, user_id) DO UPDATE SET msgs = msgs + excluded.msgs, words = words + excluded.words, "
            "media = media + excluded.media",
            [(c, u, d, v[0], v[1], v[2]) for (c, d, u), v in acc.items()])
        logger.info(f"activity_seed: строк {rows}, чатов {len({k[0] for k in acc})}, ячеек {len(acc)}")
    conn = get_conn()
    try:
        _run_once(conn, "activity_seed", _seed)
    finally:
        conn.close()


def activity_words(text: str | None) -> int:
    """Слова в тексте: число \\w+-токенов (эмодзи и знаки не считаются). Чистая функция; живёт в db.py, bot.py берёт её отсюда."""
    return len(re.findall(r"\w+", text or ""))


def credits_sum(kind: str, since_ts: int, until_ts: int, chat_id: int = None) -> float:
    sql = "SELECT COALESCE(SUM(amount), 0) FROM chat_credits WHERE kind = ? AND ts >= ? AND ts < ?"
    params: list = [kind, since_ts, until_ts]
    if chat_id is not None:
        sql += " AND chat_id = ?"
        params.append(chat_id)
    conn = get_conn()
    v = conn.execute(sql, params).fetchone()[0]
    conn.close()
    return round(v, 8)


# --- Оценка цены подписки: платные интервалы по журналам (feat/cost-weeks-subscription, docs/claude/billing.md) ---
# Истории тарифа нет (тариф = f(баланс), баланс не хранится), поэтому «сколько времени чат был в paid» восстанавливается из тех же
# двух журналов, что и get_balance: ВСЕ строки chat_credits (topup/bonus/writeoff/любой kind: amount складывается как есть, так же
# делает _BALANCE_SQL) и usage_log billed=1 (минус cost_usd). Событие = (ts, delta, is_spend). Чистые функции без БД — их берёт и
# scripts/check_subscription_estimate.py (без импорта bot.py). Админский личный чат (always_paid) — всегда paid: у него billed=1
# без writeoff, баланс может быть отрицательным, но bot.chat_tier для него всегда "paid".

def subscription_events(conn: sqlite3.Connection, chat_id: int, since_ts: int, until_ts: int) -> tuple[float, list[tuple[int, float, bool]]]:
    """(баланс на since_ts, события [since_ts, until_ts) по возрастанию ts; при равном ts кредиты раньше трат).
    Баланс на since_ts — сумма всех событий с ts < since_ts одним запросом. Только чтение."""
    opening = conn.execute(
        "SELECT COALESCE((SELECT SUM(amount) FROM chat_credits WHERE chat_id = ? AND ts < ?), 0) "
        "- COALESCE((SELECT SUM(cost_usd) FROM usage_log WHERE chat_id = ? AND billed = 1 AND ts < ?), 0)",
        (chat_id, since_ts, chat_id, since_ts)).fetchone()[0]
    events: list[tuple[int, float, bool]] = []
    for r in conn.execute("SELECT ts, amount FROM chat_credits WHERE chat_id = ? AND ts >= ? AND ts < ?",
                          (chat_id, since_ts, until_ts)).fetchall():
        events.append((int(r[0]), float(r[1]), False))
    for r in conn.execute("SELECT ts, cost_usd FROM usage_log WHERE chat_id = ? AND billed = 1 AND ts >= ? AND ts < ?",
                          (chat_id, since_ts, until_ts)).fetchall():
        events.append((int(r[0]), -float(r[1]), True))
    events.sort(key=lambda e: (e[0], e[2]))
    return float(opening), events


def paid_seconds_from_events(opening: float, events: list[tuple[int, float, bool]], since_ts: int, until_ts: int,
                             always_paid: bool = False) -> float:
    """Секунды в [since_ts, until_ts), когда баланс > PAID_MIN_BALANCE. Интервал между соседними моментами событий платный, если
    баланс в его начале (после ВСЕХ событий с этим ts) выше порога. Чистая функция."""
    if until_ts <= since_ts:
        return 0.0
    if always_paid:
        return float(until_ts - since_ts)
    evs = sorted(events, key=lambda e: (e[0], e[2]))
    bal, cursor, paid, i, n = opening, since_ts, 0.0, 0, len(evs)
    while i < n and evs[i][0] < until_ts:
        t = max(evs[i][0], since_ts)
        if bal > PAID_MIN_BALANCE:
            paid += t - cursor
        cursor = t
        while i < n and max(evs[i][0], since_ts) == t and evs[i][0] < until_ts:
            bal += evs[i][1]
            i += 1
    if bal > PAID_MIN_BALANCE and until_ts > cursor:
        paid += until_ts - cursor
    return paid


def billed_outside_paid(opening: float, events: list[tuple[int, float, bool]], always_paid: bool = False) -> int:
    """Сколько трат billed=1 лежат ВНЕ платного интервала: баланс перед тратой (кредиты того же ts уже учтены) <= PAID_MIN_BALANCE.
    _record_usage ставит billed=1 только в paid, поэтому в норме 0; >0 — гонка параллельных вызовов или дыра в восстановлении."""
    if always_paid:
        return 0
    bal, bad = opening, 0
    for _ts, delta, is_spend in sorted(events, key=lambda e: (e[0], e[2])):
        if is_spend and bal <= PAID_MIN_BALANCE:
            bad += 1
        bal += delta
    return bad


def paid_seconds(chat_id: int, since_ts: int, until_ts: int, always_paid: bool = False,
                 conn: sqlite3.Connection | None = None) -> float:
    """Обёртка над БД: платные секунды чата в [since_ts, until_ts). conn — чужое соединение (скрипт сверки, read-only)."""
    own = conn is None
    c = conn or get_conn()
    try:
        opening, events = subscription_events(c, chat_id, since_ts, until_ts)
    finally:
        if own:
            c.close()
    return paid_seconds_from_events(opening, events, since_ts, until_ts, always_paid)


# --- Дневные счётчики сообщений непроверенных (ТЗ v0.10, замена daily_messages) ---
# day — строка даты по BERLIN_TZ, считает bot.py. Считаются только сообщения, на которые
# бот реально ответил (bump зовётся после успешного ответа модели).

def daily_msgs_get(day: str, chat_id: int, user_id: int) -> int:
    conn = get_conn()
    row = conn.execute("SELECT msgs FROM daily_usage WHERE day = ? AND chat_id = ? AND user_id = ?",
                       (day, chat_id, user_id)).fetchone()
    conn.close()
    return row["msgs"] if row else 0


def daily_msgs_bump(day: str, chat_id: int, user_id: int) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO daily_usage (day, chat_id, user_id, msgs) VALUES (?, ?, ?, 1) "
        "ON CONFLICT(day, chat_id, user_id) DO UPDATE SET msgs = msgs + 1",
        (day, chat_id, user_id))
    conn.commit()
    conn.close()


def daily_limit_notice_claim(day: str, chat_id: int, user_id: int) -> bool:
    """True — уведомление о лимите ещё не слали сегодня (и теперь помечено). Атомарно."""
    conn = get_conn()
    cur = conn.execute(
        "UPDATE daily_usage SET limit_notified = 1 "
        "WHERE day = ? AND chat_id = ? AND user_id = ? AND limit_notified = 0",
        (day, chat_id, user_id))
    conn.commit()
    claimed = cur.rowcount > 0
    conn.close()
    return claimed


# --- WhatsApp: conversations ---

def save_message_by_key(phone: str, role: str, content: str):
    conn = get_conn()
    conn.execute(
        "INSERT INTO wa_conversations (phone, role, content, timestamp) VALUES (?, ?, ?, ?)",
        (phone, role, content, int(time.time()))
    )
    conn.commit()
    conn.close()


def get_conversation_by_key(phone: str, limit: int = 40) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT role, content FROM wa_conversations WHERE phone = ? ORDER BY timestamp DESC LIMIT ?",
        (phone, limit)
    ).fetchall()
    conn.close()
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


# --- WhatsApp: memory ---

def get_memory_by_key(phone: str, context: str = "whatsapp") -> list[str]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT fact FROM wa_memory WHERE phone = ? ORDER BY created_at",
        (phone,)
    ).fetchall()
    conn.close()
    return [r["fact"] for r in rows]


def add_memory_facts_by_key(phone: str, facts: list[str], context: str = "whatsapp"):
    conn = get_conn()
    existing = set(get_memory_by_key(phone))
    now = int(time.time())
    for fact in facts:
        if fact not in existing:
            conn.execute(
                "INSERT INTO wa_memory (phone, fact, created_at) VALUES (?, ?, ?)",
                (phone, fact, now)
            )
    conn.commit()
    conn.close()


# --- Режим характера чата (PERSONAS в bot.py, docs/claude/personas.md) ---

def get_chat_persona_db(chat_id: int) -> str | None:
    """Сохранённый выбор режима или None (нет строки — решает bot.get_chat_persona: дефолт / режим дня free)."""
    conn = get_conn()
    row = conn.execute("SELECT persona FROM chat_persona WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return row["persona"] if row else None


def set_chat_persona_db(chat_id: int, persona: str):
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO chat_persona (chat_id, persona) VALUES (?, ?)", (chat_id, persona))
    conn.commit()
    conn.close()


# --- Режим характера ОБЗОРА (отдельно от режима чата; нет строки = «как у чата») ---

def get_review_persona_db(chat_id: int) -> str | None:
    conn = get_conn()
    row = conn.execute("SELECT persona FROM chat_review_persona WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return row["persona"] if row else None


def set_review_persona_db(chat_id: int, persona: str):
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO chat_review_persona (chat_id, persona) VALUES (?, ?)", (chat_id, persona))
    conn.commit()
    conn.close()


def clear_review_persona_db(chat_id: int):
    conn = get_conn()
    conn.execute("DELETE FROM chat_review_persona WHERE chat_id = ?", (chat_id,))
    conn.commit()
    conn.close()


# --- Поведение бота в группе: активность и автоигнор (docs/claude/group-chat.md) ---
# Настройки чата — отдельные функции (реестр настроек для мини-приложения будет потом), логика — в bot.py.

def get_activity_percent(chat_id: int) -> int:
    conn = get_conn()
    row = conn.execute("SELECT activity_percent FROM allowed_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return int(row["activity_percent"]) if row else 0


def set_activity_percent(chat_id: int, percent: int) -> bool:
    """False — чата нет в allowed_chats (записать некуда)."""
    conn = get_conn()
    cur = conn.execute("UPDATE allowed_chats SET activity_percent = ? WHERE chat_id = ?", (int(percent), chat_id))
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n > 0


def get_autoignore_enabled(chat_id: int) -> bool:
    """Нет строки чата → включён (дефолт 1)."""
    conn = get_conn()
    row = conn.execute("SELECT autoignore_enabled FROM allowed_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return bool(row["autoignore_enabled"]) if row else True


def set_autoignore_enabled(chat_id: int, enabled: bool) -> bool:
    conn = get_conn()
    cur = conn.execute("UPDATE allowed_chats SET autoignore_enabled = ? WHERE chat_id = ?",
                       (1 if enabled else 0, chat_id))
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n > 0


def get_reactions_enabled(chat_id: int) -> bool:
    """Свои спонтанные реакции бота в чате. Нет строки чата → включены (дефолт 1)."""
    conn = get_conn()
    row = conn.execute("SELECT reactions_enabled FROM allowed_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    conn.close()
    return bool(row["reactions_enabled"]) if row else True


def set_reactions_enabled(chat_id: int, enabled: bool) -> bool:
    """False — такого чата нет."""
    conn = get_conn()
    cur = conn.execute("UPDATE allowed_chats SET reactions_enabled = ? WHERE chat_id = ?",
                       (1 if enabled else 0, chat_id))
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n > 0


# --- Ручной игнор (/ignore) ---

def block_user(chat_id: int, user_id: int, added_by: int | None = None) -> bool:
    """Бессрочный игнор в ЭТОМ чате. False — уже был (кто и когда добавил — не переписываем)."""
    conn = get_conn()
    cur = conn.execute("INSERT OR IGNORE INTO chat_blocked_users (chat_id, user_id, added_by, added_at) VALUES (?, ?, ?, ?)",
                       (chat_id, user_id, added_by, int(time.time())))
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n > 0


def unblock_user(chat_id: int, user_id: int) -> bool:
    conn = get_conn()
    cur = conn.execute("DELETE FROM chat_blocked_users WHERE chat_id = ? AND user_id = ?", (chat_id, user_id))
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n > 0


def is_user_blocked(chat_id: int, user_id: int) -> bool:
    conn = get_conn()
    row = conn.execute("SELECT 1 FROM chat_blocked_users WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
    conn.close()
    return row is not None


def list_blocked_users(chat_id: int) -> list[dict]:
    """[{user_id, added_by, added_at}] — по порядку добавления."""
    conn = get_conn()
    rows = conn.execute("SELECT user_id, added_by, added_at FROM chat_blocked_users WHERE chat_id = ? "
                        "ORDER BY added_at, user_id", (chat_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# --- Управляющие чата (feat/chat-managers): права админа ЭТОГО чата без админки в Telegram ---

def add_chat_manager(chat_id: int, user_id: int, added_by: int | None = None) -> None:
    """Выдать права управляющего. Повторная выдача перезаписывает added_by/added_at."""
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO chat_managers (chat_id, user_id, added_by, added_at) VALUES (?, ?, ?, ?)",
                 (chat_id, user_id, added_by, int(time.time())))
    conn.commit()
    conn.close()


def remove_chat_manager(chat_id: int, user_id: int) -> bool:
    conn = get_conn()
    cur = conn.execute("DELETE FROM chat_managers WHERE chat_id = ? AND user_id = ?", (chat_id, user_id))
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n > 0


def is_chat_manager_db(chat_id: int, user_id: int) -> bool:
    conn = get_conn()
    row = conn.execute("SELECT 1 FROM chat_managers WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
    conn.close()
    return row is not None


def list_chat_managers(chat_id: int) -> list[dict]:
    """[{user_id, added_by, added_at}] — по порядку выдачи."""
    conn = get_conn()
    rows = conn.execute("SELECT user_id, added_by, added_at FROM chat_managers WHERE chat_id = ? "
                        "ORDER BY added_at, user_id", (chat_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def find_users_by_username(username: str) -> list[dict]:
    """Люди из НАШЕЙ БД с этим @username: точное совпадение без учёта регистра (Bot API не ищет по нику). Может быть больше одного
    (ник переходит между людьми, строки users устаревают) — решает вызывающий. Единственное место поиска user_id по нику: мини-приложение,
    «Управляющие» (явное действие админа + подтверждение найденного человека), docs/claude/miniapp.md."""
    name = (username or "").strip().lstrip("@")
    if not name:
        return []
    conn = get_conn()
    rows = conn.execute("SELECT telegram_id, username, full_name FROM users WHERE username IS NOT NULL AND LOWER(username) = LOWER(?) "
                        "ORDER BY last_active DESC", (name,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_ignore(chat_id: int, user_id: int) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT level, ignored_until, last_strike_ts FROM chat_ignores WHERE chat_id = ? AND user_id = ?",
                       (chat_id, user_id)).fetchone()
    conn.close()
    return dict(row) if row else None


def set_ignore(chat_id: int, user_id: int, level: int, ignored_until: int | None, last_strike_ts: int):
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO chat_ignores (chat_id, user_id, level, ignored_until, last_strike_ts) "
        "VALUES (?, ?, ?, ?, ?)", (chat_id, user_id, level, ignored_until, last_strike_ts))
    conn.commit()
    conn.close()


def delete_ignore(chat_id: int, user_id: int) -> bool:
    conn = get_conn()
    cur = conn.execute("DELETE FROM chat_ignores WHERE chat_id = ? AND user_id = ?", (chat_id, user_id))
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n > 0


def get_ignored_until(chat_id: int, user_id: int) -> int:
    """Метка, до которой человек в игноре (0 — не в игноре / нет строки)."""
    row = get_ignore(chat_id, user_id)
    return int(row["ignored_until"] or 0) if row else 0


def list_active_ignores(chat_id: int, now: int) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT user_id, level, ignored_until FROM chat_ignores WHERE chat_id = ? AND ignored_until > ? "
        "ORDER BY ignored_until DESC", (chat_id, now)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_last_bot_ts(chat_id: int) -> int:
    """Метка последней реплики бота в чате (любой: ответ, обзор, активность); 0 — не было."""
    conn = get_conn()
    row = conn.execute("SELECT MAX(timestamp) AS ts FROM group_messages WHERE chat_id = ? AND is_bot = 1",
                       (chat_id,)).fetchone()
    conn.close()
    return int(row["ts"] or 0)


def get_last_sender_name(chat_id: int, user_id: int) -> str | None:
    conn = get_conn()
    row = conn.execute("SELECT sender_name FROM group_messages WHERE chat_id = ? AND user_id = ? AND is_bot = 0 "
                       "ORDER BY id DESC LIMIT 1", (chat_id, user_id)).fetchone()
    conn.close()
    return row["sender_name"] if row else None


def get_user_bot_exchange(chat_id: int, user_id: int, own_limit: int = 6, window: int = 80,
                          since_ts: int = 0, skip_bot_prefixes: tuple = ()) -> list[dict]:
    """Для проверки на травлю: последние own_limit реплик человека и реплики бота между ними и «сейчас»,
    по возрастанию. Чужие реплики не берём. hidden = 0. since_ts — строго ПОСЛЕ этой метки (timestamp > since_ts:
    уже наказанное не судим второй раз; служебная пометка паузы пишется в ту же секунду и тоже отсекается).
    skip_bot_prefixes — служебные строки бота (пометки паузы/картинки/обзора) во вход не берём.
    [{"is_bot", "text"}]"""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, user_id, content, is_bot FROM group_messages WHERE chat_id = ? AND hidden = 0 AND timestamp > ? "
        "ORDER BY id DESC LIMIT ?", (chat_id, int(since_ts or 0), window)).fetchall()
    conn.close()
    out, own = [], 0
    for r in rows:   # от новых к старым
        if r["is_bot"]:
            if skip_bot_prefixes and (r["content"] or "").startswith(tuple(skip_bot_prefixes)):
                continue
            out.append({"is_bot": True, "text": r["content"]})
        elif r["user_id"] == user_id:
            out.append({"is_bot": False, "text": r["content"]})
            own += 1
            if own >= own_limit:
                break
    out.reverse()
    while out and out[0]["is_bot"]:   # начинаем с реплики человека
        out.pop(0)
    return out


def get_abuse_context(chat_id: int, user_id: int, since_ts: int = 0, window_start_ts: int = 0, own_limit: int = 6,
                      window: int = 80, skip_bot_prefixes: tuple = (), current_text: str = "") -> tuple[list[dict], str]:
    """Вход проверки на травлю (инцидент 2026-11-02, Москвичи): (контекст, оцениваемое сообщение).
    Оцениваемое — последняя реплика человека; если передан current_text, она снимается только когда совпадает с ним (иначе её нет в
    БД — подпись/голос — и оценивается current_text, а строки не трогаем). Контекст — реплики ЭТОГО человека строго после
    max(since_ts, window_start_ts), на которые бот ответил до следующей реплики этого человека (эвристика «обращено к боту»: грубость
    другим людям и болтовня без ответа бота во вход не идут), плюс ответы бота на них. Чужие реплики, hidden=1, служебные строки бота
    (skip_bot_prefixes) не берутся. Не больше own_limit реплик. [{"is_bot","text"}] по возрастанию."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT user_id, content, is_bot FROM group_messages WHERE chat_id = ? AND hidden = 0 AND timestamp > ? "
        "ORDER BY id DESC LIMIT ?", (chat_id, max(int(since_ts or 0), int(window_start_ts or 0)), window)).fetchall()
    conn.close()
    seq = []   # [(is_bot, text)] по возрастанию; чужие реплики опущены
    for r in reversed(rows):
        if r["is_bot"]:
            if skip_bot_prefixes and (r["content"] or "").startswith(tuple(skip_bot_prefixes)):
                continue
            seq.append((True, r["content"]))
        elif r["user_id"] == user_id:
            seq.append((False, r["content"]))
    current = (current_text or "").strip()
    last_own = next((i for i in range(len(seq) - 1, -1, -1) if not seq[i][0]), None)
    if last_own is not None and (not current or seq[last_own][1].strip() == current):
        current = seq[last_own][1]
        seq = seq[:last_own]            # всё после оцениваемой реплики (ответ бота на неё) в контекст не входит
    groups = []                          # [(реплика человека, [ответы бота до следующей реплики человека])]
    for is_bot, text in seq:
        if not is_bot:
            groups.append((text, []))
        elif groups:
            groups[-1][1].append(text)
    out = []
    for own_text, bot_texts in groups:
        if bot_texts:                    # бот ответил → обращено к боту
            out.append({"is_bot": False, "text": own_text})
            out.extend({"is_bot": True, "text": t} for t in bot_texts)
    # лимит по числу реплик человека: последние own_limit
    kept_own = [i for i, x in enumerate(out) if not x["is_bot"]]
    if len(kept_own) > own_limit:
        out = out[kept_own[-own_limit]:]
    return out, current


# --- Режим разработчика (docs/claude/dev-mode.md) ---
# Свои таблицы: `conversations` режим не читает и не пишет. Файлы — на диске (data/devspace/<user_id>/).

def get_dev_mode_flag(user_id: int) -> bool:
    """Сырой флаг из БД. Решение «режим активен» — bot.dev_mode_active (личка + paid + флаг)."""
    conn = get_conn()
    row = conn.execute("SELECT enabled FROM dev_mode WHERE user_id = ?", (user_id,)).fetchone()
    conn.close()
    return bool(row and row["enabled"])


def set_dev_mode_flag(user_id: int, enabled: bool) -> None:
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO dev_mode (user_id, enabled, updated_ts) VALUES (?, ?, ?)",
                 (user_id, 1 if enabled else 0, int(time.time())))
    conn.commit()
    conn.close()


def save_dev_message(user_id: int, role: str, content: str) -> None:
    conn = get_conn()
    conn.execute("INSERT INTO dev_messages (user_id, role, content, ts) VALUES (?, ?, ?, ?)",
                 (user_id, role, content, int(time.time())))
    conn.commit()
    conn.close()


def get_dev_message_rows(user_id: int, limit: int) -> list[dict]:
    """Последние limit строк треда режима С id (старые->новые); порядок по id, как get_conversation_rows."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, role, content FROM dev_messages WHERE user_id = ? ORDER BY id DESC LIMIT ?",
        (user_id, limit)).fetchall()
    conn.close()
    return [{"id": r["id"], "role": r["role"], "content": r["content"]} for r in reversed(rows)]


def count_dev_messages(user_id: int) -> int:
    """Сколько сообщений в треде режима разработчика (для предупреждения `/forget all`)."""
    conn = get_conn()
    n = conn.execute("SELECT COUNT(*) FROM dev_messages WHERE user_id = ?", (user_id,)).fetchone()[0]
    conn.close()
    return n


def clear_dev_messages(user_id: int) -> int:
    conn = get_conn()
    cur = conn.execute("DELETE FROM dev_messages WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()
    return cur.rowcount


# --- Рассылка админа бота (feat/broadcast, docs/claude/broadcast.md) ---

def broadcast_recipients(active_days: int | None, admin_ids=()) -> dict:
    """Кому слать. active_days=None — всем известным незабаненным (`/broadcast all`).
    Группы: в allowed_chats (не rejected, не забанены) + от человека есть сообщение в group_messages за active_days.
    Лички: users не забанены (колонка и роль), last_active за active_days, писал боту (строки conversations). admin_ids — всегда в личках."""
    cutoff = None if active_days is None else int(time.time()) - int(active_days) * 86400
    conn = get_conn()
    gq = "SELECT a.chat_id FROM allowed_chats a WHERE a.chat_id < 0 AND a.banned = 0 AND a.status != 'rejected'"
    gp: tuple = ()
    if cutoff is not None:
        gq += (" AND EXISTS (SELECT 1 FROM group_messages g WHERE g.chat_id = a.chat_id AND g.is_bot = 0 AND g.timestamp >= ?)")
        gp = (cutoff,)
    groups = [r["chat_id"] for r in conn.execute(gq + " ORDER BY a.chat_id", gp)]
    pq = ("SELECT u.telegram_id FROM users u WHERE u.telegram_id > 0 AND u.banned = 0 AND u.role != 'banned' "
          "AND EXISTS (SELECT 1 FROM conversations c WHERE c.user_id = u.telegram_id)")
    pp: tuple = ()
    if cutoff is not None:
        pq += " AND u.last_active >= ?"
        pp = (cutoff,)
    private = [r["telegram_id"] for r in conn.execute(pq + " ORDER BY u.telegram_id", pp)]
    conn.close()
    for a in admin_ids:
        if a not in private:
            private.append(a)
    return {"groups": groups, "private": private}


def broadcast_create(admin_id: int, src_chat_id: int, src_message_id: int, mode: str, chat_ids: list, note: str = "") -> int:
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO broadcasts (ts, admin_id, src_chat_id, src_message_id, mode, note) VALUES (?, ?, ?, ?, ?, ?)",
        (int(time.time()), admin_id, src_chat_id, src_message_id, mode, note))
    bid = cur.lastrowid
    conn.executemany("INSERT OR IGNORE INTO broadcast_log (broadcast_id, chat_id, status) VALUES (?, ?, 'pending')",
                     [(bid, c) for c in chat_ids])
    conn.commit()
    conn.close()
    return bid


def broadcast_get(bid: int) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (bid,)).fetchone()
    conn.close()
    return dict(row) if row else None


def broadcast_last_unfinished(admin_id: int | None = None) -> dict | None:
    """Последняя рассылка, не доведённая до конца (running после рестарта бота / stopped), и не тест."""
    conn = get_conn()
    q = "SELECT * FROM broadcasts WHERE status IN ('running', 'stopped') AND mode != 'test'"
    args: tuple = ()
    if admin_id is not None:
        q += " AND admin_id = ?"
        args = (admin_id,)
    row = conn.execute(q + " ORDER BY id DESC LIMIT 1", args).fetchone()
    conn.close()
    return dict(row) if row else None


def broadcast_pending(bid: int) -> list[int]:
    """Кому ещё не ушло: pending и error (повторяем), но не sent/blocked/gone."""
    conn = get_conn()
    rows = conn.execute("SELECT chat_id FROM broadcast_log WHERE broadcast_id = ? AND status IN ('pending', 'error') "
                        "ORDER BY chat_id", (bid,)).fetchall()
    conn.close()
    return [r["chat_id"] for r in rows]


def broadcast_mark(bid: int, chat_id: int, status: str, message_id: int | None = None) -> None:
    conn = get_conn()
    conn.execute("UPDATE broadcast_log SET status = ?, ts = ?, message_id = COALESCE(?, message_id) WHERE broadcast_id = ? AND chat_id = ?",
                 (status, int(time.time()), message_id, bid, chat_id))
    conn.commit()
    conn.close()


def broadcast_set_status(bid: int, status: str) -> None:
    conn = get_conn()
    conn.execute("UPDATE broadcasts SET status = ?, finished_ts = ? WHERE id = ?",
                 (status, int(time.time()) if status != "running" else None, bid))
    conn.commit()
    conn.close()


def broadcast_counts(bid: int) -> dict:
    conn = get_conn()
    rows = conn.execute("SELECT status, COUNT(*) n FROM broadcast_log WHERE broadcast_id = ? GROUP BY status", (bid,)).fetchall()
    conn.close()
    return {r["status"]: r["n"] for r in rows}


def broadcast_note_by_message(chat_id: int, message_id: int) -> str | None:
    """Пометка объявления, если сообщение message_id в chat_id — копия рассылки (sent), иначе None."""
    conn = get_conn()
    row = conn.execute("SELECT b.note FROM broadcast_log l JOIN broadcasts b ON b.id = l.broadcast_id "
                       "WHERE l.chat_id = ? AND l.message_id = ? AND l.status = 'sent' ORDER BY l.broadcast_id DESC LIMIT 1",
                       (chat_id, message_id)).fetchone()
    conn.close()
    return row["note"] if row else None
