# Обработка ошибок API (v0.8.2)

Перед добавлением нового вызова Anthropic/HTTP API, правкой `api_errors.py`,
`reply_api_error`, ретраев, `response_text`/`parse_json_lenient` — читай этот файл.

**Инвариант: пользователь НИКОГДА не видит сырой текст исключения.** Паттерн
`except Exception as e: reply_text(f"Ошибка: {e}")` выпилен целиком — не возвращать.
Всё идёт через `api_errors.reply_api_error(send, exc, *, context_label, default=None,
clear_hint=...)`: полный traceback (`exc_info=True`) в `logger.error`, пользователю —
короткая фраза в характере Клодушки.

## Классы ошибок (проверено на anthropic 0.43.0, заново на 1.7.0 — 2026-09-19)
- **529 overloaded / любой 5xx → ретраебельно, тон «не наша вина».** На 0.43.0 единственным
  классом под весь 5xx был `anthropic.InternalServerError` — своего класса под 529 не было.
  **С 1.x это изменилось**: у 529 теперь свой класс `anthropic.OverloadedError`, и это
  СЕСТРА `InternalServerError` под `APIStatusError`, НЕ её подкласс (проверено по
  исходнику `_client.py`: `if status_code == 529: return OverloadedError(...)`, и только
  ниже `if status_code >= 500: return InternalServerError(...)` — отдельная ветка).
  `isinstance(exc, anthropic.InternalServerError)` при обновлении на 1.x молча переставал
  бы ловить именно 529 — самый частый транзиентный статус Anthropic. Найдено и починено
  при обновлении зависимостей (2026-09-19): `is_retryable`/`user_message` в `api_errors.py`
  теперь классифицируют по `isinstance(exc, anthropic.APIStatusError) and exc.status_code
  >= 500`, а не по конкретному классу — переживает появление новых 5xx-подклассов в
  будущих версиях SDK, не только этот один инцидент.
- **429 → `RateLimitError`** — ретраебельно, «притормози».
- **401/403 → `AuthenticationError` / `PermissionDeniedError`** — пользователю нейтрально,
  в лог явное «ПРОВЕРЬ ANTHROPIC_API_KEY».
- **400 с `prompt is too long` → `BadRequestError`**, ловится `api_errors.is_prompt_too_long()`.
  Проверяет И текст исключения, И `exc.body`: SDK обычно кладёт тело в сообщение
  (`Error code: 400 - {...}`), но в ветке «ответ закрыт до чтения» строит голое
  `Error code: 400` с `body=None` — тогда распознать невозможно и сработает общая ветка.
- **400 `blocked by provider safety policy` → `BadRequestError`**, ловится `api_errors.is_safety_block()`
  (текст исключения и `exc.body`). Фильтр провайдера модели режет запрос целиком; триггер — в контексте (system/история),
  не в реплике. Пользователю — отдельный текст в `user_message` (не «переформулируй»); ретрай и фолбэк не нужны
  (400 не переключает). Что чистить — `docs/claude/incidents.md`, 2026-10-30. С v2.1.0 диалог сам повторяет запрос без истории
  и после двух блоков подряд ищет и скрывает виновную строку — `docs/claude/safety-unblock.md`.
- **402 «insufficient balance» → голый `APIStatusError`** (своего класса в SDK нет),
  ловится `api_errors.is_insufficient_balance()` по `status_code`. Кошельков два: баланс ключа
  на пуле `router.apitoken.sale` и предоплата Google AI Studio (тело `type: google_native`, `is_google_native_error`) — лог
  («ПОПОЛНИ БАЛАНС на прокси» / «ПОПОЛНИ ПРЕДОПЛАТУ Google AI Studio») и алерт называют свой (v2.27.1). 402 Google — повод для
  фолбэка всегда, до `reply_api_error` доходит, только если дальше идти некуда. НЕ ретраебельно: чинится
  только пополнением. Пользователю — шутка про «скиньтесь на токены», в лог —
  «ПОПОЛНИ БАЛАНС», админу — сообщение в личку. До v0.9.2 падало в общую ветку,
  и пользователь видел «сломалось на моей стороне» (41 раз 2026-08-03).
  - Админа зовёт `api_errors.set_admin_notifier(fn)` — хук, а не прямой вызов бота:
    модуль общий с whatsapp.py и про `Application`/`ADMIN_IDS` знать не должен.
    Telegram регистрирует `notify_admins` в `post_init`; whatsapp.py хук не ставит
    (некому слать) и просто молчит.
  - **Кулдаун `BALANCE_ALERT_COOLDOWN` (30 мин, раздельный по кошельку `pool`/`google`) не убирать**: 2026-08-03 прилетел
    41 такой ответ за два часа — без кулдауна это 41 сообщение в личку подряд.
  - Уведомление висит на `reply_api_error`, то есть только на пользовательских путях.
    Фоновые вызовы (память, `should_search`) 402 лишь логируют — это осознанно.
