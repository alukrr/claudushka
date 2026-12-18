# ТЗ: недельный обзор чата (issue #16)

Перед работой прочитай `docs/claude/daily-review.md` (целиком), `docs/claude/settings.md` (реестр и меню `/settings`),
`.claude/rules/db.md`, `docs/claude/billing.md` (тариф, `usage_ctx`), `docs/claude/prompt-cache.md` (лимиты по размеру).
Схема БД расширяется обратно совместимо (новая таблица + новая колонка) → **стенд обязателен**. Версия — minor
(v3.9.0: #18 /stats занял v3.7.0, #15 рисование по фото — v3.8.0).

## Почему и решение
Нужен обзор чата за неделю. `group_messages` режется до `GROUP_MESSAGES_KEEP` = 3000 строк на чат — в активном чате неделя
не помещается. **Решение Алексея 2026-12-18:** новая таблица дневных выжимок. Каждый вечер (джоб 21:00) Haiku сжимает день
в темы (тот же JSON, что ветка B дневного обзора уже строит) + код считает счётчики; недельный обзор собирается из 7 выжимок.
Пробелы (дни до выкатки, дни без выжимки) добираются из сырой истории, если она ещё покрывает день целиком.

Решения по умолчанию (Opus, Алексей может поменять до мержа):
- недельный обзор — **воскресенье, тот же джоб 21:00**; если у чата включены и дневной, и недельный, воскресный недельный
  **заменяет** дневной (меньше шума). Не вышел недельный (мало данных, ошибка) — шлётся обычный дневной, как сегодня;
- только платные группы, не забаненные (как дневной); free — ни выжимок, ни обзора, флаги не трогаем;
- свой флаг `weekly_review_enabled`; существующим чатам миграция копирует значение `daily_review_enabled` (кто выключил
  дневной, не получит недельный молча), новым чатам — 1;
- разовый `/review week` — те же права, что `/review`, кулдаун 24 ч.

## 1. БД (`db.py`, `.claude/rules/db.md`)
### 1.1 Таблица `review_digests`
```sql
CREATE TABLE IF NOT EXISTS review_digests (
    chat_id    INTEGER NOT NULL,
    day        TEXT    NOT NULL,          -- 'YYYY-MM-DD' по Берлину: дата КОНЦА окна (вечер обзора)
    since_ts   INTEGER NOT NULL,
    until_ts   INTEGER NOT NULL,
    human_msgs INTEGER NOT NULL,
    topics     TEXT    NOT NULL,          -- JSON-список тем (формат REVIEW_CHUNK_SYSTEM), '[]' если тем нет
    stats      TEXT    NOT NULL,          -- JSON счётчиков (п. 2.2)
    source     TEXT    NOT NULL,          -- 'nightly' | 'backfill'
    created_at INTEGER NOT NULL,
    PRIMARY KEY (chat_id, day)
);
```
Функции (без бизнес-логики, константы — в bot.py):
- `save_review_digest(chat_id, day, since_ts, until_ts, human_msgs, topics_json, stats_json, source)` — upsert
  (`INSERT … ON CONFLICT(chat_id, day) DO UPDATE`). Ночная запись перезаписывает `backfill`, не наоборот:
  `backfill` поверх существующей строки не пишем (проверка в bot.py или `WHERE source='backfill'` в апсерте — на выбор).
- `get_review_digests(chat_id, day_from, day_to) -> list[dict]` — по возрастанию `day`, `topics`/`stats` уже разобраны.
- `purge_review_digests(keep_days) -> int` — удалить строки с `day` старше `keep_days` от сегодняшнего дня по Берлину
  (дату передаёт bot.py строкой, SQLite `date('now')` — UTC, не использовать).
- `group_messages_coverage(chat_id) -> tuple[int, int | None]` — `(COUNT(*), MIN(timestamp))` по чату (все строки, `hidden`
  не важен — это про обрезку, не про промпт).

### 1.2 Флаг
- `allowed_chats.weekly_review_enabled INTEGER NOT NULL DEFAULT 1`: в `CREATE TABLE` и строкой `ALTER` в списке миграций.
- `_run_once(conn, "weekly_review_flag", …)`: `UPDATE allowed_chats SET weekly_review_enabled = daily_review_enabled`.
- `set_chat_weekly_review_enabled(chat_id, enabled) -> bool` по образцу `set_chat_review_enabled` (rowcount).
- `get_review_chats()` — `… AND (daily_review_enabled = 1 OR weekly_review_enabled = 1)`; решение, что слать, — в bot.py.

## 2. Дневная выжимка (bot.py, рядом с дневным обзором)
### 2.1 Темы
- Вынеси из `prepare_review_input` сбор тем по частям в `async def review_day_topics(chat_id, entries, label) ->
  tuple[list[dict], int, int]` (темы, частей, упало): `split_review_sessions` + `_review_chunk_topics` с семафором
  `REVIEW_CHUNK_PARALLEL`. `_review_chunk_topics` получает параметр `label` (ночью — прежний `daily_review_chunk`, добор —
  `weekly_backfill`). Вызовы — как сейчас: `aux_create`, `DEFAULT_MODEL_ID`, `**aux_params()`, `out_tokens(...)`.
- `prepare_review_input(chat_id, entries, topics=None)`: если `topics` переданы — ветка B берёт их и Haiku заново НЕ зовёт.
  Поведение ветки A/B и тексты не меняются. `cmd_review` вызывает как раньше (без `topics`).

### 2.2 Счётчики (код, не модель)
`review_day_stats(entries) -> dict`: `{"human": N, "bot": M, "people": [{"uid": …, "name": label, "msgs": k}, …]}` — люди
по `uid` (не по нику), имя — последняя подпись этого `uid` в окне, по убыванию `msgs`, не больше `REVIEW_DIGEST_PEOPLE_MAX`
= 15. Чистая функция.

### 2.3 Сборка и запись
`async def build_day_digest(chat_id, since, until, source) -> dict | None` — одна точка для ночи и добора:
`get_group_messages_range` → `build_review_log` → счётчики; если людей `< REVIEW_MIN_HUMAN_MSGS` — темы `[]`, модель не
зовём; иначе `review_day_topics`. Все части упали → темы `[]` (warning), строку всё равно пишем (счётчики честные).
Темы в БД — `_cap_topics(topics, REVIEW_DIGEST_MAX_CHARS)` (= 8000, инвариант «лимит по размеру»). `day` = дата `until`
по `BERLIN_TZ`. Возвращает запись (с темами списком), чтобы ночной джоб отдал темы ветке B дневного обзора.

## 3. Ночной джоб (`daily_chat_review`)
Для каждого чата из `get_review_chats()`, `chat_tier == "paid"`, с явным `usage_ctx` (как сейчас):
1. `since, until = _review_window()`; `digest = build_day_digest(..., source="nightly")` — в своём `try`: сбой выжимки не
   мешает дневному обзору (тогда дневной считает темы сам, как раньше).
2. Если сегодня воскресенье (по Берлину) и `weekly_review_enabled` → недельный обзор (п. 4). Отправлен → дневной этого
   вечера не шлём (лог `Weekly review sent … (вместо дневного)`).
3. Иначе (или недельный не вышел) — дневной, если `daily_review_enabled` и людей ≥ `REVIEW_MIN_HUMAN_MSGS`:
   `prepare_review_input(chat_id, entries, topics=digest_topics_or_None)`. Остальное без изменений.
Существующий порядок защиты (`_delivered`, «не сгенерирован / не доставлен») сохранить и для недельного.

## 4. Недельный обзор
### 4.1 Какие дни
- `_last_digest_day(now)`: дата Берлина последнего ЗАВЕРШЁННОГО окна — сегодня, если `now ≥ сегодня DAILY_REVIEW_HOUR:00`,
  иначе вчера. Ночью в воскресенье после п. 3.1 это воскресенье. Неделя = 7 дней, `end-6 … end`.
- `async def collect_week_digests(chat_id, end_day) -> list[dict]`: строки из БД; для дня без строки — окно
  `(день-1 21:00, день 21:00)` по `BERLIN_TZ` (через дату, как `_review_window`) и добор из сырой истории ТОЛЬКО если она
  покрывает окно целиком: `count < GROUP_MESSAGES_KEEP` (ничего не срезано) или `MIN(timestamp) ≤ since`. Добор —
  `build_day_digest(..., source="backfill")`, пишется в БД. Не покрыта — день пропущен (в логе). Добор идёт под
  `usage_ctx` чата, label `weekly_backfill`.
- Порог: дней с непустыми темами `≥ WEEKLY_MIN_DAYS` (= 2), иначе обзора нет (ночью молча с info-логом, по команде —
  «Маловато данных за неделю.»).

### 4.2 Вход модели (`prepare_week_input`, чистая часть отдельно для теста)
- Шапка от кода: период «ДД.ММ–ДД.ММ», всего сообщений людей, топ-5 участников недели по сумме `msgs` (агрегация по `uid`,
  имя — из самого свежего дня), дни без данных («нет данных: Пн 14.12, …»). Цифры в обзоре — только отсюда.
- Дни по порядку: `=== Пн 14.12 (людей: N) ===` + JSON тем дня через `_cap_topics` с бюджетом
  `WEEKLY_INPUT_MAX_CHARS // дней_с_темами` (`WEEKLY_INPUT_MAX_CHARS` = 40 000). Весь вход ≤ `WEEKLY_INPUT_MAX_CHARS` + шапка
  (шапка ≤ 1500 знаков) — проверить тестом.
- `uid` в текст модели не попадают.

### 4.3 Вызов и текст
- Ночью: `aux_create(label="weekly_review", model=DAILY_REVIEW_MODEL_ID, max_hops=1, max_tokens=out_tokens(..., 2600),
  system=_weekly_review_system(chat_id), …)` — та же модель и цепочка, что у дневного.
  По команде: модель чата через `call_claude` + `dialog_params`, как `/review`.
- `_weekly_review_system`: подача — `persona_review_style(chat_id)` (режим обзора); «обзор недели — фельетон, не пересказ по
  дням»; вступление 1–3 предложения (сюжет недели) → 4–7 блоков: сквозные сюжеты (что тянулось несколько дней), герой
  недели, курьёз/провал недели, «цифры недели» ТОЛЬКО из шапки, без выдуманных чисел → афоризм под эту неделю. Plain text,
  без markdown, ориентир 2500–3500 знаков. Остальные правила формата — как в `_review_system` (вынести общие фразы в
  константу, не копировать).
- `_finish_review`: тёзки «Ник#NNNN» режутся по подписям из `stats.people[].name` всех дней (передать псевдо-записи
  `[{"label": name}]` или параметр — на выбор, без копирования логики).
