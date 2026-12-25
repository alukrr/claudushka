---
paths: ["db.py"]
---

# db.py

Слой данных SQLite (stdlib `sqlite3`, `db.py`). Схема живёт только в коде
(`init_db()`), миграции — идемпотентные `ALTER TABLE`/`UPDATE` в том же месте.

## Таблицы и где искать их семантику
db.py используется отовсюду, поэтому полная семантика каждой таблицы описана в
тематическом файле её фичи, а не здесь:
- `memory` — `docs/claude/memory.md`; `/forget` (v2.13.0): `forget_scope(user_id, context, chat_id)` — строки области только на чтение, `forget_apply(user_id, context, chat_id, keep_ids, clear_thread, snapshot)` — ОДНА транзакция `BEGIN IMMEDIATE`, удаляет РОВНО строки снимка `forget_scope` (факты по `id` кроме `keep_ids`, поля профиля по ключу+`updated_at`, предложения по `id`; позднее добавленное остаётся), по флагу личный тред; `snapshot=None` — снимок берётся внутри транзакции; `context=None` — всё везде, `forget_group_summary` (счёт треда — уже существовавшая `count_conversation`); `clear_memory` остаётся (профиль чистит тоже); первичная обработка личных тредов (только чтение, v2.14.0): `backfill_threads()`, `conversation_chunk(user_id, after_id, to_id, limit)` (по возрастанию id), `conversation_lengths(user_id, after_id, to_id)` (длины реплик для точного `dry`), `usage_label_sum(label, chat_id, since_ts)`
- Экран «Память» мини-приложения (v2.29.0): `list_memory_users`, `list_memory_rows` (только живые, область строго `context` + чат), `memory_user_name`; правка по одному факту `update_memory_fact` (сбрасывает отметку `memory_dedup_state` в той же транзакции) и `delete_memory_fact` — обе по `id` в пределах человека и области, возвращают `bool`; чтение профиля `get_profile_rows`, проверка значения `profile_value_error` (`apply_profile_ops("set")` длинное значение молча обрезает) — `docs/claude/miniapp.md` → «Экран „Память“»
- `memory_dedup_state` (автодедуп: когда группа фактов проверена в последний раз; PK `(user_id, context, chat_key, tier)`, `chat_key = COALESCE(chat_id, 0)`; `dedup_due_groups`, `dedup_state_put`; чистится в `clear_memory` и `forget_apply`) — `docs/claude/memory.md` → «Автоматическая дедупликация»
- `user_profile`, `profile_proposals` (профиль участника, `chat_id=0` для лички) — `docs/claude/profile.md`
- `group_messages` (в т.ч. `is_bot`, `hidden`), `chat_rate_limits` — `docs/claude/group-chat.md`; `hidden=1` и функции
  `hide_group_messages`/`unhide_group_message`/`list_hidden_group_messages` (без текста)/`group_message_ids_with_same_content` —
  `docs/claude/safety-unblock.md`. Любое новое чтение `group_messages` в промпт — с `hidden = 0`; `get_group_transcript` принимает
  `exclude_ids`/`min_id` (только пробы скана)
- `group_messages.tg_message_id` (v2.25.0, миграция рядом с `hidden`, NULL у старых строк, индекс `(chat_id, tg_message_id)`) — id сообщения Telegram; `save_group_message(..., tg_message_id=)` возвращает id строки,
  `set_group_tg_id` дописывает id строке, сохранённой до отправки; `get_group_transcript` отдаёт `tg_id`. Таблица `message_reactions(chat_id, tg_message_id, user_id, sender_name, emoji, ts)`, PK `(chat_id, tg_message_id, user_id, emoji)`:
  `set_user_reactions` (заменяет набор человека), `get_reactions_for`, `count_user_reactions_since`; реакции срезанных `GROUP_MESSAGES_KEEP` строк удаляются в том же `save_group_message` (`_purge_orphan_reactions`) — других мест, режущих `group_messages`, нет. `docs/claude/group-chat.md` → «Реакции»
