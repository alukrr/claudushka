# Чек-лист стенда: Nano Banana 3 и GPT Image 2.6 (`feat/image-providers`, v3.3.0)

Устройство — `docs/claude/images.md` → «v3.3.0». Нужны: `OPENAI_API_KEY` (свой, стендовый) в `~/claudushka-test/.env.test`, `GEMINI_API_KEY`; выкатка — `--force-recreate` (изменился `.env`).
Автосценарий: `tester run image-providers` (`scripts/stand_scenarios/image-providers.txt`); тестер a — в платной группе TESTER_GROUP_1 (бот там админ) и в личке.

## Что проверить
- [ ] `/imagemodels`: пять провайдеров с ценами; `/settings` → «🎨 Картинки»: те же пять, у каждого цена; выбор записывается (кнопка «✓»).
- [ ] `/banana3` → «рисуем через Nano Banana 3»; `/imagine рыжий кот` — картинка, подпись «Модель: Nano Banana 3».
- [ ] `/sunburst` и `/flare` — то же с «GPT Image 2.6 Sunburst/Flare»; картинка приходит (JPEG), время ~8–25 с.
- [ ] `/imagine 2k …` на `/sunburst` — документ 2048×2048; на `/banana3` — документ 2K.
- [ ] Модерация: заведомо отказной промпт на `/sunburst` → в логе `OpenAI image refused (moderation_blocked)`, затем один повтор с переписанным промптом; ответ человеческий («отказался рисовать…»), не сырой текст OpenAI.
- [ ] Без `OPENAI_API_KEY` (убрать в `.env.test`, `--force-recreate`): `/sunburst` выбирается, `/imagine` — «Генератор картинок сейчас недоступен», в логе warning про ключ, Traceback нет.
- [ ] Неверный ключ (подменить на `sk-wrong`): человеческий отказ пользователю + одно сообщение админу бота «Картинки GPT Image (OpenAI): HTTP 401 invalid_api_key», повтор в течение 30 мин — без нового алерта.
- [ ] Free-чат: `/sunburst` не-админом — отказ «рисую только в платном»; рисования в free нет.
- [ ] Группа: не-админ может переключить на `/banana3`, `/sunburst`, `/flare` (не restricted); `/bananapro` — по-прежнему только админам.
- [ ] «нарисуй "кот"» (литерал), «нарисуй кота» (intent) и маркер `[[DRAW]]` работают на новых провайдерах.

## Сверка в БД и в кабинете
- `usage_log`: `kind=image`, `model` ∈ `banana3/sunburst/flare`, `label` `image`/`image_2k`, `cost_usd` ≈ ожидаемому (1K OpenAI ≈ $0.048 с наценкой; Banana 3 ≈ $0.037–0.04); `input`/`output` — токены.
- Кабинет OpenAI (Home → spend): расход за прогон ≈ сумме `cost_usd` / 1.1 (наценка в `usage_log` +10%).
- Лог: нет `Traceback`; ключ нигде не печатается.

## Не проверяется автотестами
Живое качество (Sunburst против Flare), поведение `moderation=low`, лимиты запросов на тире Build (в OpenAI Settings → Limits), реальный счёт OpenAI.