- **`APIConnectionError`** (и наследник `APITimeoutError`) — ретраебельно.
- Всё остальное — общая фраза + полный лог.

## ГЛАВНОЕ ПРАВИЛО: никаких блокирующих вызовов API из event loop
`client.messages.create` синхронный. Прямой вызов из async-хендлера вешает ВСЕГО бота
на всё время запроса плюс всю лестницу SDK-ретраев. Три легальных способа:

| Что | Как звать | Ретраи |
|---|---|---|
| Пользовательский запрос (диалог, фото, файл, /search, /review) | `await call_claude(context, chat_id, label=..., **kwargs)` | свои, с «печатает…» |
| Служебный `messages.create` из async-кода (перевод, капча, приветствие, дневной обзор, фильтр фактов) | `await aux_create(**kwargs)` | SDK-шные |
| Синхронная функция целиком (`should_search`, `web_search`, `check_captcha_answer`) | `await call_claude_aux(fn, *args)` | SDK-шные внутри |
| `messages.create` внутри синхронной функции | `sync_create(**kwargs)` | SDK-шные |

`call_claude` и `sync_create` — единственные две точки входа в API; обе считают токены. Исключение по форме, не по
учёту: `call_claude_stream` (диалог с нативным поиском, стриминг) — тот же `call_with_retry` и `_track_response`.
Ошибка ПОСРЕДИ стрима приходит HTTP 200 с телом `{"error": {"type": ...}}`: `is_retryable` смотрит на
`stream_error_type` (`overloaded_error`/`api_error`/`rate_limit_error`), не только на `status_code`.

Фоновые (`extract_memory`, `extract_all_participants_memory`, `greet_new_member`) —
`_spawn_background_task(asyncio.to_thread(...))`, НЕ голый `asyncio.create_task`: без
сохранённой ссылки на task её может собрать GC до завершения (прямое предупреждение
в документации asyncio). `_spawn_background_task` (bot.py и, отдельной копией, whatsapp.py
— модули друг друга не импортируют, см. `.claude/rules/whatsapp.md`) держит ссылку в
модульном `_background_tasks: set` и снимает её через `add_done_callback` по завершении.
Введено 2026-09-19 (`d71d7c9`, живой баг найден при ревью `handle_wa_message` в
whatsapp.py, тот же паттерн нашёлся и в bot.py в трёх местах — все три починены заодно).
Прямой `client.messages.create(` остался ровно в одном месте — внутри `sync_create`.
Добавляешь новый вызов — выбери строку из таблицы, не пиши напрямую.

**Отдельная категория — блокирующий `requests.post` к сторонним HTTP API (Gemini,
GPT Image), не к Anthropic SDK.** Тот же принцип, тот же симптом (весь бот стоит на всё
время запроса), другой источник. `_try_gemini_image` был последним таким исключением
(блокировал по месту, комментарий «исторически так, не трогать») — 2026-09-19 (`a9912bc`)
переведён на `await asyncio.to_thread(http_requests.post, ...)`, как `_try_gpt_image` и
`_transcribe_audio_gemini`. Все три HTTP-вызова к Gemini/GPT-image теперь однотипны —
подробности в `docs/claude/images.md` и `docs/claude/media.md`.

## Фолбэк между провайдерами
Если модель недоступна (5xx/529/429/сеть/404), обёртки переключают запрос по цепочке до двух переходов (v2.21.0) — правила, конфиг, липкое окно,
повод по поставщику (`should_fallback(exc, next_model)`: Google 401/402/403/429 всегда, 402 пула только если дальше нативное звено) и результаты проверки
пула и Google в `docs/claude/model-fallback.md`. На основной и промежуточном звене одна повторная попытка (2 с), полная лестница `RETRY_DELAYS` — только
на последнем; 400 (запрос, safety) не переключает. `call_with_retry(..., delays=...)`.

