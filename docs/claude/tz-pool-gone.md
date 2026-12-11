# ТЗ: пул router.apitoken.sale закрылся навсегда — бот на прямых провайдерах

Дата: 2026-12-11. Автор ТЗ — Claude (архитектура), реализация — Claude Code, решения — Алексей.

## Что случилось

Пул apitoken 11.12 утром объявил в Telegram, что прекращает предоставлять модели (провайдеры перекрыли им
доступ); даты отключения нет, возврат остатка обещан в понедельник 14.12. Факты с прода (v2.31.2, логи и `usage_log` за 72 ч, сняты
2026-12-11 ~20:40 Berlin, время в `usage_log` — по часам контейнера):

- **Gemini пула мёртв:** Carbon и Neon отвечают `429 Resource has been exhausted`; последний успешный ответ Carbon —
  11.12 ~04 ч, Hydrogen — 11.12 ~01 ч. Расход пула за сутки по листу: Sol $1.37, Hydrogen $0.74, Carbon $0.28,
  Luna $0.05. Платный дефолт идёт Carbon → Neon → **GPT-6.1 Sol** (два неудачных звена на
  каждый ответ — медленно, и отвечает GPT, а не Gemini).
- **GPT пула пока жив:** Luna и Sol списываются до текущего часа; Luna иногда отдаёт 529 → Flash у Google.
- Голос, дневной обзор, `/argon` `/flash` — Google напрямую, живы. Поиск Haiku — Claude API, жив.

Когда пул отключит GPT, исход зависит от его ответа: на неверный ключ он сейчас отвечает `401 invalid_api_key`, а
401 пула без признаков апстрима `should_fallback` НЕ считает поводом для фолбэка → free и все служебные вызовы
(Luna) встанут молча, платные — тоже (последнее звено Sol). Поэтому Часть 1 должна выйти ДО отключения пула.

Живы независимо от пула: Google напрямую (`GEMINI_API_KEY`: argon_g, neon_g, flash_g, lite, banana, bananapro,
голос, дневной обзор), Claude API напрямую (`CLAUDE_API_KEY`: сейчас только поиск Haiku 5.5), Tavily.

## Решения Алексея (2026-12-11)

1. Дефолт платного режима — **Gemini 4 Argon у Google** (`argon_g`).
2. Free и служебные вызовы — **Claude Haiku 5.5 напрямую в Claude API** (`CLAUDE_API_KEY`).
3. **В free картинок нет** — рисование только в платном режиме.
4. **+10% на всё**, что списывается с кошельков чатов (LLM, картинки, поиск), — скидки пула больше нет.

Цены Haiku 5.5 сверены 2026-12-11 (platform.claude.com/docs/en/about-claude/pricing): вход $0.10, выход $0.50,
запись кэша 5m $0.125 / 1h $0.20, чтение кэша $0.01 — для промпта до 100 000 токенов; свыше 100k всё ×5
($0.50 / $2.50 / $0.625 / $1 / $0.05). Поиск — $10 за 1000. Перед релизом сверить ещё раз.

Порядок — два шага: **Часть 1** чинит прод сегодня, только на том, что уже есть и работает (Google). **Часть 2** —
новая полоса Claude API, Haiku для free и служебки, наценка, чистка — через стенд.

---

## Часть 1 — хотфикс `fix/pool-gone` (сегодня, на прод)

Цель: бот отвечает во всех режимах, ни одного вызова в пул. Временно free и служебка — на `lite` (Google, уже в `MODELS`,
работает). Haiku — в Части 2.

1. **Реестр моделей.** Из `MODELS` убрать `carbon`, `neon`, `luna`; `SERVICE_MODELS` опустеет (Hydrogen убрать; если
   словарь пустой мешает — оставить пустым, код на него не должен падать). Их id (`gemini-4-carbon`, `gemini-4-neon`,
   `gpt-6-luna`, `gemini-4-hydrogen`) — в `LEGACY_PRICES` с прежними ценами: подписи и цена старых строк `usage_log`.
   `DEFAULT_MODEL_KEY = "lite"`, `FREE_MODEL_KEYS = ("lite",)`, `PAID_DEFAULT_MODEL_KEY = "argon_g"`.
2. **Фолбэк** (`FALLBACK_CHAINS`), только Google, без мёртвых id:
   `argon_g → neon_g → flash_g`; `neon_g → argon_g → flash_g`; `flash_g → neon_g → lite`; `lite → flash_g`.
   Все звенья — один кошелёк Google: при 402 предоплаты AI Studio цепочка не спасёт — это известное ограничение
   Части 1, межпровайдерный фолбэк — Часть 2. `test_chains_have_no_dead_ids` и тесты цепочек обновить.
3. **Миграция `pool_gone`** (db.py, `_run_once`, строго после `flash_argon_gone`, id заморожены, счётчики в лог):
   `chat_models`: `gemini-4-carbon → google-direct/gemini-4-argon`, `gemini-4-neon → google-direct/gemini-4-neon`,
   `gpt-6-luna → google-direct/gemini-3.1-flash-lite`, `gemini-4-hydrogen` (если вдруг есть) → argon.
   `chat_image_provider`: строки `gpt`, `flare`, `sunburst` удалить (чат получит дефолт платного режима `banana`).
   `chat_search_mode`: `gpt → auto`.
