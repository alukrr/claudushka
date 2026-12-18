# Чек-лист стенда: `/stats` — счётчики активности (ТЗ `docs/claude/tz-activity-stats.md`, issue #18, v3.7.0)

Новая таблица и новый хендлер — стенд обязателен (`docs/claude/staging.md`). Прогон — только с согласия Алексея в моменте; в отчёт — `a`/`b`, без текстов сообщений.
Локально: `TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_activity_stats.py -q`. Сценарий тестера: `tester run stats` (`scripts/stand_scenarios/stats.txt`; шаги 3–6 частично).
Подготовка: стенд на копии прод-БД, `git checkout --detach origin/<ветка>`, `docker compose -f docker-compose.test.yml up -d --force-recreate claudushka`. Тестер `a` — админ группы, `b` — обычный участник, группа платная.

| # | Действие | Ожидание |
|---|---|---|
| 1 | Старт стенда на копии прод-БД | в логе одна строка `activity_seed: строк …, чатов …, ячеек …` и `Migration applied: activity_seed` |
| 2 | Рестарт стенда | посев не повторился (строки `activity_seed:` нет), `SELECT COUNT(*) FROM schema_migrations WHERE name='activity_seed'` = 1, суммы не удвоились |
| 3 | `a` и `b` пишут текст «раз два три», фото с подписью, пересланное, голосовое | в таблице: текст — слова, фото — `media`+1 и слова подписи, пересланное — `msgs`+1 без слов, голосовое — `media`+1 без слов |
| 4 | `b`: `/stats` | ответ с топом, «По дням», ни одного `$` и слова «Траты» |
| 5 | `a` (админ чата): `/stats` | в группе — тот же ответ без `$`; в личку `a` — версия «… — с тратами бота:» с `· $X` и строкой «Траты бота за период…» (фон — отдельно). Если `a` не открывал личку — в группе «Траты по людям шлю в личку — открой диалог…» |
| 6 | `a`: `/stats 30`, `/stats abc`, `/stats 7` | «По неделям KW…»; «Формат: /stats или /stats 30» дважды |
| 7 | `b` в личке: `/stats` | «/stats работает в групповых чатах.» |
| 8 | `a` (админ бота) в личке: `/stats <chat_id>`, `/stats <chat_id> 30`, `/stats` без chat_id | отчёт группы с деньгами; без chat_id — «Формат: /stats <chat_id> [30]» |
| 9 | Бесплатная группа: `/stats` от админа бота и от админа чата | в группе — без денег у обоих; в личку админу бота — «(+ $… бесплатно)»; админу чата — без денег совсем |
| 10 | Тёзки (два человека с одним ником) | подписи «Ник#NNNN» в топе |
| 11 | Длинный чат (> 15 человек) | «Ещё N человек — M сообщ.» |

Сверка:
```sql
SELECT chat_id, COUNT(*), MIN(day) FROM chat_activity_daily GROUP BY 1;
SELECT * FROM chat_activity_daily WHERE chat_id = <TESTER_GROUP> ORDER BY day DESC, msgs DESC LIMIT 20;
SELECT user_id, ROUND(SUM(cost_usd), 4) FROM usage_log WHERE chat_id = <TESTER_GROUP> AND billed = 1 GROUP BY user_id;
SELECT COUNT(*) FROM schema_migrations WHERE name = 'activity_seed';
```
Прогон 2026-12-18 на копии прод-БД (коммит 333c057): 11/11 прошли. Посев: 22 127 строк, 21 чат, 1 960 ячеек; рестарт посев не повторил.
Не проверено: ветка «личка не открыта» (у обоих тестеров личка с ботом открыта). Шаг 11 — на синтетике (18 фиктивных строк в копии БД).
Замечание: пересланное СВОЁ сообщение считается со словами — `forward_label` для своих сообщений пометку не ставит (`_fp` пуст), так задумано.
