# Чек-лист стенда: Claude Opus 5.6 и Sonnet 5.6 (v3.13.0, ветка `claude/project-thread-dyd16h`)

Прогон — только тестовый бот и тестовые группы, `CLAUDE_API_KEY` и `GEMINI_API_KEY` в `.env.test`, `docker compose -f docker-compose.test.yml up -d --force-recreate claudushka-test`.
Локально `python -m pytest scripts -q` (5 падений были до правки: `test_edits_forwards`, `test_help_and_retry_cap::test_real_help_fits_telegram_for_admin_and_user`,
`test_private_memory_cadence`, `test_reactions`, `test_stand_tester::test_bundled_scenarios_parse`).

| # | Действие | Ожидание | Результат |
|---|---|---|---|
| 1 | `tester run claude-56` (платная группа, тестер `a` — админ) | `/opus` и `/sonnet` проходят пробу, ответы приходят, `/fable` — заглушка, в конце снова Argon | ✓ 16/16 (2026-12-21) |
| 2 | `usage_log` после шага 1 | строки `claude-opus-5-6` и `claude-sonnet-5-6`, `cost_usd` = лист × 1.1; на втором ответе той же модели `cache_read > 0` | ✓ Opus: первый ответ $0.064 (запись кэша 11k), второй $0.006 (чтение); Sonnet $0.032 → $0.002 |
| 3 | Лог контейнера | без `HTTP 400` на `thinking`/`output_config`, без Traceback | ✓ ни одного 4xx, Traceback и FALLBACK |
| 4 | Фото с вопросом и небольшой файл на `/opus` | ответ по картинке и по файлу | ✓ фото (4 круга, 5 квадратов); файл не прогонялся |
| 5 | `/search` и обычный вопрос с поиском на `/sonnet` | ответ с источниками | ✓ обычный вопрос на `/sonnet`, источники есть; `/search` не прогонялся |
| 6 | Творческая просьба с жёсткими ограничениями на `/opus` (ода с рифмой) | полный ответ; если лимит съеден — в логе `повтор с effort=low` | ✓ ода за 28 с, рассуждений 1389 токенов, повтор не понадобился |
| 7 | Free-чат: `/opus`, `/sonnet` | «доступно в платном режиме», `chat_models` не меняется | не прогонялось вживую (юнит-тест) |
| 8 | `/settings` → «Модель» | в списке Sonnet 5.6 и Opus 5.6 с ценами, выбор работает | ✓ `claude-56-media.txt`: Sonnet отмечен, цены видны, переключение на Argon |
| 9 | Фолбэк `opus → argon_g → haiku`, `sonnet → neon_g → haiku`, отказ `refusal` (юнит-тесты `test_claude_56.py`) | зелёные | юнит-тесты зелёные, вживую не прогонялось |

Шаги 4–6 и 8 — `tester run claude-56-media` (там же рисование маркером `[[DRAW]]` на Sonnet — ✓).

Замер 2026-12-21 (контейнер стенда, настоящий system-prompt группы ≈ 6,2k токенов, `max_tokens` 12096, по одному вызову на ячейку — ориентир, не статистика):

| Запрос | Sonnet low / medium | Opus low / medium |
|---|---|---|
| Приветствие | 1.7 / 1.9 с | 1.3 / 1.3 с |
| Факт в 3–4 предложениях | 3.5 / 3.5 с | 2.6 / 2.7 с |
| Задача на счёт, только число | 0.9 / 1.0 с (верно) | 0.6 / 0.7 с (верно) |
| Ода, 5 четверостиший (рассуждений) | 11.6 с (1059) / 14.1 с (1576) | 26.5 с (2017) / 23.9 с (1863) |

Разницы между `low` и `medium` по времени почти нет — оставлен `medium` (рекомендация Anthropic). Запаса 8000 хватает: максимум рассуждений 2017.

Сверка:
```sql
SELECT label, model, input, output, cache_read, round(cost_usd,4) FROM usage_log WHERE model LIKE 'claude-%-5-6' ORDER BY ts DESC LIMIT 10;
SELECT model, count(*) FROM chat_models GROUP BY model;
```
Откат: `git revert` коммита; чаты с `claude-opus-5-6`/`claude-sonnet-5-6` в `chat_models` поедут на дефолт платного (Argon), записи не теряются.
