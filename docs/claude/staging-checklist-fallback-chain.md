# Чек-лист стенда: `feat/fallback-chain` (v2.21.0)

ТЗ — `docs/claude/tz-fallback-chain.md` (issue #5), описание — `docs/claude/model-fallback.md`. Стенд — `docs/claude/staging.md` (worktree `~/claudushka-test`,
тестовый бот; пул и ключ Google — реальные деньги, но на этих шагах это копейки). Меняется поведение ВСЕХ вызовов модели, поэтому стенд обязателен.
Стенд прогоняют Алексей и сестра; агент на сервер не ходит. Имена людей из чатов в отчёты не писать (репозиторий публичный).

## Подготовка
1. `git fetch && git checkout origin/feat/fallback-chain` в `~/claudushka-test`, `docker compose -f docker-compose.test.yml up -d --force-recreate claudushka-test`.
   В логе `claudushka-test`: «Application started», нет `Traceback`, нет warning про цены/каталог для `gpt-6.1-sol` и `gpt-6.1-terra`.
2. Локально до стенда: `TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_fallback_chain.py scripts/test_model_fallback.py -q` — зелёные.
3. Скрипт стенда: `docker cp scripts/stand_fallback_chain.py claudushka-test:/tmp/` (он работает в ОТДЕЛЬНОМ процессе контейнера и не трогает работающего бота;
   цепочку и ключ Google подменяет только у себя).

## Шаги
| # | Действие | Ожидание |
|---|---|---|
| 1 | `docker exec claudushka-test python3 /tmp/stand_fallback_chain.py real` | Ответ от `gemini-3.8-flash` (или `google-direct/…`, если пул-Gemini выключен); время — для сравнения; в `usage_log` метка без `_fallback` |
| 2 | `… stand_fallback_chain.py two-hops` | Цепочка `['google-direct/gemini-3.8-flash', 'gpt-6.1-terra']`; в логе два `FALLBACK`: `gemini-9-nonexistent → google-direct/…` (причина `pool_model_off`, 404) и `google-direct/… → gpt-6.1-terra` (причина `google_key`, HTTP 400 «API key not valid»); ответ `model='gpt-6.1-terra'`; в `usage_log` метка `*_fallback`, модель Terra, цена Terra. **Записать время ответа** (ожидание: десятки секунд не должны накапливаться — по одной повторной попытке на звено) |
| 3 | Тексты алертов в выводе скрипта («некому уведомить админа… ⚠️ …») | Первый: «Модель … не отвечает — пул выключил модель (HTTP 404)…»; второй — отдельной строкой: «⚠️ gemini-9-nonexistent и google-direct/… не отвечают (Google: ключ или биллинг (HTTP 400)), отвечаю через gpt-6.1-terra …» |
| 4 | `… stand_fallback_chain.py google-key` | `/flash_g` с неверным ключом: переход на Flash пула (причина `google_key`); если пул-Gemini выключен — ещё переход на Terra. Ответ получен в обоих случаях |
| 5 | `.env.test`: `GEMINI_API_KEY=bad`, `docker compose … up -d --force-recreate claudushka-test`; в тестовой группе `/flash_g`, обычное сообщение боту | Бот ответил (через Flash пула/Terra); админам тестового бота пришёл алерт с причиной «Google: ключ или биллинг (HTTP 400)»; в `usage_log` метка `dialog_fallback`; повтор сообщения в течение 5 минут — без нового алерта и без обращения к Google (липкое окно) |
| 6 | В том же состоянии (ключ Google плохой) чат на `/argon` (платный), обычное сообщение | Пул-Argon жив → ответ от него, фолбэка нет, Google не трогается (плохой ключ не мешает, пока пул отвечает) |
| 7 | Вернуть настоящий `GEMINI_API_KEY`, `--force-recreate`; `/flash`, `/argon`, `/luna` в чате | Ответы от своих моделей, `*_fallback` в `usage_log` не появляются |
| 8 | Дневной обзор: `/review` на чате с моделью чата (ручной `/review` идёт на модель чата) и (по возможности) автообзор 21:00 | Обзор приходит; в логе при сбое Argon — переход только на Argon пула, GPT-звена нет (`max_hops=1`; живой отказ имитировать не нужно — проверено тестом `test_max_hops_one_keeps_gpt_out`) |
| 9 | `/cost` | Строки `*_fallback` с моделью Terra/Sol и их ценой |
| 10 | Пустой `GEMINI_API_KEY` в `.env.test`, чат на `/flash`, пул отвечает | Без изменений: ответ от Flash пула; нативные звенья из цепочки выброшены (`fallback_chain("gemini-3.8-flash") == ["gpt-6.1-terra"]`, проверено тестом) |

## Что записать в отчёт стенда
- Время ответа при двух переходах (шаг 2) и при одном (шаг 4).
- Текст и статус, которые Google вернул на неверный ключ (должно совпасть с `model-fallback.md`: 400 «API key not valid»).
- **Не проверено без нулевого баланса:** что Google отдаёт на пустой prepay-баланс (ожидаем 429 `RESOURCE_EXHAUSTED`). Если у Алексея появится проект Google
  без денег — прогнать `real` с его ключом и сверить статус и текст; поправить `GOOGLE_KEY_BILLING_MARKERS` по факту.
