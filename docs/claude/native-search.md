> **НЕ ДЕЙСТВУЕТ с 2026-10-28 (v2.0.0).** Нативный `web_search` Anthropic удалён вместе с моделями Claude: `call_dialog_native`,

## Часть 2 (2026-12-11)
Поиск Haiku (`_claude_web_search`) делит ключ/`base_url` с полосой диалога (`CLAUDE_API_KEY`, `CLAUDE_API_BASE_URL`), клиент `claude_search_client` остаётся отдельным (таймаут 40 с). Цена поиска и токенов идёт в `usage_log` с наценкой +10% (`PRICE_MARKUP`). Цена Haiku в расчёте — `MODELS["haiku"]`.

## С 2026-12-11 (пул закрыт, ТЗ `docs/claude/tz-pool-gone.md`, Часть 1)
Поиск GPT через пул (`_gpt_web_search`, `SEARCH_GPT_*` кроме лимитов выжимки, `GPT_SEARCH_PRICE`, `SEARCH_PROVIDER_FREE=gpt`) **удалён**. `SEARCH_MODES = ("auto", "haiku", "tavily")`; `SEARCH_CHAIN = {"haiku": ("haiku",)}` → при пустом результате Tavily (вызывающий);
`search_provider_for`: free → Tavily (`SEARCH_PROVIDER_FREE` не настраивается); paid: `tavily` → Tavily, `auto`/`haiku` → Haiku, а без `CLAUDE_API_KEY` → Tavily. Миграция `pool_gone`: `chat_search_mode` `gpt` → `auto`. `/searchmode gpt` — «неизвестный режим».
Всё про GPT-поиск и цепочку haiku → gpt → Tavily ниже — **история до 2026-12-11**. Поиск Claude Haiku 5.5 (Claude API напрямую, не пул) работает как раньше.
> `native_answer`, `NATIVE_SEARCH*`, `pause_turn`, режим `claude` в `/searchmode`, `_native_search_on` — в коде нет.
> Действуют раздел «Поиск Claude Haiku 5.5 (провайдер `haiku`)» ниже и раздел «Провайдеры поиска» (`gpt` / `tavily`): `search_provider_for` →
> `auto` = `haiku` (есть `CLAUDE_API_KEY`) или `gpt`; free — `SEARCH_PROVIDER_FREE`; `chat_search_mode = 'claude'` мигрирован в `auto`. Реакция 👀 ставится в
> `search_with_provider`, когда реально ищем (`should_search` сказал «да»). Остальной файл — история.

## Поиск Claude Haiku 5.5 (провайдер `haiku`, решение Алексея 2026-11-29)
По итогам замера ниже Алексей решил: платный режим ищет через Claude Haiku 5.5 (ветка `feat/haiku-search`).
- **Где:** Claude API НАПРЯМУЮ (`claude_search_client`, `base_url=CLAUDE_API_BASE_URL` = `https://api.anthropic.com` ЯВНО — `ANTHROPIC_BASE_URL`
  контейнера указывает на пул), ключ `CLAUDE_API_KEY` (Claude API Console, свой биллинг; не пул — пул Claude не отдаёт с 2026-10-28).
  Это единственный вызов Claude в боте; модели чата и служебные вызовы по-прежнему только через пул.
- **Режим:** `chat_search_mode` = `auto|haiku|gpt|tavily`. В paid `auto` и `haiku` → `haiku`, если клиент есть; без ключа — `gpt` (как раньше).
  В free — без изменений (`SEARCH_PROVIDER_FREE`, Tavily). Режим назван `haiku`, не `claude`: значение `claude` в старых БД — наследие нативного
  поиска, его однажды перевела в `auto` миграция `no_anthropic_models`.
- **Цепочка:** `provider_search` по `SEARCH_CHAIN`: `haiku` → `gpt`; пусто → Tavily (в `search_with_provider` и `/search`). Один провайдер дважды не зовём.
- **Вызов** (`_claude_search_call`, в потоке через `asyncio.to_thread`): `claude-haiku-5-5`, `tools=[web_search_20250305, max_uses=3]` (как в замере),
  `max_tokens=1500`, таймаут 40 с, `max_retries=1`; промпт `SEARCH_HAIKU_PROMPT` — «выжимка: цифры, даты, названия; не нашла — так и скажи», дата
  Берлина в тексте (это не system — system у вызова нет, кэш не нужен). `pause_turn` → повтор с assistant-контентом как есть, до `SEARCH_HAIKU_MAX_TURNS` (3).
