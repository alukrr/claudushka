# Чек-лист стенда: `feat/carbon-default` (Flash/Argon пула убраны, дефолт paid — Carbon, v2.30.0, issue #32)

ТЗ — `docs/claude/tz-flash-argon-gone.md`; устройство — `docs/claude/models-and-costs.md` («Актуальный реестр»), `docs/claude/model-fallback.md`,
`docs/claude/media.md`. Прогон — тестеры стенда (`docs/claude/staging.md` → «Тестер стенда», два аккаунта `a` и `b`), оба чата — личка и
тестовая группа; прод, dnd, `edge` не трогать. Выкатка: `~/claudushka-test`, `git fetch && git checkout --detach origin/feat/carbon-default`,
`docker compose -f docker-compose.test.yml up -d --force-recreate claudushka-test` (compose/volume не менялись; на проде — обычный `/update`).
Если в `.env` стенда задан `GEMINI_AUDIO_MODEL` — убрать (иначе шаг про голос проверит не дефолт; новый смысл: запасной путь, пул).

## Подготовка
В `chat_models` стенда подложить строки для миграции (до старта): чат Flash — `gemini-3.8-flash`, чат Argon — `gemini-4-argon`, чат Neon — `gemini-4-neon`.
Оба тестовых чата — платные (баланс), `/verify`.

## Прогон
1. **Старт и миграция.** Лог: `flash_argon_gone: chat_models gemini-3.8-flash -> gemini-4-carbon: N`, `… gemini-4-argon -> google-direct/gemini-4-argon: M`,
   `Migration applied: flash_argon_gone`; без `MODEL NOT FOUND` и предупреждений `models: … нет в каталоге пула`/`нет цены` для Carbon и Hydrogen.
   `SELECT chat_id, model FROM chat_models` — строки переехали; повторный `docker restart` миграцию не повторяет.
2. **Диалог на Carbon (оба чата).** Платный чат без явного выбора: `/models` — `▸ /carbon`, цена `$4/$20`, нет `/flash` и `/argon`, нет Hydrogen. Ответ приходит;
   **время ответа записать** (ожидаем 15–25 с); индикатор «печатает…» не пропадает до конца ответа; `usage_log`: `gemini-4-carbon`, метка `dialog`, без `_fallback`.
3. **Параллельность.** Пока в группе идёт ответ Carbon, в личке другой тестер получает ответ сразу (разные чаты не ждут друг друга).
4. **Фото при боевом лимите.** Фото с подписью-вопросом — у Carbon: ответ по картинке, не пусто. Затем то же у Neon (`/neon`): если пусто — **стоп, к Алексею**
   (Neon — первое запасное звено Carbon). Вернуть `/carbon`.
5. **Голосовое (живое ogg/opus).** `a voice:` запись речи: расшифровка верна, в тексте нет рассуждений; `usage_log` `label=voice`, `gemini-3.1-flash-lite`.
   Запасной путь: временно поставить на стенде неверный `GEMINI_API_KEY` или проверить по логу `VOICE FALLBACK` → расшифровка через Hydrogen, `voice_fallback`.
6. **Команды.** `/carbon`, `/neon`, `/flash` (строка «Пул убрал эту модель — работаю через Google напрямую», в `chat_models` `google-direct/gemini-3.8-flash`),
   `/argon` (то же, `google-direct/gemini-4-argon`), `/argon_g`; `/luna` без пробы. `/help` и админский `/help` — `/carbon` вместо `/flash /argon`, цепочки описаны верно.
7. **Автодедуп.** `/dedup_auto estimate` — отчёт без вызова модели, оценка по Hydrogen; прогон на копии БД (`dedup_memory.py --mode llm --model hydrogen` без `--apply`, группа ~50–100 фактов):
   без обрезки, `usage_log` `gemini-4-hydrogen`/`memory_dedup`, время 15–40 с.
8. **`/forget`** в платном чате: «сувениры» выбираются, `usage_log` `gemini-4-neon`, метка `forget`.
9. **Фолбэк Carbon → Neon.** На стенде подменить Carbon на несуществующий id (или оборвать пул по Carbon): ответ приходит от `gemini-4-neon`, `dialog_fallback`, в логе
   `FALLBACK gemini-4-carbon → gemini-4-neon`, админу ушло одно уведомление; через 5 минут снова Carbon.
10. **`/cost <chat_id>`:** старые строки Flash/Argon подписаны «Gemini 3.8 Flash» / «Gemini 4 Argon», цены не изменились.
11. **Обзор `/review`** (Argon у Google) работает как раньше.

## Перед прокатом на прод
- `git diff --stat main..feat/carbon-default` без «переехавших» окончаний строк. Ветка стоит на `feat/bench-hydrogen` (замеры #31) — в main идёт вместе.
- Версия **minor v2.30.0** (меняется модель по умолчанию). Готовая команда: `git tag -a v2.30.0 -m "Дефолт платного режима — Gemini 4 Carbon, Flash и Argon пула убраны, Hydrogen для автодедупа, голос на Flash-Lite у Google"`.
- После выкатки на проде: нет `MODEL NOT FOUND`; в `usage_log` Carbon без `_fallback`; `chat_models` — миграция в логе; стоимость типичного ответа ~$0.048 по списанию.

## Результат прогона на стенде
_(заполняется после прогона)_
