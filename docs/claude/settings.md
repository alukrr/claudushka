# Единый реестр настроек чата (`feat/settings-registry`, v2.4.1)

ТЗ — `docs/claude/tz-settings-registry.md`; готовит почву для мини-приложения (`docs/claude/tz-miniapp.md`): оно должно применять ровно те
же правила, что команды. Это РЕФАКТОРИНГ — пользователь ничего не заметил: тексты ответов, порядок проверок, тарифная логика и запись не менялись
(доказательство — `scripts/test_settings_registry.py`, 720 случаев на нетронутом коде, ожидания в рефакторинге не правились).

## Что в реестре (bot.py, секция «Реестр настроек чата», перед `_parse_target_chat`)
`SETTINGS: dict[str, ChatSetting]` — двенадцать ключей (с v3.9.0 добавлен `weekly_review`, с v3.12.0 — `voice_reply`, с v3.15.0 — `bot_names`, с v3.16.0 — `reactions`; имя теста `test_eight_keys` историческое):

| Ключ | Команда(ы) | Кто меняет | Free |
|---|---|---|---|
| `model` | `/argon /flash /luna` | любой; `restricted` в группе — админ чата/бота | `admin_saves` (проба модели перед записью, кроме Luna и free) |
| `image_provider` | `/banana /bananapro /gptimage /flare /sunburst` | как `model` (`bananapro` restricted) | `admin_saves` |
| `persona` | `/classic /business /toxic /flirt /granny` | личка — сам; группа — админ чата/бота | `admin_saves` |
| `review_persona` | `/review_persona` | админ чата/бота; смотреть — все; только группы | `admin_saves` |
| `review_enabled` | `/review_on /review_off` | админ чата/бота; только группы; нет строки чата — отказ записи | `allow` |
| `weekly_review` | `/weekly_on /weekly_off` | как `review_enabled` (хелпер `_set_review_flag` общий; колонка `allowed_chats.weekly_review_enabled`); меню «Обзор» — `("review_enabled", "weekly_review", "review_persona")`, код `wr`; эталон `settings_golden.json` расширен случаями `weekly_on|…`/`weekly_off|…`, старые записи не менялись | `allow` |
| `search_mode` | `/searchmode` | любой | `admin_saves` |
| `voice_reply` | `/voice off\|ask\|mirror` | личка — сам; группа — админ чата/управляющие (`who=chat_admin`); смотреть — все | `deny` (free: голоса нет — отказ `VOICE_FREE_MSG`); хранение — `chat_voice_mode`, нет строки — `ask`; меню «🎙 Голос» (`v`); v3.12.0, `docs/claude/media.md` → «Голос на выход» |
| `bot_names` | `/names` | админ чата/управляющие; смотреть — все; только группы; `kind="text"` (строка через запятую; в меню — показ, правка командой или в приложении); v3.15.0, `docs/claude/group-chat.md` → «Прозвища бота» | `allow` |
| `activity` | `/activity` | админ чата/бота; смотреть — все; только группы; 0–100 | `allow` (сохраняется, но не работает) |
| `autoignore` | `/autoignore` | админ чата/бота, смотреть — тоже; только группы | `allow` |
| `reactions` | `/reactions [on\|off]` | админ чата/бота; смотреть — все; только группы; нет строки чата — отказ записи; меню «Активность», код `rx` | `allow` |

Чужой чат (`chat_id` аргументом) — во всех командах, где он есть, только админ бота. `/ratelimit`, `/ignore`, `/unignore`, деньги и баны — НЕ в реестре.

`ChatSetting` (frozen dataclass): `key`, `label`, `scope` (`group|both`), `kind` (`choice|int|bool|text`), `choices(chat_id)` — значения и подписи из
реестров-источников (`MODELS`, `IMAGE_PROVIDERS`, `PERSONAS`, `SEARCH_MODES`), `int_range`, `get(chat_id)` → `{"value","stored","note"}`,
`who`/`view_who` (кто меняет/смотрит), `restricted_values()` (в группе — только админ чата/бота), `free_policy`
(`deny` — никто; `admin_saves` — не-админ бота отказ, админ сохраняет с пометкой; `allow` — без тарифной проверки), `validate`
(текст ошибки или `None`; `validate_late` — после прав, как у `/autoignore`), `apply` (async-запись с побочными эффектами), `texts` —
тексты отказов по причинам `foreign | group_only | free | restricted | chat_admin` (дословно как у команд до реестра).