## Ретраи: два уровня, не путать
1. **SDK-ретраи** (`ANTHROPIC_SDK_RETRIES = 3` в конструкторе `anthropic.Anthropic`) —
   для служебных вызовов. SDK ретраит 408/409/429/5xx, бэкофф 0.5→8с, блокирующий —
   поэтому и они обязаны идти через поток (см. таблицу выше).
2. **Свои ретраи** (`api_errors.call_with_retry`, паузы `RETRY_DELAYS = (2, 6, 15)`) —
   для пользовательских вызовов. Работают на `client_noretry`
   (`client.with_options(max_retries=0)`), иначе задержки перемножились бы.

**Индикатор держится ВСЮ паузу, а не дёргается после неё.** `send_chat_action` живёт в
Telegram ~5 секунд, а пауза бывает 15 — поэтому `_sleep_with_keepalive` поднимает фоновую
задачу `_keep_chat_action`, тикающую каждые 4 секунды, и гасит её по окончании сна.
`_keep_chat_action(bot, chat_id, action, stop_event)` общий и для «печатает…», и для
«отправляет фото…» в рисовании — не разводить обратно на две функции.

## 400 prompt is too long: резать ТОТ компонент, который весит
`db.save_message()` вызывается ПОСЛЕ успешного запроса, поэтому упавший запрос не пишет
историю — следующее сообщение собирает тот же промпт и падает снова, чат заклинивает
навсегда (инцидент 2026-07-26, `docs/claude/incidents.md`).

Лечение: сравнить `system_chars(system)` и `history_chars`, и резать доминирующий компонент.
- **История больше** → `api_errors.halve_history()`, подсказка про `/clear`.
- **System больше** → пересборка `build_system(..., include_memory=False)` (длина — `system_chars`, не `len`),
  подсказка про `/forget`. В инциденте 26.07 вес был именно здесь: 236k токенов
  групповой памяти против ~7k истории — обрезка истории не спасла бы, а совет «/clear»
  был бы бесполезен, потому что `/clear` чистит `conversations` и НЕ трогает память.
- **Обрезка ничего не изменила** (`halve_history` вернул `None`, пересборка не ужалась) →
  повтора НЕТ, сразу сообщение. Иначе это лишний вызов с гарантированным тем же 400.

`halve_history` возвращает `None`, когда резать нечего, и откатывается к ПОСЛЕДНЕМУ
user-сообщению (не к последнему вообще) — иначе на хвосте из одних assistant вернулся бы
одинокий assistant и API отдал бы другой 400, про чередование ролей.
Повтор ровно ОДИН. В лог — `PROMPT TOO LONG` с размерами по каждому компоненту ДО и ПОСЛЕ.

## Разбор ответа: никогда не `content[0].text`
`content` — список блоков, и первым может идти НЕ текст. У пятого поколения адаптивное
мышление включено по умолчанию, поэтому `content[0]` — thinking-блок (при
`display="omitted"` вообще с пустым текстом). `response.content[0].text` на таком ответе
падает с `AttributeError`, а при отказе модели (`stop_reason="refusal"`, пустой `content`)
— с `IndexError`. Оба — не ошибки API, поэтому пользователь видел «Что-то сломалось
на моей стороне» при полностью успешном запросе. Так сломался групповой чат сразу после
миграции на `claude-opus-5` (v0.9.0).

Всегда `api_errors.response_text(response)` — перебирает блоки и склеивает текстовые.
Пустая строка — ЛЕГАЛЬНЫЙ результат (отказ / только thinking / упёрлись в max_tokens),
и её обязан проверить каждый вызывающий: пустой `reply_text("")` роняет отправку.
Диагностика для лога — `api_errors.response_debug(response)` (stop_reason, типы блоков,
output_tokens, модель).

## Уровень логов httpx: не поднимать обратно на INFO
`logging.getLogger("httpx").setLevel(logging.WARNING)` рядом с `basicConfig` в bot.py.
На INFO httpx печатает полный URL каждого запроса, а в URL Telegram API лежит **токен
бота** — 51 069 строк из 57 066 (89% лога) содержали его открытым. Это и утечка токена
всем, у кого есть доступ к `docker logs`, и шум, в котором тонут настоящие ошибки.

## Логирование размера промпта
Перед каждым основным вызовом:
`PROMPT uid=... chat=... model=... system=... history_chars=... msgs=... imgs=...`