- `conversations.tg_message_id` (v2.26.0, миграция `ALTER TABLE` + индекс `(user_id, tg_message_id)`, NULL у старых строк и у ответов бота) — id сообщения Telegram у реплики пользователя в личном треде; `save_message(user_id, role, content, tg_message_id=None)`.
  Правка сообщения: `edit_group_message(chat_id, tg_message_id, content)` (только `is_bot=0`, `hidden` не меняет) и `edit_private_message(user_id, tg_message_id, content)` — `UPDATE … WHERE id = (SELECT … LIMIT 1)`, `rowcount > 0`; чтение — `get_group_human_row`, `get_private_user_row`. `docs/claude/group-chat.md` → «Правка сообщения и пересланное»
- `chat_activity_daily` (v3.7.0, `/stats`: `chat_id, user_id, day, msgs, words, media`, PK `(chat_id, day, user_id)`, `day` — по `BERLIN_TZ`, считает bot.py): `activity_bump`, `activity_by_user`, `activity_by_day`, `activity_first_day`, `activity_names`, `activity_words`; миграция `activity_seed` (`db.activity_seed(day_of_ts)` — день по Берлину живёт в bot.py, поэтому вызов из `post_init`, `_run_once`). `"user_id"` добавлен в `_USAGE_GROUP_COLS` (траты по людям — `usage_grouped(..., ("user_id",))`) — `docs/claude/group-chat.md` → «Счётчики активности `/stats`»
- `chat_models` — `docs/claude/models-and-costs.md`
- `chat_image_provider` — `docs/claude/images.md`; миграция `banana3_default` (`_mig_banana3_default`, 2026-12-14, после `pool_gone`): `banana` → `banana3`, SQL-дефолт `'banana3'`
- `chat_search_mode` (`auto|haiku|tavily`; `claude` и `gpt` мигрированы в `auto`; `haiku` — поиск Claude Haiku через Claude API, не путать со старым `claude`) — `docs/claude/models-and-costs.md`, `docs/claude/native-search.md`.
  `chat_free_model` с v2.0.0 не читается и не создаётся (в free единственная модель — DEFAULT_MODEL_ID, Flash-Lite); в старых БД таблица осталась, не трогать
