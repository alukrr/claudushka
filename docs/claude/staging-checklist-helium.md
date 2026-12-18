# Чек-лист стенда: Gemini Helium вместо Flash 3.8 (v3.10.0, ветка `claude/project-thread-8c7g8l`)

Прогон — только тестовый бот и тестовые группы, платный тариф стенда, `GEMINI_API_KEY` в `.env.test`. Замер до правки (2026-12-18, dry-run автодедупа на 12 группах
стенда) — `docs/claude/models-and-costs.md` → «Helium». Подготовка: `git fetch origin && git checkout --detach origin/claude/project-thread-8c7g8l`,
`docker compose -f docker-compose.test.yml up -d --force-recreate claudushka`; локально `python -m pytest scripts -q` (4 падения в
`test_edits_forwards`, `test_private_memory_cadence`, `test_reactions`, `test_stand_tester::test_bundled_scenarios_parse` — были до правки).

| # | Действие | Ожидание |
|---|---|---|
| 1 | Лог старта контейнера | `flash_to_helium: chat_models google-direct/gemini-3.8-flash -> google-direct/gemini-helium: N`, без Traceback |
| 2 | `tester run helium` (группа, тестер `a` — админ) | `/models` показывает `/helium` и «Gemini Helium», `/flash` → «Flash убран… Helium», `/helium` без пояснения, ответ на «привет» приходит |
| 3 | Живой вызов с уровнем low: `docker exec claudushka-test python3 -` с `bot.google_native_create(model="google-direct/gemini-helium", …)` | 200; `thinking_tokens` в сотнях, не тысячах (на HIGH — ~350 уже на «привет» из трёх строк) |
| 4 | `docker exec claudushka-test python3 /app/dedup_memory.py --mode llm --limit-groups 3` (без `--apply`) | модель `google-direct/gemini-helium` (дефолт), группы `ok`, `$` в отчёте копейки, в БД ничего не меняется |
| 5 | `/dedup_auto` в личке админа (режим `estimate`) | отчёт без ошибок; расход по `usage_log` label `memory_dedup` — `google-direct/gemini-helium` |
| 6 | Фолбэк: цепочка `helium → lite → haiku` (юнит-тесты `test_fallback_chain.py`, `test_model_fallback.py`) | зелёные |
| 7 | `/cost` на старых строках Flash | подпись «Gemini 3.8 Flash (Google)» и прежняя цена |

Сверка:
```sql
SELECT label, model, input, output, round(cost_usd,4) FROM usage_log WHERE model LIKE '%helium%' ORDER BY ts DESC LIMIT 10;
SELECT model, count(*) FROM chat_models GROUP BY model;   -- Flash у Google не осталось
```
Откат: `git revert` коммита; чаты, переехавшие на Helium миграцией, обратно не вернутся автоматически (в `chat_models` будет id Helium, которого в старом реестре нет — дефолт платного, Argon).