`api_errors.history_stats()` считает **только текстовые блоки**, картинки — отдельным
счётчиком `imgs`. base64 изображения в `history_chars` включать нельзя: одна картинка —
сотни килобайт, метрика распухает и перестаёт соотноситься с токенами. Именно этих цифр
не хватало при разборе июльского инцидента (`docs/claude/incidents.md`) — не удалять и
не «упрощать» обратно до `str(content)`.

## Разбор JSON из ответа модели: только `parse_json_lenient`
`text.find("{")` + `text.rfind("}")` — мина, а не разбор. Если ответ обрезан по
`max_tokens`, `rfind` находит ВНУТРЕННЮЮ скобку последнего целого элемента, срез выходит
вида `{"participants": [{...}, {...}` и `json.loads` падает с `Expecting ',' delimiter`.
Теряется не хвост, а ВСЁ окно памяти по всем участникам сразу, и молча: `except` глотал.

Всегда `api_errors.parse_json_lenient(text, "{" | "[", label=...)`: сначала строгий
разбор, при неудаче — досборка (скан глубины скобок с учётом строковых литералов,
последний недописанный элемент отбрасывается). `None` = разобрать не удалось вообще.
Применён во всех четырёх точках: `extract_memory`, `extract_all_participants_memory`,
фильтр фактов в `greet_new_member`, `whatsapp.extract_memory`. Не возвращать find/rfind.

Рядом — `api_errors.was_truncated(response)` (`stop_reason == "max_tokens"`). Проверять
ОБЯЗАТЕЛЬНО при разборе структурированного ответа: без этой строки факт обрезки не виден
в логе вообще, и ошибка выглядит загадочной. Живой случай потери ~11% извлечений памяти
из-за этого — инцидент 2026-08-03 в `docs/claude/incidents.md`.

## Разбор ответа `should_search`: только `parse_search_decision`
`should_search` (bot.py и whatsapp.py) — классификатор «нужен ли веб-поиск», ответ
модели должен быть либо `NO`, либо короткий поисковый запрос. `result.upper() == "NO"`
в чистом виде — та же мина, что голый find/rfind для JSON: если модель вместо
классификации сболтует что-то ("Я понимаю, что вы делитесь своим опытом…"), это
целиком уходит в Tavily как поисковый запрос, а результат — пользователю как «гуглёж
подсказал». Живой случай — стенд 2026-09-19, `docs/claude/incidents.md`.

Всегда `api_errors.parse_search_decision(raw, label=...)`: берёт первую непустую
строку, если она начинается с `NO` (без учёта регистра) — поиска нет, готово (даже
если модель дописала болтовню ПОСЛЕ NO — решение уже верное). Иначе строка обязана
быть похожа на короткий запрос: не длиннее 80 символов, единственная непустая строка
в ответе, не похожа на законченное предложение (не длиннее 6 слов, если кончается на
`.`/`!`/`?`/`…`) — иначе невалидный ответ, поиска нет, `warning` в лог с первыми 100
символами сырого ответа. Текст пользователя, который классифицируется, оборачивается
в `<message>...</message>` в промпте — system-prompt явно говорит, что это данные для
классификации, не реплика для ответа.

## Общий обработчик ошибок хендлеров (`on_error`, v2.4.2)
`app.add_error_handler(on_error)` в `main()`. Без него PTB писал в лог «No error handlers are registered» с traceback на любое
необработанное исключение — в том числе когда бота лишили права писать в группе (живой случай на стенде 2026-11-01, `/activity`).
`Forbidden` и `BadRequest` про права/запрет записи/«chat not found» → `logger.warning` одной строкой; остальное → `logger.error` с
traceback. Пользователю ничего не шлётся. Это страховка, а не замена: ошибки API модели по-прежнему ловит `reply_api_error` по месту.

## Потолок ожидания SDK-ретраев (`SDK_RETRY_WAIT_CAP`, v2.5.1)

