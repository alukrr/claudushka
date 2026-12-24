# Модели per-chat (реестр MODELS: Gemini Carbon/Neon и GPT-6 Luna + нативные Google; с 2026-12-02 Carbon — дефолт paid, Flash/Argon пула убраны, v2.30.0)

## Claude Opus 5.6 и Sonnet 5.6 — модели платного чата (v3.13.0, 2026-12-21, ТЗ `docs/claude/tz-claude-56.md`) — этот раздел важнее всех ниже там, где они говорят, что из Claude есть только Haiku
- **Что.** `MODELS["sonnet"]` (`claude-sonnet-5-6`, лист $2/$10) и `MODELS["opus"]` (`claude-opus-5-6`, $4/$20), сразу после `haiku`; кэш: чтение 0.05×, запись 5m 1.25×, 1h 2×; окно 1M по одной цене (ступени ×5 нет, `fit_prompt_to_tier` — только у моделей с `tier_threshold`). С наценкой: $2.2/$11 и $4.4/$22. Команды `/sonnet`, `/opus` (платный режим, без `restricted`); `/fable` — заглушка. Free, служебные вызовы, поиск, дефолт платного (Argon), модель дневного обзора не менялись.
- **Рассуждения не выключаются** (`thinking_always`): `thinking: disabled`, `between_tools`, `budget_tokens` → 400. `dialog_params` — adaptive + `CLAUDE_DIALOG_EFFORT` (env, дефолт `medium`, low/medium/high); `aux_params` (проба перед записью) — adaptive + `low`. `thinking_headroom` 8000. `temperature/top_p/top_k`, prefill, принудительный `tool_choice` → 400.
- **Смена модели.** `kwargs_for_model` при `src != model` всегда ставит thinking/output_config Claude заново из `dialog_params(model)`; разовый `thinking_level` своей модели превращается в `output_config.effort`.
- **Повтор при съеденном лимите** работает и здесь (`exhausted_retry_level: "low"`); если вызов уже шёл с `low` — повтора нет.
- **Фолбэк:** `opus → argon_g → haiku`, `sonnet → neon_g → haiku` (первый переход — другой кошелёк); отказ `refusal` — один переход без окна и алерта.
- **Opus 5.6 требует 30-дневного хранения данных** в организации Claude Console (при ZDR → 400, проба перед записью покажет отказ); Sonnet — нет.
- **Контекст:** system-prompt, память, история и их лимиты не менялись. У Opus/Sonnet длинный промпт не урезается (окно 1M), размер ограничен прежними лимитами памяти и истории.
- **Стенд пройден 2026-12-21** (диалог, кэш, фото, поиск, рисование, `/settings`; замер скорости) — `docs/claude/staging-checklist-claude-56.md`. Не прогонялись вживую: free-чат, фолбэк и отказ, файлы, режим разработчика.

## Argon у Google = Carbon (с 2026-12-15)
Google объявил `gemini-4-argon` устаревшим и перенаправляет на `gemini-4-carbon` (письмо 2026-12-01; живая проба 2026-12-21: `modelVersion` = `gemini-4-carbon`). Цена та же, id и подписи в боте не меняли. Уровень по умолчанию бот не шлёт, и ответы стали длиннее в рассуждениях: прод `usage_log`, диалог, 1–15.12 против 15–21.12 — выход в среднем 228 → 715 токенов (рассуждения 2 → 494), ответ $0.039 → $0.058 (с наценкой). **Открыто:** уровень `low` или Neon по умолчанию — решает Алексей, замера качества нет.

## Рассуждения съели лимит — повтор Argon с `low` (v3.12.3, 2026-12-20)
- **Что было.** Просьба о стихах (ода «в стиле Саят-Новы в переводе Мандельштама», 5 четверостиший, безупречная рифма) в платной группе — дважды «Модель вернула пустой ответ». Лог: `stop_reason=max_tokens blocks=[] output_tokens=8096 model=google-direct/gemini-4-argon`: Argon у Google потратил на рассуждения весь `max_tokens` (4096 видимых + 4000 запаса), до текста не дошёл; каждая попытка ~2 мин и ≈ $0.18 впустую.
- **Почему.** Argon (Pro) мы шлём без `thinkingConfig` — по умолчанию модель думает без потолка. Обычно мало (30 дней на проде: p50 выхода 207 токенов, p99 2452, ≥ 4096 — 3 из 1613 ответов), но творческая задача с жёсткими ограничениями раздувает рассуждения.
- **Живой замер того же запроса (2026-12-20, короткий system, без истории):** без уровня — 5357 токенов рассуждений, 62 с, ответ полный; `low` — 0 рассуждений, 11 с, ответ полный (557 токенов); `medium` — 7794, 96 с, обрезан по `MAX_TOKENS`; `high` — 24000 из 24000, 255 с, текста нет. Поднимать запас бессмысленно: на `high` не хватило и 24k. Neon с `low` всё равно израсходовал 4000 из 4000 на рассуждения — поэтому Neon поле не получил. Flash-Lite принимает `low` (144 рассуждения).
- **Что сделано.** Поле реестра `exhausted_retry_level: "low"` — только у `argon_g`. `call_claude` после ответа зовёт `thinking_exhausted_retry(response, used, kwargs)`: ответ запрошенной модели упёрся в `max_tokens` и текста нет либо рассуждения больше запаса (`_headroom`) → ОДИН повтор той же модели с `kwargs["thinking_level"]` (разовая замена уровня; `google_native_payload` берёт её раньше поля модели, `kwargs_for_model` оставляет её только своей модели — звену фолбэка и полосе Claude не передаётся). Повтор не помог — вызывающий показывает прежнее «пустой ответ». Оба вызова в `usage_log` с той же меткой. Лог: `Рассуждения съели лимит: …` и `thinking_exhausted retry=ok|fail`. Работает во всех путях через `call_claude` на Argon (диалог, фото, файл, `/search`, обзоры). Тест `scripts/test_thinking_exhausted.py`.
- **Не сделано.** Дефолтный уровень Argon не меняли (решение о качестве/цене — отдельно, нужен замер). Neon — без защиты. Обычный ответ со стихами на дефолтном уровне занимает ~1 мин — так и было.

## Ночной обзор и JSON служебных вызовов (v3.14.1, 2026-12-24)
- **Обзор не выходил.** 19.12 и 22.12 на ветке B `daily_review` получил `stop_reason=max_tokens blocks=[] output_tokens=6200`: всё ушло в рассуждения. Повтор v3.12.3 жил только в `call_claude`, а ночные обзоры идут через `sync_create`.
- **Что сделано.** `sync_create` делает тот же разовый повтор (`thinking_exhausted_retry`); повтор упал или пуст — остаётся первый ответ. Дневной обзор (джоб и `/review`) просит `DAILY_REVIEW_OUT_TOKENS` = 8000 сверх запаса вместо 2200.
- **Структурированный вывод.** `should_search` и выжимка частей обзора отправляют `output_config.format` (`aux_json_params`, схемы `SEARCH_DECISION_SCHEMA`, `REVIEW_TOPICS_SCHEMA`): свободный текст Haiku не разбирался — отвечал на само сообщение вместо классификации. На звене Google схему снимает `kwargs_for_model`, там прежний разбор текста.

## Helium вместо Flash 3.8 (v3.10.0, 2026-12-18) — этот раздел важнее всех ниже там, где они говорят про `flash_g`
- **Что вышло.** Google выпустил Gemini Helium (18.12.2026, замена Hydrogen). API-id `gemini-helium` (НЕ `gemini-4-helium`) — страница цен AI Studio (`aistudio.google.com/docs/pricing`) и Google Cloud docs; доступна в Gemini API напрямую (на стенде ответила с первого запроса). $1.50 вход / $7.50 выход за 1M, кэшированный вход $0.075 (5%), батч — половина, ступеней цены нет, окно 1M, выход до 65 536. Уровни рассуждений `minimal/low/medium/high/xhigh`, по умолчанию HIGH; `thinking_budget` даёт HTTP 400.
- **Что сделано.** `MODELS["helium"]` (`id google-direct/gemini-helium`, `api_model gemini-helium`, `thinking_level: "low"`, `thinking_headroom` 4000); `flash_g` из `MODELS` убран, его id `google-direct/gemini-3.8-flash` — в `LEGACY_PRICES` (подпись и цена старых строк `usage_log`, ступень 2027-01-01 сохранена). `google_native_payload` кладёт `generationConfig.thinkingConfig.thinkingLevel` из поля `thinking_level` модели вызова (у остальных моделей поля нет — запросы как раньше). `/helium` — выбор; `/flash` и `/flash_g` выбирают Helium с пояснением (`FLASH_GONE_NOTE`). Миграция `flash_to_helium` переводит `chat_models` с Flash на Helium. Цепочки фолбэка и `DEDUP_AUTO_MODEL_ID`, `dedup_memory.py` (`MODEL_ALIASES["helium"]`, дефолт `--model helium`), `dedup_tui.py` — Helium. `WA_MODEL` в `whatsapp.py` (голый id пула, сервис на паузе) не трогали.
- **Почему low.** Бот раньше не слал Gemini настроек рассуждений, а Helium по умолчанию думает на HIGH. Замер на стенде (`claudushka-test`, dry-run автодедупа, 12 групп по 8–70 фактов, прод не трогали; список цен Google без наценки):

  | Модель | 12 групп | медиана на группу | сохранено слов исходных фактов* | осталось фактов |
  |---|---|---|---|---|
  | Flash-Lite | $0.008 | 1.4 с | 0.54 (+11% новых слов) | 45% |
  | Flash 3.8 | $0.117 (цена 2026), $0.234 (2027) | 13 с | 0.76 | 49% |
  | Helium high (умолчание) | $0.331 | 9.6 с | 0.87 | 71% |
  | Helium **low** | **$0.078** | **2.4 с** | 0.85 | 73% |
  | Helium medium | $0.214 | 6.8 с | 0.87 | 69% |

  *Грубая метрика (пересечение основ слов 5+ букв), не оценка смысла; вручную сверена одна группа. Flash сворачивает факты по темам (33 → 15 длинных пунктов) и теряет детали, Helium склеивает настоящие дубли и почти не трогает остальное (на группах с множеством дублей результаты совпали: 12 → 4, 26 → 12). Побочный эффект: после Helium фактов остаётся больше, чем после Flash, — память в промпте сжимается слабее. Заявленная Google экономия токенов («−40% к Hydrogen») к Flash не относится: на high выходных токенов у Helium больше, чем у Flash. Стенд потратил ≈ $0.75 (три прогона + проба).
- **Не проверено.** Helium в диалоге платных чатов (выбор модели чата): только автодедуп; `thinkingLevel` `low` в диалоге с длинной историей на живом чате не прогонялся. Сравнения с Neon/Argon по качеству нет (у Google Helium — «быстрый исполнитель», Neon/Argon — для планирования). Страница цен у исполнителя была из кэша инструмента: перед ценовыми решениями сверить с живой.


## Замер служебки: Haiku 5.5 против Flash-Lite (2026-12-14) — итог: служебка остаётся на Haiku
Вопрос Алексея: перевести служебные вызовы на Gemini 3.1 Flash-Lite у Google («хорошо и быстро работал в дедупе»). Скрипт `scripts/bench_service.py`
(настоящие функции бота с подменённым `sync_create`, без usage_log; база — снимок в /tmp, удалён; запуск и флаги — в шапке). Прогон на проде
2026-12-14, `--runs 2`: 268 вызовов, $0.05 по листу; реальные данные — 4 личных треда и 4 самые активные группы за 30 дней.
- **Качество классификации одинаковое:** `should_search` 44/44 у обеих (22 синтетических случая ×2), `captcha_check` 10/10; на реальных группах
  `abuse_check` и `activity_check` совпали во всех случаях; `reaction_check` — обе ставят реакцию, эмодзи/строка совпали в 2 из 4.
- **Скорость:** Lite НЕ быстрее Haiku — короткие вызовы медиана 0.70 с против 0.48 с (`should_search`), извлечение памяти ~2 с у обеих.
- **Цена за вызов:** Lite дороже в 1.4–2.4 раза, а не в 2.5–3 (лист): токенизатор Gemini считает русский текст примерно на 30% короче
  (`should_search` вход 536 против 800 токенов). Групповое извлечение — ×2.4 (Lite пишет больше).
- **Извлечение памяти:** Lite находит примерно вдвое больше фактов (группы 81 против 42 за 8 вызовов), но заметная часть — мнения и разовые эпизоды
  («поспорил», «посмотрел фильм») и оценочные формулировки; Haiku чаще пишет устойчивые факты (работа, город, семья). Больше фактов — больше
  памяти в промпте и работы дедупу. Обе модели нестабильны между прогонами (Haiku в одном прогоне по чату — 0 фактов, во втором — 6).