## `can_change` — единственное место прав
```python
can_change(key, *, actor_id, is_bot_admin, is_chat_admin, target_chat_id, in_target_chat, tier, value=None) -> (bool, str)
```
Чистая функция: без Telegram, БД и записи. `is_chat_admin` считает вызывающий (`_check_change`: запрос к Telegram только когда он может повлиять) и
передаёт флагом. `value=None` — «посмотреть» (команда без значения). `in_target_chat=False` — `chat_id` пришёл аргументом (чужой чат).
Порядок: **чужой чат → «только группы» → значение → free → restricted → админ чата** (автоигнор проверяет значение после прав).
Группа определяется по знаку `target_chat_id` (группы < 0, личка = user_id > 0).
«Админ чата» в правах = результат `is_chat_admin`, включая **управляющих чата** (`chat_managers`, `docs/claude/group-chat.md` → «Управляющие чата»): для `can_change` это просто `is_chat_admin=True`.

## `apply_setting`
```python
await apply_setting(key, chat_id, value, *, context=None, probe_chat_id=None) -> (bool, str)
```
Валидация значения (`validate`) → `apply`. Неверное значение или упавшая проба модели → `(False, текст)`, ничего не пишем. Права НЕ проверяет —
их проверяет `can_change` в команде/мини-приложении ДО вызова. Для `model` проба идёт на чат `probe_chat_id` (в командах — текущий чат,
как раньше), в free и для Luna пробы нет.

## Как команда использует реестр
`_parse_target_chat` → `(chat_id, in_target, err)` разбирает только ID (у не-админа не разбирает: отказ «чужой чат» идёт раньше ошибок формата) →
`_check_change` (флаги + `can_change` + ответ об отказе) → тексты успеха/предупреждений остаются в команде → `apply_setting`.
Информационные команды (`/models`, `/imagemodels`, `/personas` без аргументов) реестр не трогают.

## Как добавить настройку
1. Ключ в `SETTINGS` (`ChatSetting` со всеми полями: `get`, `apply`, `texts`, `validate`, `choices` из реестра-источника, без хардкода).
2. Команда: разбор аргументов → `_check_change` → `apply_setting`; права НЕ писать в хендлере.
3. Тест: строки в `scripts/test_settings_units.py` (таблица `can_change`, валидация, `apply_setting`), а для команды — случаи в характеризации.

**Инвариант:** права на настройку чата — только `can_change`; новая настройка чата — только через `SETTINGS`.
Мини-приложение (`docs/claude/miniapp.md`) читает и пишет через тот же реестр: форма строится из `SETTINGS`, права — `can_change`, запись — `apply_setting`.

## Известные тонкости (сохранены намеренно)
- `/autoignore` проверяет право и на просмотр; `/review_on|off` и `/autoignore` не принимают `chat_id` (чужого чата там не было и нет).
- `/autoignore on|off` не проверяет, нашлась ли строка чата (как было); `/review_on|off` и `/activity` — проверяют и отказывают.
- `/activity` в free сохраняет значение (пометка в ответе), в отличие от `admin_saves` — это `allow`.
- Для не-админа с `chat_id`-аргументом ID не разбирается: сначала «менять чужой чат может только админ».
- Один лишний запрос `get_chat_member` возможен там, где команда в free всё равно откажет раньше (раньше его не было) — на решение не влияет.


## Меню `/settings` (`feat/settings-menu`, v3.2.0)
ТЗ — `docs/claude/tz-settings-menu.md`; чек-лист стенда — `docs/claude/staging-checklist-settings-menu.md`. **Третий интерфейс над реестром** (после команд и
мини-приложения): одно сообщение с кнопками, которое РЕДАКТИРУЕТСЯ на месте. Новых правил, текстов отказа и проверок в меню нет:
права — `check_setting_rights` → `can_change` (общая сборка флагов с командой: `_check_change` зовёт её же; запрос к Telegram «админ чата?» — только когда он
влияет на решение), запись — `apply_setting`, значения — `get` записи реестра.

**Поля реестра для меню** (`ChatSetting`, только показ, на права и запись не влияют): `help` (1–2 строки простым языком), `cmd` («Командой: …»),
`presets` (int: кнопки-значения, у `activity` — 0/5/10/20/35/50; точное значение — командой), `unit` («%»), `menu_name` (короткое имя в строке меню у
второй настройки раздела), `probe` (apply делает долгую пробу — у `model`), `hint(value)` (пояснение к варианту на экране раздела: цена модели за MTok через
`display_price`, цена картинки). Подписи вариантов — из `choices`.

