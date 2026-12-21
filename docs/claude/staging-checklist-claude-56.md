# Чек-лист стенда: Claude Opus 5.6 и Sonnet 5.6 (v3.13.0, ветка `claude/project-thread-dyd16h`)

Прогон — только тестовый бот и тестовые группы, `CLAUDE_API_KEY` и `GEMINI_API_KEY` в `.env.test`, `docker compose -f docker-compose.test.yml up -d --force-recreate claudushka-test`.
Локально `python -m pytest scripts -q` (5 падений были до правки: `test_edits_forwards`, `test_help_and_retry_cap::test_real_help_fits_telegram_for_admin_and_user`,
`test_private_memory_cadence`, `test_reactions`, `test_stand_tester::test_bundled_scenarios_parse`).

| # | Действие | Ожидание | Результат |
|---|---|---|---|
| 1 | `tester run claude-56` (платная группа, тестер `a` — админ) | `/opus` и `/sonnet` проходят пробу, ответы приходят, `/fable` — заглушка, в конце снова Argon | не прогонялось |
| 2 | `usage_log` после шага 1 | строки `claude-opus-5-6` и `claude-sonnet-5-6`, `cost_usd` = лист × 1.1; на втором ответе той же модели `cache_read > 0` | не прогонялось |
| 3 | Лог контейнера | без `HTTP 400` на `thinking`/`output_config`, без Traceback | не прогонялось |
| 4 | Фото с вопросом и небольшой файл на `/opus` | ответ по картинке и по файлу | не прогонялось |
| 5 | `/search` и обычный вопрос с поиском на `/sonnet` | ответ с источниками | не прогонялось |
| 6 | Творческая просьба с жёсткими ограничениями на `/opus` (ода с рифмой) | полный ответ; если лимит съеден — в логе `повтор с effort=low` | не прогонялось |
| 7 | Free-чат: `/opus`, `/sonnet` | «доступно в платном режиме», `chat_models` не меняется | не прогонялось |
| 8 | `/settings` → «Модель» | в списке Sonnet 5.6 и Opus 5.6 с ценами, выбор работает | не прогонялось |
| 9 | Фолбэк `opus → argon_g → haiku`, `sonnet → neon_g → haiku`, отказ `refusal` (юнит-тесты `test_claude_56.py`) | зелёные | не прогонялось на стенде |

Сверка:
```sql
SELECT label, model, input, output, cache_read, round(cost_usd,4) FROM usage_log WHERE model LIKE 'claude-%-5-6' ORDER BY ts DESC LIMIT 10;
SELECT model, count(*) FROM chat_models GROUP BY model;
```
Откат: `git revert` коммита; чаты с `claude-opus-5-6`/`claude-sonnet-5-6` в `chat_models` поедут на дефолт платного (Argon), записи не теряются.