- **Деньги в месяц** (usage_log прода с 12.12 07:30, 2.5 дня × 11.8 — оценка грубая): служебка на Haiku ≈ $7 по листу (групповое извлечение $2.8,
  описание медиа $1.5, активность/травля/поиск-решение/реакции по ~$0.5); на Lite по замеренным коэффициентам ≈ $14. Для сравнения: Argon у Google
  в платных чатах ≈ $180/мес по листу — кредит Google AI Pro (~9 €/мес) уходит на него за пару дней, служебку на Lite он «бесплатной» не делает.
- **Решение Алексея (2026-12-14): служебка остаётся на Claude Haiku 5.5.** Не проверено: `media_describe` (нужны картинки), `daily_review_chunk`, автодедуп Flash против Lite.
- **Попутно:** `--list-models` подтвердил id `gemini-3.1-flash-lite`, `gemini-nano-banana-3`, `gemini-nano-banana-2.1`; в списке есть и `gemini-3.5-flash-lite`
  (цены в прайсе Алексея нет — не оценивали). Google Search grounding как замена поиска не годится по условиям API (раздел в `native-search.md`).
## v3.1.0 (2026-12-11): Haiku 5.5 выбирается и в платном чате
`/haiku` — обычная модель чата (`_set_chat_model(…, "haiku")`, запись `chat_models`), есть в `/models` (группа «Claude напрямую»), в реестре настроек и мини-приложении; платный дефолт — по-прежнему `argon_g`. Флага `chat_selectable` больше нет.
В free модель всегда Haiku (`FREE_MODEL_KEYS`): `/haiku` там — «я и так на Haiku». Проба перед записью — у ВСЕХ моделей платного чата, Haiku тоже (мёртвый ключ или пустой баланс Claude Console дадут отказ с причиной, а не залипший выбор); в free пробы нет.
Фолбэк выбранной Haiku — тот же (`haiku → lite → helium`, с v3.10.0). Пункты ниже («в чате не выбирается», `chat_selectable=False`) — состояние v3.0.0. `/sonnet /opus /fable` — заглушки (`cmd_claude_gone`).

## ЧАСТЬ 2 (v3.0.0, 2026-12-11, ТЗ `docs/claude/tz-pool-gone.md`): полоса Claude API, Haiku 5.5, наценка +10%
Этот блок важнее блока «ПУЛ ЗАКРЫТ» ниже там, где они расходятся.
- **Две полосы вызова** (`MODELS[...]["lane"]`, `model_lane`, `_LANE_CREATE`; `_messages_create` — единственное место вызова): `google` (`google_native_create`, `GEMINI_API_KEY`) и `anthropic` (`claude_api_create`, `CLAUDE_API_KEY`,
  `claude_client`/`claude_client_noretry` с явным `base_url=https://api.anthropic.com`). Новая полоса — запись в `_LANE_CREATE` + поле `lane`; обёртки и фолбэк не правятся. Модель без полосы → `MODEL LANE MISSING` + `RuntimeError`.
- **`MODELS["haiku"]`** = `claude-haiku-5-5` («Haiku 5.5»): `DEFAULT_MODEL_KEY` (free и ВСЕ служебные вызовы), `FREE_MODEL_KEYS = ("haiku",)`; в v3.0.0 в чате не выбиралась (`chat_selectable=False`), с v3.1.0 выбирается (блок выше). Платный дефолт — по-прежнему `argon_g`. `lite` — снова обычная платная модель (проба перед записью, в free «доступно в платном режиме»).
- **Параметры вызова Haiku** (сверено с документацией 2026-12-11: platform.claude.com/docs/en/build-with-claude/effort, раздел Claude Haiku 5.5; `shared/model-migration.md` скилла claude-api): thinking по умолчанию включён (adaptive) и тратит `max_tokens`;
  `budget_tokens` → 400; `thinking: {"type": "disabled"}` допустим на effort low/medium/high; effort low…max, дефолт `medium`; не дефолтный `temperature`/`top_p`/`top_k` → 400; prefill → 400. Бот: `aux_params()` — `thinking disabled` + `effort low`
  (служебка); `dialog_params()` — `adaptive` + `effort = HAIKU_DIALOG_EFFORT` (env, дефолт `low`; при утечке рассуждений в текст — `medium` в `.env` + `--force-recreate`); `thinking_headroom` 4000. Ставит параметры ОДНО место —
  `kwargs_for_model`: Claude → Claude оставляет параметры вызывающего; Google → Claude — диалоговые; Claude → Google — снимает; sampling для Claude снимает; `cache_control` для Claude СОХРАНЯЕТ (минимум 512 токенов префикса, docs prompt-caching), для Google снимает.
- **Ступень > 100k:** `calc_llm_cost` — при `input + cache write + cache read > 100 000` ВСЕ ставки ×5 (`tier_threshold`, `tier_mult`; множители кэша те же). Защита: `fit_prompt_to_tier` в `kwargs_for_model` урезает историю с начала до
  `CLAUDE_TIER_GUARD_TOKENS` (95 000, оценка ≈ 2.2 симв./токен, картинка ≈ 1600), факт — `warning claude_tier_guard`. Лимит по РАЗМЕРУ — инвариант.
- **Цепочки (`FALLBACK_CHAINS`):** `haiku → lite → helium`; `argon_g → neon_g → haiku`; `neon_g → argon_g → haiku`; `helium → lite → haiku`; `lite → haiku`. Звено без ключа своей полосы пропускается (`lane_ready`). Отказ Haiku (`stop_reason="refusal"`, повтор даёт то же) —
  ОДИН переход на следующее звено (`_FallbackRun.advance_refusal`), без липкого окна и алерта; сам отказ — строка `usage_log` `<метка>_refused`. Подробности — `docs/claude/model-fallback.md`.
- **Наценка +10%:** `PRICE_MARKUP = 1.10` умножает КАЖДУЮ запись `usage_log` при вставке (`_record_usage`: LLM, картинки, поиск, голос); цены Google в `MODELS` — теперь ЛИСТ (`_gprice`/`GOOGLE_NATIVE_MARKUP` удалены, иначе ×1.21); пользователь видит
  лист × наценка один раз (`display_price`, `image_price_text`). Старые строки не пересчитываются; оценка подписки берёт деньги из `usage_log` и наценку второй раз не умножает. `dedup_memory.PRICING` — лист без наценки.
- **Чистка пула:** удалены `client`/`client_noretry`, `pool_session_id`/`pool_lane`/`x-session-id`, `thinking_budget`/`THINKING_*`, `ANTHROPIC_API_KEY`; `api_errors` без текстов про apitoken (кошельки — Claude Console / Google AI Studio); `scripts/bench_pool*.py`, `probe_terra.py`, `bench_leak.py`,
  `bench_replace*.py`, `bench_thinking.py`, `stand_fallback_chain.py`, сценарии `pool-session-ab-*`/`carbon-default*` — удалены. Остались только заметки «история до 2026-12-11» в документах и `whatsapp.py` (на паузе, сломан при подъёме).
- **Баланс Claude:** 402 `billing_error` (документация API errors) ИЛИ 400 `invalid_request_error` с текстом про баланс/лимит трат (`api_errors.CLAUDE_BALANCE_MARKERS`: «credit balance», «plans & billing», «spend limit», «specified api usage limits») — текст пустого предоплаченного баланса в официальной
  документации не описан (есть только лимит трат → 400), маркеры взяты из обращений пользователей: проверить на стенде и поправить список.

## ПУЛ ЗАКРЫТ 2026-12-11 — актуальный реестр (v2.32.0, ТЗ `docs/claude/tz-pool-gone.md`, Часть 1)
Пул router.apitoken.sale прекратил работу (деньги вернули); Gemini пула мёртв (429), GPT пула отключится в любой момент. Всё ниже про Carbon/Neon/Luna/Hydrogen, GPT и пул — **история до 2026-12-11**; действует это:
- **`MODELS` (выбираются в чате) — только нативная полоса Google:** `argon_g` (`google-direct/gemini-4-argon`, **дефолт paid**, `PAID_DEFAULT_MODEL_KEY`), `neon_g`, `flash_g`, `lite` (`google-direct/gemini-3.1-flash-lite`: **дефолт free и ВСЕХ служебных вызовов**,
  `DEFAULT_MODEL_KEY = "lite"`, `FREE_MODEL_KEYS = ("lite",)`, запас рассуждений `thinking_headroom` 1000). Цены — прайс Google ×1.10 (`_gprice`), ступени `price_steps` (Argon с 2026-12-01, Flash с 2027-01-01) через `effective_price`.
- **`SERVICE_MODELS` пуст** (Hydrogen убран); код на него не падает (`_MODELS_BY_ID`, `thinking_budget` читают как есть — `thinking_budget` теперь всегда 0, поле осталось только в мёртвом коде).
- **`LEGACY_PRICES`** — подписи и цены старых строк `usage_log`: `gemini-4-carbon`, `gemini-4-neon`, `gemini-4-hydrogen`, `gpt-6-luna`, `gpt-6.1-terra/sol`, Flash/Argon пула, Flash-Lite пула, Claude. Эти id модель чата не принимает (`get_chat_model` → дефолт).
- **`_messages_create`** — единственное место вызова: нативный id → `google_native_create`; любой другой → `logger.error("MODEL LANE MISSING …")` + `RuntimeError` (тихого запроса в пул нет). `client`/`client_noretry` — только носитель маркера «без ретраев», фабрика исключений SDK (`_google_status_error`) и потолок `Retry-After`;
  созданы с явным `base_url=https://api.anthropic.com` и ключом-заглушкой — ни `ANTHROPIC_API_KEY`, ни `ANTHROPIC_BASE_URL` в них не попадают. `ANTHROPIC_API_KEY` необязателен (`os.environ.get`), бот стартует и с ним, и без него.
- **Команды:** `/argon_g /neon_g /flash_g /lite` — модели; `/argon /flash /neon` — выбирают `argon_g /flash_g /neon_g` с пояснением (`GONE_POOL_NOTE`); `/carbon` `/luna` — заглушка `cmd_pool_model_gone`; `/haiku /sonnet /opus /fable` — заглушка `cmd_claude_gone`.
- **Миграция `pool_gone`** (`db._mig_pool_gone`, строго ПОСЛЕ `flash_argon_gone`; id заморожены; счётчики в лог): `chat_models` `gemini-4-carbon` → `google-direct/gemini-4-argon`, `gemini-4-neon` → `google-direct/gemini-4-neon`, `gpt-6-luna` → `google-direct/gemini-3.1-flash-lite`, `gemini-4-hydrogen` → argon;
  `chat_image_provider` `gpt/flare/sunburst` удалены (чат получит дефолт платного режима `banana`); `chat_search_mode` `gpt` → `auto`. SQL-дефолт `chat_models.model` — `google-direct/gemini-3.1-flash-lite`.
