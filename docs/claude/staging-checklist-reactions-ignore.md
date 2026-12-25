# Чек-лист стенда: реже реакции, `/reactions`, `/ignore` (v3.16.0, кандидат)

ТЗ — `docs/claude/tz-reactions-ignore.md`, описание — `docs/claude/group-chat.md` → «Реакции» и «Ручной игнор». Схема БД расширена обратно совместимо
(колонка `allowed_chats.reactions_enabled`, таблица `chat_blocked_users`). Не прогонялся. В отчёт и репозиторий — только `a`/`b`.

**Кто есть кто.** `TESTER_GROUP` — платная; `a` — админ группы, `b` — участник, не админ бота. Бот в группе — админ.

## Шаги
| # | Действие | Ожидание |
|---|---|---|
| 1 | Выкатка ветки, `docker compose -f docker-compose.test.yml up -d --force-recreate claudushka-test` | нет `Traceback`; `PRAGMA table_info(allowed_chats)` — есть `reactions_enabled` (у всех 1); таблица `chat_blocked_users` создана |
| 2 | `tester run reactions-ignore` | все `expect` прошли: права `/reactions` и `/ignore`, игнорируемый `b` не получает ответа на реплай, `/search`, `/imagine`, `/say`; после `/unignore` отвечает |
| 3 | После шага 2: `SELECT content FROM group_messages ORDER BY id DESC LIMIT 20` | реплики `b` во время игнора записаны |
| 4 | `/settings` → «Активность» (`a`) | кнопки «Реакции: Вкл / Выкл», переключаются; `b` — отказ всплывающим уведомлением |
| 5 | Мини-приложение, экран группы | переключатель «Реакции» виден и работает |
| 6 | `/reactions off`, затем `tester run reactions-auto` | в `usage_log` нет новых `reaction_check` по группе; 👀 на поиске `a` всё равно ставится |
| 7 | `/reactions on`, снова `reactions-auto` | между двумя строками бота в `message_reactions` не меньше 20 мин; в сутки не больше 10 |
| 8 | Альбом из 2–3 фото от игнорируемого `b` с реплаем на бота | ответа нет, строки «[Фото…]» в транскрипте есть |
| 9 | `/ignore` реплаем на анонимного админа и в теме форума без реплая (вручную) | отказ «не человек»; в теме — список, а не игнор автора темы |