- Отправка — `split_telegram_text(review, WEEKLY_REVIEW_FOOTER)` ночью («Отключить недельный обзор: /weekly_off (админ
  чата)»), без футера по команде.

### 4.4 Запись в историю и служебные пометки
- `REVIEW_WEEK_LABEL = "обзор недели по"`; `_review_week_note(n)` — «(обзор недели по N сообщениям за 7 дней (ДД.ММ–ДД.ММ);
  большинство из них вне твоего окна истории)». В `group_messages` — пометка + темы, через тот же `_review_history_text`
  (параметризуй пометкой), лимит `REVIEW_HISTORY_MAX_CHARS` тот же.
- `REVIEW_SENT_LABEL` и `_review_sent_note` НЕ менять. Заведи кортеж `REVIEW_NOTE_PREFIXES = ("(" + REVIEW_SENT_LABEL,
  "(" + REVIEW_WEEK_LABEL)` и используй его везде, где сейчас проверяется только дневная пометка:
  `build_review_log` (выкинуть оба), `strip_leaked_service_note` (утечка недельной пометки — так же отбрасывается),
  `_abuse_skip_prefixes`. Найди остальные места `grep -n REVIEW_SENT_LABEL bot.py`.
- `_core_rules`: к фразе про пометку обзора дня добавить недельную (одна статичная фраза, system остаётся статичным).
  Это меняет префикс кэша ОДИН раз при выкатке — нормально, отметить в отчёте.