- **Разбор** (`parse_claude_search`, чистая функция): текст — склейка всех text-блоков без разделителя; URL — сначала `citations`, потом выдача
  `web_search_tool_result`; ошибка поиска — блок с `error_code` (HTTP 200, не исключение). Результат None (идём дальше по цепочке): исключение
  SDK, пустой текст, ошибки поиска без единого URL. Текст режется до `SEARCH_GPT_MAX_CHARS` (3000), источников ≤ `SEARCH_GPT_MAX_SOURCES` (5) —
  выжимка идёт в `service_block`, как у GPT.
- **Учёт:** на каждую итерацию — LLM-строка `claude_search` по `calc_llm_cost("claude-haiku-5-5", …)` (цена из `LEGACY_PRICES`, лист $0.10/$0.50;
  запись/чтение кэша, если API их вернул) и по строке `kind=search`, `model=claude`, `label=claude_search`, `CLAUDE_SEARCH_PRICE` = $0.010 на каждый
  `server_tool_use.web_search_requests`. По замеру ≈ $0.02 за ответ (против ≈ $0.001 + неизвестная цена поиска у GPT) — пользователь платит больше.
- **Логи:** статус и тип ошибки, не тело и не ключ.
- Тесты — `scripts/test_claude_search.py`; сценарий стенда — `scripts/stand_scenarios/search-haiku.txt` (`tester run search-haiku`).
  Стенд пройден 2026-11-29 (8/8): платная группа, `auto` → Haiku, ответ ~9 с от `should_search` до выжимки, строка 🔗 с тремя доменами;
  `usage_log`: `claude_search` 19.3k вход / 1.7k выход = $0.0028 + 2 поиска × $0.01, `billed=1`; после `/searchmode gpt` — `gpt_search`.

## Решение «искать?» на Haiku 5.5 и пустой поиск Claude (v3.1.2, ТЗ `docs/claude/tz-search-decision.md`, инцидент 2026-12-12)
- **`should_search`** с v3.0.0 — Haiku 5.5 (`thinking: disabled`, `effort: low`), и он нарушает формат ответа: «Поиск нужен: <пояснение>» + запрос последней строкой, либо префикс «Поисковый запрос:» / «Ищу:». До v3.0.0 из 249 решений невалидных 0, после — 4 из 62.
  `api_errors.parse_search_decision` теперь терпим к форме и строг к сути: срезает префикс (`SEARCH_DECISION_PREFIXES`); при «Поиск нужен» / «Search needed» / «Нужен поиск» берёт ПОСЛЕДНЮЮ непустую строку (одна строка — это пояснение без запроса, невалидно);
  `NO` и «Поиск не нужен» в первой строке — поиска нет; кандидат проходит прежние проверки (≤ 80 знаков, не законченное предложение). Заодно `NO` теперь только отдельное слово: запрос «Nobel prize 2026» / «NOAA …» раньше молча считался «NO» (`startswith("NO")`).
  В промпт `should_search` добавлено «Не пиши „Поиск нужен“, не объясняй решение, без префиксов … — только запрос или NO».
- **Пустой поиск Claude** (10:30, 2 поиска, 20.6k вх. / 1.7k вых. токенов, текста 0 знаков → Tavily): вызов без `thinking`/`output_config` — у Haiku 5.5 рассуждения включены по умолчанию и считаются в `max_tokens` (был 1500). Теперь `max_tokens = out_tokens(SEARCH_HAIKU_MODEL, SEARCH_HAIKU_MAX_TOKENS)` (+ `thinking_headroom` 4000).
  Альтернатива (`thinking: disabled` + `effort: low`) НЕ выбрана: могла ухудшить выжимку относительно замера #27, а `bench_search.py` без `CLAUDE_API_KEY` не прогнать. Когда текста нет, `claude_search_diag` пишет `stop_reason` и число блоков по типам (без текста запроса и тел) — гипотезу «рассуждения съели лимит» подтвердит первый такой лог.