4. **Команды.** `/neon` выбирает `neon_g` (как `/flash` → `flash_g`). `/carbon`, `/luna`, `/gptimage`, `/flare`,
   `/sunburst` — заглушки на один релиз с понятным текстом («модель больше недоступна, выбери /argon …»).
   `USER_HELP`/`ADMIN_HELP`, `/models`, `/imagemodels`, README, мини-приложение — без мёртвых пунктов.
5. **Картинки.** Из `IMAGE_PROVIDERS` убрать `gpt`, `flare`, `sunburst` (и `IMAGE_PRICES` для них). В free рисования нет:
   `get_chat_image_provider` для free — «нет провайдера»; `/imagine` и «нарисуй» в кавычках в free — короткий отказ
   «рисую только в платном режиме» + как пополнить; маркер `[[DRAW]]` в ответе free-чата вырезается молча, без
   генерации. Чтобы модель в free не обещала рисунок — пометка в `service_block` (хвост), НЕ в system (инвариант кэша).
   Лимиты `FREE_IMAGES_*` — убрать или оставить мёртвыми с комментарием, на выбор реализации.
6. **Поиск.** `SEARCH_CHAIN`: `haiku → tavily`, режим `gpt` удалить из `SEARCH_MODES`; `auto` без `CLAUDE_API_KEY` →
   tavily. `SEARCH_PROVIDER_FREE` — только tavily.