### 4.5 `/review week`
- `cmd_review`: аргумент `week` (без него — как сейчас). Права и тариф — те же проверки и тексты, что у `/review`.
- Кулдаун: `REVIEW_WEEK_CMD_COOLDOWN_MIN` = 1440, по `db.get_last_review_ts(chat_id, "(" + REVIEW_WEEK_LABEL)`. Админ бота —
  без кулдауна. Кулдаун дневного `/review` считать по ОБОИМ префиксам (максимум двух вызовов): недельный в 21:00 → дневной
  `/review` до 22:00 — отказ, как после дневного.
- Неделя по команде — 7 завершённых дней до `_last_digest_day(now)`; сегодняшний незавершённый день не входит (сказать в
  `USER_HELP`/доках, не в ответе).
- Флаг `weekly_review_enabled` команде не нужен (как `/review` не смотрит `daily_review_enabled`).

## 5. Настройка
- Реестр: `"weekly_review": ChatSetting(key="weekly_review", label="Недельный обзор", scope="group", kind="bool",
  who="chat_admin", free_policy="allow", get=…, apply=…, cmd="/weekly_on, /weekly_off", help="По воскресеньям в 21:00
  бот присылает обзор недели (вместо дневного в этот вечер).", texts=…)` — по образцу `review_enabled`.
- Команды `/weekly_on`, `/weekly_off` — через `_check_change` + `apply_setting`, как `_set_chat_review_enabled`
  (обобщи хелпер ключом настройки, не копируй).