SDK при 429/5xx слепо ждёт заголовок `Retry-After` (проверено в anthropic 1.7.0: `_calculate_retry_timeout` возвращает `min(retry_after, 4_294_967)`).
Пул отдал `429` с «866 с» — служебный вызов (`sync_create` в потоке) висел 14 минут, а PTB обрабатывает апдейты ПО ОЧЕРЕДИ
(`concurrent_updates` не включён) — на стенде 2026-11-02 перестали отвечать все команды. Поэтому у `client` (не у `client_noretry`, у него ретраев нет)
ожидание между ретраями ограничено `SDK_RETRY_WAIT_CAP = 10` с; короткий `Retry-After` пула уважаем. После исчерпания ретраев — обычный фолбэк
(`sync_create` → GPT, `docs/claude/model-fallback.md`). Тест — `scripts/test_help_and_retry_cap.py`. Новый клиент SDK с ретраями — патчить так же.

## Сбои связи с Telegram (v3.1.1, ТЗ `docs/claude/tz-tg-network.md`, инцидент 2026-12-11)

Одиночные обрывы соединения с `api.telegram.org` (3–6 в сутки: `NetworkError: httpx.ConnectError` на `start_tls`, изредка `TimedOut`, `Bad Gateway` на `get_updates`) — штатный шум сети, не авария. Правила:
- **Повтор запроса — только в подклассе `RetryingHTTPXRequest(HTTPXRequest)`** (`bot.py`, подключён `Application.builder().request(...)`; `get_updates_request` не трогаем — опрос PTB повторяет сам). Повторяется ТОЛЬКО заведомо неотправленный запрос
  (`_tg_request_not_sent`): `NetworkError` с `__cause__` `httpx.ConnectError` и `TimedOut` с `__cause__` `httpx.ConnectTimeout`; до двух повторов, паузы `TG_CONNECT_RETRY_DELAYS` = 0.5 и 1.5 с, каждый повтор — `warning` одной строкой (метод Bot API и класс причины; токен стоит в `url` — в лог не пишем).
  `ReadTimeout`/`WriteTimeout`/`RemoteProtocolError`/`ReadError` — НЕ повторяем (запрос мог дойти, получится дубль сообщения), `PoolTimeout` — тоже (перегрузка, не сеть).
  Multipart (файлы) повторяется, только если содержимое — байты (`_multipart_resendable`; `InputFile` из байтов PTB 22.8 собирает заново на каждый `httpx.request`), иначе не повторяем.
- **Второстепенное не обрывает главное:** индикатор «печатает…» — только через `_typing` (best-effort, `debug`); пассивное распознавание медиа в группе — через `_passive_media`/`_passive_photo_row`: сбой скачивания или модели → строка без содержимого (`[Фото] подпись`, `[Голосовое]`, `[Кружок]`, `[Видео]`, `[GIF]`),
  запись в `group_messages` ВСЕГДА, `warning` одной строкой; адресованное голосовое/кружок/видео/гифка — весь блок разбора в `try`, сбой → `reply_api_error` («Не смогла скачать файл из Telegram…»), не необработанное исключение. Ветки документа/фото (`handle_message`, `handle_dev_message`) уже были в `try` с `reply_api_error`.
- **`on_error`:** `NetworkError`/`TimedOut` (включая опрос без чата; `BadRequest` — подкласс `NetworkError` в PTB 22.8, но это ошибка нашего запроса: остаётся `error` с traceback) — `warning` одной строкой без traceback.
- **Дневной обзор:** лог различает «не сгенерирован», «сгенерирован, но не доставлен» (в историю чата как доставленный не пишется) и «доставлен, но не записан в историю».

## Параллельная обработка апдейтов (v2.7.0, `PerChatUpdateProcessor`)

ТЗ — `docs/claude/tz-concurrent-updates.md`, чек-лист — `docs/claude/staging-checklist-concurrent-updates.md`. До v2.7.0 PTB обрабатывал апдейты
по одному (один долгий `await` стоял всем чатам; 2026-11-02 — `Retry-After: 866`, см. `incidents.md`).

**Что в исходнике PTB 22.8** (читали, не по памяти): при `max_concurrent_updates > 1` `Application.__update_fetcher` делает на КАЖДЫЙ апдейт
`create_task(__process_update_wrapper(update))` → отдельная задача asyncio, у неё своя копия contextvars (`usage_ctx` изолирован); при `== 1` апдейт
ждётся в самой задаче-fetcher'е (старое поведение). `BaseUpdateProcessor.process_update` помечен `@final` и берёт общий семафор ДО `do_process_update`.

**Как устроено** (`bot.py`, перед `post_init`):
- `PerChatUpdateProcessor(MAX_CONCURRENT_UPDATES)` подключён `Application.builder().concurrent_updates(...)`. Ключ очереди — `effective_chat.id`,
  иначе `effective_user.id`, иначе без очереди (только общий лимит).