**Раскладка** — константа `SETTINGS_MENU` (разделы `(id, эмодзи, заголовок, (ключи реестра))`) и `MENU_KEY_CODES` (короткие коды ключей для callback_data).
Раздел, все ключи которого не подходят чату по `scope` (в личке — групповые), не показывается. Тест `test_every_registry_key_in_layout_once_and_has_code`
падает, если ключ реестра не попал в раскладку.

**Экраны:** главный (`settings_main_screen`: режим/баланс, значения по разделам, note под значением, «Изменил(а): имя — Модель → X, 14:05» в группе, кнопки
разделов по два в ряд, «📱 Приложение» (`_pay_app_button`, без `miniapp_enabled()` нет) и «✖ Закрыть»); раздел (`settings_section_screen`: help, «Командой:», «Сейчас:», note,
варианты с «✓ » у текущего и « · админам» у `restricted_values()` (только в группе), bool — «Вкл / Выкл», int — пресеты, «⭐ Пополнить» в free — тот же `_send_pay_menu`,
что у `/pay`, «← Назад»). Текст — обычный (без parse_mode): названия чатов не экранируем.

**callback_data** (без chat_id — чат берётся из `callback_query.message.chat`, подделать чужой нельзя; ≤ 64 байт, тест по всему реестру): `st:h`, `st:s:<раздел>`,
`st:v:<код ключа>:<значение>`, `st:x`, `st:pay`. Значение принимается только из того, что меню само предлагает (варианты `choices`, `1/0`, пресеты) —
`parse_settings_callback`; мусор/устаревшее → alert «Меню устарело — открой /settings», ничего не пишем. Кнопки «Приложение» — URL/web_app, `st:app` нет.

**Изменение:** `check_setting_rights(…, in_target=True, value=)` → отказ: `answer_callback_query(причина, show_alert=True)`, сообщение не меняется; разрешено →
`apply_setting`. Для `probe` (модель в платном чате) сначала сразу `answer("Проверяю…")`, итог — правкой экрана («✓ Модель чата — X» / «✗ … сейчас недоступна — модель не меняю»):
второго answer у callback уже нет (`answered`-флаг, answer ровно один). Успех без пробы — toast «Готово: Модель → X» + перерисовка раздела со строкой «✓ …».
Настройка со `view_who="chat_admin"` (автоигнор в группе): общее сообщение значения не показывает («Смотреть и менять могут админы чата»), при открытии раздела
`can_change(value=None)` у нажавшего: отказ — alert без правки; ок — экран + alert с текущим значением ЛИЧНО нажавшему.
«Message is not modified» глотается; сообщение удалено/недоступно → «меню устарело».

**Состояние только в памяти** (теряется при рестарте, меню без него работает — всё читается заново): `_settings_menu` (chat_id → message_id; новый `/settings`
удаляет прежнее сообщение меню, как `_pay_menu`), `_settings_last` (chat_id → кто/что/когда, только группы; плюс строка `info` в лог: чат, uid, ключ, старое → новое).
Апдейты callback идут в очередь чата сообщения (`PerChatUpdateProcessor.queue_key` по `effective_chat`; тест) — два нажатия подряд не гоняются.

**Не в меню:** выбор чужого чата (мини-приложение и команды с chat_id у админа бота), действия над людьми (`/ratelimit`, `/manager`, `/unignore`, `/forget`).
Слеш-команды остаются (текстовые клиенты, тестер стенда); из короткой `/help` ушли в `/help all` (`HELP_SHORT`, `HELP_ALL_PREFIX`).

**«✓» не по `value`:** поле реестра `mark(chat_id)` задаёт, какой вариант отметить, если он отличается от действующего значения `get` — у «Характера обзора» («✓» на «Как у чата» (`off`), пока свой не задан; `_mark_review_persona`). Меню команд Telegram (`setMyCommands`/BotFather) в коде не задаётся — список ведёт Алексей.

**Как добавить настройку в меню:** запись в `SETTINGS` (с `help`/`cmd`), её ключ в одну строку `SETTINGS_MENU` и код в `MENU_KEY_CODES` — код меню не правится.