- Меню: раздел «Обзор» — `("review_enabled", "weekly_review", "review_persona")`, `MENU_KEY_CODES["weekly_review"] = "wr"`.
- `scripts/settings_golden.json`: эталон меняется осознанно (новая настройка) — добавить запись, остальное байт в байт.
  Мини-приложение: проверь, показывает ли оно настройки реестра само; если нет — не трогать, отметить в отчёте.

## 6. Чистка
`memory_purge_job` — четвёртым `try`: `purge_review_digests(REVIEW_DIGEST_KEEP_DAYS)` (= 35, хватит и на месячный обзор
потом), одна строка в лог.

## 7. Деньги и контекст (в отчёт)
Все вызовы — через `aux_create`/`call_claude` с `label=` (`daily_review_chunk`, `weekly_backfill`, `weekly_review`,
`/review week chat=…`), чат — из `usage_ctx`. Новое постоянное: Haiku-выжимка каждый вечер и в дни ветки A (раньше там
Haiku не звали) — по прикидке копейки (Haiku $0.10/$0.50 за 1M по листу в `MODELS`, день 60k знаков ≈ 20–25k токенов);
недельный — вход ≤ ~41,5k знаков (≈ 14–17k токенов Argon), прикидка ≈ $0.1–0.15 на чат в неделю. Числа сверить на стенде
по `usage_log`. Диалоговый промпт не растёт (в историю — пометка + темы ≤ 800 знаков, как у дневного).

## 8. Тесты (без сети) — `scripts/test_weekly_review.py`
- БД: апсерт и приоритет `nightly` над `backfill`; `get_review_digests` по диапазону; `purge_review_digests`; миграция флага
  (чат с выключенным дневным → недельный 0; новый чат → 1); `group_messages_coverage`.
- `_last_digest_day`: до и после 21:00, ночь перехода CET/CEST.
- `review_day_stats`: агрегация по `uid` при смене ника, топ-15, боты отдельно.
- Добор: покрыто/не покрыто (count < KEEP; MIN ≤ since; MIN > since → пропуск).
- `prepare_week_input`: размер ≤ лимита при 7 жирных днях; дни без данных в шапке; нет `uid` в тексте.
- Пометки: `build_review_log` выкидывает недельную; утечка недельной пометки в ответ режется; `_abuse_skip_prefixes`.
- Ночной джоб на заглушках: воскресенье + оба флага → только недельный; недельный не вышел → дневной; дневной выкл,
  недельный вкл, будний день → только выжимка; free → ничего (и Haiku не зовётся); ветка B берёт темы выжимки без второго
  прохода Haiku.
- `/review week`: кулдаун 24 ч, админ бота без кулдауна; дневной `/review` в кулдауне после недельного.
- Прогнать и старые: `test_review_access.py`, `test_settings_registry.py`, тесты дневного обзора/тёзок (`test_group_nicks.py`),
  `test_leaked_service_note.py`.

## 9. Документация (Definition of Done)
- `docs/claude/daily-review.md` — новый раздел «Недельный обзор (v3.9.0)» вверху: таблица, ночной порядок, добор, вход,
  пометка, команда, флаг, константы.
- `.claude/rules/db.md` — таблица `review_digests`, колонка, миграция `weekly_review_flag`.
- `docs/claude/settings.md` — новая настройка и строка меню.
- `CLAUDE.md` — строка индекса «Дневной обзор»: `review_digests`, `build_day_digest`, `collect_week_digests`,
  `/review week`, `/weekly_on|off`, ТЗ и чек-лист; версия — ставит Opus при мерже.
- `USER_HELP`/`ADMIN_HELP`, `README.md` — `/weekly_on`, `/weekly_off`, `/review week`.
- `docs/claude/open-tasks.md` — пункт «недельный обзор → #16» отметить сделанным.
- Чек-лист стенда `docs/claude/staging-checklist-weekly-review.md`: миграция на копии прод-БД (флаги совпали с дневными),
  `/review week` на стенд-чате с добором из сырой истории, ночной прогон джоба вручную (как его дёрнуть — по образцу других
  чек-листов), запись выжимки, `usage_log` по меткам, вставка 7 искусственных выжимок SQL-ом и воскресный путь, кулдауны.

## Не делать
- Не менять окно, ветки и тексты дневного обзора, `REVIEW_SENT_LABEL`, `GROUP_MESSAGES_KEEP`.
- Не класть выжимки в system/диалоговые промпты — только во вход недельного обзора.
- Не добавлять время обзора per-chat (#17) и счётчики активности (#18) — отдельные задачи.