- Как звучит Terra/Sol как последнее звено (по ответам шагов 2, 5, 6) — решение Алексея 2026-11-24: «лучше ответить не так, чем промолчать».

## Итог
Каждый шаг: пройден / не пройден (что в логе) / пропущен (почему). Стенд вернуть на `main`, `.env.test` вернуть к настоящему ключу.

## Результаты прогона шагов 5–10 (2026-11-29, issue #12, стенд на `main` = v2.26.0, тестовый бот, две тестовые группы)

Стенд поднят `--force-recreate`, в логе «Application started», `Traceback` нет (кроме ожидаемой ошибки пробы при плохом ключе). Группы `1` и `2` — без названий.
Группа 1 — на Argon пула, группа 2 — на `google-direct/gemini-4-argon`. Админ-алерты уходят `ADMIN_IDS` (Алексею) — тестер их не видит, подтверждение — за Алексеем.

| # | Итог | Что в логе и БД |
|---|---|---|
| 5 | пройден, с поправкой к ожиданию | `GEMINI_API_KEY=bad`. **`/flash_g` с плохим ключом чат НЕ переключает**: проба `_probe_model` получает 400 «API key not valid», бот пишет «Gemini 3.8 Flash (Google) сейчас недоступна — модель не меняю» (в логе ожидаемая ошибка пробы). Поэтому шаг прогнан на группе 2, которая уже на `google-direct/gemini-4-argon`: ответ получен за 12 с; `FALLBACK google-direct/gemini-4-argon → gemini-4-argon [диалог] причина=google_key BadRequestError HTTP 400`; `usage_log` 1753 `dialog_fallback`. Повтор через ~30 с: ответ получен, `FALLBACK` в логе по-прежнему ОДИН, `usage_log` 1756 `dialog_fallback`, Google не опрашивался (липкое окно). Алерт: проверял Алексей: один «⚠️ Модель google-direct/gemini-4-argon не отвечает — Google: ключ или биллинг (HTTP 400); отвечаю через gemini-4-argon ближайшие 5 мин.» около 09:06 по времени сервера и ни одного после повтора. **Подтверждено Алексеем: пришло ровно одно сообщение, слово в слово, повторов нет — алерт пройден** |
| 6 | пройден | плохой ключ, группа 1 на Argon пула: ответ от пула, `usage_log` 1749 `dialog` (без `_fallback`), `FALLBACK` не появился |
| 7 | пройден | ключ возвращён (длина 39), `--force-recreate`; `/flash` → 1770 `gemini-3.8-flash dialog`, `/argon` → 1774 `gemini-4-argon dialog`, `/luna` → 1778 `gpt-6-luna dialog`; `FALLBACK` в логе 0 (на первое обращение при `/luna` пришло предупреждение автоигнора — повторили сообщение) |
| 8 | пройден частично | `/review` в группе 1 (админ чата `a`), плохой ключ: обзор пришёл, `usage_log` 1757 `/review gemini-4-argon` (модель чата, пул), GPT-звена нет. Обзор пришёл ДВАЖДЫ подряд — не баг: Алексей (админ бота, у админа кулдауна `/review` нет) написал `/review` почти одновременно с тестером. Ручной `/review` идёт на модель чата, а не на Google, поэтому переход Google→пул у обзора здесь не воспроизводился; автообзор 21:00 не ждали — `max_hops=1` закрыт тестом `test_max_hops_one_keeps_gpt_out` |
| 9 | пройден частично | `/cost` в группе 2: баланс, неделя, «по видам» — работают; строк с моделями и метками в групповом выводе нет, `dialog_fallback` видны в `usage_log` (1753, 1756, 1765). Построчный `/cost <chat_id>` — админу бота, Алексею |
| 10 | пройден | пустой ключ (`GEMINI_API_KEY=`), группа 1 на `/flash`: ответ Flash пула, 1762 `dialog`, `FALLBACK` 0. Дополнительно группа 2 (нативная Argon) при пустом ключе: `FALLBACK … причина=google_key AuthenticationError HTTP 401 «GEMINI_API_KEY не задан…»` → Argon пула, 1765 `dialog_fallback`, ответ получен |

- Время ответа при одном переходе (шаг 5): 12 с до ответа в группе (включая 2 вызова служебки), в повторе в липком окне — ~25 с по часам тестера (Argon пула, модель думает).
- Текст и статус Google на неверный ключ: HTTP 400, «API key not valid. Please pass a valid API key.» — совпадает с `model-fallback.md`.
- **Ответ Google на исчерпанный лимит расходов** (случайно получен 2026-11-29 при замерах #13): HTTP **429** `RESOURCE_EXHAUSTED`, «Your project has exceeded its monthly spending cap…» — не 400. `should_fallback` для Google 429 переключает «всегда», `GOOGLE_KEY_BILLING_MARKERS` править не нужно.
- Terra/Sol в этих шагах не отвечали (оба перехода шли на Argon пула) — «как звучит последнее звено» не оценивалось.
- Не проверено: `/cost <chat_id>` построчно, автообзор 21:00. Расход шагов 5–10 ≈ $0.12 (по `usage_log` стенда).
- `.env.test` возвращён к настоящему ключу (проверено `diff`), копия с ключами удалена, стенд остаётся на `main`.