- Порядок взятия: **замок чата → общий слот** (свой `asyncio.Semaphore`; иначе флуд одного чата занял бы все слоты). Поэтому `process_update`
  переопределён (в PTB он `@final` — это осознанный обход; контракт держит `scripts/test_concurrent_updates.py`, при апдейте PTB его запускать).
- Порядок внутри чата: задачи стартуют в порядке создания, до `async with lock` нет `await`, `asyncio.Lock` — FIFO. НЕ вставлять `await`
  перед взятием замка в `process_update`.
- Запись замка живёт, пока есть держащий/ожидающий, потом удаляется. Исключение/отмена апдейта замок не держит.
- `MAX_CONCURRENT_UPDATES` (по умолчанию 16; `1` = как раньше, строго по одному — **аварийный откат без кода**: `.env` + `docker compose up -d --force-recreate`).
  Без переменной работает дефолт 16 — в т.ч. после `/update`.
- **Исключение: `pre_checkout_query`** (оплата Stars, `docs/claude/billing.md` → «Пополнение Stars») идёт мимо замка и слота (`process_update` проверяет `update.pre_checkout_query` первым): ответить надо за 10 с, у него нет чата → ключ = `user_id` = очередь лички, где может идти многосекундный ответ модели. Хендлер `on_pre_checkout` лёгкий (только проверки по БД) — держать таким; тест `test_processor_does_not_queue_pre_checkout`. `gate_update` пропускает мимо проверок бана сообщения с `successful_payment` (деньги уже взяты).
- `THREAD_POOL_WORKERS` (по умолчанию 32) — размер пула `asyncio.to_thread` (`loop.set_default_executor` в `post_init`).
- SQLite: `sqlite3.connect(..., timeout=30)` в `db.get_conn` (было 5 с), WAL уже включён; `record_usage` — `BEGIN IMMEDIATE`. Длинных транзакций не вводить.
  Обращения к SQLite в хендлерах по-прежнему синхронные прямо в event loop (короткие, как и раньше) — параллельная запись из потоков делает их ожидание
  на блокировке чуть вероятнее; цель — не «database is locked», а короткое ожидание.
- Логи: фильтр `_ChatLogFilter` дописывает ` [chat=<id>]` к каждой строке, записанной внутри обработки апдейта (по `usage_ctx`), если `chat=` в ней уже нет.

**Правило для нового кода:** модульное изменяемое состояние — с ключом по чату (тогда очередь чата его защищает) или с явной защитой; проверка-и-запись
через `await` по ключу, общему для РАЗНЫХ чатов (модель, пользователь в двух чатах, глобальный флаг), — гонка. Проверка-и-запись без `await` между ними
в event loop атомарна (но не из `to_thread`-потоков).

**Аудит глобального состояния (2026-11, v2.7.0)** — ни одной гонки, требующей правки кода:
- ключ = чат / (чат, пользователь) / личка пользователя (= чат): `_known_groups`, `_bonus_checked`, `_free_msg_counter`, `_activity_last_check`, `_recent_addresses`,
  `_safety_*`, `_reaction_chain`, `_reacted`, `_HISTORY_ANCHORS`, `_dev_albums`, `_street_notified`, `captcha_state` — защищены очередью чата (и проверка-запись у них без `await`);
- глобальные/по модели — только косметика: `_fallback_until`, `_last_fallback_alert`, `_unknown_model_warned`, `api_errors._last_balance_alert` (из потоков `sync_create`: возможен
  лишний дубль предупреждения/сообщения админам — не ущерб);
- `_ma_cache` — мини-приложение, свой сервер на том же loop, от очереди апдейтов не зависело и не зависит; `_background_tasks`, `usage_ctx` — безопасны;
- установленные один раз в `post_init`: `_admin_bot`, `_main_loop`, `context_bot_id`, `bot_username`, `_miniapp_server`; `CAPTCHA_ENABLED` — булев флаг админ-команды.
- Известное допущение: дневной лимит непроверенного участника, пишущего одновременно в двух группах, может пропустить +1 ответ.
- Известный риск: лимиты Telegram на отправку (флуд в нескольких чатах сразу) — `AIORateLimiter` не подключали (новых зависимостей нет), смотреть 429 от Telegram в логах.