- **След поиска в истории:** `(по поиску: bfm.ru, rg.ru)` (до 3 доменов, ≤ 80 знаков; Tavily без источников — `(по поиску)`) дописывается отдельной строкой в конец реплики в `conversations` / `group_messages` (`search_history_note`, `with_search_note`); в Telegram не уходит; при утечке в ответ вырезается (`strip_leaked_service_note`). Правило для модели — `_core_rules`, `docs/claude/personas.md`; кэш — `docs/claude/prompt-cache.md`.

## Сравнение провайдеров (2026-11, issue #27)

Замер на стенде 2026-11-29, `scripts/bench_search.py --runs 2` (15 вопросов × 6 полос × 2 прогона = 180 вызовов, все успешны), ТЗ `docs/claude/tz-search-bench.md`.
Один короткий system для всех («Ответь по-русски кратко и по делу… Сегодня <дата>»), без персоны бота. Сырое — `docs/claude/bench/2026-11-29-search.txt` и `.json`,
слепая таблица для оценки — `…-search-blind.md` (буквы A–F), ключ «буква → полоса» — ОТДЕЛЬНО `…-search-key.json` (не открывать до оценки).
Цены — официальные листовые (то, что бот берёт с пользователя): Luna $0.10/$0.50; Claude Haiku 5.5 $0.10/$0.50 и Sonnet 5.5 $2/$10 + поиск $10/1000;
Gemini 3.8 Flash $0.75/$3.75 (до 31.12.2026), Argon $2/$10 (до 30.11.2026, с 1.12 — вдвое) + grounding $14/1000 запросов (5000 в месяц бесплатно, общие на
Gemini 3+, в замере по листу); поиск GPT через пул — цена вызова поиска неизвестна (`GPT_SEARCH_PRICE = 0.0`), в сумме только токены; Tavily $0.008/запрос.

| Полоса | Время, с (медиана / макс) | $ за ответ (медиана) | Сумма за 30 вызовов | Источников | Поисков |
|---|---|---|---|---|---|
| `gpt` (пул, `/v1/responses`) | 10.7 / 64 | 0.001 (+ поиск ?) | 0.04 | 1 | 2 |
| `tavily` + Luna | **5.9** / 11.5 | 0.008 | 0.25 | 5 | 1 |
| `google_flash` (grounding) | 11.4 / 25 | 0.031 | 0.96 | 4.5 | 2 |
| `google_argon` (grounding) | 15.2 / 36 | 0.024 | 0.93 | 4.5 | 1.5 |
| `claude_haiku` (5.5, `web_search_20250305`) | 6.8 / 13 | 0.022 | 0.52 | **15.5** | 2 |
| `claude_sonnet` (5.5, `web_search_20260209`) | 14.4 / 109 | 0.088 | 2.73 | 12 | 2 |

Итого за прогон — $5.43 по листу (порог $6, одобрен Алексеем).

Объективные проверки (скрипт): дата в ответе — 93% у всех полос (13 из 15 вопросов не про дату; шума много, не различает); ловушка (несуществующий саммит) —
все шесть полос ответили «такого нет / не нашла» в обоих прогонах (регэксп скрипта пропустил формулировки GPT и Tavily — перепроверено вручную);
«17×23» — GPT и Tavily ищут всегда (в боте это решает `should_search`, в замере он не участвует), Google, Haiku и Sonnet не искали ни разу.

Наблюдения:
- **Argon у Google с `google_search` отвечает** (30 из 30, HTTP 200) — отказа «Gemini 4 does not support server-side tools» у прямого Google нет (эта оговорка — про пул).
- **Sonnet 5.5 с `web_search_20260209`**: самый дорогой ($0.09 за ответ, 3 поиска почти на каждый вопрос) и самый медленный (до 109 с); в части ответов (например, по
  несуществующему саммиту, оба прогона) сам пишет, что поиск «выдал ошибку / превысил лимит» — динамическая фильтрация упирается в `max_uses=3`; в текст
  попадают промежуточные реплики («Ищу Flight 13»).
- **Haiku 5.5**: быстрее GPT и Google, больше всего источников (15 в медиане), самые длинные ответы (~1000 знаков при просьбе «кратко»).
- **Tavily + Luna** — самый быстрый, но ответ короткий и целиком зависит от выдачи (по ловушке честно «в результатах нет»).
- GPT пула: 10.7 с в медиане, но один выброс 64 с; 1 источник в медиане — цитирует мало.
- Цена Gemini через пул — официальная минус скидка (в замере не участвует): `google_*` ходили напрямую у Google.

