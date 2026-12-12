# Клодушка — Telegram-бот с Claude API

## Definition of Done (читать первым)

Задача НЕ считается выполненной, пока не сделано всё из списка. Это не опция
и не «если попросят» — это часть любой задачи, напоминать не будут.

1. **CLAUDE.md или соответствующий файл в `docs/claude/`/`.claude/rules/` обновлён**,
   если изменилось хоть что-то из: архитектура, схема БД, список команд, инварианты,
   известные грабли, workflow, зависимости, модели. Обновлять в том же коммите, что и
   код, — не «потом». Если не уверен, какой файл — см. индекс ниже; когда меняется
   что-то, задевающее сам этот индекс (новая тема, новый файл) — обновлять и его.
2. **README.md обновлён**, если изменился пользовательский интерфейс
   (новые/удалённые команды, изменение поведения).
3. **`USER_HELP` / `ADMIN_HELP` обновлены**, если добавлена или удалена команда.
4. **Синтаксис проверен**: `python3 -c "import ast; ast.parse(open('bot.py').read())"`
   для каждого изменённого .py. Плюс проверка на повторяющиеся имена верхнего уровня (дубль `def` молча перекрывает первую функцию, инцидент 2026-11-10): `python3 -c "import ast,collections as c; t=ast.parse(open('bot.py').read()); print([k for k,v in c.Counter(n.name for n in t.body if hasattr(n,'name')).items() if v>1])"` — должен быть `[]`.
5. **Версия предложена по SemVer** с обоснованием и готовым текстом для тега.
   Тег ставит Алексей вручную — не создавать самостоятельно.
6. **Отчёт о том, что НЕ сделано**: если что-то отложено или не проверено — сказать явно,
   а не умолчать.

Если правка затрагивает system-prompt, память, историю или лимиты — обязательно
оценить влияние на размер контекста и написать об этом в отчёте.

## Тематические файлы — где что искать

Это ядро; подробности вынесены в тематические файлы (не `@`-импорты — грузятся только
когда сам их откроешь). Перед правкой соответствующей области — сначала прочитай файл:

- Рисование (`react`/`REACTIONS`, `_try_gemini_image`, `_try_gpt_image`, `_draw_and_send`, `DRAW_MARKER_RE`,
  `LEAKED_DRAW_RE`, `IMAGE_PROVIDERS`, `GEMINI_IMAGE_PRICING`, `/imagine [2k]` `/banana` `/bananapro` `/gptimage` `/flare`
  `/sunburst` `/imagemodels`, `parse_draw_request`, `draw_intent`) — `docs/claude/images.md`; ТЗ «дословно только в кавычках» — `docs/claude/tz-draw-intent.md`; чек-лист стенда — `docs/claude/staging-checklist-draw-intent.md`
- Режимы характера (мета-отказ модели: `looks_like_meta_refusal`, `neutralize_meta_refusal`, `META_REFUSAL_FALLBACK`, v2.31.2 — раздел «Мета-отказ» в `docs/claude/personas.md`; `PERSONAS`, `/classic /business /toxic /flirt /granny /personas`, `_persona_text`, `CORE_IDENTITY`/`_core_rules`,
  `get_chat_persona`, `get_review_persona`, `chat_review_persona`, `/review_persona`, `free_persona`, `personas/*.md`, volume `./personas`) — `docs/claude/personas.md`; ТЗ — `docs/claude/tz-personas.md`; ТЗ «характер обзора отдельно» — `docs/claude/tz-review-persona.md`
