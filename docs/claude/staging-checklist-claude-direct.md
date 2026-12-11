# Чек-лист стенда: полоса Claude API (Часть 2 ТЗ pool-gone, v3.0.0, ветка `feat/claude-direct`)

ТЗ — `docs/claude/tz-pool-gone.md` (Часть 2). Стенд — `docs/claude/staging.md`, тестер — `scripts/stand_tester.py`. Нужны на стенде `GEMINI_API_KEY` и `CLAUDE_API_KEY`; тестер `a` — админ бота (`EXTRA_ADMIN_IDS`).

## Сценарии (`tester run …`)
1. `smoke`, `pool-gone-paid` (платный режим: Google; группа), `claude-direct-free` (free на Haiku: ответы, поиск, фото, голос, отказ в рисовании), `claude-direct-misc` (`/forget`, `/dedup_auto estimate`, `/review`), `group-two`, `search-haiku`.
2. После `claude-direct-free` — SQL по строкам `b` (`q`): `model='claude-haiku-5-5'` у `dialog`/`should_search`/`extract_*`/`media_describe`; **`cache_read > 0` у ВТОРОГО `dialog`** (инцидент «cache_read = 0», v1.1.4: минимум префикса 512 токенов);
   `cost_usd` = формула × 1.10 (Haiku $0.10/$0.50 за MTok; `calc_llm_cost` × `PRICE_MARKUP`); у платных моделей Google — лист × 1.10 один раз (не ×1.21).
3. `/models`, `/cost` — цены с наценкой: Argon `$2.2/$11` (до 2026-12-01 была ступень), Lite `$0.275/$1.65`, картинки `$0.03696`.

## v3.1.0: выбор Haiku в платном чате
В платной личке тестера `a`: `/haiku` → «→ Haiku 5.5», ответ модели; `/models` показывает «Claude напрямую» с `▸ /haiku`; в `usage_log` `dialog` на `claude-haiku-5-5` с `cache_read > 0` со второго запроса; `/argon` вернуть. В free (`b`): `/haiku` — «я и так на Haiku».

## Ручные шаги (меняют `.env.test` стенда — сначала копия, потом вернуть, `docker compose -f docker-compose.test.yml up -d --force-recreate claudushka-test`)
- **Неверный `CLAUDE_API_KEY`:** free-чат отвечает через Lite (метка `dialog_fallback`), админу (тестеру `a`) пришёл алерт с «Claude» и кошельком/ключом; в логе `FALLBACK claude-haiku-5-5 → … причина=claude_key`. Следующие 5 минут — сразу на Lite (липкое окно).
- **Неверный `GEMINI_API_KEY`:** платный чат отвечает через Haiku (`dialog_fallback`), алерт про Google.
- **Пустой баланс Claude Console** вживую не проверить: текст ошибки/статус — по `api_errors.CLAUDE_BALANCE_MARKERS`; при первом настоящем случае сверить `status`/`message` в логе (`grep "credit balance\|HTTP 40"`) и поправить маркеры.
- **Промпт > 100k:** `docker exec claudushka-test python3 -c "…"` — `bot.kwargs_for_model` с огромным `messages` для Haiku → в логе `claude_tier_guard: … отброшено N`, итог ≤ 95k по оценке (вызов API не нужен). Расчёт ступени — `scripts/test_fallback_chain.py::test_tier_cost_*`.
- **Отказ Haiku (`refusal`)** вживую не вызвать — только юнит-тест (`test_refusal_goes_to_next_link_once…`).

## После прогона
Вернуть баланс `b` (`/topup … 7.9`), `.env.test`, `/activity 0` в группе; удалить копии. Что не проверено — в отчёт.