Качество (0–2 по слепой таблице) оценивает Алексей; предварительная рекомендация ниже — по скорости, цене и источникам, до оценки:
- **Платный режим:** оставить GPT пула (дёшево, без нового ключа и кода), если слепая оценка не покажет ощутимого проигрыша; кандидат на замену — **Claude Haiku 5.5**
  (быстро, много источников, $0.02 за ответ), но это новый провайдер (`CLAUDE_API_KEY` в проде, свой биллинг, `pause_turn`, учёт в `usage_log`) — отдельная задача.
  Sonnet 5.5 не рекомендую (дорого, медленно, ошибки поиска). Google grounding — второй кандидат (Flash $0.03), но потолок расходов Google уже упирался в лимит
  (2026-11-29, #10): общий ключ с рисованием и голосом.
- **Бесплатный режим:** оставить Tavily + Luna (самый быстрый, $0.008).
- Решает Алексей.

# Нативный веб-поиск Anthropic в платном режиме (ТЗ `feat/native-search`, v1.2.0)

## Схема
- **Платный чат** (`chat_tier == "paid"`, личный чат админа — всегда paid): серверный инструмент
  `web_search` в `tools` самого диалогового запроса. Модель сама решает, искать ли. `should_search` и
  Tavily НЕ вызываются.
- **Бесплатный чат** (баланс 0): как раньше — `should_search` (Haiku) → Tavily → результаты в `service_block`.
  Напоминание о пополнении: `_free_search_hint` — при поиске и раз в `FREE_SEARCH_HINT_EVERY`=5 сообщений
  чата (счётчик `_free_msg_counter` в памяти, сброс рестартом/напоминанием) в `service_block` уходит
  `FREE_SEARCH_HINT` («поиск в free работает не очень, обратитесь к Алексею пополнить счёт»). В system и БД не пишется
  (кэш не страдает), +~40 токенов в этих запросах. Paid — никогда.
- Фото и документ, `/search`, служебные вызовы — без изменений (tools не передаются).
- Включение: `_native_search_on` = `NATIVE_SEARCH` и paid и `_search_allowed` (дневной лимит поиска
  непроверенных действует и здесь). `NATIVE_SEARCH=0` — платный режим на Tavily, реакции остаются.

## Env и константы (bot.py, рядом с блоком prompt cache)
| Имя | Дефолт | Смысл |
|---|---|---|
| `NATIVE_SEARCH` | `1` | `0` — откат на Tavily без правки кода (нужен `docker compose up -d --force-recreate`) |
| `NATIVE_SEARCH_TOOL` | `web_search_20250305` | версия инструмента. **`web_search_20260209` пул НЕ пропускает** (см. гейт) |
| `NATIVE_SEARCH_MAX_USES` | `3` | `max_uses` в определении инструмента |
| `NATIVE_SEARCH_PRICE` (const) | `0.01` | $ за один поиск; официальный прайс Anthropic $10/1000 (та же база, что у токенов); у пула стоит $0.004 — см. «Цена у пула» |
| `NATIVE_SEARCH_MAX_PAUSE` (const) | `3` | сколько раз продолжать при `pause_turn` |

## Гейт: что умеет пул (2026-10-10, из контейнера стенда)
- `web_search_20250305` работает на **Sonnet 5.5, Haiku 5.5, Opus 5.5, Fable 5.1**: в `content` есть
  `server_tool_use` и `web_search_tool_result`, `usage.server_tool_use.web_search_requests = 1`, ответ актуальный.
- `web_search_20260209` (динамическая фильтрация) **не работает**: на Sonnet модель уходит в серверный
  `code_execution`, поиск «недоступен» при `web_search_requests=0`; на Haiku — `invalid_tool_input`. Пул не
  пропускает code execution. Дефолт — `20250305`.
- Пул сам кэширует эти запросы (`cache_write` 9–13k, `cache_read` ~2.8k) — это его автокэш.
- Ответ приходит несколькими text-блоками: цитата рвёт предложение посередине (блок без `citations`, блок
  с одним `url`, блок без). Склеивать **без разделителя**, URL брать со всех блоков.
- Цена поиска у пула: см. раздел «Цена у пула» ниже.

## Вызов (`call_dialog_native` → `call_claude_stream`)
- **Стриминг.** `client_noretry.messages.stream`, внутри потока (`_stream_final_message`); на событии
  `content_block_start` с блоком `server_tool_use` (`name == "web_search"`) через
  `loop.call_soon_threadsafe(react, ...)` ставится 👀. На стенде первое событие поиска приходит на ~1.6 с, ответ
  целиком — на 5–7 с. Дальше обычное `get_final_message()` — учёт токенов `_track_response` не меняется.
- **Ретраи** — те же `api_errors.call_with_retry` (клиент без SDK-ретраев, «печатает…» между попытками).
  Ошибка ПОСРЕДИ стрима приходит SSE-событием при HTTP 200: SDK 1.7.0 бросает обычный `APIStatusError` с
  `status_code=200` и телом `{"error": {"type": "overloaded_error"}}` (проверено). Поэтому
  `api_errors.is_retryable` и `user_message` смотрят на тип в теле (`stream_error_type`): `overloaded_error`,
  `api_error`, `rate_limit_error` ретраятся.
- **`pause_turn`.** Запрос повторяется, к `messages` добавляется assistant-контент как есть
  (`model_dump(mode="json", exclude_none=True)`, с `encrypted_content`/`signature`; круг проверен — 400 нет),
  не больше `NATIVE_SEARCH_MAX_PAUSE` раз, дальше берём что есть + warning. Каждая итерация — отдельная строка
  `usage_log` (`dialog` для первой, `dialog_pause` для продолжений).
- **Отказ инструмента.** `BadRequestError` с «web search»/«web_search» в тексте (не prompt-too-long) →
  warning и этот же запрос идёт по схеме Tavily (`_tavily_search` + `compose`). Ошибки внутри
  `web_search_tool_result_error` (`too_many_requests`, `unavailable`, `max_uses_exceeded`…) приходят с HTTP 200:
  только warning, модель продолжает сама.
- Аварийная ветка prompt-too-long повторяет запрос БЕЗ tools (обычным `call_claude`): поиск в ней теряется,
  но запрос короче.

## Ответ пользователю (`native_answer`, `sources_line`)
- **Текст** — text-блоки после последнего `web_search_tool_result`, склеенные без разделителя; «сейчас
  поищу» до поиска отбрасывается. Поиска не было — обычный `response_text`.
- **Источники** (требование доки к показу цитат): до 3 разных доменов из `citations`, одной строкой
  `🔗 reuters.com · ecb.europa.eu`, домен — текст ссылки; превью ссылок выключено
  (`LinkPreviewOptions(is_disabled=True)`). Бот шлёт `parse_mode="Markdown"` (legacy): в URL `( ) _ * \` [ ]` и пробел
  кодируются процентами (хост НЕ кодируется — `%5F` в имени хоста ломает ссылку), в тексте домена `_` экранируется.
  Не принял Telegram Markdown — фолбэк в plain: `🔗 домен · домен` без ссылок. Не влезла в 4096 вместе с ответом
  — отдельным сообщением.
- **В БД** (`conversations`/`group_messages`) — только итоговый текст: без источников и без блоков поиска.
  Поэтому `encrypted_content` в следующих репликах не нужен, токены выдачи в историю не тянутся.
- Маркер `[[DRAW: ...]]` обрабатывается по итоговому тексту, как раньше.

## Учёт денег
- `usage.server_tool_use.web_search_requests` → по строке на каждый поиск: `kind='search'`,
  `model='anthropic'` (в `/cost` — «Anthropic web_search», отдельно от «Tavily»), `label='native_search'`,
  цена `NATIVE_SEARCH_PRICE` (наценка `PRICE_MARKUP` — общая, в `_record_usage`).
- Токены выдачи поиска идут во вход и уже в обычном `usage`.
- Дневной лимит поиска непроверенных считает строки `kind='search'` — нативные тоже в счёт.

## Кэш префикса
Определение `tools` стоит в самом начале префикса (tools → system → messages) и одно для всех платных чатов,
без динамических полей. Бесплатные чаты идут без `tools` — их префикс отличается, поэтому точка кэша №1
(персона) между платным и бесплатным режимом НЕ общая; внутри каждого режима — общая.

## Персона
Фраза «Просто скажи что сейчас поищешь…» заменена на нейтральную («Если нужны свежие данные или событие тебе
незнакомо — ищешь и отвечаешь по найденному…»), блок персоны одинаков для обоих режимов. Дата идёт в
`service_block`. Если на стенде Haiku в платном чате ищет слишком редко — добавлять формулировку из гайда
Haiku 5.5 («Search behavior»), а не «ищи всегда» (по гайду это поиск на половине запросов, где он не нужен).

## Грабля учёта: usage финального сообщения стрима (найдено на стенде 2026-10-10, починено)
В `get_final_message()` стрима с серверным поиском `usage.cache_creation` (разбивка записи в кэш по TTL) остаётся
нулевой — от `message_start`, а `cache_creation_input_tokens` (итого) обновлён. `_track_response` считал цену записи
по разбивке, и запись кэша выпадала из `cost_usd`: диалоги с поиском выходили в 1.5–2.7× дешевле формулы (ids 315/317
на стенде: 0.0022 и 0.0013 вместо 0.0032 и 0.0035). Теперь `_track_response` докладывает недостающее до итога в 5m.
Заодно: `cache_read`/`cache_write` в таком ответе — СУММА по внутренним итерациям (поиск = несколько проходов модели),
поэтому `cache_read` может быть больше длины самого промпта (25 063 при ~13k) — это не ошибка учёта.
Строки `dialog` с поиском, записанные до фикса, занижены. При сверке с формулой `cost55h` брать только после него.

## Цена у пула (сверено 2026-10-10)
20 запросов Haiku 5.5 с одним поиском каждый (`web_search_requests=20`): токены ≈ $0.029 по нашей таблице, поиски
20 × $0.01. Пул показал по запросу «$0.01 → ≈$0.0046» и списал с баланса $0.09 (27.96 → 27.87). Это 40% от
официальной цены (поиск $0.01 + токены ≈ $0.0115 за запрос): скидка пула 60% распространяется и на поиск. Поиск
у пула ≈ **$0.004**. Мы учитываем по официальному прайсу ($0.01), как и токены — `PRICE_MARKUP = 1.0`, скидка
пула в `usage_log` не заводится, так что в `/cost` поиск виден по официальной цене.

## Провайдеры поиска и режим чата (ТЗ `feat/gemini-models`, v1.9.0)
Схема `should_search` (Haiku) → провайдер → `service_block` с выбором провайдера (`search_with_provider`). Провайдеры:
- `claude` — нативный `web_search` Anthropic (всё, что выше). Только на Claude-моделях чата.
- `gpt` — `_gpt_web_search`: веб-поиск GPT (`gpt-6-luna`) через пул, работает при ЛЮБОЙ модели чата; выжимка идёт в
  `service_block` так же, как результаты Tavily.
- `tavily` — как раньше.

**Режим чата** — `chat_search_mode` (`auto|gpt|claude|tavily`, дефолт `auto`, таблица по образцу `chat_image_provider`),
команда `/searchmode [режим] [chat_id]` (чужой чат — только админ бота; в группе переключает любой, как модели).
`search_provider_for(chat_id, model_id)`:
- free → `SEARCH_PROVIDER_FREE` (env `tavily|gpt`, дефолт `tavily`, пока не замерена цена поиска GPT). Ручного выбора
  в free нет: не-админу отказ; админ может записать режим — включится после пополнения.
- paid, `auto`: Claude-модель → `claude` (при `NATIVE_SEARCH=0` → `tavily`), Gemini-модель → `gpt`;
- `gpt`/`tavily` — принудительно; `claude` при Gemini-модели невозможен → как `auto` (`/models` пишет «Claude →
  недоступен на Gemini, сейчас GPT»).
- **Фолбэк** (`NativeSearchUnavailable` или пул отклонил инструмент) → `gpt`, а если тот вернул `None` — `tavily`
  (с пометкой в логе); без Tavily — ответ без поиска. Тот же провайдер второй раз не зовём: платили бы дважды.
- Решение «искать или нет» для `gpt`/`tavily` — `should_search(text, reply_context)`; вход собирает `search_decision_input`:
  `<today>` (дата Berlin), `<message>` и отдельно `<reply_to>` — цитату не перепроверять, искать то, что в реплике (v2.24.2,
  инцидент 2026-11-27 в `docs/claude/incidents.md`). Дневной лимит поиска непроверенных
  (`_search_allowed`) — на все провайдеры (строки `kind=search` считаются независимо от `model`).
- `/search` в платном чате с режимом `gpt` идёт через GPT, иначе (в т.ч. `claude`, нативный поиск живёт только в
  диалоге) — Tavily, как раньше; в free — `SEARCH_PROVIDER_FREE`.

**`_gpt_web_search(query)`** (env `SEARCH_GPT_MODEL`=`gpt-6-luna`, `SEARCH_GPT_EFFORT`=`low`):
`POST {POOL_BASE_URL}/v1/responses`, `Authorization: Bearer <ключ бота>`, `tools=[{"type":"web_search"}]`, без
`max_output_tokens` и `store`, `requests` в потоке (без зависимости `openai`). Таймаут `(10, 40)`; одна повторная попытка
на 429/5xx/сеть; 400 при заданном `reasoning` → один повтор без него (принимает ли пул `reasoning.effort` у luna —
проверить на стенде); `None` при любой ошибке. Выжимка ≤ 3000 символов (инвариант про размер).
- **Источники:** `url_citation` из `output[].content[].annotations[]` (`title`, `url`), без дублей, ≤ 5, `utm_source=openai`
  срезан; ссылки настоящие (не редиректы). Строка `🔗 домен · домен` под ответом — всегда кликабельная (Markdown-ссылки,
  фолбэк plain только при отказе Telegram), до 3 доменов (`sources_line`), как у нативного поиска. Условие OpenAI —
  «inline citations must be made clearly visible and clickable»; предложение про ссылки рядом с фактом — в отчёте ТЗ.
- **Деньги:** LLM-строка `gpt_search`, модель `gpt-6-luna` (`LEGACY_PRICES`: $0.10/$0.50, кэш-чтение 10%): вход без
  `cached_tokens`, кэш-чтение отдельно, выход = `output_tokens` (reasoning внутри; при `total_tokens != input+output`
  warning в логе). Поиск — `kind=search`, `model=gpt` (в `/cost` — «GPT web_search»), по строке на
  `usage.server_tool_use.web_search_requests` (нет поля — по числу `web_search_call`), цена `GPT_SEARCH_PRICE = 0.0` —
  **НЕ ИЗВЕСТНО** («Search actions incur a tool call cost» без цифры), замерить по балансу пула.

**Замер стенда 2026-10-24 (`gpt-6-luna`, `/v1/responses`):** пул принимает `reasoning.effort` = `none|low|minimal` (дефолт —
`low`), ответ 200. Время сильно гуляет и от effort почти не зависит: 7–39 с, чаще 15–25 с (запрос «курс евро»: 25 / 19.5 /
39 / 24 с; на повторе 14 и 8 с). Число поисков в одном ответе 1–3 (`server_tool_use.web_search_requests`), от этого и время;
фраза «не более одного веб-поиска» картину не меняет. `usage`: `total_tokens == input + output`, `reasoning_tokens` внутри
`output_tokens`, `cached_tokens` ≈ 4096 внутри `input_tokens` — формула учёта верна (строка `gpt_search` на стенде:
0.000586 $ = формула). Модель сама вставляет в текст markdown-ссылки `([домен](url?...&utm_source=openai))` — `utm_*` чистятся и в
тексте, и в источниках; прочие трекинговые параметры сайтов (`GL_Campaign_ID`…) остаются. Сквозной прогон на `/flash`
(`should_search` 4.8 с + GPT 7.3 с + ответ flash 9.8 с) = 22 с — выше порога 20 с из ТЗ.

**Google Search (grounding Gemini) не используем.** Условия Gemini API (https://ai.google.dev/gemini-api/terms, раздел
Grounding with Google Search, сверено 2026-10-24): результат показывать только автору запроса и вместе с Search
Suggestions (HTML), нельзя изменять/перемежать другим контентом, «analyze… or otherwise learn from». Схема «нашли → модель
чата пересказала в группу» им противоречит. Рабочий вызов нативной полосы с `google_search` остаётся в истории git
(ветка `feat/gemini-search`, коммит `bf4c8d5`), в коде его нет.

## Открыто
- Стоимость токенов выдачи: сравнить среднюю цену реплики с поиском — Tavily против нативного (шаг 9 чек-листа).