- Миграция `no_anthropic_models` (`_mig_no_anthropic`, `_run_once`): `chat_models` Claude → Gemini, id заморожены в db.py — `docs/claude/models-and-costs.md`
- Миграция `lite_gone` (`_mig_lite_gone`, `_run_once`, 2026-11-14): `chat_models` `gemini-3.1-flash-lite` → `gpt-6-luna`, точное сравнение, счётчик в лог; строго ПОСЛЕ `no_anthropic_models` (тот пишет id Flash-Lite бывшим Haiku). SQL-дефолт `chat_models.model` — `gpt-6-luna`. `docs/claude/tz-lite-gone.md`
- Миграция `flash_to_helium` (`_mig_flash_to_helium`, `_run_once`, 2026-12-18, v3.10.0): `chat_models` `google-direct/gemini-3.8-flash` → `google-direct/gemini-helium`, точное сравнение, счётчик в лог; идёт последней в списке миграций (после `banana3_default`). Обратного пути нет.
- Миграция `flash_argon_gone` (`_mig_flash_argon_gone`, `_run_once`, 2026-12-02, issue #32): `chat_models` `gemini-3.8-flash` → `gemini-4-carbon`, `gemini-4-argon` → `google-direct/gemini-4-argon`, точное сравнение, счётчики в лог; строго ПОСЛЕ `no_anthropic_models` (тот пишет id Flash/Argon бывшим Sonnet/Opus). `docs/claude/tz-flash-argon-gone.md`
- Миграция `pool_gone` (`_mig_pool_gone`, `_run_once`, 2026-12-11, ТЗ `docs/claude/tz-pool-gone.md`): `chat_models` `gemini-4-carbon` → `google-direct/gemini-4-argon`, `gemini-4-neon` → `google-direct/gemini-4-neon`, `gpt-6-luna` → `google-direct/gemini-3.1-flash-lite`, `gemini-4-hydrogen` → argon;
  `chat_image_provider` `gpt/flare/sunburst` удалены; `chat_search_mode` `gpt` → `auto`; точное сравнение, счётчики в лог; строго ПОСЛЕ `flash_argon_gone`. SQL-дефолт `chat_models.model` — `google-direct/gemini-3.1-flash-lite`. `chat_search_mode`: допустимы `auto|haiku|tavily` (старые `gpt` мигрированы).
- `chat_voice_mode` (`off|ask|mirror`, нет строки — `ask`; `get_chat_voice_mode`/`set_chat_voice_mode`; v3.12.0, `CREATE TABLE IF NOT EXISTS`, миграции нет) — `docs/claude/media.md` → «Голос на выход».
- `chat_bot_names` (прозвища бота в группе строкой «Клава, Клавдия»; пусто — строки нет; `get_chat_bot_names`/`set_chat_bot_names`; v3.15.0, `CREATE TABLE IF NOT EXISTS`, миграции нет) — `docs/claude/group-chat.md` → «Прозвища бота»
- `chat_persona` (режим характера чата, личка — `user_id`) — `docs/claude/personas.md`
- `chat_ignores` (автоигнор: `chat_id, user_id, level, ignored_until, last_strike_ts`) и колонки `allowed_chats.activity_percent` (дефолт 0), `allowed_chats.autoignore_enabled` (дефолт 1) — `docs/claude/group-chat.md`
- `chat_blocked_users` (ручной игнор `/ignore`: `chat_id, user_id, added_by, added_at`, PK `(chat_id, user_id)`; отдельно от `chat_ignores`) и колонка `allowed_chats.reactions_enabled` (дефолт 1, `/reactions`); `get_last_user_reaction_ts` — зазор между своими реакциями — `docs/claude/group-chat.md`
- `chat_managers` (управляющие чата: `chat_id, user_id, added_by, added_at`, PK `(chat_id, user_id)`; права админа ЭТОГО чата без админки в Telegram) — `docs/claude/group-chat.md` → «Управляющие чата»
- `chat_review_persona` (отдельный режим характера ОБЗОРА; нет строки = «как у чата») — `docs/claude/personas.md`
- `dev_mode` (флаг режима разработчика), `dev_messages` (его тред, отдельно от `conversations`; индекс `(user_id, id)`) — `docs/claude/dev-mode.md`
- `review_digests` (v3.9.0, дневные выжимки для недельного обзора: PK `(chat_id, day)`, `day` — дата конца окна по Берлину, `topics`/`stats` — JSON, `source` `nightly|backfill`; `save_review_digest` — upsert, `backfill` не затирает `nightly`;
  `get_review_digests(chat_id, day_from, day_to)`, `purge_review_digests(keep_days, today)` — дату передаёт bot.py по Берлину, не `date('now')`, `group_messages_coverage(chat_id)` → `(COUNT, MIN(timestamp))` по всем строкам, `hidden` не важен) — `docs/claude/daily-review.md` → «Недельный обзор»
- `allowed_chats.weekly_review_enabled` (v3.9.0, `INTEGER NOT NULL DEFAULT 1`, строка в списке `ALTER` и в `CREATE TABLE`; миграция `weekly_review_flag` (`_mig_weekly_review_flag`, `_run_once`, после `banana3_default`) копирует `daily_review_enabled`;
  `set_chat_weekly_review_enabled` по образцу `set_chat_review_enabled`; `get_review_chats()` — дневной ИЛИ недельный флаг)
- `allowed_chats` (в т.ч. `daily_review_enabled`, `status`) — `docs/claude/daily-review.md`;
  колонки `banned` (и `users.banned`), смысл `status` как «проверена/нет» — `docs/claude/billing.md`
- `broadcasts` / `broadcast_log` (рассылка админа бота: что слали и кому/чем кончилось; `pending` создаются сразу на всех получателей — основа `/broadcast resume`; `broadcast_recipients` — отбор активных чатов) — `docs/claude/broadcast.md`
- `star_payments` (платежи Telegram Stars, `charge_id` PK = идемпотентность; `star_payment_record` пишет платёж и `chat_credits` одной транзакцией, `star_refund_begin`/`star_refund_revert` — при возврате единственного платежа снимают проверку и отзывают остаток бонуса отрицательной строкой `kind='bonus'`, `star_payments_sum`). `grant_starter_bonus`/`_grant_bonus_conn` довыдают бонус до полного по ЧИСТОЙ сумме строк `kind='bonus'`, а не «если строка есть» — `docs/claude/billing.md` → «Пополнение Stars»
- `usage_log`, `chat_credits`, `daily_usage`, `schema_migrations` (баланс, тарифы, лимиты,
  однократные миграции) — `docs/claude/billing.md`
- `chat_extract_state` (`last_extract_id`) — ниже, каденс извлечения памяти

Здесь — только готчи уровня самих db.py-функций, не привязанные к одной фиче.

## `count_chat_messages()` немонотонна — не использовать для каденса
`save_group_message` подрезает `group_messages` до `GROUP_MESSAGES_KEEP` (3000, было 1000) строк на чат, поэтому
`COUNT(*)` перестаёт расти и любая проверка `% N == 0` от него залипает навсегда.
Именно так однажды перестала обновляться групповая память (инцидент 2026-07-26,
`docs/claude/incidents.md`). Для каденса использовать `should_extract_chat_memory()`,
а не счётчик. Сама `count_chat_messages` больше нигде не вызывается — оставлена как
справочная, не удалять и не возвращать в каденс.

## `should_extract_chat_memory`: дельту брать по `id` чата, не `MAX(id)` глобально
`group_messages.id` — глобальный AUTOINCREMENT на все чаты, и болтовня в соседней
группе продвигала бы счётчик тихому чату (извлечение = вызов Haiku на 50 реплик —
запускалось бы почти на каждом сообщении). Считаются строки **этого** чата новее
`last_extract_id` (таблица `chat_extract_state`).

## `db.get_group_history()` vs `get_group_transcript()` — не путать
`get_group_history()` (строки «Имя: текст») оставлена специально — её используют
`daily_chat_review` и `cmd_review` (`docs/claude/daily-review.md`). `get_group_transcript()`
кормит `build_group_messages()` для основного диалога (`docs/claude/group-chat.md`).
Разные форматы для разных потребителей — не сливать в одну функцию и не удалять первую.
Исключение: дневной обзор и `/review` с v1.10.0 берут `get_group_messages_range(chat_id, since_ts, until_ts)` — dict'ы
`{id, ts, sender, text, is_bot}` по возрастанию времени, БЕЗ LIMIT по числу (размер ограничивает вызывающий:
`build_review_log` режет реплики, ветки A/B держат общий лимит; `docs/claude/daily-review.md`). `get_group_history`
остаётся для остальных потребителей.
`get_group_transcript()` отдаёт `user_id` каждой строки (может быть None; читает его только групповое извлечение памяти — метки участников, `docs/claude/memory.md`; `build_group_messages`, обзор и скан ключ не используют). `get_user_id_by_name_in_chat` удалена (v2.7.2) — факты и профили группы только по `user_id`, не по нику. `get_group_transcript()` отдаёт и `id` строки, а `get_conversation_rows()` (личка, порядок по `id`) — строки с `id`:
по ним якорь окна истории шагами (`pick_history_window`, `docs/claude/prompt-cache.md`). `get_conversation()` (без id)
остался для счётчика сообщений.

## Паттерн: `UPDATE`-функция обязана возвращать `bool` (нашлась ли строка)
`db.set_chat_status()` раньше делала голый `UPDATE allowed_chats SET status=... WHERE
chat_id=?` без проверки `rowcount` — вызывающий код (тогда `cmd_approve_chat`, удалён в ТЗ v0.10) не мог отличить
«обновили» от «строки не было вообще», и рапортовал успех, когда `UPDATE` молча не менял
ноль строк. Починено: `set_chat_status` теперь возвращает `bool` (`rowcount > 0`), вызывающий
код обязан его проверить. Живой случай — инцидент 2026-09-16/17 в `docs/claude/incidents.md`.
Тот же `rowcount`-паттерн у `set_chat_review_enabled` (`docs/claude/daily-review.md`).
Пиши новые `UPDATE`-функции по этому же контракту, если вызывающий код должен знать,
сработало ли обновление, — не полагайся на «ноль строк = ошибка будет видна и так».

## `allowed_chats.chat_id > 0` — личные чаты, ошибочно попавшие в таблицу
Telegram ID групп/супергрупп/каналов отрицательные, личных чатов — положительные (это
сам `telegram_id` пользователя). `allowed_chats` по смыслу — только группы; до фикса
2026-09-19 `handle_new_chat` не проверял `chat.type` и писал туда личку тоже (см.
инцидент 2026-09-19 в `docs/claude/incidents.md`) — `my_chat_member` Telegram шлёт и на
`/start`/разблокировку бота в личке, не только на добавление в группу. Функционального
влияния такие строки не оказывают, пока остаются `status='pending'` (`is_group_verified`
читает только `status='approved'`, личный гейтинг `allowed_chats` вообще не трогает) — но если
такую строку по ошибке проверить (`/verify`), в неё начнёт слать `daily_chat_review`
(`get_review_chats` берёт только `chat_id < 0`, так что и тут защищено). Посмотреть, сколько таких строк накопилось (read-only):
```sql
SELECT chat_id, name, status, created_at FROM allowed_chats WHERE chat_id > 0;
```
Удалять или нет — решает Алексей, автоматической чистки/миграции нет и не планируется:
```sql
DELETE FROM allowed_chats WHERE chat_id > 0;
```

## Паттерн потолка на чтение: `ROW_NUMBER() OVER (PARTITION BY ...)`
`get_memory`, `get_memory_for_private`, `get_all_chat_memory` (`docs/claude/memory.md`)
все используют один и тот же паттерн для потолка «N самых свежих строк на группу»:
`ROW_NUMBER() OVER (PARTITION BY <ключ группировки>, tier ORDER BY created_at DESC)`,
затем `WHERE rn <= N`. Копируй этот паттерн для новых источников данных с похожим
требованием «топ-N на партицию», а не изобретай новый способ пагинации.

## Общий инвариант (не только про db.py)
Любой источник данных из db.py, попадающий в system-prompt или в `messages`, ОБЯЗАН
иметь лимит по РАЗМЕРУ на чтении, а не только по количеству элементов — таблицы растут,
и без лимита на чтении промпт рано или поздно перестаёт помещаться в окно модели.
Добавляешь новую читающую функцию для system-prompt/messages — сразу с лимитом.

## Транзакции с балансом: `BEGIN IMMEDIATE` и округление
`db.record_usage` и `db.settle_negative_balance` читают баланс и пишут writeoff в ОДНОЙ
транзакции с `BEGIN IMMEDIATE` — иначе два параллельных вызова оба увидели бы «баланс ещё
плюс» и оба ушли бы в минус. `get_balance` округляет до 8 знаков, а тариф paid — это баланс >
`PAID_MIN_BALANCE` (0.0001), а не «> 0»: пыль от float-сложений не должна оставлять чат в
платном режиме. Новые функции, меняющие баланс, — тем же паттерном. Однократные миграции данных
— только через `_run_once` (маркер в `schema_migrations`), не голыми `UPDATE` в списке `ALTER`.

## Платные интервалы по журналам (только чтение)
`subscription_events` / `paid_seconds_from_events` / `billed_outside_paid` / `paid_seconds` восстанавливают, сколько времени чат был в paid, из
`chat_credits` (все `kind`) и `usage_log billed=1` — те же слагаемые, что `_BALANCE_SQL`. Схему не трогают; чистая часть не ходит в БД (её берёт
`scripts/check_subscription_estimate.py` без импорта bot.py). Изменишь формулу баланса — поправь и их. `docs/claude/billing.md` → «Оценка цены подписки».