- **Служебные исключения:** дневной обзор — `argon_g` (`DAILY_REVIEW_MODEL_ID`); `/forget` в paid — `argon_g` (`FORGET_PICK_MODEL_ID`, было Neon пула); автодедуп — `flash_g` (`DEDUP_AUTO_MODEL_ID`, было Hydrogen; на Flash он работал до #32, Luna и Haiku слияние фактов делают хуже — без замера не менять);
  free — `DEFAULT_MODEL_ID`. Голос — Flash-Lite у Google напрямую (`docs/claude/media.md`).
- **Не сделано (Часть 2, `feat/claude-direct`):** полоса Claude API (Haiku 5.5 как модель free и служебки), наценка +10% на всё (сейчас `PRICE_MARKUP = 1.0`; нативные Google уже ×1.10 — при включении наценки снять `_gprice`, иначе выйдет ×1.21), межпровайдерный фолбэк, чистка мёртвого кода пула
  (`pool_session_id`, `thinking_budget`, `GEMINI_AUDIO_*` sticky, `scripts/bench_pool*.py`, пул-сообщения `api_errors`). Мёртвый код, до которого нельзя дойти, до Части 2 оставлен.

Перед правкой `MODELS`, `_set_chat_model`, `/luna /flash /argon`, `/models`, `_track_response`, `calc_llm_cost`, `/cost` —
читай этот файл. Учёт, тарифы, `/cost` — `docs/claude/billing.md`.

## Актуальный реестр (с 2026-12-02, v2.30.0, issue #32, ТЗ `docs/claude/tz-flash-argon-gone.md`)
2026-12-01 пул убрал `gemini-3.8-flash` и `gemini-4-argon` (404 без списания). Теперь:
- **`MODELS` (выбираются в чате):** `carbon` (`gemini-4-carbon`, лист $4/$20, **дефолт paid**, `PAID_DEFAULT_MODEL_KEY`, ответ ~18–20 с), `neon`, `luna`
  (free + служебка) и нативные Google `argon_g` `neon_g` `flash_g` `lite`. Цены — ЛИСТОВЫЕ (пул списывает Алексею 0.4 × лист — личная скидка, раздел
  «Замер кандидатов…» ниже; учёт бота завышает расход пула ×2.5, не трогаем).
- **`SERVICE_MODELS` (не выбираются, нет команды, нет в `/models` и в `SETTINGS["model"]`):** `hydrogen` (`gemini-4-hydrogen`, лист $1.5/$7.5, запас 4000):
  автодедуп (`DEDUP_AUTO_MODEL_ID`), второе звено Luna, запасной путь голоса. `get_chat_model` принимает только `_CHAT_MODEL_IDS`.
- **`LEGACY_PRICES`:** `gemini-3.8-flash` и `gemini-4-argon` (пул) — цены и подписи старых строк `usage_log` (ступени Google: Argon с 2026-12-01 $4/$20, Flash с 2027-01-01).
- **Команды:** `/carbon` — модель. `/flash` и `/argon` (пул модели убрал) — **не заглушки**: выбирают `flash_g` / `argon_g` (те же модели у Google, цена ×1.10)
  и добавляют строку «Пул убрал эту модель — работаю через Google напрямую» (`GONE_POOL_NOTE`, `_set_chat_model(note=…)`). Выбор: заглушка заставила бы
  человека искать замену, а явно выбравший Argon хотел именно эту модель. Их можно убрать отдельным релизом.
- **Миграция `flash_argon_gone`** (`db._mig_flash_argon_gone`, после `no_anthropic_models` и `lite_gone`): `chat_models` `gemini-3.8-flash` → `gemini-4-carbon`
  (Flash выбирали как «дефолт»), `gemini-4-argon` → `google-direct/gemini-4-argon` (явный выбор Argon сохранён — та же модель у Google). Точное сравнение,
  идемпотентна, счётчики в лог. Argon можно было вести и на Carbon — решение «сохранить модель» принято по ТЗ; спросить Алексея, если нужно иначе.
- **Служебные роли:** автодедуп — Hydrogen (`dedup_memory.py`: алиасы `hydrogen carbon neon luna`, `THINKING_HEADROOM` Hydrogen 6000); выбор «сувениров» `/forget` —
  Neon пула (`FORGET_PICK_MODEL_ID`); дневной обзор — `argon_g` (не менялось); голос — Flash-Lite у Google, запасной Hydrogen пула (`media.md`).
- **Фолбэк:** `docs/claude/model-fallback.md` (Carbon → Neon → Sol; Luna → Flash у Google → Hydrogen; нативные → Neon пула → GPT).
- **Запас токенов (замер #31):** Carbon, Neon, Hydrogen думают — `out_tokens` даёт `+4000`; служебный JSON при малом `max_tokens` пуст (Carbon/Neon стабильны от 600, Hydrogen от 1000), с запасом — ок.

**`MODELS` в bot.py — единственный источник правды.** Команды, цены, гейтинг по ролям, окна контекста, `/models` — оттуда.
Строки моделей по месту больше не писать.

**С 2026-10-28 пул не отдаёт модели Anthropic** (403 `model_blocked`), Claude убран из бота (ТЗ `docs/claude/tz-no-anthropic.md`,
v2.0.0). Всё ниже про Claude (таблица Claude-моделей, Haiku 5.5, Opus 5.5, ступенчатая цена, thinking/effort) — **история**,
в коде этого нет; Claude-id живут только в `LEGACY_PRICES` для подписей старых строк `usage_log`.

| ключ | id | label | $/MTok in/out (листовая) | cache read | запись | окно | thinking_headroom | роль |
|---|---|---|---|---|---|---|---|---|
| `luna` | `gpt-6-luna` | GPT-6 Luna (`provider: openai`) | 0.10 / 0.50 | 0.1× | 1.25× (`_GPT_MULTS`) | 872K | 2000 | **free (единственная)**, ВСЕ служебные вызовы (`DEFAULT_MODEL_ID`), описание медиа, выжимки обзора |
| `flash` | `gemini-3.8-flash` | Gemini 3.8 Flash | 0.75 / 3.75 (с 2027-01-01 — 1.5 / 7.5) | 0.1× | 1.0× | 1M | 4000 | дефолт платного чата (`PAID_DEFAULT_MODEL_KEY`) |
| `argon` | `gemini-4-argon` | Gemini 4 Argon | 2 / 10 (с 2026-12-01 — 4 / 20) | 0.05× | 1.0× | 1M | 4000 | платный выбор, дневной обзор (`DAILY_REVIEW_MODEL_ID`) |
| `neon` | `gemini-4-neon` | Gemini 4 Neon | 3 / 15 | 0.05× | 1.0× | 1M | 4000 | платный выбор (v2.18.0); дефолтом нигде не стал |

Цены — **листовые (зачёркнутые)** со страницы пула, не со скидкой; кошельки в «виртуальных долларах» по листу. Gemini пул
тарифицирует по официальному прайсу Google («Gemini rates follow the official Google standard paid tier», apitoken.sale/docs#models,
сверка 2026-11-29: Argon, Neon, Flash, кэш 5%/10%, записи кэша нет) — поэтому у `argon`/`flash` те же ступени `price_steps`, что у
`argon_g`/`flash_g` (v2.26.1). GPT сверены там же: Luna 0.10/0.50, Terra 6.1 1/5, Sol 6.1 2/10, кэш и запись 1.25× — совпадают. Gemini на этой
полосе кэш промпта не даёт (`cache_control` → 400): вход каждый раз по полной цене (фактически чтение кэша может быть
неявным — `cached_content`; не гарантировано). Gemini 3.8 Flash и Argon **думают всегда**, токены рассуждений входят в
`usage.output_tokens` — `out_tokens(model, visible)` добавляет запас; без него ответ обрывается.

**Luna (GPT) на этой полосе (с 2026-11-14):** `cache_control` пул не режет (200), но `kwargs_for_model` вычищает его всё равно;
кэш у GPT автоматический, чтение 0.1×, запись 1.25× по таблице пула (тарифицируется ли на `/v1/messages` — не проверено).
`max_tokens` у GPT пул «принимает и игнорирует» — лимит ответ не обрезает; `thinking_headroom` 2000 ставится по-прежнему
(при переходе Luna → Flash запас заменяется на 4000, `kwargs_for_model`). Опора на `stop_reason == "max_tokens"` у дефолтной
модели есть в трёх местах (`api_errors.was_truncated`): извлечение памяти (личное и групповое — только warning в лог) и
`_finish_review` (обзор идёт на Argon, не на Luna): с Luna эти ветки просто не срабатывают, ломать нечему. Окно Luna 872K
(у Lite было 1M): лимиты истории и памяти калиброваны под 200k — не поднимать; у GPT вход >272K тарифицируется ×2 (при текущих
лимитах недостижимо). Картинку на входе Luna принимает (замер 2026-11-14), `/models` показывает её под заголовком «GPT»
(`model_provider`), не «Gemini».

Роли (решения Алексея 2026-10-28 и 2026-11-14, остальное «предложено»): free — Luna без выбора (`FREE_MODEL_KEYS = ("luna",)`; таблица
`chat_free_model` больше не читается и не пишется — выбора нет, строки оставлены на диске); платный дефолт — Flash;
дневной обзор — Argon (нестримовый вывод ≤ 32K, обзор берёт `2200 + 4000`); `restricted` (дорогие, в группе только админам) —
сейчас ни у одной модели нет; режим разработчика — модель чата. Единственная GPT-модель чата — Luna (Terra — фолбэк Flash и
рисование, Шаг 2). `get_chat_model`: free → Luna; paid → `chat_models`, а строка не из реестра (старый Claude до миграции,
убранная Flash-Lite без миграции) → Flash.

Параметры вызова: `aux_params()` и `dialog_params()` возвращают `{}` — ни одна модель пула не принимает `thinking` /
`output_config` (Gemini → 400; у GPT влияние на `/v1/messages` не доказано). Функции остались единой точкой, чтобы
не править ~20 вызовов, если управляемая модель вернётся. Служебные вызовы обязаны оборачивать лимит в
`out_tokens(DEFAULT_MODEL_ID, N)` (запас Luna 2000; у Flash 4000 — иначе ответ обрезается на рассуждениях).

Команды `/haiku /sonnet /opus /fable` — заглушки `cmd_claude_gone` (подсказка выбрать модель в `/models`), на один релиз;
подтверждение `/fable` удалено. Миграция БД `no_anthropic_models` (`db._mig_no_anthropic`, `_run_once`, один раз):
`chat_models` haiku → `gemini-3.1-flash-lite` (id заморожен в миграции), sonnet → flash, opus/fable → argon; `chat_search_mode`
claude → auto; счётчики в лог. Без пути назад. Вторая миграция — `lite_gone` (`db._mig_lite_gone`, 2026-11-14, строго ПОСЛЕ первой):
`chat_models` с `gemini-3.1-flash-lite` → `gpt-6-luna` (точное сравнение; без неё платный чат, выбравший `/lite`, молча уехал бы на
Flash — в 7 раз дороже). На проде затрагивает 0 строк, на стенде и в копиях базы — сколько есть; счётчик в лог. SQL-дефолт
колонки `chat_models.model` — `gpt-6-luna` (только новая база).

Команда `/lite` была заглушкой `cmd_lite_gone` в v2.16.x; с v2.17.0 это снова модель — Flash-Lite напрямую у Google
(`cmd_lite`, раздел «Нативная полоса Google» в конце файла); `/luna` —
`cmd_luna` → `_set_chat_model(..., "luna")`. Luna — дефолт: пробного запроса перед записью нет (условие по `DEFAULT_MODEL_ID`).
`gemini-3.1-flash-lite` лежит в `LEGACY_PRICES` (0.25 / 1.50) — подпись и цена старых строк `usage_log` в `/cost`.

Фолбэк — GPT другого провайдера: `docs/claude/model-fallback.md`. Цены GPT (фолбэк, поиск, Terra для картинок) в
`LEGACY_PRICES`: Luna 0.10/0.50, Terra 1.00/5.00, Sol 2.00/10.00; запись в кэш 1.25× (непроверено на `/v1/messages`).

**Дедуп** (`dedup_memory.py`, `dedup_tui.py`): `MODEL_ALIASES` = luna/flash/argon/neon, дефолт `luna` (запас рассуждений 2000);
`PRICING` — ручная копия `MODELS` (общий модуль `models.py` не заводили — решение за Алексеем, п. 3.2 ТЗ; расхождение ловит
`scripts/test_model_fallback.py::test_dedup_pricing_matches_bot`). Вызов дедупа шлёт только `model`/`max_tokens`/`system`/`messages`
— Luna их принимает (без `thinking`, `output_config`).

---- ИСТОРИЯ (до 2026-10-28) ---

**`LEGACY_PRICES`** (bot.py) — модели с ценой, но БЕЗ выбора пользователем: `claude-haiku-4-5-20251001`
(прошлый `/haiku`, 1 / 5, 0.1×), `claude-sonnet-5`
(прошлый `/sonnet`, 2 / 10, 0.1×), `claude-opus-5`
(прошлый `/opus`, 5 / 25, 0.1× — для подписи старых строк `usage_log` в `/cost`) и
`claude-opus-4-8` (5 / 25, 0.1× — фолбэк safeguards Opus 5.5, см. «Учёт токенов»).
`price_meta(id)` ищет в `MODELS` + `LEGACY_PRICES` (для цены и подписи), `model_meta(id)` — только
в `MODELS` (для выбора/гейтинга). Точная строка Opus 4.8 взята из доков Anthropic; если в логах
всплывёт warning про неизвестную модель — добавить фактическую строку из `response.model`.

Поле `admin_only` из реестра убрано (ТЗ v0.10): гейтинг — «админ ИЛИ paid», кроме Haiku
(`DEFAULT_MODEL_KEY`) — см. `_set_chat_model`. Эффективная модель чата — `get_chat_model(chat_id)`:
free → Haiku, paid → `chat_models` или Sonnet (`PAID_DEFAULT_MODEL_KEY`). `db.get_chat_model_db(chat_id,
default)` теперь отдаёт только сохранённый выбор, без своего дефолта.

Пул `router.apitoken.sale` принимает эти строки — проверено живым запросом 29.07.2026
(плюс старые `claude-sonnet-4-6`, `claude-opus-4-8`, `claude-opus-4-7`). Цены — официальный
прайс Anthropic, прокси даёт скидку сверху; **сверено 2026-09-19** по
[models/overview](https://platform.claude.com/docs/en/about-claude/models/overview) и
[pricing](https://platform.claude.com/docs/en/about-claude/pricing).
**Sonnet 5 / 5.5: цена $2/$10 постоянная** — доки Anthropic прямо говорят, что запланированное
повышение до $3/$15 (1.09.2026) отменено. Старый комментарий в реестре («после 31.08
станет верным само») был ошибкой — цена и так стоит правильно, `/cost` больше не завышает.

`cache_read_mult`, `cache_write_5m_mult`, `cache_write_1h_mult` — поля модели (с 2026-09-23 глобальных
`CACHE_READ_MULTIPLIER`/`CACHE_WRITE_MULTIPLIER` больше нет). Чтение из кэша: 0.1× у Haiku 5.5/Haiku 4.5/Sonnet 5/Opus 5,
0.05× у Opus 5.5 и Sonnet 5.5 (до 2026-10-09 у Sonnet 5.5 по ошибке стояло 0.1× — `/cost` завышал чтение кэша вдвое; старые строки `usage_log` остаются как есть), 0.025× у Fable 5.1. Модель без явного поля — `DEFAULT_CACHE_MULTS` (0.1 / 1.25 / 2.0).

**Prompt caching (v1.1.4)** — как собирается префикс диалога и почему `cache_read` был 0: `docs/claude/prompt-cache.md`.

**Haiku 4.5 → Haiku 5.5 (`claude-haiku-5-5`) — 2026-10-09, ТЗ `feat/haiku-5-5`.** Дефолтная/free-модель и
ВСЕ служебные вызовы. Сверено по докам Anthropic (overview, migration-guide, prompting-claude-haiku-5-5, pricing)
2026-10-09; пул принимает `claude-haiku-5-5` — проверено curl на сервере 2026-10-09 (`end_turn`, `text`, thinking_tokens=0); `anthropic==1.7.0` принимает `thinking=` и `output_config=` именованными аргументами (проверено
mock-транспортом в venv, тело запроса содержит оба). Что важно:
- **Thinking по умолчанию включён** (adaptive, effort `medium`) и тратит `max_tokens`. Служебные вызовы имеют лимиты
  30–512 → без правки ответ был бы пуст. Решение — два хелпера в bot.py, оба смотрят на флаг `"effort": True` в
  записи `MODELS` (у других моделей возвращают `{}`; НЕ через `model_meta` — тот фолбэчит на дефолт и выдал бы чужой
  модели параметры Haiku):
  - `aux_params()` — `thinking={"type":"disabled"}` + `output_config={"effort":"low"}` на ВСЕХ служебных вызовах
    (should_search, rewrite, translate, media_describe, captcha×2, extract_memory, memory_backfill, extract_chat_memory, greet_filter,
    greet) и в `_probe_model`. `disabled` допустим только на low/medium/high (на xhigh/max — 400).
  - `dialog_params(model)` — `thinking={"type":"adaptive"}` + `effort=HAIKU_DIALOG_EFFORT` (env, дефолт `low`;
    допустимы low/medium/high, иначе warning и `low`) на ответах пользователю: диалог (+аварийная обрезка), фото, файл,
    `/search`, `/review`. `thinking_headroom` Haiku = 4000 (стартовое значение, уточнить по `usage_log.thinking` на стенде).
  - Риск из гайда: на `low` рассуждения могут протекать в видимый текст → `HAIKU_DIALOG_EFFORT=medium` в `.env` (нужен
    `docker compose up -d --force-recreate`, `restart` env не перечитывает), без правки кода.
- **Ступенчатая цена.** Промпт >100 000 токенов — in 0.50 / out 2.50 (×5), множители кэша те же. По доке pricing
  («Long context pricing») длина промпта = ВЕСЬ вход: `input + cache write + cache read`; каждый запрос считается
  отдельно. **Это ДОПУЩЕНИЕ, не подтверждённый факт:** дока явно говорит только «prompts over 100,000 tokens cost more»;
  фразу про учёт cache read/write содержал WebFetch-вывод страницы pricing, но ручная перепроверка её не нашла.
  Формула консервативна (при ошибке `/cost` списывает больше, не меньше); юнит-тест проверяет только её, не расчёт
  Anthropic. Сверить с реальным счётом при первом входе >100k. В записи
  модели: `tier_threshold/tier_in/tier_out`, учтено в `calc_llm_cost`; `_track_response` пишет `warning`, если вход
  Haiku >100k. Лимиты памяти/истории НЕ поднимали — прежняя причина (инцидент 2026-07-26) + ×5 выше 100k.
- Токенизатор даёт ~+30% токенов на тот же текст; изображения — тарифицируются в более высоком разрешении (до ~2.5× токенов
  на крупном фото; касается `media_describe`). Экономия ожидается ~7–8×, а не 10× (проверить по `usage_log`).
- Отказы: у Haiku 5.5 safety-классификаторы без fallback (`stop_reason="refusal"`), повтор даёт тот же отказ. Диалог
  отвечает пользователю (`bot.py` «Отказалась отвечать…»); служебные вызовы трактуют пустой текст как «нечего делать»
  (should_search → нет поиска, память → ничего не пишем, rewrite → без повтора). Закрыто попутно: `draw_translate` при
  пустом ответе рисует по исходному тексту, `captcha_gen` — запасной вопрос.
- Миграция `chat_models`: `claude-haiku-4-5-20251001` → `claude-haiku-5-5` (точное сравнение, идемпотентна, проверена на
  временной БД). Именно UPDATE, а не DELETE: запись Haiku в платном чате — осознанный `/haiku`, удаление молча перевело бы
  чат на дорогой Sonnet. `_mig_defaults` (`billing_defaults`) — одноразовая, не трогали. SQL-дефолт колонки — 5.5.
- `WA_AUX_MODEL` (whatsapp.py), `MODEL_ALIASES`/`PRICING`/`TIERS`/`AUX_PARAMS` (dedup_memory.py) синхронизированы;
  в dedup цена теперь считается по запросу (ступень зависит от каждого запроса, а не от суммы). Диалог WhatsApp идёт на
  Sonnet (`WA_MODEL`), ему параметры Haiku не нужны.
- Откат: вернуть запись `MODELS["haiku"]` на `claude-haiku-4-5-20251001` (цены 1/5, окно 200k, headroom 0, убрать `effort` и
  `tier_*`) — хелперы вернут `{}`, параметры уйдут сами. Миграцию `chat_models` назад придётся делать руками.

**Opus 5 → Opus 5.5 (`claude-opus-5-5`) — 2026-09-23, ТЗ `feat/opus-5-5`.** Стенд пройден 2026-09-23 по
`docs/claude/staging-checklist-opus-5-5.md`: пул принимает `claude-opus-5-5`, `response.model`
совпадает с таблицей цен (warning'ов «нет в таблице цен» не было), миграция и `/cost` — ок. `MODELS["opus"]`,
`/opus`, `DAILY_REVIEW_MODEL_ID` (берётся из `MODELS["opus"]`), `_probe_model` (получает id из
реестра), справка — на 5.5. Миграция `chat_models` — в `init_db()` (точное сравнение
`WHERE model='claude-opus-5'`, не `LIKE`). Особенности 5.5, которые касаются бота:
thinking выключить НЕЛЬЗЯ (`{type: "disabled"}` и `budget_tokens` → 400) — в коде параметра
`thinking` нет нигде, это ок; дефолтный effort у 5.5 — `medium` (у Opus 5 был `high`), бот
effort не задаёт; forced `tool_choice` (`any`/`tool`) → 400 — в коде не используется; thinking
тратит `max_tokens`, текст ответа извлекается только `response_text()` — перебором блоков.

**Sonnet 5 → Sonnet 5.5 (`claude-sonnet-5-5`) — 2026-10-04, ТЗ `feat/sonnet-5-5`**, по образцу Opus.
Пул принимает строку (проверено). Цена $2/$10, кэш 0.1× / 1.25× / 2× — как у Sonnet 5 (сверено с pricing на
2026-10-04). `MODELS["sonnet"]`, `WA_MODEL` (whatsapp.py), `MODEL_ALIASES`/`PRICING` в `dedup_memory.py` — на 5.5;
`claude-sonnet-5` остался в `LEGACY_PRICES` и `PRICING` для старых строк `usage_log`. Миграция `chat_models` —
точное `WHERE model='claude-sonnet-5'` (идемпотентна, проверена на временной БД); `claude-sonnet-4-%` теперь
мигрируют сразу в 5.5. Таблицы цен в bot.py и dedup_memory.py дублируются — сверены построчно, в общий
модуль не выносили.

**`max_tokens` на модели чата — только через `out_tokens(model, visible)`** = бюджет на видимый
ответ + `MODELS[...]["thinking_headroom"]` (Haiku 5.5 — 4000 для диалога, Sonnet/Opus/Fable 8000; Sonnet 5.5 — тот же запас, что у 5). Найдено на стенде
2026-09-23: `/review` с `max_tokens=500` на Opus 5.5 → `stop_reason=max_tokens blocks=['thinking']`,
весь лимит ушёл на thinking, текста ноль. Касается всех вызовов на `get_chat_model` /
`DAILY_REVIEW_MODEL_ID` (диалог, фото, документ, `/search`, `/review`, дневной обзор). Служебные
вызовы на Haiku — голые числа, но с `**aux_params()` (thinking выключен). Запас сам не стоит денег,
длину видимого текста держит промпт + `trim_to_last_sentence`.

**Fable 5 → Fable 5.1 (`claude-fable-5-1`) — сделано 2026-09-19.** Пул `router.apitoken.sale`
подтверждён живым запросом (200 на `claude-fable-5-1`, `claude-sonnet-5` в той же
проверке — тоже 200). `MODELS["fable"]` теперь на `claude-fable-5-1`, миграция
`chat_models` — в `init_db()` (idempotent `UPDATE ... WHERE model='claude-fable-5'`),
`dedup_memory.py` (`MODEL_ALIASES`/`PRICING`) синхронизирован.

- `model_meta(model_id)` → метаданные по API-строке; неизвестная модель → дефолт,
  без исключения (в `chat_models` могли остаться строки прошлых поколений).
  В `/cost` такая модель помечается «нет в реестре» — иначе цифра выглядела бы точной.
- `db.get_chat_model_db / set_chat_model_db`, обёртка `get_chat_model(chat_id)` в bot.py.
- **Окна: у Haiku 5.5 и пятого поколения 1M, но лимиты памяти/истории калиброваны под 200k —
  не поднимать их, ссылаясь на 1M.** Дефолт остаётся Haiku; поднять потолок значит вернуть июльский
  инцидент всем на `/haiku`, а у Haiku 5.5 вход >100k ещё и в 5 раз дороже.
  См. «Потолок на чтении» в `docs/claude/memory.md`.
- **Служебные вызовы — ТОЛЬКО `DEFAULT_MODEL_ID` (Haiku) и всегда с `**aux_params()`, без исключений** (правило
  Алексея, 2026-09-19): капча, `should_search`, перевод промпта рисования,
  `greet_new_member`, извлечение памяти (и `extract_memory` в личке, и
  `extract_all_participants_memory` в группе — раньше `extract_memory` в личке шёл на
  Sonnet «осознанно, аналитическая задача»; это решение отменено, теперь единообразно
  Haiku, срабатывает каждые 10 сообщений и не должно платить по цене Sonnet/Opus).
  `cmd_review` — это ОТВЕТ пользователю (уходит в чат), не служебный вызов, поэтому модель
  чата (`get_chat_model`). `daily_chat_review` с ТЗ v0.10 — ОСОЗНАННОЕ исключение: всегда Opus
  (`DAILY_REVIEW_MODEL_ID`), платная фича paid-групп (`docs/claude/billing.md`). **Второе осознанное исключение (v2.13.0):** выбор «сувениров»
  `/forget` (`pick_forget_keepsakes`, `docs/claude/memory.md` → «`/forget`») — в платном чате Argon (`FORGET_PICK_MODEL_ID` рядом с
  `DAILY_REVIEW_MODEL_ID`, модель чата не учитывается), в free `DEFAULT_MODEL_ID`; `label="forget"`. Не хардкодить
  `MODELS["..."]["id"]` в новых вызовах — служебный вызов берёт `DEFAULT_MODEL_ID`,
  ответ пользователю — `get_chat_model(chat_id)`. Исключение — `_probe_model`: он по
  своей природе обязан тестировать ИМЕННО ту модель, на которую переключаются
  (`/haiku /sonnet /opus /fable`), это не подпадает под классификацию «служебный/ответ».
- whatsapp.py собственного реестра `MODELS` не имеет, но своих моделей теперь две
  константы: `WA_MODEL = "claude-sonnet-5-5"` (ответы пользователю, было
  `claude-sonnet-4-6` → `claude-sonnet-5` 2026-09-19 → 5.5 2026-10-04, тот же ID, что и `/sonnet` в bot.py) и
  `WA_AUX_MODEL = "claude-haiku-5-5"` + `WA_AUX_PARAMS` (служебные `should_search`/
  `extract_memory`, тот же принцип «служебное — только Haiku»). Появится третья точка
  с похожей логикой — тогда осмысленно выносить `MODELS` в общий модуль.

## Gemini как модели чата (v1.9.0, ТЗ `feat/gemini-models`)
> Историческая секция. С 2026-11-14 `/lite` (Gemini 3.1 Flash-Lite) убрана пулом — вместо неё `/luna` (GPT-6 Luna), см. таблицу вверху файла.
`MODELS` содержит три записи с `"provider": "gemini"`: `/argon` = `gemini-4-argon` ($2/$10), `/flash` =
`gemini-3.8-flash` ($0.75/$3.75), `/lite` = `gemini-3.1-flash-lite` ($0.25/$1.50), окно 1M, `thinking_headroom` 4000,
без `effort`/`restricted`. `model_provider(id)` → `anthropic|gemini|openai` (флаг в записи цены, иначе префикс `gemini*`).
- Вызов идёт через ту же Anthropic-полосу (`/v1/messages`) и те же обёртки; `kwargs_for_model` чистит параметры
  (без `thinking`/`output_config`/`tools`/`cache_control`, запас на рассуждения уже в `out_tokens`). `dialog_params` и
  `aux_params` для них `{}`. Служебные вызовы и дневной обзор от выбора модели чата не зависят.
- **Явного кэша промпта нет** (`cache_control` режется — пул отвечает 400), но неявный кэш Google иногда срабатывает
  (`cache_read_input_tokens` > 0, `prompt-cache.md`): цена входа на 5–10k system — по прайсу, со скидкой на попавшую в кэш
  часть. Множитель записи 1.0 непроверен.
- **Argon прошёл Шаг 0 на стенде 2026-10-24** (`model-fallback.md`): текст, system, картинка, транскрипт, стрим, нестримовый
  `max_tokens=32000`. `check_fallback_models` на старте предупреждает, если Gemini-моделей нет в каталоге пула.
- Обратный фолбэк Gemini → Claude — `model-fallback.md`.
- **Free:** доступны Haiku и Lite (`FREE_MODEL_KEYS`). Выбор free хранится в `chat_free_model` (НЕ в `chat_models`:
  его в free не трогаем, прошлый платный выбор возвращается при пополнении); `get_chat_model` в free = запись
  `chat_free_model` (если это Haiku/Lite), иначе Haiku. Остальным моделям не-админ в free получает «доступно в платном режиме».
  Кто переключает — как в paid. Проба (`_probe_model`) перед записью — для всего, кроме Haiku. Админ, выбирающий в free-чате
  платную модель, пишет `chat_models` как раньше («включится после пополнения»).
- **Деньги free:** Lite ($0.25/$1.50) дороже Haiku 5.5 ($0.10/$0.50) в 2,5–3 раза и без кэша промпта, у Haiku кэш есть —
  реальная разница на чат больше прайсовой. Free-чаты платит Алексей; замер на стенде (10 одинаковых сообщений Haiku vs Lite)
  — в чек-листе `staging-checklist-gemini-models.md`.

## Команды и гейтинг
Все четыре (с v1.9.0 — семь: плюс `/argon /flash /lite`) — через общий `_set_chat_model(update, context, key)`, где `key` — ключ
реестра, а не API-строка.
- **`restricted` (с v1.3.0): `/opus` и `/fable` (и `/bananapro` — `docs/claude/images.md`) в ГРУППЕ переключают только
  админы бота и админы этой группы (`can_change` → `is_chat_admin`, `docs/claude/settings.md`); в личке — сам пользователь платного чата;
  чужой чат по `chat_id` — только админ бота (как раньше). До этого гейтинг был только по тарифу — любой участник платной
  группы мог включить Fable. Чаты, уже стоявшие на Opus/Fable, остаются; обычный участник может уйти с них на
  `/sonnet`/`/haiku`, но вернуться не может.** `/models` показывает «(админы)» у таких строк и секцию «Генерация
  картинок» (`IMAGE_PROVIDERS` с ценами `image_price_text`).
- Гейтинг: не-Haiku — админу или платному чату, иначе отказ «доступно в платном режиме»
  с ценой, а не молчанием (раньше — `admin_only` в реестре). `/fable` в paid просит повтор
  в течение 2 минут (`_fable_pending`), см. `docs/claude/billing.md`.
- **Без аргумента → текущий чат, доступно всем.** С аргументом `/opus -1001109809707` →
  указанный чат, **ТОЛЬКО АДМИНУ**: иначе любой участник менял бы модель в чужом чате,
  зная только ID. Раньше аргумент читался лишь из лички и вся команда была admin-only.
- Аргумент валидируется: не парсится в int → подсказка по формату; чата нет в
  `allowed_chats` → предупреждение, но запись разрешена (чат мог ещё не попасть в таблицу).
- В ответе всегда имя + ID чата, чтобы админ не переключил не тот.
- **Перед записью — пробный запрос** (`_probe_model`, `max_tokens=1`, «hi») через
  `call_claude`. Не прошёл → «модель сейчас недоступна», в БД НЕ пишем. 529 при этом
  ретраится и не выглядит как «модели не существует» (для 404 отдельная фраза).
- `/models [chat_id]` — список с ценами и окном, `▸` = эффективная модель чата, режим
  (платный/бесплатный), пометка «(платный режим)» у недоступных в free. С v1.9.0 — два блока (Claude, Gemini),
  внизу строка «Поиск: <режим> (сейчас: <провайдер>)» (`_search_status_line`), цены — «прайс провайдера».

## Учёт токенов
С ТЗ v0.10 учёт пишется в таблицу `usage_log` (не в память) — подробности схемы, `billed`,
`usage_ctx`, `label` — `docs/claude/billing.md`. Здесь — то, что относится к самой формуле цены.

`_track_response(model, response, label)` вызывается ВНУТРИ обёрток `call_claude()` и
`sync_create()`, а НЕ по месту — новый вызов API попадает в учёт автоматически, ручной
учёт по месту вернёт двойной счёт. Стоимость — `calc_llm_cost(model, inp, out, cache_write_5m,
cache_write_1h, cache_read)` (без наценки; `PRICE_MARKUP` применяет `_record_usage`).

**Цена — по фактической модели (`response.model`), не по запрошенной** (`_billed_model`): Opus 5.5
может прозрачно отдать запрос другой модели при срабатывании safeguards. В `usage_log.model`
пишется та же фактическая. Модели из ответа нет в `price_meta` → цена по запрошенной +
`logger.warning` с обеими строками (один раз на пару за процесс, `_unknown_model_warned`).

**Подстраховка разбивки:** если `cache_creation.ephemeral_5m + ephemeral_1h` меньше `cache_creation_input_tokens`,
остаток считается как 5m (`_track_response`). Нужна для СТРИМА с серверным поиском: там разбивка остаётся нулевой
от `message_start` (см. `docs/claude/native-search.md`, «Грабля учёта»).

**Запись в кэш — раздельно по TTL:** `usage.cache_creation.ephemeral_5m_input_tokens` ×
`cache_write_5m_mult`, `ephemeral_1h_input_tokens` × `cache_write_1h_mult`. Нет `cache_creation` в
ответе — весь `cache_creation_input_tokens` считается как 5m. В `usage_log.cache_write` по-прежнему
пишется сумма (разбивка не хранится — цена уже заморожена в `cost_usd`).

**`usage_log.thinking`** (с 2026-09-23) — `usage.output_tokens_details.thinking_tokens`, ВХОДИТ в
`output` (не прибавлять к нему), только для видимости доли thinking. `/cost <chat_id>` показывает
«(из них thinking N)». Старые строки — 0.

**Carbon с `thinking` budget 1024: `thinking = 0` в `usage_log` — верное значение, не потерянное поле** (замер #36, 2026-12-02, `docs/claude/bench/2026-12-02-leak-report.md`).
Пул отдаёт блок `thinking` с пустым текстом и подписью, а `usage.output_tokens_details` не присылает вовсе (ни в теле ответа, ни после разбора SDK). Carbon при этом бюджете
почти не рассуждает: `output_tokens` ≈ длина текста (в среднем ~118 токенов) против ~760 токенов рассуждений у Carbon без `thinking` (поле там приходит). Neon отдаёт
краткое английское резюме и `thinking_tokens` всегда. Вывод: по `usage_log.thinking` долю рассуждений у Carbon не оценить, смотреть на `output`.

**Кэш обязателен в формуле (найдено и починено в v0.11.7):** пул автоматически кеширует любой
достаточно большой вход. `usage.input_tokens` при этом почти пустой (единицы токенов), а реальный
вес — в `cache_creation_input_tokens`/`cache_read_input_tokens`; порядок занижения без них
подтверждён живьём в `dedup_memory.py`: 40690 символов входа → `input_tokens=2`,
`cache_creation_input_tokens=16186` — порядки, не проценты. Множители — поля модели (см. таблицу
выше), дефолт — `DEFAULT_CACHE_MULTS`.
**После деплоя/рестарта в `/cost` видна волна `cache_read = 0` — это не поломка.** Якоря окна истории
(`_HISTORY_ANCHORS`) живут в памяти процесса: после рестарта у каждого чата один промах кэша на первой
реплике (`cache_write` ≈ вся история), дальше чтение возвращается. Подробности — `prompt-cache.md`.
До ТЗ v0.10 счётчик жил в памяти и сбрасывался рестартом (`token_usage`, `_track_tokens` — удалены);
старые цифры не восстановить, история копится с момента деплоя. Подробнее про кеширование —
`docs/claude/open-tasks.md` (раздел про `dedup_memory.py`).

## Миграция chat_models
В `init_db()`, идемпотентная, вместе с остальными:
`UPDATE chat_models SET model='claude-sonnet-5-5' WHERE model LIKE 'claude-sonnet-4-%'`
(с 2026-10-04 сразу на 5.5) и то же для `claude-opus-4-%` → `claude-opus-5-5` (с 2026-09-23 сразу на 5.5). Плюс
`UPDATE chat_models SET model='claude-opus-5-5' WHERE model='claude-opus-5'` (точное сравнение) и `... SET model='claude-sonnet-5-5' WHERE model='claude-sonnet-5'` (с 2026-10-04).
`chat_models` — единственное место выбора модели, оно же хранит «прошлый платный выбор» для
возврата из free (free-режим таблицу не трогает). `usage_log` НЕ мигрируется: это история,
`cost_usd` заморожен при вставке, старые строки Opus 5 остаются по $5/$25. Строки Haiku 4.5 в `usage_log` тоже остаются (цена 1/5 заморожена; подпись — через `LEGACY_PRICES`).
В `chat_models` Haiku 4.5 мигрируется в 5.5 (`UPDATE ... WHERE model='claude-haiku-4-5-20251001'`, с 2026-10-09).

## Замеры пула 2026-10-28 (ТЗ `docs/claude/tz-no-anthropic.md`, Шаг 0)

Прогон 1 — 28.10 ~19:20 Berlin, `scripts/bench_pool.py --images`, 3 прогона на точку, медиана. Сырой вывод —
`docs/claude/bench/2026-10-28-1921.txt`. **Один прогон; скорость пула за сутки менялась в 3–4 раза — решать после
второго прогона в другое время.** Claude: 403 `model_blocked` на все три. `gemini-3.6-flash` (голос) в каталоге НЕТ.

Полоса бота `/v1/messages` (anthropic SDK), вопрос в характере Клодушки:

| Модель | Первый токен, с | Весь ответ, с | Стрим | JSON-служебка (max_tokens=300) | Листовая цена in/out |
|---|---|---|---|---|---|
| gemini-3.1-flash-lite | 0.74 | 1.10 | да | OK, 1.0 с | 0.25 / 1.50 |
| gemini-2.5-flash-lite | 0.91 | 1.33 | да | OK, 0.9 с | 0.10 / 0.40 |
| gemini-2.5-flash | 0.91 | 1.29 | да | OK, 0.8 с | 0.30 / 2.50 |
| gemini-3-flash-preview | 2.97 | 3.13 | нет | **обрыв** (думает ~290 ток.) | 0.50 / 3.00 |
| gemini-3.8-flash | 4.99 | 5.03 | нет | **обрыв** (думает ~290 ток.) | 0.75 / 3.75 |
| gemini-4-argon | 3.43 | 5.33 | да | OK, 2.4 с | 2.00 / 10.00 |
| gpt-6-luna | 2.9 | 3.01 | нет | OK, 6.7 с | 0.10 / 0.50 |
| gpt-5.6-luna | 3.19 | 3.30 | нет | OK, 5.3 с | 0.20 / 1.20 |
| gpt-6.1-terra | 1.43 | 3.31 | да | OK, 2.2 с | 1.00 / 5.00 |
| gpt-6.1-sol | 2.87 | 5.63 | да | OK, 2.6 с | 2.00 / 10.00 |
| gpt-6-sol | 2.78 | 5.38 | да | OK, 2.7 с | 2.00 / 10.00 |
| gpt-6-astra | 2.56 | 7.01 | да | OK, 3.4 с | 10.00 / 50.00 |

- Все GPT и Gemini принимают `/v1/messages` (вариант A ТЗ). Для GPT эта полоса не медленнее `chat/completions` и
  `responses` (Terra: 3.3 / 7.8 / 3.9 с); у Gemini все три полосы ~одинаковы.
- `cache_control`: GPT — 200, Gemini — 400 (как и раньше). Вызов функции (`tools`) — все модели вызвали.
- «Обрыв» у 3.x Flash — это лимит 300 при обязательном thinking, в боте лечится запасом `thinking_headroom` (с
  2026-10-28 бенч проверяет и с запасом). Lite и 2.5 почти не думают.
- Характер (субъективно, по 1 ответу): Gemini заметно ироничнее и ближе к Клодушке, GPT суше, шутка в конце фразы.
- Картинка на входе: в прогоне 1 тестовый PNG был битым (ошибка скрипта) — **не проверено**, исправлено для прогона 2.
- Генерация: GPT Image 2 / Flare / Sunburst — 21–23 с, `usage` = 30 вход + 515 выходных image-токенов (≈ $0.015 по
  листовой $30/1M — приблизительно; в боте плоские $0.02, т.е. не занижено). Terra через `/v1/responses` +
  `image_generation` — 23 с, `quality: low`, `size: 1374x1145`, PNG; в `usage` только текст (2242/62) — цена самой
  картинки по-прежнему неизвестна.

Прогон 2 — 28.10 ~20:44 Berlin (через ~1.5 ч после первого, т.е. тот же вечер — разброс по времени суток
по-прежнему не измерен), `--lanes messages`, сырой вывод `docs/claude/bench/2026-10-28-2044.txt`:
- Время на `/v1/messages` — в пределах разброса прогона 1 (весь ответ): Lite 1.28, 2.5 Flash 1.03, 2.5 Flash-Lite
  1.30, 3-flash-preview 3.02, 3.8 Flash 3.34 (в прогоне 1 — 5.03), Argon 5.41, Terra 3.37, Sol 6.1 5.19, Sol 6 5.04,
  Astra 6.94, Luna 4.19, Luna 5.6 2.90. Стрим — как в прогоне 1.
- **Картинка на входе (64×64 PNG, красная) — все 12 моделей ответили верно.** Фото-хендлер на выбранных моделях работает.
- JSON-служебка с запасом +4000 токенов: 3-flash-preview и 3.8 Flash — OK (659 и 432 выходных токена вместе с
  рассуждениями). Без запаса — обрыв, как и ожидалось.
- Аудио (нативный `generateContent`, 1 с тишины `audio/wav`): `gemini-3.6-flash` — 404 (модели нет), Lite / 2.5
  Flash-Lite / 2.5 Flash — 200, ответ «тишина» (не галлюцинация, в отличие от 3.6-flash в 08.2026). **OGG/Opus из
  Telegram не проверялся** — бенч шлёт WAV.

## Замеры пула 2026-11-14 (ТЗ `docs/claude/tz-lite-gone.md`)

Пул убрал `gemini-3.1-flash-lite`, `gemini-2.5-flash-lite`, `gemini-2.5-flash`, `gemini-3-flash-preview` (404 на всех полосах,
~13:00 Berlin). В каталоге `GET /v1/models` — 20 моделей: живые Gemini `gemini-3.8-flash`, `gemini-4-argon` и новые
`gemini-4-hydrogen`, `gemini-4-carbon`; `gemini-3.6-flash` отсутствует по-прежнему; Claude — 403 `model_blocked`. Сырые выводы:
`docs/claude/bench/2026-11-14-1525.txt` (`/v1/messages`, 3 прогона на точку, картинка и инструменты) и
`docs/claude/bench/2026-11-14-1531-gemini.txt` (Gemini по обеим полосам). Скрипт — `scripts/bench_pool.py` (под новый каталог).

Прогон 15:25 Berlin, полоса `/v1/messages`, вопрос в характере Клодушки (медиана 3 прогонов):

| Модель | Весь ответ, с | JSON-служебка (max_tokens=300) | Картинка на входе | `cache_control` | Листовая цена in/out |
|---|---|---|---|---|---|
| gpt-6-luna | 5.18 | OK, 3.0 с, 66 вых. токенов | да («Красная») | 200 | 0.10 / 0.50 |
| gpt-5.6-luna | 4.05 | OK, 3.4 с | да | 200 | 0.20 / 1.20 |
| gpt-6.1-terra | 3.99 | OK, 3.3 с | да | 200 | 1.00 / 5.00 |
| gpt-5.6-terra | 4.70 | OK, 3.0 с | да | 200 | — |
| gpt-6.1-sol | 5.39 | OK, 4.4 с | да | 200 | 2.00 / 10.00 |
| gpt-6-sol / gpt-5.6-sol | 3.15 / 3.27 | OK | да | 200 | — |
| gpt-6-astra | 5.65 | OK, 3.9 с | да | 200 | — |
| gemini-3.8-flash | 4.63 (761 вых. токен на ответ) | обрыв без запаса, OK с запасом +4000 (2.4 с) | да (ответ с оговоркой) | **400** | 0.75 / 3.75 |
| gemini-4-hydrogen | 6.42 (1262 вых.) | пусто без запаса, OK с запасом | пусто | **400** | не измерена |
| gemini-4-carbon, gemini-4-argon | — | 529 `Overloaded` | — | — | — |

- Luna на `/v1/messages` отвечает за ~5 с (28.10 было 3.0 с — разброс пула по времени суток большой), JSON-служебку отдаёт с
  первого раза и без запаса, картинку на входе принимает; `reasoning` в ответе не виден. Поэтому служебные вызовы и free
  переведены на неё (`DEFAULT_MODEL_KEY = "luna"`): Flash думает всегда (~300+ токенов рассуждений на вызов) и на тех же
  токенах за 14 дней обошёлся бы ≈ $20 против ≈ $1.7 у Luna и $4.42 у Lite (оценки по токенам, не замер).
- **Не измерено: Carbon, Argon, голос и нативная полоса `generateContent`.** Gemini в пуле лежал (`/v1/messages` — 529,
  нативная — 503) с ~15:27 Berlin на обоих прогонах; первый прогон успел снять только Flash и Hydrogen. Голос на
  `gemini-3.8-flash` (OGG/Opus из Telegram) на живом пуле не проверен — шаг стенда `staging-checklist-lite-gone.md`.
- Аудио принимает только Gemini через нативный `generateContent`; у GPT `input_audio` → 400 на `chat/completions` и
  `responses`, `/v1/audio/transcriptions` → 404 (проверено 2026-11-14) — запасного провайдера у голоса в пуле нет. С v2.16.2 запасной — прямой Google API
  (`gemini-3.1-flash-lite`, ключ `GEMINI_API_KEY`, метка `voice_fallback`, прайс Google $0.25 / аудио $0.50 / выход $1.50) —
  `docs/claude/media.md`.
- Hydrogen и Carbon в бот **не добавлены** (решение Алексея 2026-11-14), вопрос — в `open-tasks.md`.

## Нативная полоса Google (v2.17.0, `feat/google-native`, 2026-11-15)

Зачем: когда Gemini в пуле лежит, платные чаты отвечают через GPT-фолбэк (Sol/Terra) — по оценке Алексея, не дотягивает по
юмору и звучит «как ChatGPT». Поэтому те же модели можно выбрать напрямую у Google, мимо пула.

| Команда (ключ `MODELS`) | id (в `chat_models`, `usage_log`, `response.model`) | Модель у Google | Цена в боте, $/MTok |
|---|---|---|---|
| `/argon_g` | `google-direct/gemini-4-argon` | `gemini-4-argon` | 2.2 / 11 (с 2026-12-01 — 4.4 / 22) |
| `/flash_g` | `google-direct/gemini-3.8-flash` | `gemini-3.8-flash` | 0.825 / 4.125 (с 2027-01-01 — 1.65 / 8.25) |
| `/lite` | `google-direct/gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` | 0.275 / 1.65 |
| `/neon_g` | `google-direct/gemini-4-neon` | `gemini-4-neon` | 3.3 / 16.5 (без ступеней по датам) |

- **Цена = прайс Google × `GOOGLE_NATIVE_MARKUP` (1.10)**, решение Алексея. Прайс сверен на странице Google 2026-11-15; у Argon и
  Flash он со сроком (акционная цена до 30.11 / 31.12, потом вдвое) — ступени в поле `price_steps`, читать ТОЛЬКО через
  `effective_price(meta)` (дата по Берлину; `calc_llm_cost` и `/models` уже через неё). До подорожания прайс Google равен
  листовой цене пула в `MODELS`. Кэш у Google только неявный: `cachedContentTokenCount` → `cache_read`, доля — как в прайсе
  (Argon 5%, Flash и Lite 10%). Ступень >200k токенов у Google для этих моделей не заявлена.
- **Только платный режим** (free — всегда Luna), права — общий `can_change("model")`; перед записью — обычная проба `_probe_model`.
- **Вызов**: `_messages_create(sdk_client, kwargs)` — единственное место, где уходит запрос модели. Нативная модель
  (`is_native_model`, флаг `native` в `MODELS`) → `google_native_create`, остальные → SDK пула. Адаптер переводит kwargs
  `messages.create` в `generateContent` (`google_native_payload`: system-блоки → `systemInstruction`, соседние реплики одной роли
  склеиваются, картинки → `inline_data`) и возвращает объект в форме ответа SDK (`google_native_response`: `content`, `usage`,
  `model` = id с префиксом `google-direct/`, `stop_reason`). Поэтому обёртки, `response_text`, учёт (`_track_response`) и разбор ошибок
  не менялись. Ошибки Google превращаются в настоящие исключения SDK (`client._make_status_error`): 429/5xx/сеть — ретрай и
  фолбэк, 400 — нет; «token count exceeds» → маркер `prompt is too long` (лечится обрезкой истории).
- **Safety-блок**: `promptFeedback.blockReason` или `finishReason` SAFETY/PROHIBITED_CONTENT/… без текста → 400 с маркером
  `blocked by provider safety policy` → штатное самовосстановление (`docs/claude/safety-unblock.md`). `safetySettings` не
  задаём — действуют умолчания Google.
- **Фолбэк ОТ нативных** — та же модель через пул, затем GPT последним звеном (`FALLBACK_CHAINS`: `google-direct/gemini-4-argon` → `gemini-4-argon` → `gpt-6.1-sol`,
  `google-direct/gemini-3.8-flash` → `gemini-3.8-flash` → `gpt-6.1-terra`, `google-direct/gemini-3.1-flash-lite` → `gemini-3.8-flash` → Terra), до двух переходов
  с v2.21.0 (`docs/claude/model-fallback.md`); дневной обзор на Argon у Google — `max_hops=1`, GPT в его цепочке нет. С 2026-11-19 есть и фолбэк НА нативные: Gemini пула и Luna → та же/Flash модель у Google (пул выключил Gemini,
  решение Алексея; `docs/claude/model-fallback.md`). Ошибки Google 401/402/403/429 — всегда повод для перехода (ключ/предоплата/биллинг/квота), 400 — по признаку ключа/биллинга. Если лежат все звенья — ошибка последнего.
- **Ключ и деньги**: `GEMINI_API_KEY` (тот же, что у banana и запасного голоса); расход идёт со счёта Google, не с баланса пула.
  Лимиты запросов ключа Google (RPM/TPM) не проверялись.
- **Дневной обзор — через нативную полосу** (с 2026-11-15, `DAILY_REVIEW_MODEL_ID` = `google-direct/gemini-4-argon`).
- **Не через нативную полосу**: служебные вызовы (Luna), «сувениры» `/forget` (Argon пула), поиск (GPT пула).
- **Замер 2026-11-15** (адаптер из ветки, контейнер прода, system ~2.5k токенов + картинка): Lite 1.2 с, Flash 4.8 с, Argon 10 с;
  короткая проба без system на Argon — 33 с. Таймаут `GOOGLE_NATIVE_TIMEOUT` = 180 с.
- Тесты — `scripts/test_google_native.py`.

### Gemini 4 Neon (v2.18.0, `feat/neon`, 2026-11-19)

Модель Google «для кода и сложных рассуждений»; платный выбор `/neon` (пул) и `/neon_g` (напрямую), дефолтом нигде не стала
(ни free, ни служебка, ни обзор, ни `/dev`). `restricted` нет — в группе переключают как Argon.
- **Цена Google** (https://aistudio.google.com/docs/pricing, сверка 2026-11-19): вход $3.00, выход $15.00 (рассуждения включены),
  неявный кэш $0.15 (доля 0.05); акции со сроком и ступени >200k токенов у Neon не заявлены. Страница прочитана не целиком
  (последние ~16k из 116k знаков). Проверка по Argon на той же странице — $2/$10 до 30.11.2026, потом $4/$20 — сошлась.
  В боте: `_gprice(3.0)`/`_gprice(15.0)` = $3.3 / $16.5.
- **Цена пула $3 / $15 — сверена 2026-11-29** со страницей пула `apitoken.sale/docs#models` (раньше была оценка ниже).
- *История:* на страницах apitoken.sale (`/`, `/plans`, `/models`) Neon и Argon тогда не были названы.
  Выведена по каталогу `GET /v1/models` (вход 1.20, выход 6.00, кэш 0.06 за MTok) и соотношению у Argon (каталог 0.80/4.00 при листовой 2/10 — ×0.4).
  **Сверить, когда появится прайс пула** (решение Алексея); правка — `MODELS["neon"]` и `dedup_memory.PRICING`.
- **Замер 2026-11-19**: пул — окно 1 048 576, выход 65 536; пул в этот день отключил Gemini целиком (400 «currently unavailable»),
  поэтому `/neon` не проходит пробу — команда честно откажет, фолбэк (v2.17.1) уйдёт на `/neon_g`. Google напрямую — ответ в
  характере 6–9 с, JSON-служебка 4.5 с; думает всегда (~400–550 токенов рассуждений даже на короткую реплику, `thoughtsTokenCount`,
  оплачиваются как выход).
- **Стенд 2026-11-19** (контейнер `claudushka-test` на `feat/neon`, прогон изнутри контейнера: настоящие `cmd_models`/`cmd_neon*`/
  `call_claude`, запись выбора в БД подменена; Telegram-чат вживую не проходили): `/models` — обе строки с ценами $3/$15 и
  $3.3/$16.5; справка (`USER_HELP` и `ADMIN_HELP`) с `/neon` и `/neon_g`; `/neon_g` — проба прошла, выбор записан;
  диалог на Neon (Google) — ответ в характере, `usage_log` — цена по `calc_llm_cost` сходится вручную, метка `dialog`, рассуждения
  437 токенов; `/neon` — отказ пробы (пул отдаёт 400 на Gemini), модель не записана; фолбэк пул-Neon → Neon у Google сработал,
  метка `dialog_fallback`; free `/neon` — отказ «доступно в платном режиме». Текст отказа `/neon` при 400 пула общий («запрос не
  прошёл: он API не понравился») — не про «модель выключена»; поведение прежнее, как у Argon.

## Замеры 2026-11-29 (issue #13, стенд, `scripts/bench_pool.py --lanes messages,native --runs 2` + `scripts/bench_pool_extra.py`)

Сырые выводы — `docs/claude/bench/2026-11-29-pool.txt` и `…-pool-extra.txt`. Прод не трогали, бот не менялся. Расход замера ≈ $1–2 (оценка по токенам;
в `usage_log` он не пишется, точную сумму — по счетам пула и Google).

**Голос OGG/Opus** (синтезированная фраза 24 КБ, `audio/ogg`, как из Telegram; 4 ключевых слова в эталоне, цифры «17» вместо слов — норма):
- пул `gemini-3.8-flash`: HTTP 200, 10.2 и 14.1 с (думает 650–1170 токенов), текст верный, имя собственное искажается («Кладушка», «Клаудия»);
- Google напрямую `gemini-3.1-flash-lite` (запасной путь голоса): HTTP 200, 1.8 и 1.0 с, текст верный, то же искажение имени; `gemini-3.8-flash` напрямую: 4.2 и 7.0 с.
- Вывод: OGG принимают оба пути; запасной путь быстрее пула в 5–10 раз. Имена собственные надо ловить по контексту, не по расшифровке.

**Кэш на `/v1/messages` пула** (system 3.3k и 6.6k токенов, 3–6 вызовов подряд, 5 с между):
- В `usage` нет `cache_creation_input_tokens` ни у одной модели — «запись кэша Luna 1.25×» **не наблюдается** (платной записи нет в ответе; сверить со счётом пула — отдельно).
- GPT (Luna, Terra, Sol): `cache_read_input_tokens` приходит, но редко и с шагом 128 токенов (6528 из 6657), `input_tokens` при этом уменьшается на эту сумму. Попадания из 18 вызовов на модель (с `cache_control` и без — вместе): Luna 1, Terra 6, Sol 2 — плавающие, от `cache_control` не зависят. Считать кэш GPT бонусом, а не расчётным.
- Gemini на пуле: `cache_control` в `system` → **HTTP 400** «Unsupported parameter: 'cache_control' is not supported with this endpoint»; без него `cache_read` всегда пуст. Подтверждает инвариант «ни одной модели не слать `cache_control`».

**`thinking_headroom` GPT** (задача на рассуждение, `max_tokens` 50…4000): Luna, Terra, Sol отвечают верно и непусто при любом `max_tokens`, пул лимит GPT игнорирует (Luna при 50 отдала 63 токена); у Flash при 50 — пустой ответ (`max_tokens`), с 200 — норма. Запас 2000 у GPT не нужен, но и не вредит — менять нечего.

**Gemini-4 Hydrogen и Carbon** (в бот не добавлены): Hydrogen — 7.3 с на 126 токенов, на служебный JSON при малом лимите уходит в рассуждения (пустой ответ), на вопрос по картинке вернул пустой ответ; Carbon — 19–20 с (медленнее Argon в 2.4 раза), служебный JSON пуст при малом лимите; Argon — 8.1 с, JSON в порядке. Решение Алексея: по скорости и стабильности ни одна не лучше Flash/Argon — добавлять нет повода.

**Пул, остальное:** Claude (Haiku/Sonnet/Opus) через пул теперь отвечает HTTP 529 `overloaded_error` (раньше 403 `model_blocked`) — не работает; убранные Gemini (`3.1-flash-lite`, `2.5-*`, `3-flash-preview`) — 404. GPT-пары: Luna 4.2 с, Terra 2.9 с, Sol 6.9 с (разовый выброс), Astra 5.3 с на 100–150 токенов.

**Ключ Google напрямую (`GEMINI_API_KEY`):**
- Всплеск 30 и 100 параллельных вызовов Flash и Argon: все 200, без 429 (медиана Flash 2.1 с, Argon 4.4 с); один запрос 55k токенов — 200, 2.5 с.
- **Неявный кэш срабатывает не всегда:** повтор ИДЕНТИЧНОГО запроса на 55k токенов дал `cachedContentTokenCount` 53114 (96%); system 20k токенов, три серии по 3–4 вызова подряд (паузы 3, 5 и 40 с), — `cachedContentTokenCount` пуст ни разу (0 из 20). В боте хвост меняется каждый запрос → на кэш Google не рассчитывать, цена — как «без кэша».
- Фильтр Google на режиме «toxic» (`personas/toxic.md` как system, 6 типичных реплик группы, Flash и Argon): 12 из 12 — `finishReason` STOP/MAX_TOKENS, без `blockReason`.
- **Google отдал 429 `RESOURCE_EXHAUSTED`: «Your project has exceeded its monthly spending cap»** (ai.studio/spend; `Retry-After` нет) после замера — месячный лимит расходов проекта исчерпан (замер мог его добить). Ключ общий с banana, запасным голосом и дневным обзором — они упрутся в то же. Лимит поднимает Алексей. Это же — «ответ Google на пустой баланс»: 429, не 400; в `api_errors.fallback_reason` 429 от Google идёт в причину «Google: …» и включает фолбэк.

## Замер кандидатов на замену Flash и Argon (2026-12-01, issue #31)

2026-12-01 пул убрал `gemini-3.8-flash` и `gemini-4-argon` (404 «does not exist or you do not have access»; в каталоге `/v1/models` 29 моделей,
Hydrogen, Carbon и Neon на месте; Claude в каталоге числится как `anthropic/claude-*`, но отвечает 529). Код бота этим замером НЕ менялся;
решение о замене — за Алексеем, миграция — отдельным issue. Скрипты: `scripts/bench_pool.py` (скорость, служебный JSON, картинка, аудио; списки
обновлены), `scripts/bench_replace.py` (лесенка запаса, слепые ответы, слияние фактов), `scripts/bench_replace2.py` (списание по `/usage`,
картинка при разных `max_tokens`, эталон Google напрямую). Сырые выводы — `docs/claude/bench/2026-12-01-*` (`gemini-*.txt`, `replace*-raw.txt`,
`replace*.json`); слепая таблица — `…-replace-blind.md` (6 ответов на вопрос: Hydrogen, Neon, Carbon, Luna, Flash и Argon у Google), ключ — отдельно
`…-replace-key.json` (не открывать до оценки). Расход замера ≈ $0.7 по листу (≈ $0.3 списано пулом) и ≈ $0.05 у Google.

**Цена по фактическому списанию (`GET router.apitoken.sale/usage`, поля `cost` и `list_cost`; 2026-12-01).** Страница `apitoken.sale/docs#models`
показывает «платим» = 50% листа, но ФАКТИЧЕСКИ списывается **ровно 40% официального листа Google**: у всех моделей за месяц `cost / list_cost = 0.400`
(Argon $11.03 / $27.57, Flash $5.22 / $13.04, Luna $3.68 / $9.21 и т. д.), а «лист» совпадает с официальным прайсом Google (Hydrogen 1.5/7.5, Neon 3/15,
Carbon 4/20). Контрольные вызовы с разным соотношением вход/выход (дельта `/usage` вокруг одного вызова, два уравнения → цена входа и выхода):

| Модель | вход / выход из списания, $ за 1M | лист Google | страница «платим» |
|---|---|---|---|
| gemini-4-hydrogen | **0.60 / 3.00** | 1.5 / 7.5 | 0.75 / 3.75 |
| gemini-4-neon | **1.20 / 6.00** | 3 / 15 | 1.5 / 7.5 |
| gemini-4-carbon | **1.60 / 8.00** | 4 / 20 | 2 / 10 |

Выходные токены включают рассуждения (в `/usage` `output_tokens` = то, что пришло в `usage` ответа). **40% — личная скидка Алексея
в пуле (его слова, 2026-12-02), не общий тариф: страница показывает 50% для всех.** Закладывать как «списывается 0.4 × лист»; вопрос поддержке
снят — ответа не ждём. Следствие для учёта: `MODELS`/`LEGACY_PRICES`
держат лист Google (Argon 2/10 → 4/20, Neon 3/15, Flash 0.75/3.75), то есть учёт бота завышает ФАКТИЧЕСКИЙ расход пула в 2.5 раза — это решение
о наценке, не баг этого замера, но сверять `/cost` с балансом пула надо через `/usage`, не по странице цен.
Типичный запрос (вход 25k, выход ≈ 1000 токенов с рассуждениями): **списывает пул** Hydrogen ≈ $0.018, Neon ≈ $0.036, Carbon ≈ $0.048; для
сравнения нынешний фолбэк у Google напрямую (прайс +10%) — Flash ≈ $0.025, Argon (с 2026-12-01 $4/$20) ≈ $0.12.
Hydrogen по листу вдвое дороже Flash ($1.5/$7.5 против $0.75/$3.75) и думает дольше (≈ 900–1000 токенов выхода против ≈ 750 у Flash на том же
вопросе), зато стоит дешевле Flash у Google напрямую.

**Google напрямую снова работает** (предоплата AI Studio пополнена; 402 больше нет): Flash и Argon отвечают 200. Эталон (скорость на 6 вопросах из
слепой таблицы, 1 прогон; у Google Flash сегодня медленный):

| | Flash у Google | Argon у Google |
|---|---|---|
| Ответ в характере, с | 6.2–27.9 (медиана ≈ 12.5) | 5.8–10.8 (медиана ≈ 8.2) |
| Служебный JSON при 300 / 4300 | пусто / OK | OK / OK (41 токен, почти не думает) |
| Картинка (красная) | «Красного» | «Красная» |
| Аудио, 1 с тишины | **выдумывает** («А также высказался за возвращение права на забастовку») | **выдумывает** («Кот Леопольд…») |

Тишина — слабая проверка: эталоны тоже выдумывают, Hydrogen и Neon на ней отвечали «тишина» (лучше эталона), Carbon выдумывал. Качество
расшифровки на настоящей записи не проверено.

**Замер кандидатов** (пул, `/v1/messages` и нативная полоса, 5 прогонов на точку; ошибок 5xx/529 — 0):

| | Hydrogen | Neon | Carbon |
|---|---|---|---|
| Ответ в характере, с (медиана; на 6 вопросах) | 6.9 (6.1) | 10.5 (10.0) | 18.4 (19.6) |
| Служебный JSON при `max_tokens` 300 | пусто | пусто | пусто |
| …с какого лимита всегда непусто (3 из 3) | 1000 (на 600 — 2 из 3) | 600 | 600 |
| Картинка (красная и «синий/жёлтый») при `max_tokens` 500 | пусто: рассуждения съели лимит (`MAX_TOKENS`, 500 из 500) | красная — да; двухцветная — пусто (лимит) | да |
| …при `max_tokens` 4000 (как с запасом в боте) | **да в обеих полосах** («Красный», «слева синий, справа жёлтый») | да | да |
| Инструменты (`get_weather`) | да | да | да |
| `cache_control` | 400 | 400 | 400 |

**Поправка к замерам 14.11 и первому прогону 01.12:** пустой ответ Hydrogen на картинку — не слепота, а лимит: он тратит ≈ 500–900 токенов на
рассуждения; с запасом (как `out_tokens` в боте) картинку видит в обеих полосах, пустым остаётся только вызов с малым `max_tokens`.

Слияние фактов (системный промпт автодедупа, 3 группы из копии прод-БД, 24/70/113 фактов, у всех группа с профилем; тексты не сохранены):
Hydrogen — 24→23, 70→70, 113→48, JSON цел, обрезки нет, 14/29/37 с, выход 3.1k/7.9k/9.4k токенов (в основном рассуждения), «выдуманных» 1/0/0;
Neon — 24→21, 70→70, 113→22 (**ответ обрезан по `max_tokens`**, группа не применилась бы), 41/62/94 с. На группе в ~100 фактов модель тратит ≈ 9–12k
токенов выхода: при цене списания Hydrogen ≈ $0.03 на такую группу.

**Предварительная рекомендация (качество диалога — по слепой таблице Алексея, она ещё не оценена):**
- **Flash (дефолт paid, автодедуп):** Hydrogen. Самый быстрый из кандидатов (≈ 6–7 с против ≈ 12 с у Flash у Google сегодня), дешевле Flash у Google
  напрямую; пустой ответ на картинку — только при малом `max_tokens`, не слепота; служебному JSON нужен запас от 1000, автодедупу — запас на рассуждения
  (группа в ~100 фактов ≈ 9–12k токенов). Цена по листу вдвое выше прежнего Flash пула.
- **Argon:** Neon (10 с, ≈ $0.036 за типичный запрос против ≈ $0.12 у Argon напрямую). Argon у Google напрямую быстрее (≈ 8 с) и почти не думает,
  но с 2026-12-01 стоит $4.4/$22. Carbon — только если по слепой оценке заметно лучше: 18–20 с, самый дорогой из трёх.
- **Голос:** Hydrogen и Neon принимают аудио; на тишине выдуманного текста нет (у эталонов есть). Настоящая запись не проверена.
- **«Ничего не менять»:** прежние модели у Google напрямую (+10%) работают, предоплата пополнена; платим вдвое-втрое больше пула и держим один
  кошелёк (AI Studio) под всю нагрузку.
- **Не проверялось:** настоящая запись голоса (ogg/opus), слепая оценка качества (ждёт Алексея), Hydrogen на реальных запросах ~25k токенов,
  (ответ поддержки по скидке не нужен: 40% — личная скидка Алексея).

## Замер бюджета рассуждений `thinking` (2026-12-02, issue #33; код бота не менялся)
Поддержка пула советует `"thinking": {"type": "enabled", "budget_tokens": 1024}` (1024–4095 = уровень low, `max_tokens` от 2000). Скрипт `scripts/bench_thinking.py`
(фазы accept/latency/jsonimg/dedup/price/blind, на проде, БД не пишет), сырое — `docs/claude/bench/2026-12-02-thinking-*`. Расход ≈ $0.64 + $0.29 пересчёта цены по списанию (0.4 × лист).

**Принимает ли пул.** Да: 200 у Carbon, Hydrogen и Neon при всех бюджетах (1024 / 2048 / 4095), без 400. Параметр НЕ игнорируется молча — выход заметно падает (ниже).
В `content` всегда есть блок `thinking` с ПУСТЫМ текстом (`thinking` = "", сами рассуждения не отдаются; в стриме у Hydrogen/Neon порядок `thinking, text, thinking`, у Carbon `text, thinking`).
Это есть и БЕЗ параметра. SDK бота (anthropic 1.7.0) блок разбирает, `api_errors.response_text()` его отбрасывает и возвращает только текст — проверено на сыром ответе и через SDK.

**Диалог (вопрос в характере, стрим, медиана; Neon — 3 прогона, остальные 5; `max_tokens` 3000):**

| модель | вариант | первый токен, с | всего, с | выход, токенов |
|---|---|---|---|---|
| Carbon | без thinking | 17.6 | 18.7 | 817–930 |
| Carbon | 1024 / 2048 / 4095 | 6.2 / 5.3 / 5.2 | 8.4 / 7.2 / 7.2 | 96–133 (рассуждений почти нет) |
| Hydrogen | без thinking | 7.0 | 7.7 | 983–1389 |
| Hydrogen | 1024 / 2048 / 4095 | 3.4 / 3.0 / 3.0 (текст 4.3–4.8) | 4.7 / 5.2 / 5.1 | 503–734 |
| Neon | без thinking | 16.5 | 16.5 | 989–1094 |
| Neon | 1024 / 2048 / 4095 | 6.7 / 6.9 / 4.5 (текст 8.5–10.9) | 11.5 / 9.3 / 9.4 | 641–711 |

Между бюджетами 1024, 2048 и 4095 разницы нет (шум): параметр включает «low», а не задаёт точный потолок. Carbon с `thinking` почти не рассуждает: время падает в 2.5 раза, выход — в ~8.

**Цена по фактическому списанию** (запрос ≈ 18.7k токенов входа, свой фон на каждый вызов — без неявного кэша; цена = дельта `GET /usage` поля `cost` вокруг вызова; `list_cost` — лист, `cost` = ровно 0.4 × лист; повтор 2026-12-02, сырое — `…-thinking-price2.txt`):

| модель | вариант | выход, токенов | время, с | списано, $ | лист, $ |
|---|---|---|---|---|---|
| Carbon | без thinking | 895 | 24.1 | 0.0372 | 0.0929 |
| Carbon | 1024 / 2048 / 4095 | 192 / 111 / 185 | 7.4 / 6.5 / 11.7 | 0.0316 / 0.0309 / 0.0315 | 0.079 / 0.077 / 0.079 |
| Hydrogen | без thinking | 1006 | 8.4 | 0.0142 | 0.0356 |
| Hydrogen | 1024 / 2048 / 4095 | 353 / 662 / 408 | 4.6 / 6.2 / 5.5 | 0.0123 / 0.0132 / 0.0124 | 0.031 / 0.033 / 0.031 |
| Neon | без thinking | 993 | 17.4 | 0.0285 | 0.0713 |
| Neon | 1024 / 2048 / 4095 | 604 / 664 / 534 | 30.9 / 21.5 / 10.7 | 0.0262 / 0.0265 / 0.0257 | 0.065 / 0.066 / 0.064 |

На запросе такого размера вход (≈ $0.03 у Carbon) важнее выхода: `thinking` экономит у Carbon ~15% цены (0.037 → 0.031), у Hydrogen ~13%, у Neon ~8%; главный выигрыш — время (Carbon 24 → 6.5–11.7 с), а не деньги.
Один вызов Neon с `thinking` занял 30.9 с против 10.7 с у соседнего варианта — разброс времени у Neon большой, выводы по нему осторожнее, чем по Carbon и Hydrogen.
В первом прогоне фазы (с кэшем префикса) вход был 2049 токенов и цена выходила заниженной — не ориентироваться на неё.

**Служебный JSON при `max_tokens` 2000:** непустой и валидный у всех моделей и вариантов (3/3). Картинка (красная и двухцветная): отвечают все, пустых нет (Neon при 4095 фаза не дошла — потолок бюджета фазы).
**Слияние фактов (Hydrogen, 2 группы с профилем из копии базы, только числа):**

| группа | вариант | время, с | выход | было → стало | дословных | выдуманных |
|---|---|---|---|---|---|---|
| 59 фактов | без / 1024 / 2048 / 4095 | 15.3 / 11.3 / 7.5 / 12.0 | 3093 / 2472 / 1380 / 2648 | 22 / 22 / 27 / 25 | 0.59 / 0.55 / 0.70 / 0.76 | 0 |
| 109 фактов | без / 1024 / 2048 / 4095 | 40.5 / 19.8 / 22.2 / 24.6 | 9437 / 4310 / 4291 / 5163 | 51 / 52 / 52 / 54 | 0.57 / 0.62 / 0.69 / 0.93 | 0 |

Обрезки нет, выдумок нет; с `thinking` вдвое быстрее и вдвое меньше выхода (дешевле вдвое), доля дословных не хуже.

**Слепая таблица** — `docs/claude/bench/2026-12-02-thinking-blind-table.md` (6 вопросов × Carbon и Hydrogen × 4 варианта = 48 ответов; ключ `…-blind-key.json` — не открывать до оценки Алексея).
Оценка качества ответов в характере — за Алексеем; без неё рекомендация по качеству предварительная.

**Итог слепой оценки** (4 оценщика: Алексей и трое из чата; 6 вопросов × 8 ответов, 0–2; сумма / максимум; ключ — `…-thinking-blind-key.json`):

| вариант | Алексей | Марина | Константин С. | Константин KZ | все |
|---|---|---|---|---|---|
| Carbon без thinking | 6/12 | 0/12 | 0/12 | 4/12 | 10/48 |
| Carbon 1024 | 7/12 | 1/12 | 1/12 | 2/12 | 11/48 |
| Carbon 2048 | 5/12 | 0/10 | 0/12 | 2/12 | 7/46 |
| Carbon 4095 | 6/10 | 4/12 | 1/12 | 5/12 | 16/46 |
| Hydrogen без | 8/12 | 3/12 | 0/12 | 1/12 | 12/48 |
| Hydrogen 1024 | 5/12 | 8/12 | 1/12 | 3/12 | 17/48 |
| Hydrogen 2048 | 3/12 | 3/12 | 2/12 | 4/12 | 12/48 |
| Hydrogen 4095 | 4/12 | 4/12 | 1/12 | 4/12 | 13/48 |

Carbon: `thinking` качество не роняет (у Алексея 1.00 → 1.06 балла на ответ, у всех — на уровне шума), ответ в 2.5–3 раза быстрее; бюджеты 1024/2048/4095 не различимы. Hydrogen: у Алексея без `thinking` лучше, у остальных наоборот — шум; тексты диалога
для его ролей (автодедуп, запасной голос) неважны. Внешние оценщики поставили почти всем ответам 0 — это оценка стиля короткого `SYSTEM` замера (не настоящие `personas/*.md`), различий между вариантами в ней нет.
**Поправка поддержки пула (2026-12-02):** у Hydrogen `thinking` с бюджетом рассуждения НЕ уменьшает (на картинке 300–650 токенов с параметром и без) — рабочий путь один, `max_tokens` ≥ 2000 (платятся только потраченные токены).
Наши прогоны (выше) показали у Hydrogen −40% выхода, но разброс большой; один контрольный прогон на стенде в #34. Пул также сообщает: Hydrogen и Neon сейчас отвечают 400 на сообщение «только картинка без текста» (Carbon принимает, фикс
у пула в работе); все пути бота кладут картинку вместе с текстом (`_describe_media`, фото в диалоге, режим разработчика), в замере картинка тоже с текстом.
Решение Алексея 2026-12-02: внедрить (issue #34) — сделано в v2.31.0, `docs/claude/tz-thinking-low.md`.

**Не измерено / оговорки:** Neon JSON и картинка при бюджете 4095; один прогон дедупа на вариант (разброс слияния виден: 22–27 и 51–54 фактов); Carbon на запросе ≈ 25k токенов (был ≈ 19k).

**Рекомендация (предварительная, решает Алексей; внедрение — отдельный issue):**
- Включать `thinking` с бюджетом **1024** (выше смысла нет) для **Carbon в диалоге** (быстрее в 2.5 раза, ответ ~7–8 с вместо ~19; решающее — слепая оценка), для **автодедупа на Hydrogen** (вдвое быстрее и дешевле, результат не хуже) и для Neon как запасного звена (на 40% быстрее).
- Что придётся менять: инвариант CLAUDE.md («ни одна модель не получает `thinking`…») — оставить запрет для GPT-звеньев и нативной полосы Google (там другой формат: `thinkingConfig`), разрешив `thinking` только моделям пула с `provider == "gemini"`; `kwargs_for_model` — сейчас вырезает `thinking`, для звена пула Gemini его надо ставить, для GPT и `google-direct/` убирать; `max_tokens` держать ≥ 2000, `out_tokens`/`thinking_headroom` можно снизить (Carbon 4000 → 2000, рассуждения почти не расходуют лимит); тест на цепочки (Carbon → Neon оба получают бюджет, Sol — нет), `response_text` менять не надо.