7. **Служебные исключения.** Автодедуп (`DEDUP_AUTO_MODEL_ID`) → `flash_g` (на Flash он работал до #32; Luna и Haiku
   слияние фактов делали хуже — не менять без замера). `/forget` (`FORGET_PICK_MODEL_ID`) → `argon_g`. Дневной обзор —
   без изменений (`argon_g`). Голос — основной путь `lite` у Google без изменений, **запасной путь через пул убрать**
   (ошибка Google → честный отказ пользователю); если реализации проще оставить запасным `flash_g` — допустимо, но
   отметить в отчёте риск галлюцинаций Flash на тишине (замер #31).
8. **Пул не зовётся вообще.** `ANTHROPIC_API_KEY` — необязательный (`os.environ.get`), без него бот стартует.
   `_messages_create`: не-нативный id → громкая ошибка в лог и исключение, а не тихий запрос в пул.
   `check_fallback_models` (каталог пула) — выключить. `dedup_memory.py`/`dedup_tui.py`: короткие имена только
   нативные (`flash_g` дефолт, `argon_g`, `neon_g`, `lite`), вызов через `bot.google_native_create`,
   `ANTHROPIC_API_KEY` не требовать.
9. Документы по DoD: CLAUDE.md (инварианты про модели, служебку, фолбэк, голос, рисование, поиск), `models-and-costs.md`,
   `model-fallback.md`, `images.md`, `native-search.md`, `media.md`, `memory.md`; инцидент 2026-12-11 в `incidents.md`.

Проверка: юнит-тесты (цепочки, миграция на копии схемы, `get_chat_model` free/paid, отказ рисования в free, поиск без gpt),
`ast.parse` и проверка дублей. Стенд — короткий прогон по согласованию с Алексеем (миграция данных → формально не
«мелкий фикс», но прод лежит): личка free/paid, группа paid, голос, `/imagine` в free и paid, `/cost`, `/models`.
Версия — предложить (ориентир: minor, как v2.30.0).

---

## Часть 2 — `feat/claude-direct` (через стенд)

### 2.1 Полоса Claude API
- В `MODELS` — `haiku`: id **`claude-haiku-5-5`** (тот же, что в старых строках `usage_log`: цена и подпись совпадают),
  поле полосы (например `"lane": "anthropic"`). Вместо `is_native_model` — одна функция полосы модели
  (`google` / `anthropic`); `_messages_create` по ней выбирает `google_native_create` или клиент Claude API
  (`CLAUDE_API_KEY`, `base_url="https://api.anthropic.com"` ЯВНО — как у `claude_search_client`; можно один клиент на
  поиск и диалог). Структуру «полоса → функция вызова» сохранить: третья полоса (другой поставщик) должна добавляться
  записью, а не правкой обёрток. Саму третью полосу НЕ делать.
- `DEFAULT_MODEL_KEY = "haiku"`, `FREE_MODEL_KEYS = ("haiku",)`. Служебные вызовы — через `DEFAULT_MODEL_ID` как и
  сейчас (активность, реакции, извлечение памяти, `should_search`, описание медиа — Claude принимает картинки; голос
  остаётся на Gemini — аудио Claude не принимает). В платном режиме Haiku не выбирается (не решено — спросить Алексея
  в отчёте).
- Миграция: `chat_models` `google-direct/gemini-3.1-flash-lite`, записанные миграцией `pool_gone` из Luna, —
  НЕ трогать (это выбор платного чата); free от `chat_models` не зависит.

### 2.2 Параметры вызова Haiku
- `kwargs_for_model` для полосы `anthropic`: `cache_control` НЕ снимать (Claude его поддерживает — ради этого кэш и
  строился, `docs/claude/prompt-cache.md`), `thinking`/`effort` — по истории Haiku 5.5 в `models-and-costs.md`
  (раздел «Haiku 4.5 → Haiku 5.5», 2026-10-09) и `staging-checklist-haiku-5-5.md`: служебка без рассуждений, диалог —
  как тогда. **Имена и формат параметров сверить с текущей документацией Claude API**, не по памяти.
  `thinking_headroom` — как было (4000 диалог).
- Минимальная длина кэшируемого префикса у Haiku 5.5 — сверить в документации; на стенде проверить, что
  `cache_read > 0` со второго запроса диалога (инцидент «cache_read = 0», v1.1.4).
- `stop_reason="refusal"` у Haiku: повтор даёт тот же отказ — поэтому отказ = повод перейти на следующее звено
  (Google), один раз; в историю — как сейчас при safety-блоке (`_dialog_call`).

### 2.3 Цена свыше 100k
- Ступень «промпт > 100 000 токенов → все ставки ×5» вернуть в расчёт (`calc_llm_cost`; раньше были поля `tier_*`).
- Лимиты памяти/истории калиброваны под 200k: для Haiku добавить страховку — если оценка промпта > ~95k, урезать окно
  истории до укладывания; факт урезания — в лог. Размер — по инварианту «лимит по РАЗМЕРУ».

### 2.4 Межпровайдерный фолбэк
- Цепочки: `claude-haiku-5-5 → lite → flash_g`; `argon_g → neon_g → claude-haiku-5-5`; `neon_g → argon_g → claude-haiku-5-5`;
  `flash_g → lite → claude-haiku-5-5`; `lite → claude-haiku-5-5`. Дневной обзор и автодедуп — `max_hops=1` как сейчас.
- `should_fallback`/`fallback_reason` для Claude API: 429, 529/overloaded, 5xx, обрыв/таймаут, 401/403 (ключ), и
  **исчерпанный баланс Claude API** — по памяти он приходит как 400 `invalid_request_error` с текстом про credit balance;
  ТОЧНЫЙ статус и текст сверить с документацией ошибок Claude API и завести маркер, иначе 400 не переключит.
  Алерт админу называет кошелёк: «Claude Console» / «Google AI Studio».

### 2.5 Наценка +10% на всё
- `PRICE_MARKUP = 1.10` (умножается на каждую строку `usage_log` при вставке). Одновременно цены нативных Google вернуть
  к листу (`_gprice`/`GOOGLE_NATIVE_MARKUP` убрать), иначе у Google выйдет ×1.21. Проверить все места показа цен
  (`/models`, `/imagemodels`, `image_price_text`, мини-приложение): пользователь видит цену с наценкой, один раз.
  Старые строки `usage_log` не пересчитываются. Оценка подписки уже берёт деньги из `usage_log` — второй раз не умножать.

### 2.6 Чистка пула
Удалить: `POOL_BASE_URL`, пул-клиент `client`/`client_noretry` (если клиент Claude API их заменяет), `x-session-id`
(`pool_session_id`, `pool_lane`, `POOL_SESSION_*`), `_gpt_web_search`, backend `pool` картинок, аудио через пул,
`thinking_budget` пула, пул-сообщения в `api_errors` («кончились деньги на apitoken.sale»), `ANTHROPIC_BASE_URL` в
`.env.example`/`.env.test.example`, `scripts/bench_pool*.py`, `scripts/probe_terra.py`. Документы: CLAUDE.md (стек,
инварианты — раздел «С 2026-10-28 пул НЕ отдаёт Anthropic» переписать под новую реальность), все тематические файлы,
где пул — текущее состояние (в истории — оставить пометкой «история до 2026-12-11»). `whatsapp.py` на паузе — не
трогать, но в `.claude/rules/whatsapp.md` записать, что при подъёме он сломан (ходил в пул).

### 2.7 Стенд
Чек-лист `docs/claude/staging-checklist-claude-direct.md`: free личка и группа на Haiku (ответ, `cache_read > 0` со
второго запроса, цена в `/cost` с наценкой), служебка на Haiku (`usage_log` по меткам), отказ Haiku → Lite,
неверный `CLAUDE_API_KEY` на стенде → фолбэк на Google и алерт с кошельком, неверный `GEMINI_API_KEY` → paid на Haiku,
промпт > 100k (искусственно) → урезание и цена ступени, голос, дневной обзор, `/forget`, автодедуп `estimate`.
Версия — предложить (ориентир: major — модель free, кошельки и цены меняются для всех).

## Не делать
- Никаких новых пулов-перепродавцов в этой задаче (оценка LLMbaza — отдельно, в переписке с Алексеем).
- Не возвращать Claude как модель чата платного режима (решение — Argon).