- Файлы целиком (`[[FILE: имя]]`, `FILE_MARKER_RE`, `extract_files`, `_file_sent_note`, `FILE_*`) — `docs/claude/files.md`
- Настройки чата (`SETTINGS`, `ChatSetting`, `can_change`, `apply_setting`) — `docs/claude/settings.md`; ТЗ — `docs/claude/tz-settings-registry.md`; чек-лист стенда — `docs/claude/staging-checklist-settings-registry.md`
- Групповой чат (`build_group_messages`, `group_messages`, `reply_context`/`_bot_reply_quote`, `detect_repeat`, `compute_strike`, `_apply_strike`, `chat_ignores`, `/autoignore /unignore /activity`, `activity_should_check`, эмодзи-реакции (v2.25.0: `message_reactions`, `group_messages.tg_message_id`, `on_message_reaction`, `reactions_note`, `reaction_check`/`reaction_should_check`, `REACTION_*`; ТЗ `docs/claude/tz-reactions.md`, раздел «Реакции» в `docs/claude/group-chat.md`, чек-лист — `docs/claude/staging-checklist-reactions.md`), управляющие чата (`chat_managers`, `/manager`, `/managers`, `is_real_chat_admin`), гейтинг доступа,
  `/ratelimit`, `is_chat_admin`) — `docs/claude/group-chat.md`; ТЗ активности и автоигнора — `docs/claude/tz-group-behavior.md`; ТЗ «тёзки и смена ника в транскрипте» (issue #3, v2.23.0; `group_sender_labels`, `participants_note`, `PARTICIPANTS_NOTE_MAX_CHARS`) — `docs/claude/tz-group-nicks.md`, раздел «Тёзки и смена ника в транскрипте» в `docs/claude/group-chat.md`; чек-лист стенда — `docs/claude/staging-checklist-group-nicks.md`; ТЗ «эмодзи-реакции: читать чужие и ставить свои» (`message_reactions`, `reactions_note`, `reaction_check`; сделано, v2.25.0) — `docs/claude/tz-reactions.md`; ТЗ «отредактированные и пересланные сообщения» (`handle_edited_message`, `conversations.tg_message_id`, `forward_label`, `FORWARD_RULE`, `edited_row_content`, `replace_row_caption`; сделано, v2.26.0, issue #8; раздел «Правка сообщения и пересланное» в `docs/claude/group-chat.md`) — `docs/claude/tz-edits-forwards.md`, чек-лист — `docs/claude/staging-checklist-edits-forwards.md`
- Голос/видео/кружочки/GIF (`_transcribe_audio_gemini`, `_extract_video_frames`,
  `_describe_media`, ветки `voice`/`video_note`/`video`/`animation`) —
  `docs/claude/media.md`
- Дневной обзор (`daily_chat_review`, `cmd_review`, `/review_on`, `/review_off`,
  `run_daily`, `BERLIN_TZ`, `_review_window`, `build_review_log`, `REVIEW_CMD_COOLDOWN_MIN`, `db.get_last_review_ts` (`/review` админам чата, v2.24.0; ТЗ `docs/claude/tz-review-chat-admins.md`, чек-лист `docs/claude/staging-checklist-review-chat-admins.md`), `split_review_sessions`, `prepare_review_input`, `REVIEW_*`, `_review_history_text`, `GROUP_MESSAGES_KEEP`) — `docs/claude/daily-review.md`; ТЗ «характер обзора отдельно» — `docs/claude/tz-review-persona.md`; чек-лист стенда — `docs/claude/staging-checklist-review-persona.md`; ТЗ «весь день + блоки тем» — `docs/claude/tz-daily-review-topics.md`; чек-лист стенда — `docs/claude/staging-checklist-review-topics.md`; ТЗ «`/review` админам чата и управляющим, платный чат, раз в час» (`REVIEW_CMD_COOLDOWN_MIN`, `get_last_review_ts`; не сделано) — `docs/claude/tz-review-chat-admins.md`
- Модели и цены (С 2026-12-11 ПУЛ ЗАКРЫТ: актуальный реестр — в начале `docs/claude/models-and-costs.md`; ТЗ `docs/claude/tz-pool-gone.md`, записка исполнителю `docs/claude/tz-pool-gone-note.md`; Часть 2 (Claude API, Haiku 5.5, наценка +10%, межпровайдерный фолбэк, v3.0.0) — первый блок того же файла, чек-лист стенда — `docs/claude/staging-checklist-claude-direct.md`; ниже про Carbon/Neon/Luna/Hydrogen/пул — история; `MODELS` = Gemini Carbon (`/carbon`, дефолт paid с v2.30.0)/Neon (`/neon`) + GPT-6 Luna через пул (Flash и Argon пула убраны 2026-12-01 — `/flash` `/argon` выбирают `flash_g` `argon_g`), `SERVICE_MODELS` (Hydrogen — служебная, в чате не выбирается), нативная полоса Google `/argon_g /neon_g /flash_g /lite` (`google_native_create`, `_messages_create`, `is_native_model`, `effective_price`/`price_steps`, `GOOGLE_NATIVE_MARKUP`), `/luna`, заглушки `/haiku /sonnet /opus /fable`, `/models`, `calc_llm_cost`, миграции `no_anthropic_models` и `lite_gone`) —
  `docs/claude/models-and-costs.md`; ТЗ «Flash-Lite убрана, служебка и free на Luna» — `docs/claude/tz-lite-gone.md` (замеры пула 14.11 — `docs/claude/bench/2026-11-14-*.txt`);
  чек-лист стенда `fix/lite-gone` — `docs/claude/staging-checklist-lite-gone.md`; ТЗ «Gemini 4 Neon — `/neon` (пул) и `/neon_g` (Google)» —
  `docs/claude/tz-neon.md` (сделано, v2.18.0), чек-лист стенда — `docs/claude/staging-checklist-neon.md`; ТЗ «`thinking` с бюджетом 1024 для Gemini пула» (issue #34, v2.31.0) — `docs/claude/tz-thinking-low.md`, чек-лист — `docs/claude/staging-checklist-thinking-low.md`; ТЗ «пул убрал Flash и Argon: Carbon — дефолт paid, Hydrogen, голос на Flash-Lite у Google» (issue #32, v2.30.0) — `docs/claude/tz-flash-argon-gone.md`, чек-лист — `docs/claude/staging-checklist-carbon-default.md`; замер кандидатов (#31) — `docs/claude/bench/2026-12-01-*`
- Prompt caching (`x-session-id` у вызовов пула — `pool_session_id`, `pool_lane`, `POOL_SESSION_SALT`, `_messages_create`, раздел «Неявный кэш Gemini у пула» в `docs/claude/prompt-cache.md`, issue #35, v2.31.1; `build_system`, `service_block`, `mark_cache_tail`, `pick_history_window`,
  `PROMPT_CACHE`, `HISTORY_STEP`, `CACHE_TTL_PERSONA`) — `docs/claude/prompt-cache.md`
- Поиск (платный режим на Claude Haiku 5.5 через Claude API — `_claude_web_search`, `parse_claude_search`, `provider_search`, `SEARCH_CHAIN`, `CLAUDE_API_KEY`, `SEARCH_HAIKU_*`, `CLAUDE_SEARCH_PRICE`, режим `haiku`, раздел «Поиск Claude Haiku 5.5» в `docs/claude/native-search.md`; сравнение провайдеров 2026-11-29, issue #27: `scripts/bench_search.py`, раздел «Сравнение провайдеров» в `docs/claude/native-search.md`, ТЗ `docs/claude/tz-search-bench.md`; `sources_line`, провайдеры gpt/tavily, `/searchmode`, `chat_search_mode`, `search_provider_for`, `_gpt_web_search`, `SEARCH_PROVIDER_FREE`, `SEARCH_GPT_*`;
  нативный web_search Anthropic удалён 2026-10-28, файл — история) — `docs/claude/native-search.md`; ТЗ «сравнение провайдеров поиска: GPT, Tavily, Google grounding, Claude API» (`scripts/bench_search.py`, замер без правки бота; issue #27, замер сделан 2026-11-29) — `docs/claude/tz-search-bench.md`
- Деньги и доступ (`usage_log`, `chat_credits`, баланс, тарифы paid/free, `usage_ctx`,
  `_record_usage`, `gate_update`, `/cost`, `/topup`, `/verify /unverify /ban /unban`,
  лимиты непроверенных, стартовый бонус, `/fable`-подтверждение; пополнение звёздами Telegram — `/pay` `/terms` `/paysupport` `/refund`,
  `STARS_USD_RATE`/`STARS_PACKS`, `star_payments`, `apply_topup`/`notify_topup`, `check_star_payment`, `on_pre_checkout`/`on_successful_payment`,
  `star_payment_record`/`star_refund_begin`) — `docs/claude/billing.md` → «Пополнение Stars»; ТЗ — `docs/claude/tz-stars-topup.md`; чек-лист стенда —
  `docs/claude/staging-checklist-stars-topup.md`; `/pay` без засорения чата (URL-кнопки `createInvoiceLink`, кэш ссылок, одно меню на чат, v2.12.1) — `docs/claude/staging-checklist-pay-links.md`
- Ошибки API, ретраи, блокирующие вызовы, `response_text`, `parse_json_lenient`, параллельные апдейты (`PerChatUpdateProcessor`, `MAX_CONCURRENT_UPDATES`,
  `THREAD_POOL_WORKERS`, `_ChatLogFilter`), сбои связи с Telegram (`RetryingHTTPXRequest`, `_tg_request_not_sent`, `_typing`, `_passive_media`, v3.1.1; ТЗ `docs/claude/tz-tg-network.md`) — `docs/claude/api-errors.md`; ТЗ — `docs/claude/tz-concurrent-updates.md`; чек-лист стенда —
  `docs/claude/staging-checklist-concurrent-updates.md`
- Уход с Anthropic (пул закрыл Claude 2026-10-28; Шаги 1 и 3 сделаны в v2.0.0, Шаг 2 — рисование Terra `/terra` — не сделан), замеры всех моделей пула (`scripts/bench_pool.py`) —
  ТЗ `docs/claude/tz-no-anthropic.md`; чек-лист стенда `feat/no-anthropic` — `docs/claude/staging-checklist-no-anthropic.md`
- Фолбэк между провайдерами при сбоях пула (с 2026-11-19 Gemini пула и Luna → Gemini напрямую у Google, нативные → пул; с v2.21.0 цепочка до двух переходов, последним звеном GPT пула; `FALLBACK_CHAINS`, `fallback_chain`, `_FallbackRun`, `FALLBACK_*`, `should_fallback(exc, next_model)`, `fallback_reason`, `is_model_unavailable`, `_call_with_fallback`, `kwargs_for_model`,
  липкое окно, цены GPT в `LEGACY_PRICES`) — `docs/claude/model-fallback.md`; ТЗ «цепочка до двух переходов» (issue #5, v2.21.0) — `docs/claude/tz-fallback-chain.md`; чек-лист стенда — `docs/claude/staging-checklist-fallback-chain.md`
- Safety-блок провайдера (`is_safety_block`, `_dialog_call`, `safety_scan`, `safety_find`, `group_messages.hidden`, `SAFETY_*`,
  `/hidden /unhide /safety_scan`) — `docs/claude/safety-unblock.md`; ТЗ — `docs/claude/tz-safety-unblock.md`; чек-лист стенда
  `feat/safety-unblock` — `docs/claude/staging-checklist-safety-unblock.md`; ручной разбор — инциденты 2026-10-30/31
- Профиль участника (`user_profile`, `profile_proposals`, `_profile_text`, `profile_updates`, `send_profile_digest`,
  `/profile` `/profile_ok` `/profile_no` `/profile_digest`, экран «Профили» в dedup TUI; v2.22.0 — вторая очередь: `load_profiles`, `SYSTEM_PROMPT_PROFILE`, `dropped_by_profile`, `DEDUP_PROFILE_MAX_DROP`, `PROFILE_NO_DUP_RULE`; v2.20.0: `profile_merge`, `PROFILE_LIST_FIELDS`, `op`, `speaker_profile_card`, `decide_digest(ids)`) — `docs/claude/profile.md` → «Профиль v2»; ТЗ — `docs/claude/tz-profile-v2.md`; чек-лист стенда — `docs/claude/staging-checklist-profile-v2.md` (стенд пройден 2026-11-23; дайджест #5 на копии прод-БД — без потерь); ТЗ второй очереди (дедуп по профилю, извлечение без дублей; issue #4, v2.22.0) — `docs/claude/tz-profile-stage2.md`; чек-лист стенда — `docs/claude/staging-checklist-profile-stage2.md`
- Память (`memory`-таблица, `extract_memory`, `extract_all_participants_memory`; чужая память админом бота — `/memory <user_id>`, `parse_memory_target`, `_memory_data`, `_reply_memory`, v2.28.0, issue #28, раздел «Чужая память для админа бота»;
  `/memory`, `/memory_full`, `/forget` (подтверждение кнопками, `on_forget_button`, `forget_apply`, `pick_forget_keepsakes`, `FORGET_*`), метки участников `P1…` в групповом извлечении) — `docs/claude/memory.md`; ТЗ — `docs/claude/tz-memory-uid.md`; чек-лист стенда — `docs/claude/staging-checklist-memory-uid.md`; восстановление после `/forget` из копии базы (`scripts/restore_user_memory.py`, сделано 2026-11-12; раздел «Восстановление после `/forget`» в `docs/claude/memory.md`, ТЗ `docs/claude/tz-forget-restore.md`); ТЗ «`/forget` с подтверждением, в пределах чата, `/forget all`» — `docs/claude/tz-forget-confirm.md` (v2.13.0, стенд пройден 2026-11-12; чек-лист — `docs/claude/staging-checklist-forget-confirm.md`; раздел «`/forget`» в `docs/claude/memory.md`); личное извлечение памяти — каденс по базе (`_maybe_extract_private_memory`, `private_extract_due`, `clip_extract_messages`, `MEMORY_EXTRACT_*`), `fix/private-memory-extract`, ТЗ `docs/claude/tz-private-memory.md`, чек-лист — `docs/claude/staging-checklist-private-memory.md`; первичная обработка старых личных тредов — `/memory_backfill dry|run|stop`, `_backfill_worker`, `_extract_private_raw`, `MEMORY_BACKFILL_*`, `data/memory_backfill.json`, метка `memory_backfill` (`feat/memory-backfill`, раздел «Первичная обработка личных тредов» в `docs/claude/memory.md`, чек-лист — `docs/claude/staging-checklist-memory-backfill.md`); ТЗ «личная память: починка извлечения и обработка старых тредов» — `docs/claude/tz-private-memory.md` (сделано: часть 1 — v2.13.1, часть 2 — v2.14.0); автоматическая еженедельная дедупликация — `/dedup_auto`, `dedup_auto_job`, `_dedup_auto_*`, `memory_dedup_state`, `DEDUP_AUTO_*`, `data/dedup_auto.json`, метка `memory_dedup` (v2.19.0, раздел «Автоматическая дедупликация» в `docs/claude/memory.md`, ТЗ `docs/claude/tz-dedup-auto.md`, чек-лист — `docs/claude/staging-checklist-dedup-auto.md`); автоудаление старых копий базы — `purge_old_db_backups`, `DB_BACKUP_KEEP_DAYS`/`DB_BACKUP_KEEP_NEWEST`, `feat/backup-purge` (v2.15.0, раздел «Автоудаление копий базы» в `docs/claude/staging.md`, ТЗ `docs/claude/tz-backup-purge.md`, чек-лист — `docs/claude/staging-checklist-backup-purge.md`)- Режим разработчика в платной личке (`dev_mode_active`, `handle_dev_message`, `_dev_answer`, `/dev`, `/ws`, `ws_*`, `DEV_*`,
  workspace `data/devspace/`, таблицы `dev_mode`/`dev_messages`) — `docs/claude/dev-mode.md`; ТЗ — `docs/claude/tz-dev-mode.md`;
  чек-лист стенда `feat/dev-mode` — `docs/claude/staging-checklist-dev-mode.md`
- Рассылка админа бота (`/broadcast` ответом на сообщение: текст/стикер/фото, предпросмотр + кнопка, `test`/`all`/`stop`/`resume`, `copyMessage`, `broadcast_log`, `BROADCAST_*`) — `docs/claude/broadcast.md`; ТЗ — `docs/claude/tz-broadcast.md`; чек-лист стенда — `docs/claude/staging-checklist-broadcast.md`
- История инцидентов с датами (полные дословные разборы) — `docs/claude/incidents.md`
  — сверься, если баг похож на уже виденный, прежде чем чинить с нуля
- Открытые задачи (незакрытое, не баги) — `docs/claude/open-tasks.md`
- План работ ноябрь 2026 (мини-приложение, активность, характер обзора, рисование по кавычкам, автоигнор + пункты ту-ду):
  решения и порядок веток — `docs/claude/roadmap-2026-11.md`
- Мини-приложение, экран «Память» админа бота (`/api/memory/…`, `_ma_memory_*`, `list_memory_rows`, `update_memory_fact`, `delete_memory_fact`, `MEMORY_FACT_MAX`; v2.29.0, issue #29) — `docs/claude/miniapp.md` → «Экран „Память“», чек-лист — `docs/claude/staging-checklist-miniapp-memory.md`
- Мини-приложение настроек (`miniapp/server.py`, `miniapp/index.html`, `validate_init_data`, `_ma_*`, `/settings`, `MINIAPP_PUBLIC_URL`) — `docs/claude/miniapp.md`; чек-лист стенда — `docs/claude/staging-checklist-miniapp.md`;
  runbook прокси `edge` — `docs/claude/runbook-edge-proxy.md`; ТЗ реестра настроек —
  `docs/claude/tz-settings-registry.md`; ТЗ мини-приложения — `docs/claude/tz-miniapp.md`; ТЗ v2 (экран «Расходы», открытие из группы через Main Mini App `startapp`, «По месяцам» в `/cost <chat_id>`; `_cost_data`, `_ma_chat_costs`, `MINIAPP_MAIN_APP`) — `docs/claude/tz-miniapp-v2.md`; чек-лист стенда v2 — `docs/claude/staging-checklist-miniapp-v2.md`; ТЗ «тест Расходов не зависит от даты» (issue #2) — `docs/claude/tz-test-costs-date.md`; ТЗ «недели KW и оценка цены подписки» (`_cost_week_windows`, `_subscription_estimate`, `_paid_seconds`, `db.paid_seconds`, поля `weeks`/`subscription` в `/costs`, `scripts/check_subscription_estimate.py`) — `docs/claude/tz-cost-weeks-subscription.md`, раздел «Оценка цены подписки» в `docs/claude/billing.md`; ТЗ управляющих чата — `docs/claude/tz-chat-managers.md`; раздел «Управляющие» в приложении (`_ma_managers_*`, `_manager_assign`, `find_users_by_username`, `/api/chats/{id}/managers`) — `docs/claude/miniapp.md`, ТЗ `docs/claude/tz-miniapp-managers.md`, чек-лист — `docs/claude/staging-checklist-miniapp-managers.md`
- Параллельная обработка апдейтов (`PerChatUpdateProcessor`, `MAX_CONCURRENT_UPDATES`): ТЗ — `docs/claude/tz-concurrent-updates.md`
- Атрибуция групповой памяти по uid (метки участников `P1…`): ТЗ — `docs/claude/tz-memory-uid.md`
- `whatsapp.py` — `.claude/rules/whatsapp.md` (грузится автоматически при чтении файла)
- `db.py` — `.claude/rules/db.md` (автоматически)
- `docker-compose.yml` — `.claude/rules/docker-compose.md` (автоматически)
- Тестовый стенд (`docker-compose.test.yml`, обновление зависимостей, рискованные
  правки перед продом; бэкап БД и автоудаление старых копий) — `docs/claude/staging.md`; тестер стенда — два пользовательских аккаунта
  на Telethon прогоняют сценарии (`scripts/stand_tester.py`, `scripts/stand_scenarios/`, сервис `stand-tester` профиля `tester`,
  функция `tester`, `data-tester/`; issue #6) — `docs/claude/staging.md` → «Тестер стенда»; пошаговый чек-лист ТЗ v0.10 (с SELECT'ами) —
  `docs/claude/staging-checklist-v0.10.md`; чек-лист ТЗ `feat/opus-5-5` (Opus 5.5, цена по
  `response.model`, миграция `chat_models`) — `docs/claude/staging-checklist-opus-5-5.md`;
  чек-лист ТЗ `feat/haiku-5-5` (Haiku 5.5, thinking/effort, ступенчатая цена >100k) —
  `docs/claude/staging-checklist-haiku-5-5.md`; чек-лист ТЗ `feat/prompt-cache` (кэш префикса, окно
  истории шагами) — `docs/claude/staging-checklist-prompt-cache.md`; чек-лист ТЗ `feat/reactions`
  (реакции 👀/✍ вместо «Рисую…»/«ищу…») — `docs/claude/staging-checklist-reactions.md`; чек-лист ТЗ `feat/native-search` (нативный
  `web_search` в платном режиме) — `docs/claude/staging-checklist-native-search.md`; чек-лист ТЗ `feat/banana-21` (Nano Banana 2.1,
  `/bananapro`, 2K) — `docs/claude/staging-checklist-banana-21.md`; чек-лист ТЗ `feat/personas` (режимы характера, выкатка только `--force-recreate`) — `docs/claude/staging-checklist-personas.md`; чек-лист ТЗ `feat/user-profile` (профиль участника,
  дайджест, экран «Профили») — `docs/claude/staging-checklist-profile.md`; чек-лист ТЗ `feat/model-fallback`
  (фолбэк на Gemini) — `docs/claude/staging-checklist-model-fallback.md`

## Стек
- Python 3.12 (python:3.12-slim Docker image)
- python-telegram-bot 22.8 (мажорное обновление с 21.10 — 2026-09-19, см.
  `docs/claude/staging.md` про прогон на тестовом стенде перед продом)
- anthropic 1.7.0 — клиент Claude API (`claude_client`, `claude_client_noretry`, `claude_search_client`: Haiku 5.5 напрямую, `base_url` явный) и фабрика исключений SDK; пул закрыт 2026-12-11 (`docs/claude/tz-pool-gone.md`; HTTP-слой SDK на
  `httpx2`, ОТДЕЛЬНОМ пакете от обычного `httpx`, см. `docs/claude/api-errors.md`) — реестр моделей
  `MODELS` в bot.py (Claude Haiku 5.5 — free и служебка; Gemini `/argon_g /neon_g /flash_g /lite` напрямую у Google). Подробности — `docs/claude/models-and-costs.md`.
- tavily-python 0.8.4 — веб-поиск в бесплатном режиме и `/search`; платный режим — поиск GPT через пул (`docs/claude/native-search.md`)
- Генерация изображений — `/imagine`, DRAW-маркер, провайдеры banana/GPT Image 2/GPT Image
  2.5 Flare/Sunburst. Подробности — `docs/claude/images.md`.
- fastapi 0.141.1 + uvicorn 0.53.0 — WhatsApp webhook. Подробности — `.claude/rules/whatsapp.md`.
- httpx 0.28.1 (для FastAPI/PTB/наших прямых вызовов — не путать с `httpx2`, отдельной
  зависимостью только anthropic SDK)
- tzdata — гарантирует `zoneinfo.ZoneInfo` независимо от системной базы поясов в
  образе. Единственный часовой пояс проекта — `BERLIN_TZ = ZoneInfo("Europe/Berlin")`
  (bot.py); новое место с датой/временем — брать его, не писать
  `timezone(timedelta(...))`. Подробности — `docs/claude/daily-review.md`.
- SQLite (stdlib `sqlite3`, обёртка в db.py). Подробности — `.claude/rules/db.md`.
- Docker Compose (без Dockerfile). Подробности — `.claude/rules/docker-compose.md`.

## Структура
- bot.py — основной код Telegram-бота (~3750 строк)
- db.py — слой данных SQLite (пользователи, история, память, чаты, учёт расхода, балансы) — `.claude/rules/db.md`
- api_errors.py — классификация ошибок Anthropic API, ретраи, сообщения пользователю
  (общий для bot.py и whatsapp.py) — `docs/claude/api-errors.md`
- whatsapp.py — WhatsApp-бот (FastAPI webhook, отдельный сервис; **сервис на паузе с
  2026-09-19**, код и правила не трогали) — `.claude/rules/whatsapp.md`
- docker-compose.yml — два сервиса: claudushka + claudushka-wa (WhatsApp, `profiles:`,
  на паузе) — `.claude/rules/docker-compose.md`
- .env — секреты (не в git)
- requirements.txt — все зависимости
- dedup_memory.py — ручная дедупликация фактов памяти (CLI + интерактивный TUI `dedup_tui.py` с построчной правкой фактов, оценка стоимости
  без API, бэкап перед apply, обрезанные группы не применяются; только нативные Google-модели `flash_g`/`argon_g`/`neon_g`/`lite`, ключ пула не нужен, собственного фолбэка нет (с 2026-12-11)), см. `docs/claude/open-tasks.md`;
  на сервере запускается функцией `dedup` из `docs/claude/prod-aliases.sh`

## Инварианты (коротко — подробности в тематических файлах)
- Никаких блокирующих вызовов API/HTTP из event loop — `await asyncio.to_thread(...)`
  или выделенные обёртки (`call_claude`/`aux_create`/`sync_create`). `docs/claude/api-errors.md`.
- Фоновые fire-and-forget задачи — только через `_spawn_background_task`, не голый
  `asyncio.create_task` (иначе задачу может собрать GC до завершения). `docs/claude/api-errors.md`.
- Разбор ответа Claude — только `api_errors.response_text()`, никогда `content[0].text`.
- JSON из ответа модели — только `api_errors.parse_json_lenient()`, никогда `find`/`rfind`.
- Мини-приложение — только через `SETTINGS`/`can_change`/`apply_setting` (новых правил в нём нет), авторизация — только подпись `initData` (`validate_init_data`, по документации Telegram); выкатка — `docker compose up -d --force-recreate` (том `./miniapp`, сеть `edge`), не `/update` (`docs/claude/miniapp.md`).
- Права «админ этого чата» — только `is_chat_admin` (включает управляющих `chat_managers`); выдача и снятие прав управляющим — только `is_real_chat_admin` (без управляющих), иначе управляющий начнёт назначать других (`docs/claude/group-chat.md` → «Управляющие чата»).
- Апдейты ОДНОГО чата — по очереди, РАЗНЫХ — параллельно (`PerChatUpdateProcessor`, `MAX_CONCURRENT_UPDATES`, `1` = аварийный откат на «по одному»). Новое глобальное изменяемое состояние — с ключом по чату
  или с явной защитой; проверка-и-запись через `await` по ключу, общему для разных чатов, — гонка; перед взятием замка чата в процессоре `await` не вставлять (`docs/claude/api-errors.md`).
- Автоигнор и активность — только кодом и только в группах; модель паузу не объявляет и не включает (`docs/claude/group-chat.md`, ТЗ `docs/claude/tz-group-behavior.md`, чек-лист `docs/claude/staging-checklist-group-behavior.md`).
- Ответы бота в группе сохраняются в `group_messages` с `is_bot=True` во всех ветках
  (текст/фото/документ/рисование/обзор) — иначе Клодушка не видит собственные реплики.
- Любой источник данных, попадающий в system-prompt или `messages`, обязан иметь лимит
  по РАЗМЕРУ (не только по числу элементов) — см. инцидент 2026-07-26 в `docs/claude/incidents.md`.
- Каждый новый `.py`-файл, который импортируют bot.py/whatsapp.py — добавить в volume
  mounts ОБОИХ сервисов в `docker-compose.yml`. `.claude/rules/docker-compose.md`. Новый volume (как `./personas`) —
  релиз только через `docker compose up -d --force-recreate`, не `/update`.
- Характер: `CORE_IDENTITY` → режим (`personas/*.md`) → `_core_rules()` → групповой аддендум; режим задаёт тон, не правила
  (честность/маркеры/служебный блок/группа). Новое место с зашитым «характером» — брать `tone`/`review_style` режима
  чата. Ключ режима в личке — `user_id`. `docs/claude/personas.md`.
- Новая настройка чата — только через `SETTINGS`; права на неё — только `can_change`, не в хендлере (`docs/claude/settings.md`).
- Модель чата — только `get_chat_model` (free → всегда `DEFAULT_MODEL_ID` = Claude Haiku 5.5 через Claude API, `chat_models` в free не трогаем; paid → `chat_models` или Argon у Google (`PAID_DEFAULT_MODEL_KEY` = `argon_g`); Haiku в платном чате выбирается (`/haiku`, с v3.1.0), убранные id модель чата не принимает).
  Режим поиска чата — `chat_search_mode` через `search_provider_for` (`auto`/`haiku` → Claude Haiku через Claude API, без `CLAUDE_API_KEY` и `tavily` → Tavily), не читать напрямую; поиск провайдера — только `provider_search` (цепочка `SEARCH_CHAIN` = haiku, затем Tavily). Параметры вызова под модель — только
  `kwargs_for_model` (первый вызов и фолбэк). `docs/claude/models-and-costs.md`, `docs/claude/native-search.md`.
- **Пул-перепродавец (router.apitoken.sale) закрыт 2026-12-11** (ТЗ `docs/claude/tz-pool-gone.md`; Часть 1 — v2.32.0, Часть 2 — v3.0.0): ни одного вызова в него, `ANTHROPIC_API_KEY`/`ANTHROPIC_BASE_URL` боту не нужны и не читаются (`.env` на сервере не трогаем). Полос вызова ДВЕ: `google` (нативная,
  `GEMINI_API_KEY`, id `google-direct/…`: `argon_g` — дефолт paid, `neon_g`, `flash_g`, `lite`) и `anthropic` (Claude API НАПРЯМУЮ, `CLAUDE_API_KEY`, `claude_client` с явным `base_url`: Claude Haiku 5.5 — модель free и ВСЕХ служебных вызовов, в платном чате — на выбор `/haiku`). `SERVICE_MODELS` пуст;
  Carbon/Neon/Hydrogen/Luna/GPT-модели и старые Claude — только `LEGACY_PRICES` (подписи и цены старых строк `usage_log`). Новых вызовов на модели не из `MODELS` не добавлять. Голос — только Gemini Flash-Lite у Google (метка `voice`, запасного пути нет, `docs/claude/media.md`). Рисования в free НЕТ
  (`get_chat_image_provider` → `None`, `_image_limit_blocked` — отказ вслух явному запросу и молча маркеру `[[DRAW]]`; пометка модели — только в `service_block(no_draw=True)`, в хвосте, не в system). Наценка +10% — `PRICE_MARKUP` при записи в `usage_log` ОДИН раз (цены в `MODELS` — лист; показ — `display_price`).
  Переезд — `docs/claude/tz-pool-gone.md`, итог Части 2 — начало `docs/claude/models-and-costs.md`.
- Вызов модели уходит ТОЛЬКО через `_messages_create` (внутри обёрток `call_claude`/`sync_create`): полоса — по `MODELS[...]["lane"]` (`model_lane`), функция — `_LANE_CREATE` (`google_native_create` / `claude_api_create`); третий поставщик — запись в `_LANE_CREATE` + поле `lane`, обёртки не правятся. Модель без полосы —
  `logger.error("MODEL LANE MISSING")` + `RuntimeError`, тихого запроса нет. Ошибки полосы Claude помечены `exc.lane = "anthropic"` (по метке `api_errors` отличает кошелёк Claude Console от Google AI Studio). Цены `MODELS` — ЛИСТ поставщика, читать через `effective_price`/`display_price`. `docs/claude/models-and-costs.md`.
- Фолбэк живёт ТОЛЬКО в обёртках (`call_claude`/`sync_create`): новый вызов модели — через них, не `claude_client.messages.create` напрямую. Обход цепочки — ОДИН (`_FallbackRun`) на обе обёртки, не копировать логику. Цепочки (`FALLBACK_CHAINS`, до двух переходов) межпровайдерные: `haiku → lite → flash_g`; `argon_g → neon_g → haiku`; `neon_g → argon_g → haiku`;
  `flash_g → lite → haiku`; `lite → haiku`; звено без ключа своей полосы (`lane_ready`) пропускается. Пробам, которым нужна именно запрошенная модель, — `fallback=False`; дневному обзору и автодедупу — `max_hops=1`. Отказ Claude (`stop_reason="refusal"`) — ОДИН переход без липкого окна и алерта (`advance_refusal`).
  Параметры вызова под полосу ставит ТОЛЬКО `kwargs_for_model`: Google — без `thinking`/`output_config`/`cache_control`; Claude — `cache_control` сохраняется, sampling снимается, `thinking`/`effort` из `aux_params`/`dialog_params`, промпт > `CLAUDE_TIER_GUARD_TOKENS` (95k) урезается (ступень ×5 выше 100k); `tools` никому. Повод для перехода (`api_errors.should_fallback`):
  Claude — деньги (402, 400 с маркером баланса/лимита), 401/403/404, 429, 5xx/529, обрыв; Google — 401/402/403/429 всегда; `prompt is too long`, safety и прочие 400 не переключают; админу — причина и КОШЕЛЁК, кулдаун алерта по причине. `docs/claude/model-fallback.md`.
- Кэш префикса у полосы Claude работает (`cache_control` сохраняется, минимум 512 токенов — `docs/claude/prompt-cache.md`); заголовка `x-session-id` и хелперов пула больше нет.
- Уровень логов httpx не поднимать до INFO — токен бота утекает в URL.
- Вызовы Telegram, не нужные для ответа (индикатор «печатает…», реакции, пассивное распознавание медиа), — best-effort (`_typing`, `_passive_media`): сбой не обрывает обработку. Повтор запросов к Bot API — только в подклассе `RetryingHTTPXRequest` и только при неотправленном запросе (`ConnectError`/`ConnectTimeout`); в лог — метод Bot API, не `url` (там токен). `docs/claude/api-errors.md` → «Сбои связи с Telegram».
- Пользователь никогда не видит сырой текст исключения — только `api_errors.reply_api_error`.
- Служебные вызовы (капча, поиск, перевод промпта, извлечение памяти, описание медиа) —
  только `DEFAULT_MODEL_ID` (Claude Haiku 5.5), ВСЕГДА с `**aux_params()` (thinking disabled + effort low) и `max_tokens=out_tokens(DEFAULT_MODEL_ID, N)` (запас `thinking_headroom` обязателен); ответы пользователю — `get_chat_model(chat_id)` с
  `**dialog_params(model)` и `out_tokens(...)`.
  `MODELS["..."]["id"]` в новых вызовах не хардкодить (сознательные исключения — три: `daily_chat_review` на Argon у Google (`DAILY_REVIEW_MODEL_ID`), платная фича; выбор «сувениров» `/forget` на Argon у Google в paid-чате, `FORGET_PICK_MODEL_ID`, label `forget`;
  автодедуп памяти на Flash у Google, `DEDUP_AUTO_MODEL_ID`, label `memory_dedup` — слияние фактов Haiku делает хуже, без замера не менять; вызов только через `sync_create`, фолбэк самого `dedup_memory.py` в процессе бота выключен, `docs/claude/memory.md` → «Автоматическая дедупликация»). `docs/claude/models-and-costs.md`.
- Начало запроса к модели (system) — СТАТИЧНО: изменчивое (время, результаты поиска, reply-контекст)
  только в `service_block` последнего user-turn, не в system, и не в БД. Система собирается через
  `build_system` (блоки с `cache_control`), длина — `system_chars`, не `len`. Окно истории — шагами
  (`pick_history_window`), не скользящее. `docs/claude/prompt-cache.md`.
- Каждый вызов, стоящий денег (LLM/картинка/поиск), обязан попасть в `usage_log` через
  `_record_usage` (LLM — автоматически внутри `call_claude`/`sync_create`/`aux_create`, но
  ВСЕГДА с `label=`). Чат берётся из `usage_ctx` (contextvar, ставит `gate_update`; в джобах —
  явно) — не передавать chat_id руками и не писать в `usage_log` в обход. Цена LLM — по
  `response.model` (фактической), множители кэша — поля модели в `MODELS`/`LEGACY_PRICES`,
  глобальных констант нет. Нативные вызовы `generateContent` (голос) — `_record_gemini_direct_audio_usage` с `label="voice"`. `docs/claude/billing.md`, `docs/claude/models-and-costs.md`.
- Тариф чата — `chat_tier(chat_id)`; модель/провайдер — только через `get_chat_model` /
  `get_chat_image_provider` (учитывают free), не читать `chat_models`/`chat_image_provider`
  напрямую. В free записи этих таблиц не менять. `docs/claude/billing.md`.
- Деньги Stars: баланс пополняется ТОЛЬКО по `successful_payment` (`on_successful_payment` → `db.star_payment_record`, идемпотентно по `charge_id`) и только через
  `apply_topup` (общий хвост с `/topup`); `pre_checkout_query` — только лёгкие проверки (`check_star_payment`), `PerChatUpdateProcessor` пропускает его без замка
  (10 с на ответ); возврат — только `/refund` админа (`star_refund_begin` → `refundStarPayment`, отказ → `star_refund_revert`) (`docs/claude/billing.md`). Порог авто-проверки — только `_verify_min_topup(chat_id)` (личка $2, группа $5), бонус `STARTER_BONUS_*` ($2/$5) — одно правило для Stars, `/topup`, `/verify`.
- Режим разработчика (только личка + paid + флаг) — ТОЛЬКО через `dev_mode_active`; свои таблицы (`dev_messages`), обычный тред
  `conversations`, память, профиль, персону и рисование не читает и не пишет; файлы — состояние в workspace (`data/devspace/<user_id>/`),
  в историю только пометки; вызов — `call_claude` с `usage_label="dev"`, `timeout=DEV_REQUEST_TIMEOUT`. `docs/claude/dev-mode.md`.
- Чтения `group_messages`, идущие в промпт модели, — ТОЛЬКО с `hidden = 0` (`get_group_transcript`, `get_group_messages_range`,
  `get_group_history`); скрытые строки (`hidden=1`, safety-блок) физически остаются, ничего не удаляем. Основной вызов диалога —
  через `_dialog_call` (повтор без истории при safety-блоке), пробы скана — настоящий запрос бота через `_model_call`.
  `docs/claude/safety-unblock.md`.
- Чужую память показывают только админу бота: `/memory`/`/memory_full` — только в личку (из группы — `send_message` админу, в чат фактов не выводим) — и экран «Память» мини-приложения (`is_admin` на каждом `/api/memory/…`; факты по `id` в пределах человека и области, профиль только через `apply_profile_ops`, тексты фактов не логируем) (`docs/claude/memory.md`, `docs/claude/miniapp.md`).
- Факты и профили участников группы — только по `user_id` (метки `P1…` в запросе извлечения), не по нику: ник меняется и совпадает у разных людей
  (инцидент 2026-09-28); поиск `user_id` по нику не делать (`docs/claude/memory.md`) — единственное исключение: мини-приложение, «Управляющие», явное действие админа с подтверждением найденного человека (`docs/claude/miniapp.md`).
- Реакции людей (`message_reactions`, v2.25.0) — модели ТОЛЬКО строкой `reactions_note` в ХВОСТЕ (`service_block`), не в system и не в строки истории (приходят задним числом — правка старых строк ломает кэш префикса); модель на саму реакцию не зовём; свои реакции бот ставит только через `_queue_reaction` (одна реакция на сообщение: рабочие 👀/✍ вытесняют спонтанную, `unreact` её возвращает), запись в таблицу — после успеха Telegram (`docs/claude/group-chat.md` → «Реакции»).
- Правка сообщения (`edited_message`, v2.26.0) только обновляет строку истории (`db.edit_group_message`/`edit_private_message` по `tg_message_id`, `hidden` не трогать) и НИКОГДА не запускает модель, реакции, активность, автоигнор и извлечение; пометка «[Переслано от …]» ставится только через `forward_prefix` (одно место сборки, в НАЧАЛО строки) (`docs/claude/group-chat.md` → «Правка сообщения и пересланное»).
- Подпись отправителя в строке группового транскрипта — только `group_sender_labels` по строкам ОКНА (тёзки → «Ник#NNNN», остальным ник байт в байт; время/случайность/хвост в подпись не берём — иначе ломается кэш префикса);
  смена ника — только `participants_note` в ХВОСТЕ (`service_block`), ≤ `PARTICIPANTS_NOTE_MAX_CHARS`, не в system и не в память; «#цифры» — различие тёзок, не имя для обращения (`docs/claude/group-chat.md`).
- Профиль участника: модель только ПРЕДЛАГАЕТ (`profile_proposals`), в `user_profile` пишет админ через
  `db.apply_profile_ops` (бот и dedup TUI — один путь); значения полей-списков склеивает только `db.profile_merge` (approve — поверх ТЕКУЩЕГО значения), переполнение — отказ, не обрезка; карточка автора — только в `service_block` (хвост), не в system; личка — `chat_id=0`, не NULL; любое новое место, удаляющее
  память человека, обязано чистить и профиль и отметки автодедупа `memory_dedup_state` (`db.clear_memory` и `forget_apply` уже чистят). Дедуп видит ТОЛЬКО подтверждённый профиль (`dedup_memory.load_profiles`, pending не берёт);
  `dropped_by_profile` — для отчёта, не для удаления; в Telegram — числа, удалённые факты — только в файл прогона (v2.22.0). `docs/claude/profile.md`.

## Команды (актуальный список)
`/help` показывает всем пользователям базовые команды, adminам — полный список из двух блоков (`USER_HELP` + `ADMIN_HELP` в bot.py). При добавлении новой команды обновлять оба константы.

## Версионность
Текущая версия: v3.1.1 (сбои связи с Telegram: повтор запроса при оборванном соединении (`RetryingHTTPXRequest`), «печатает…» и пассивное распознавание медиа не обрывают обработку (`_typing`, `_passive_media`), `on_error` — сетевые сбои одной строкой, лог дневного обзора различает «не сгенерирован/не доставлен»; `docs/claude/tz-tg-network.md`, инцидент 2026-12-11); предыдущая: v3.1.0 (`/haiku` — Claude Haiku 5.5 выбирается и в платном чате: обычная модель реестра/настроек/`/models`, проба перед записью у всех моделей платного чата, флаг `chat_selectable` убран; `/sonnet /opus /fable` — заглушки; стенд — `docs/claude/staging-checklist-claude-direct.md`); предыдущая: v3.0.0 (Часть 2 ТЗ pool-gone, ветка `feat/claude-direct`: полоса Claude API (`claude_api_create`, `CLAUDE_API_KEY`) — Claude Haiku 5.5 вместо Flash-Lite для free и ВСЕХ служебных вызовов (в платном чате не выбирается); цепочки фолбэка межпровайдерные (Google ↔ Claude), отказ `refusal` — один переход на Google;
`PRICE_MARKUP = 1.10` на ВСЕ расходы (цены Google в `MODELS` — лист), ступень ×5 для промпта > 100k и урезание истории до 95k; чистка пула (`client`, `x-session-id`, `thinking_budget`, bench-скрипты); `docs/claude/models-and-costs.md`, `model-fallback.md`, `staging-checklist-claude-direct.md`); предыдущая: v2.32.0 (пул-перепродавец закрыт 2026-12-11, Часть 1 ТЗ `docs/claude/tz-pool-gone.md`, ветка `fix/pool-gone`: бот не ходит в пул ни одним вызовом — `MODELS` только нативные Google (дефолт paid — Argon у Google; free и служебка — Flash-Lite; `/neon` → `neon_g`; `/luna` `/carbon` `/gptimage` `/flare` `/sunburst` — заглушки), цепочки фолбэка только Google, миграция `pool_gone`
(`chat_models` на нативные, `chat_image_provider` пула удалены, `chat_search_mode` gpt → auto), в free рисования нет, поиск — Haiku (Claude API) → Tavily, голос — только Google, автодедуп на Flash, `/forget` на Argon, `dedup_memory.py` — только нативные алиасы; `docs/claude/models-and-costs.md`, `model-fallback.md`, `images.md`, `native-search.md`, `media.md`, инцидент 2026-12-11; Часть 2 — Haiku как модель free, наценка +10%, межпровайдерный фолбэк, чистка пула — не сделана); предыдущая: v2.31.2 (мета-отказ модели — разбор запроса от третьего лица вместо ответа в образе — ловит `looks_like_meta_refusal` (≥ 2 групп признаков, не факт отказа), `_dialog_call` повторяет один раз, после второй неудачи в чат и в историю уходит `META_REFUSAL_FALLBACK`; `docs/claude/personas.md` → «Мета-отказ», инцидент 2026-12-02, issues #36, #37; `thinking` не менялся); предыдущая: v2.31.1 (заголовок `x-session-id` — хэш чата и полосы с солью, сырой id пулу не уходит — во всех вызовах пула, ставит только `_messages_create`: неявный кэш Gemini у пула срабатывает со второго запроса диалога; `docs/claude/prompt-cache.md` → «Неявный кэш Gemini у пула», issue #35, замер до/после — там же); предыдущая: v2.31.0 (`thinking` с бюджетом 1024 — Carbon, Neon и Hydrogen пула, через `kwargs_for_model`: ответ Carbon ~19–24 с → ~7–12 с, выход ~900 → ~110–200 токенов, цена −15%; запас токенов 2000, автодедуп 3000; инвариант про `thinking` изменён — `docs/claude/tz-thinking-low.md`, замер #33 в `docs/claude/models-and-costs.md`, issue #34; стенд — `docs/claude/staging-checklist-thinking-low.md`); предыдущая: v2.30.0 (дефолт платного режима — Gemini 4 Carbon через пул (~18–20 с на ответ); пул убрал Flash и Argon 2026-12-01: из `MODELS` ушли, `/flash` и `/argon` выбирают те же модели у Google, миграция `flash_argon_gone`; служебная Hydrogen (`SERVICE_MODELS`) — автодедуп памяти и запасной путь голоса; голос — Flash-Lite у Google, запасной Hydrogen; `/forget` — Neon; цепочки фолбэка без мёртвых id — `docs/claude/tz-flash-argon-gone.md`, issue #32; стенд пройден 2026-12-02 (оба тестера, обе лички и две группы, 29/29; не проверено: живая запись голоса, запрос ~25k токенов) — `docs/claude/staging-checklist-carbon-default.md`); предыдущая: v2.29.0 (экран «Память» в мини-приложении для админа бота: факты и профиль людей по группам и в личке, исправление и удаление по одному; дедуп не применяет группу, если тексты изменились после снимка — `docs/claude/miniapp.md`, issue #29; выкатка только `docker compose up -d --force-recreate`; стенд пройден частично 2026-12-01: доступ, чтение, правка факта и поля профиля, лог — `docs/claude/staging-checklist-miniapp-memory.md`); предыдущая: v2.28.0 (`/memory` и `/memory_full` админа бота для другого человека: в группе `<user_id>` или реплаем — ответ в личку, в личке `<chat_id> <user_id>` / `0 <user_id>`; `EXTRA_ADMIN_IDS` — доп. админы бота только на стенде — `docs/claude/memory.md`, issue #28; стенд пройден 2026-11-30, `scripts/stand_scenarios/memory-admin.txt`); предыдущая: v2.27.1 (402 Google «кончилась предоплата AI Studio» переключает на следующее звено, включая GPT; лог и алерт админу называют свой кошелёк, кулдаун раздельный — `docs/claude/model-fallback.md`, инцидент 2026-12-01, issue #30; без стенда); предыдущая: v2.27.0 (поиск платного режима — Claude Haiku 5.5 напрямую в Claude API (`CLAUDE_API_KEY`, не пул): `/searchmode auto|haiku|gpt|tavily`, `auto` = haiku (без ключа — gpt), при сбое haiku → gpt → Tavily (`provider_search`, `SEARCH_CHAIN`); учёт `claude_search` — токены по листу + $0.01 за поиск; решение по замеру #27 — `docs/claude/native-search.md` → «Поиск Claude Haiku 5.5»; стенд пройден 2026-11-29, `scripts/stand_scenarios/search-haiku.txt`); предыдущая: v2.26.1 (цена Gemini через пул со ступенями Google: Argon с 2026-12-01 $4/$20, Flash с 2027-01-01 $1.5/$7.5 — пул тарифицирует по официальному прайсу, сверка 2026-11-29; Neon $3/$15 сверен; убран мёртвый `handle_captcha`, имя пула `router.apitoken.sale` в документации — `docs/claude/models-and-costs.md`; без стенда); предыдущая: v2.26.0 (бот видит правки сообщений — `edited_message` обновляет строку `group_messages`/`conversations` по `tg_message_id` («… (исправлено)», подпись медиа — под тегом), ответа на правку нет; пересланное помечается «[Переслано от …]» в начале строки (`forward_label`/`forward_prefix`), `FORWARD_RULE` в промптах извлечения памяти и профиля — факты из пересланного не берутся; схема БД расширена обратно совместимо (`conversations.tg_message_id`) — `docs/claude/group-chat.md` → «Правка сообщения и пересланное», ТЗ `docs/claude/tz-edits-forwards.md`; стенд — `docs/claude/staging-checklist-edits-forwards.md`); предыдущая: v2.25.0 (эмодзи-реакции в группах: бот читает реакции людей (`message_reaction`, нужна админка бота в группе) и показывает их модели строкой в хвосте запроса (`reactions_note`); сам иногда ставит реакцию независимо от ответа — фоновая проверка `reaction_check` на Luna (кулдаун 3 мин, ≥3 новых строк, до 15 в сутки на чат), `group_messages.tg_message_id` и таблица `message_reactions` (схема расширена обратно совместимо) — `docs/claude/group-chat.md` → «Реакции», ТЗ `docs/claude/tz-reactions.md`; стенд — `docs/claude/staging-checklist-reactions.md`); предыдущая: v2.24.3 (фоновая проверка активности не переключает полосу модели и не будит админа: `FALLBACK_QUIET_LABELS` — переход только для своего вызова, без липкого окна и алерта — `docs/claude/model-fallback.md`; голос/кружок/видео/GIF больше 20 МБ не скачиваются (`TG_FILE_MAX_BYTES`, `tg_file_too_big`), адресованным — понятный отказ — `docs/claude/media.md`; инцидент 2026-11-27 в `docs/claude/incidents.md`; без стенда); предыдущая: v2.24.2 (качели «слажала / не слажала» после поиска: `should_search` получает дату и цитату отдельно (`search_decision_input`: `<today>`, `<message>`, `<reply_to>`), ищет по реплике, а не по прошлой реплике бота; в `_core_rules` — не пересматривать свои прошлые реплики по свежей выдаче без поправки, признание не отменять без нового датированного источника, «перепроверила» только при результатах по пункту — инцидент 2026-11-27 в `docs/claude/incidents.md`; без стенда); предыдущая: v2.24.1 (рассуждения модели обычным текстом («Thinking Process / **Analyze the Request**», Argon у Google без thought-частей) в ответ не уходят: `looks_like_leaked_reasoning` → `strip_leaked_service_note` и `_finish_review` отбрасывают, `_dialog_call` повторяет запрос один раз; `handle_message` не падает на изменённом сообщении (`update.message is None`) — инцидент 2026-11-26 в `docs/claude/incidents.md`; без стенда); предыдущая: v2.24.0 (`/review` — админам чата и управляющим (`_group_admin_gate`), только платный чат, не чаще раза в час на чат (`REVIEW_CMD_COOLDOWN_MIN`); время последнего обзора — из строки обзора в `group_messages` (`db.get_last_review_ts`, ежедневный тоже считается, рестарт не сбрасывает); админ бота — без ограничений; схема БД не менялась — `docs/claude/daily-review.md`, ТЗ `docs/claude/tz-review-chat-admins.md`; стенд — `docs/claude/staging-checklist-review-chat-admins.md`); предыдущая: v2.23.0 (тёзки и смена ника в групповом транскрипте: `group_sender_labels` — «Ник#NNNN» у разных `user_id` с одним ником в окне (по строкам окна, кэш стабилен), в `build_group_messages`/обзоре/проверке активности; `participants_note` — карточка «один человек — разные ники» в хвосте запроса и строкой перед логом обзора (до 400 знаков, «по профилю — Имя»); подпись в карточке автора как в окне; правило «#цифры только для тёзок» в групповом аддендуме; схема БД не менялась — `docs/claude/group-chat.md`, ТЗ `docs/claude/tz-group-nicks.md`; стенд — `docs/claude/staging-checklist-group-nicks.md`, пройден 2026-11-26); предыдущая: v2.22.0 (профиль, вторая очередь: автодедуп сверяет факты с подтверждённым профилем — `{"profile", "facts"}` + `SYSTEM_PROMPT_PROFILE`, группы без профиля уходят байт в байт как раньше; `dropped_by_profile` только для отчёта (дословные строки), страховка 30% (`DEDUP_PROFILE_MAX_DROP`), в Telegram только числа, факты — в файле прогона, в TUI «✗ профиль»; группа возвращается в проверку, если профиль менялся после `checked_at`; извлечение (группа/личка/`/memory_backfill`) не дублирует профиль в фактах — `PROFILE_NO_DUP_RULE` в `_profile_rules()`; схема БД не менялась — `docs/claude/profile.md` → «Вторая очередь», ТЗ `docs/claude/tz-profile-stage2.md`; стенд — `docs/claude/staging-checklist-profile-stage2.md`, пройден 2026-11-26 на копии прод-БД); предыдущая: v2.21.0 (фолбэк — цепочка до двух переходов: Gemini пула → та же у Google → GPT пула (Terra для Flash, Sol для Argon/Neon), нативные → пул → GPT; `FALLBACK_CHAINS`/`fallback_chain` вместо `FALLBACK_PAIRS`, обход `_FallbackRun` один для `call_claude` и `sync_create`; повод зависит от поставщика (Google 401/403/429 всегда, 400 по признаку ключа/биллинга; 402 пула — только если дальше нативное звено); алерт админу с причиной, кулдаун по причине; дневной обзор и автодедуп — `max_hops=1` без GPT — `docs/claude/model-fallback.md`, ТЗ `docs/claude/tz-fallback-chain.md`; стенд — `docs/claude/staging-checklist-fallback-chain.md`); предыдущая: v2.20.0 (профиль v2: многозначные поля `nicknames/hobbies/family/communication` ДОПОЛНЯЮТСЯ, а не затираются — колонка `profile_proposals.op`, чистая `db.profile_merge`, склейка при approve поверх текущего значения, склейка двух pending, переполнение → `failed` без обрезки; карточка автора в хвосте группового запроса (`service_block(speaker_profile=…)`, до 600 знаков); профиль перед фактами в `/memory`; `/profile_ok|no <N> <id…>` по отдельным строкам дайджеста — `docs/claude/profile.md` → «Профиль v2», ТЗ `docs/claude/tz-profile-v2.md`; стенд — `docs/claude/staging-checklist-profile-v2.md`, пройден 2026-11-23, дайджест #5 на копии прод-БД — без потерь; тег стоит, прод обновлён 2026-11-24); предыдущая: v2.19.0 (автоматическая еженедельная дедупликация памяти: `/dedup_auto`, понедельник 05:07 Berlin, Gemini 3.8 Flash через `sync_create` (метка `memory_dedup`), ядро — `run_llm`/`apply_results` из `dedup_memory.py` (собственный фолбэк дедупа в процессе бота выключен — `state["no_fallback"]`), только группы с новыми фактами (таблица `memory_dedup_state`), бюджет $2, страховка «стало < 10% и < 20 фактов», режим `data/dedup_auto.json` — после выкатки `estimate` (отчёт без модели), `apply` включает Алексей; новый mount `./dedup_memory.py` — выкатка только `--force-recreate`; `docs/claude/memory.md` → «Автоматическая дедупликация», ТЗ `docs/claude/tz-dedup-auto.md`; стенд — `docs/claude/staging-checklist-dedup-auto.md`); предыдущая: v2.18.1 (дедуп памяти: при сбое пула Gemini Flash/Argon/Neon — та же модель напрямую у Google до конца прогона (`NATIVE_FALLBACK`, `create_with_fallback`, ленивый `bot.google_native_create`), Luna без фолбэка; `--model flash_g|argon_g|neon_g` — `docs/claude/open-tasks.md` → «Гигиена памяти»; без стенда); предыдущая: v2.18.0 (Gemini 4 Neon: `/neon` через пул — $3/$15, цена пула ОЦЕНОЧНАЯ, сверить с прайсом, — и `/neon_g` напрямую у Google — прайс $3/$15 +10%; пары фолбэка `neon ↔ neon_g`, без ключа Google neon → `gpt-6.1-sol`; дефолтом нигде не стала — `docs/claude/models-and-costs.md` → «Gemini 4 Neon», ТЗ `docs/claude/tz-neon.md`; стенд — `docs/claude/staging-checklist-neon.md`); предыдущая: v2.17.1 (пул выключил Gemini — 400 «currently unavailable… use another model» теперь включает фолбэк (`api_errors.is_model_unavailable`), пары Gemini пула и Luna — на Gemini напрямую у Google, не на GPT; без `GEMINI_API_KEY` — прежние GPT-пары `FALLBACK_PAIRS_NO_GOOGLE` — `docs/claude/model-fallback.md`, инцидент 2026-11-19; без стенда); предыдущая: v2.17.0 (нативная полоса Google: `/argon_g`, `/flash_g`, `/lite` — Gemini 4 Argon, 3.8 Flash и 3.1 Flash-Lite напрямую у Google по `GEMINI_API_KEY`, мимо пула; цена — прайс Google +10% со ступенями по датам (`effective_price`), фолбэк от них — та же модель пула; `/lite` из заглушки снова модель — `docs/claude/models-and-costs.md` → «Нативная полоса Google»; без стенда, решение Алексея); предыдущая: v2.16.3 (реплай на картинку бота без слова «нарисуй» — подсказка модели ставить маркер `[[DRAW]]`, а не обещать «перерисую» (`service_block(image_reply=True)`) — `docs/claude/images.md`, инцидент 2026-11-14; без стенда, вживую не проверено); предыдущая: v2.16.2 (голос не молчит при падении Gemini в пуле: запасной путь расшифровки — прямой Google API, `gemini-3.1-flash-lite`, `GEMINI_API_KEY`, метка `voice_fallback`, липкое окно 5 мин — `docs/claude/media.md`, инцидент 2026-11-14; без стенда); предыдущая: v2.16.1 (голосовое и кружочек реплаем на бота в группе — обращение (`is_bot_mentioned`); адресованные расшифровываются и в бесплатных непроверенных группах, строка транскрипта дополняется (`db.update_last_group_message`) — `docs/claude/media.md`, инцидент 2026-11-14; без стенда); предыдущая: v2.16.0 (пул убрал Gemini Flash-Lite 2026-11-14: бесплатный режим и все служебные вызовы — на GPT-6 Luna (`gpt-6-luna`, $0.10/$0.50, окно 872K; `/luna` вместо `/lite`, `/lite` — заглушка на один релиз), обратная пара фолбэка Luna → `gemini-3.8-flash`, голос на `gemini-3.8-flash` (части `thought` в расшифровку не берутся), миграция `chat_models` `lite_gone`, цена старых строк Flash-Lite — в `LEGACY_PRICES`; `docs/claude/tz-lite-gone.md`, `docs/claude/models-and-costs.md`, инцидент 2026-11-14; тег стоит, прод обновлён 2026-11-14, стенд пройден — `docs/claude/staging-checklist-lite-gone.md`); предыдущая: v2.15.0 (бот сам удаляет копии базы старше 14 дней — `data/backups/*.db` и `data/claudushka.db.bak-*`, три самые свежие остаются всегда; `purge_old_db_backups` третьим `try` в `memory_purge_job` (04:30 Berlin и на старте), одна строка итога и одна со списком имён в логе — `docs/claude/staging.md`, ТЗ `docs/claude/tz-backup-purge.md`; стенд — `docs/claude/staging-checklist-backup-purge.md`); предыдущая: v2.14.0 (`/memory_backfill` — разовая обработка накопленных личных тредов в факты памяти: только админ бота и только личка, `dry|run|stop`, куски по 20 строк через тот же вызов, что живое извлечение (`_extract_private_raw`), лимит размера без потерь (строки с начала куска, отметка на последней отправленной), точный `dry`, «пустые ответы» в отчёте; отметки в `data/memory_backfill.json`, расход на личный чат админа, метка `memory_backfill` — `docs/claude/memory.md`, ТЗ `docs/claude/tz-private-memory.md` часть 2; стенд пройден 2026-11-13: полный прогон 205 вызовов, $0.15); предыдущая: v2.13.1 (личное извлечение памяти починено: каденс по числу строк треда в базе, `_maybe_extract_private_memory` после каждого сохранения пары в личке (диалог, «нарисуй», фото/файлы), лимит размера запроса 1500/12000 знаков, факты только из реплик пользователя — `docs/claude/memory.md`, инцидент 2026-11-12, ТЗ `docs/claude/tz-private-memory.md` часть 1; стенд пройден 2026-11-12, шаги с фото, «нарисуй» и dedup TUI вживую не проходили); предыдущая: v2.13.0 (`/forget` с подтверждением кнопками: только в текущем чате, `/forget all` только в личке, два факта «на память» по выбору модели (Argon в платном чате, Lite в free; label `forget`), файл-копия стёртого `data/forget-backups/` на 30 дней, возврат — `scripts/restore_user_memory.py --from-json`; `docs/claude/memory.md`, ТЗ `docs/claude/tz-forget-confirm.md`; стенд пройден 2026-11-12); предыдущая: v2.12.1 (`/pay` не засоряет чат: кнопки пакетов — URL-кнопки со ссылкой на счёт (`createInvoiceLink`, кэш ссылок), одно меню на чат, кнопка «Открыть в приложении»; старые callback-кнопки отвечают «меню устарело»; курс `STARS_USD_RATE` на проде 0.013 — `docs/claude/billing.md`; стенд пройден 2026-11-10); предыдущая: v2.12.0 (раздел «Управляющие» в мини-приложении: список, добавление по user_id или @username с подтверждением, снятие; права — `is_real_chat_admin`; общие `_manager_assign`/`_manager_unassign` с `/manager` — `docs/claude/miniapp.md`, ТЗ `docs/claude/tz-miniapp-managers.md`; стенд пройден 2026-11-10); предыдущая: v2.11.0 (рассылка админа бота `/broadcast` — только в личке, ответом на своё сообщение (текст/стикер/фото), предпросмотр с кнопкой, `test`/`all`/`stop`/`resume`, отчёт; таблицы `broadcasts`, `broadcast_log` — `docs/claude/broadcast.md`, ТЗ `docs/claude/tz-broadcast.md`; стенд пройден 2026-11-10); предыдущая: v2.10.0 (пополнение баланса звёздами Telegram: `/pay`, `/refund`, `/terms`, `/paysupport`, кнопка «Пополнить» и справка «Как купить звёзды из России» в мини-приложении, таблица `star_payments`, курс `STARS_USD_RATE` 0.010; стартовый бонус и порог автопроверки — личка $2, группа $5 (`_verify_min_topup`); возврат единственного платежа снимает проверку и отзывает остаток бонуса — `docs/claude/billing.md`, ТЗ `docs/claude/tz-stars-topup.md`; стенд пройден 2026-11-10); предыдущая: v2.9.0 (недели KW по ISO 8601 в расходах — 12 последних, в мини-приложении и `/cost <chat_id>`; оценка цены подписки — месяц ≈ траты/платные дни×30, неделя ×7 +5%, окно 90 дней не раньше 2026-10-28, <7 дней — «мало данных»; платные дни — по восстановленному балансу `db.paid_seconds`; `docs/claude/billing.md`, ТЗ `docs/claude/tz-cost-weeks-subscription.md`; сверка на копии прод-БД 2026-11-10: 0 нарушений); предыдущая: v2.8.0 (мини-приложение v2: экран «Расходы» — админы чата, управляющие и админ бота, бесплатное только админу бота, 12 месяцев; открытие из группы через Main Mini App `?startapp=chat_n…` при `MINIAPP_MAIN_APP=1`; «По месяцам» в `/cost <chat_id>`, общий `_cost_data` — `docs/claude/miniapp.md`, ТЗ `docs/claude/tz-miniapp-v2.md`); предыдущая: v2.7.3 (`/cost <chat_id>`, `/verify`, `/unverify`, `/ban <id>`, `/unban <id>` снова работают: дубль `_parse_chat_arg` переименован в `_parse_safety_chat`, инцидент 2026-11-10 в `docs/claude/incidents.md`); предыдущая: v2.7.2 (групповая память и профили — атрибуция по `user_id` через метки участников `P1…` (`build_memory_participants`, `resolve_memory_participant`), метки в тексты фактов не попадают (`replace_memory_tags`), `get_user_id_by_name_in_chat` удалена — `docs/claude/memory.md`, ТЗ `docs/claude/tz-memory-uid.md`); предыдущая: v2.7.1 (утечки служебных пометок «(обзор дня по», «(служебное:» и формата транскрипта «[время] Имя:» в ответы режутся на выходе — `strip_leaked_service_note`; автоигнор судит только текущее обращение (`ABUSE_MARK`, контекст `get_abuse_context` за 60 мин); активность отвечает на сообщение-триггер; инциденты 2026-11-02 в `docs/claude/incidents.md`); предыдущая: v2.7.0 (параллельная обработка апдейтов: разные чаты — параллельно, один чат — по очереди, `PerChatUpdateProcessor`, `MAX_CONCURRENT_UPDATES` (16; 1 = откат), пул потоков `THREAD_POOL_WORKERS` (32), SQLite timeout 30 с, метка `[chat=…]` в логах — `docs/claude/api-errors.md`); предыдущая: v2.6.0 (мини-приложение настроек: `/settings`, кнопка меню в личке, сервер внутри процесса бота на :8090 за прокси `edge` (`claudushka.alukr.de`), авторизация только `initData`, права только `can_change`; выкатка только `docker compose up -d --force-recreate`; `docs/claude/miniapp.md`, ТЗ `docs/claude/tz-miniapp.md`); предыдущая: v2.5.1 (`/help` админу режется под лимит Telegram — `split_lines_for_telegram`; потолок ожидания `Retry-After` у SDK-клиента `SDK_RETRY_WAIT_CAP` = 10 с — `docs/claude/api-errors.md`); предыдущая: v2.5.0 (управляющие чата — `/manager add|rm`, `/managers`, таблица `chat_managers`; `is_chat_admin` учитывает управляющих, выдача прав — только `is_real_chat_admin`; `docs/claude/group-chat.md`, ТЗ `docs/claude/tz-chat-managers.md`); предыдущая: v2.4.2 (маркеры `[[DRAW]]`/`[[FILE]]` разбираются и в ответах на фото и файлы — `_finish_media_answer`, `_extract_draw_marker`, `docs/claude/images.md`; общий обработчик ошибок хендлеров `on_error` — `docs/claude/api-errors.md`); предыдущая: v2.4.1 (единый реестр настроек чата `SETTINGS` / `can_change` / `apply_setting`, команды переведены на него без изменения поведения — `docs/claude/settings.md`); предыдущая: v2.4.0 (активность в группе `/activity` per-chat — кубик + проверка Lite + реплика модели чата; автоигнор за повторы и травлю — лестница предупреждение → 5/15/30/60 мин, `/autoignore` `/unignore`, таблица `chat_ignores`; `docs/claude/group-chat.md`, ТЗ `docs/claude/tz-group-behavior.md`); предыдущая: v2.3.0 (отдельный характер обзора `/review_persona`, `chat_review_persona`; в историю — пометка + темы обзора вместо полного текста; `docs/claude/personas.md`, `docs/claude/daily-review.md`); предыдущая: v2.2.0 («нарисуй» дословно только в кавычках и `/imagine`, без кавычек — через диалог: модель сама пишет промпт по пометке `draw_intent`; «покажи» больше не триггер; `parse_draw_request`, `docs/claude/images.md`, ТЗ `docs/claude/tz-draw-intent.md`); предыдущая: v2.1.1 (реплай на реплику Клодушки доходит до модели — `_bot_reply_quote`, `docs/claude/group-chat.md`; `/update` возвращает владельца и новым каталогам, и после упавшего pull — `_repo_parent_dirs`); предыдущая: v2.1.0 (самовосстановление чата после safety-блока провайдера: повтор без истории, автоскан и скрытие строки `group_messages.hidden`, `/hidden /unhide /safety_scan`: `docs/claude/safety-unblock.md`); предыдущая: v2.0.0 (уход с Anthropic: Claude убран из бота, модели только Gemini `/argon /flash /lite`, фолбэк на GPT, поиск через GPT, миграция `chat_models`: `docs/claude/tz-no-anthropic.md`, `docs/claude/models-and-costs.md`; Шаг 2 — рисование Terra — не сделан); предыдущая: v1.11.1 (хотфикс `CLAUDE_DISABLED`); v1.11.0 (режим разработчика в платной личке: `/dev`, `/ws`, workspace `data/devspace/`, тред `dev_messages`, альбомы файлов одним запросом: `docs/claude/dev-mode.md`; предыдущая: v1.10.0 — дневной обзор за сутки с блоками тем: окно с прошлого обзора 21:00, ветки A/B (один вызов Opus / выжимки Haiku + итог Opus), `group_messages` 3000 строк, `/review` тем же путём: `docs/claude/daily-review.md`; предыдущая: v1.9.0 (Gemini как модели чата `/argon /flash /lite`, free-выбор Haiku/Lite в `chat_free_model`, поиск через GPT и `/searchmode`, обратный фолбэк Gemini → Claude, Gemini в дедупе: `docs/claude/models-and-costs.md`, `docs/claude/native-search.md`, `docs/claude/model-fallback.md`; предыдущая: v1.8.0 — фолбэк Claude → Gemini при сбоях пула: липкое окно, цены Gemini в /cost, `docs/claude/model-fallback.md`; предыдущая: v1.7.1 — граница признания ошибок и пометка обзора в транскрипте, инцидент 2026-10-22, `docs/claude/incidents.md`; предыдущая: v1.7.0 — режимы характера: 5 режимов per-chat, режим дня в free, `docs/claude/personas.md`; предыдущая: v1.6.0 — файлы целиком документом по `[[FILE: имя]]`, `docs/claude/files.md`; предыдущая: v1.5.1 — dedup: обрезанный кусок большой группы делится пополам, провал слияния не роняет группу, `docs/claude/open-tasks.md`; предыдущая: v1.5.0 — профиль участника: предложения модели, еженедельный дайджест .md вс 19:00 Berlin, подтверждение /profile_ok, экран «Профили» в dedup TUI, `docs/claude/profile.md`; предыдущая: v1.4.4 — промпты извлечения памяти: поездки/отпуск/командировки не пишутся в long, `docs/claude/memory.md`; предыдущая: v1.4.3 — бот удаляет просроченные факты памяти — `memory_purge` 04:30 Berlin, `docs/claude/memory.md`; dedup: только
живые факты, `--mode purge-expired`, большие группы по частям, не платить дважды за обрезанное, срок слияния = минимум;
`docs/claude/open-tasks.md`, инцидент 2026-10-18; предыдущие: v1.4.2 — построчная правка и ручная правка в dedup TUI, v1.4.1 — видимость скрытого выбора, накопительная калибровка, функция `dedup`, v1.4.0 — dedup TUI, v1.3.0 — Nano Banana 2.1, `/bananapro`, 2K по запросу, `/opus` `/fable` `/bananapro` в группе только
админам, 2026-10-10, `docs/claude/images.md`; предыдущие: v1.2.0 — нативный web_search, `docs/claude/native-search.md`, v1.1.5 — реакции 👀/✍, `docs/claude/images.md`, v1.1.4 — prompt cache,
`docs/claude/prompt-cache.md`, v1.1.3 — Haiku 5.5, v1.1.2 — Sonnet 5.5, v1.1.1 — Opus 5.5, v1.1.0 — GPT Image 2.5 Flare/Sunburst, v1.0.0 — учёт стоимости,
тарифы paid/free, ТЗ v0.10, `docs/claude/billing.md`). Теги обычно ставит Алексей вручную:
`git tag -a vX.Y.Z -m "..."`. Клод тоже может создать тег и запушить его — когда Алексей
явно попросил об этом в моменте (например, «поставь тег сам, я в дороге»), а не по
умолчанию на каждую задачу: дефолт по-прежнему «предложить версию и готовую команду,
тег ставит Алексей».

**Не плодить теги.** Тег — на ЗАВЕРШЁННУЮ задачу/фичу, а не на каждый коммит внутри
неё. Если сразу после деплоя нашёлся баг в только что сделанном — это ещё та же задача,
фиксишь и коммитишь без нового тега; тег ставится (или предлагается) один раз, когда
всё действительно закончено и проверено, а не отдельно на каждый хотфикс по дороге.
Инцидент 2026-09: за одну сессию с одной фичей (переключаемый провайдер картинок)
поставил три тега подряд (v0.12.0, v0.12.1, v0.12.2) на фичу и два последовавших
хотфикса — Алексей попросил так больше не делать.

Версия доступна через `/version` в боте. Команды `cmd_update` и `cmd_version` используют хелпер `_git()` — не переписывай их без необходимости.

SemVer:
- **patch** (0.8.x) — багфиксы, поведение для пользователя не меняется
- **minor** (0.x.0) — новые команды/фичи, обратно совместимые
- **major** — несовместимые изменения схемы БД или поведения

`git describe --tags --always --dirty` питает `/version`. Строка «(vX.Y.Z)» в сообщении
коммита БЕЗ реального тега — ошибка: так уже случилось с v0.7.0, тег пришлось ставить
ретроспективно. Предлагая версию, всегда давай готовую команду `git tag -a ... -m "..."`.

## Правила
- Отчёты и ответы Алексею — на русском.
- Новые зависимости добавлять осознанно, минимизировать
- Переменные окружения через .env и docker-compose env_file
- Проверка/бан/балансы — только в БД (`allowed_chats`, `users`, `chat_credits`), НЕ через .env; белых списков и allowed.json больше нет
- Контейнер без Dockerfile, используем image + command
- Данные (SQLite, data/) монтируются в /app/data, не в git
- Не правь файлы напрямую на сервере — это ведёт к `-dirty` версии и расхождению с git

## Пути (не перепутать)
- Windows (PowerShell): `C:\Users\ukrai\projects\claudushka` — рабочая копия, из неё тоже можно править, коммитить и пушить
- WSL: `~/projects/claudushka` — вторая рабочая копия; допустимо работать в обеих средах, главное — не терять правки между ними
  (перед работой `git pull`, после — commit + push)
- Сервер: `~/claudushka` ← только `git pull` и деплой, файлы не править
- Окончания строк: в репозитории только LF — в корне `.gitattributes` с `* text=auto eol=lf`. В Windows-копии файлы на диске могут быть
  CRLF: при правке скриптами сохранять окончания как в файле, не плодить смешанные; перед коммитом смотреть `git diff --stat`
  (раздутый diff = «переехали» окончания строк). Python в PowerShell — `python`, не `python3`.
- `.env` живёт ТОЛЬКО на сервере и внутри контейнера. В WSL и Windows его нет —
  скрипты вида `. ./.env` там молча ничего не подхватят.

## Доступ к серверу (SSH)
- На ПК Алексея (и в Windows, и в WSL) в `~/.ssh/config` есть SSH-алиас прод-сервера. Ниже он
  обозначен как `SSH_HOST`: настоящее имя алиаса задано в глобальных инструкциях Алексея
  (`~/.claude/CLAUDE.md`), подключение — `ssh <значение SSH_HOST>`. Если значение не задано —
  спросить Алексея, не угадывать. IP, пользователь и ключ живут только в локальном
  `~/.ssh/config`. Ни имя алиаса, ни их в репозиторий (он публичный) не переносить.
- **Заходить на сервер только с явного согласия или по просьбе Алексея в текущей сессии**
  («да, заходи на сервер» и т. п.), например когда его нет у компьютера. ТЗ или разрешение
  из прошлой сессии не считаются.
- Сначала только чтение (логи, `docker ps`, `grep` по файлам в контейнере). Перед любым
  изменением на сервере (рестарт, `git pull`, правка `.env`, запись в БД) — спросить ещё раз.
- Правило «не править файлы на сервере» действует и через SSH: код меняется только через git.
- Секреты из `.env` не печатать, не копировать в чат и в git; при проверке выводить длину.
- На том же сервере работает `dnd-mcp` (`~/dnd-mcp`, `~/dnd-mcp-staging`): его контейнеры,
  сети и тома не трогать.

## Workflow
1. Правки в WSL (`~/projects/claudushka`) или в Windows/PowerShell (`C:\Users\ukrai\projects\claudushka`) — см. «Пути»
2. Проверить синтаксис: `python3 -c "import ast; ast.parse(open('bot.py').read())"`
3. Коммит → push в ветку → мерж в main
4. Деплой: `/update` в Telegram (пишет Алексей) или `git pull && docker restart claudushka`
   на сервере — **но это перезапускает только Telegram-сервис (`claudushka`)**.
   `claudushka-wa` (WhatsApp) **на паузе с 2026-09-19** (`profiles: ["whatsapp"]` в
   `docker-compose.yml`, токен Meta протух, каналом никто не пользуется) — обычный
   `docker compose up -d` его больше не поднимает и не перезапускает. Правки в
   `whatsapp.py` сейчас никуда не выкатываются, пока сервис не поднят явно
   (`docker compose --profile whatsapp up -d`) — см. `.claude/rules/whatsapp.md`.
   - Менялись `db.py` или `api_errors.py` (общие для обоих сервисов) или
     `requirements.txt` — `docker restart claudushka` достаточно: `command:`
     перевыполняет `pip install` при каждом старте процесса, пересоздавать
     контейнер не нужно.
   - Менялся сам `docker-compose.yml` (volumes, command, env) — `restart` и `/update` его НЕ
     применяют, нужен `docker compose up -d --force-recreate claudushka`. Живой случай:
     ТЗ v0.10 убрало mount `allowed.json` вместе с файлом — со старым контейнером `restart`
     мог не поднять сервис.
   - Менялся `.env` — `restart` его НЕ подхватит (переменные окружения читаются один
     раз при создании контейнера), нужен `docker compose up -d --force-recreate`.
     Подробности — `.claude/rules/docker-compose.md`.

## Мелкий фикс vs стенд

Не каждая правка требует прогона на тестовом стенде (`docs/claude/staging.md`) — стенд
обязателен для рискованных изменений (мажорные апдейты зависимостей, изменения схемы БД,
крупные рефакторинги хендлеров). Мелкий фикс — сразу в прод, без стенда, если ВСЕ условия
выполняются:
- TLS для dnd, Клодушки и eve-mcp (`eve.alukr.de` → `eve-mcp:8000`, с 2026-11-21, репо alukrr/eve) — общий стек `edge`
  (`infra/edge/`, контейнер `edge-caddy`, сеть `edge`; запускается только из `~/claudushka/infra/edge/`), переезд выполнен
  2026-11-01 по `docs/claude/runbook-edge-proxy.md` (там же — как добавить сайт без простоя). Его правка затрагивает все
  эти сайты — только с согласия Алексея.
- Правка локальна: пара мест в существующей функции/регексе, не новый handler и не
  изменение схемы БД.
- Логику можно проверить локально (юнит-тест на функции/регексе вне бота вживую,
  `ast.parse`), не полагаясь только на ручной прогон в реальном чате.
- Откат тривиален (`git revert`/новый патч-коммит), без миграции данных назад.

Если хоть одно условие не выполняется — стенд. При сомнении — спросить Алексея, не
решать самостоятельно.

Стиль коммитов: `feat:`, `fix:`, `docs:`, `chore:`. Коротко и осмысленно — сообщения видны пользователям в `/update`.

## Agent skills

### Issue tracker

Задачи — GitHub Issues (`alukrr/claudushka`, через `gh`). См. `docs/agents/issue-tracker.md`.

### Triage labels

Стандартные метки: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. См. `docs/agents/triage-labels.md`.

### Domain docs

Single-context: один `GLOSSARY.md` и `docs/adr/` в корне (создаются лениво). См. `docs/agents/domain.md`.

## Открытые задачи
Задачи к работе — GitHub Issues и доска https://github.com/users/alukrr/projects/1 (с 2026-11-28, `docs/agents/issue-tracker.md`); контекст и история — `docs/claude/open-tasks.md` — незакрытые TODO, не «известные баги» (открытых
известных багов нет, см. `docs/claude/incidents.md` для закрытых).
