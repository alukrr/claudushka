# Чек-лист стенда: недельный обзор (v3.7.0, issue #16)

ТЗ — `docs/claude/tz-weekly-review.md`, описание — `docs/claude/daily-review.md` → «Недельный обзор». Схема БД расширена (таблица `review_digests`, колонка `allowed_chats.weekly_review_enabled`,
миграция `weekly_review_flag`) → стенд обязателен. Прогон — тестерами (`docs/claude/staging.md` → «Тестер стенда»). В отчёт и репозиторий — только `a`/`b`, без ников, названий групп и `user_id`.
Выкатка на прод — `docker restart claudushka`/`/update` достаточно (новых файлов и volume нет); префикс кэша system меняется один раз (фраза в `_core_rules`).

## Подготовка
1. `~/claudushka-test`: `git fetch && git checkout --detach origin/<ветка>`, `docker compose -f docker-compose.test.yml up -d --force-recreate claudushka-test`. В логе «Application started», нет `Traceback`.
2. Локально до стенда: `python -m pytest scripts/test_weekly_review.py scripts/test_review_access.py scripts/test_review_topics.py scripts/test_settings_registry.py scripts/test_group_nicks.py scripts/test_leaked_service_note.py -q` — зелёные.
3. **Миграция на копии прод-БД** (не на пустой): положить копию в `data-test/`, стартовать. В логе `Migration applied: weekly_review_flag` и строка «скопирован с daily_review_enabled: N».
   Проверка: `SELECT COUNT(*) FROM allowed_chats WHERE weekly_review_enabled != daily_review_enabled;` → 0; `SELECT name FROM sqlite_master WHERE name='review_digests';` — есть. Повторный рестарт — миграция не повторяется (ручной `/weekly_off` живёт).
4. Баланс тестовой группы > 0 (платный режим): `SELECT chat_id, balance_usd FROM chat_credits`. Пополнение — Алексей: `/topup <id> 5 стенд force`.
5. В группе наберётся хотя бы 8 сообщений людей за окно (`tester run`-сценарий «наполнить окно» из `review-access`).

## Шаги
| # | Действие | Ожидание |
|---|---|---|
| 1 | `a: /weekly_off`, затем `/weekly_on`; `b: /weekly_off` | `a`: «Недельный обзор чата ВЫКЛЮЧЕН / ВКЛЮЧЁН»; `b` (не админ) — «Включать/выключать недельный обзор может только админ этого чата.»; в `/settings` → «Обзор» есть строка «Недельный обзор», кнопки Вкл/Выкл работают; в БД флаг меняется, `daily_review_enabled` не меняется |
| 2 | Ночной прогон джоба вручную в контейнере стенда: `docker compose -f docker-compose.test.yml exec claudushka-test python -c "import asyncio,bot; …"` по образцу других чек-листов (`docs/claude/staging.md`) или дождаться 21:00 Berlin; будний день, дневной вкл | Приходит ОБЫЧНЫЙ дневной обзор (футер `/review_off`); в БД строка `review_digests` на сегодня, `source='nightly'`, `topics` — JSON тем, `stats.people` без ников-тёзок «#»; в логе `daily_review_chunk` без повторного прохода Haiku в ветке B |
| 3 | Дневной выкл (`/review_off`), недельный вкл, будний день, тот же прогон | Обзор не приходит; выжимка в БД пишется (по желанию — `SELECT day, human_msgs, source FROM review_digests WHERE chat_id=<id>`) |
| 4 | `usage_log` по меткам: `SELECT label, COUNT(*), ROUND(SUM(cost_usd),4) FROM usage_log WHERE chat_id=<id> AND ts > <старт прогона> GROUP BY label` | Есть `daily_review_chunk` (на выжимку), дальше по шагам — `weekly_backfill`, `weekly_review`, `/review week chat=…`; цены — по листу Haiku/Argon +10%; сверить с прикидкой ТЗ (Haiku-выжимка — копейки, недельный ≈ $0.1–0.15) |
| 5 | **Добор:** выжимок за прошлые дни нет, сырая история есть. `a: /review week` | Обзор приходит (если хотя бы 2 дня с темами); в БД появились строки `source='backfill'` на дни окна, покрытые историей; дни, не покрытые (сырая история короче недели при `count ≥ 3000`) — в логе «пропущен, сырая история не покрывает окно»; в шапке модельного входа «Нет данных» — проверка по тексту обзора: числа только из шапки |
| 6 | `a: /review week` сразу ещё раз | Отказ «Недельный обзор уже был ДД.ММ ЧЧ:ММ, следующий — после ДД.ММ ЧЧ:ММ.» (+24 ч); `a: /review` (дневной) сразу после недельного — «Обзор уже был в HH:MM, следующий — после HH:MM.» (+60 мин, кулдаун по обоим префиксам) |
| 7 | Админ бота: `/review week` подряд два раза | Оба раза без кулдауна (Алексей руками) |
| 8 | Мало данных: тестовая группа, где меньше 2 дней с темами, `/review week` | «Маловато данных за неделю.» |
| 9 | **Воскресный путь, вставка 7 выжимок SQL-ом** (на копии БД): `INSERT INTO review_digests (chat_id, day, since_ts, until_ts, human_msgs, topics, stats, source, created_at) VALUES (…)` на 6 прошлых дней + сегодня (воскресенье по Берлину; либо на стенде сдвинуть системную дату/запустить джоб с подменой `_berlin_now`), недельный вкл, дневной вкл | Приходит ТОЛЬКО недельный обзор (футер `/weekly_off`), дневной этого вечера нет; в логе «Weekly review sent for … (вместо дневного)»; в `group_messages` строка `(обзор недели по N сообщениям за 7 дней (ДД.ММ–ДД.ММ); …)` + «Темы обзора: …»; вывод — фельетон 2500–3500 знаков, без markdown, цифры из шапки |
| 10 | Тот же воскресный путь, но недельный не должен выйти (в БД только 1 день с темами) | Приходит обычный дневной |
| 11 | Утечка/пометки: после недельного обзора написать боту в группе «что это за обзор недели?» | Бот не «признаётся», что выдумал обзор, и не копирует пометку «(обзор недели по …» в ответ; в следующем дневном обзоре недельный обзор в лог не попадает |
| 12 | Free-группа с `weekly_review_enabled=1` | Ни выжимок (`review_digests` для этого `chat_id` пусто), ни обзора, ни вызовов модели в `usage_log` по меткам обзора |
| 13 | Чистка: `INSERT` выжимки на дату 40 дней назад → `memory_purge_job` (04:30 Berlin или рестарт) | В логе «memory_purge: удалено дневных выжимок старше 35 дн.: 1» |

## Не проверено автотестами (смотреть глазами на стенде)
- Качество текста недельного обзора на реальных выжимках (формат «сквозные сюжеты / герой / курьёз / цифры»), живая модель Argon.
- Мини-приложение: настройка «Недельный обзор» должна появиться в экране настроек группы сама (`chat_view` строит по реестру) — открыть и переключить.
- Реальный запуск `run_daily` в воскресенье 21:00 (в тестах джоб вызывается напрямую с подменой `_berlin_now`).
