# ТЗ: `thinking` с бюджетом 1024 для Gemini пула — Carbon, Neon, Hydrogen (issue #34, v2.31.0)

Статус: **сделано** (ветка `feat/thinking-low`), стенд — `docs/claude/staging-checklist-thinking-low.md`. Основание — замер #33 (`docs/claude/models-and-costs.md` → «Замер бюджета рассуждений»,
сырое `docs/claude/bench/2026-12-02-thinking-*`), решение Алексея 2026-12-02.

## Что и почему
Пул принимает `"thinking": {"type": "enabled", "budget_tokens": 1024}` на `/v1/messages` (200 у Carbon, Hydrogen, Neon). Carbon (дефолт paid): ответ ~19–24 с → ~7–12 с, выход ~900 → ~110–200 токенов,
цена −15% (вход важнее выхода); качество в слепой оценке не хуже. Бюджеты 1024/2048/4095 пул не различает — берём 1024. Hydrogen: поддержка пула говорит, что рассуждения параметр не уменьшает (наши прогоны — −40% выхода, разброс большой): контрольный прогон на стенде.

## Решения
| Что | Решение |
|---|---|
| Кто получает | Только модели Gemini ПУЛА с полем `thinking_budget` в `MODELS`/`SERVICE_MODELS`: Carbon, Neon, Hydrogen (`THINKING_BUDGET_LOW = 1024`). Не GPT (Luna/Terra/Sol), не `google-direct/*`, не LEGACY |
| Где ставится | ТОЛЬКО `kwargs_for_model`: снимает входной `thinking`, ставит заново по полю ЦЕЛЕВОЙ модели. Первый вызов и каждое звено идут через неё → Carbon → Neon бюджет сохраняет, → Sol/Google — нет |
| `max_tokens` | Для модели с бюджетом не ниже 2000 (`THINKING_MIN_MAX_TOKENS`, совет пула; бюджет < max_tokens) |
| Запас `thinking_headroom` | Carbon, Neon, Hydrogen: 4000 → **2000** (с `thinking` весь ответ 96–734 токенов в замере, ×2.7 запас; платятся только потраченные токены). Нативные Google — 4000 как раньше |
| Автодедуп | `dedup_memory.py`: Hydrogen запас 6000 → **3000** (max_tokens 11192; с `thinking` на 109 фактах 4.3–5.2k токенов выхода — вдвое выше максимума). CLI берёт параметры из `bot.kwargs_for_model` (`_prepare`, ленивый import); из бота — `sync_create` |
| Инвариант CLAUDE.md | Запрет `thinking` снят только для этих моделей; `output_config`/`tools`/`cache_control` — по-прежнему никому |
| Учёт | Цена по `usage` ответа. Колонка `usage_log.thinking`: у Carbon с бюджетом 0 (почти не рассуждает: выход 24–80 токенов — один ответ), у Neon заполнена (стенд: 470 из 516), `output` везде полный — не ошибка |
| Голос, картинки | Не менялись (`generateContent`) |

## Не делали
`thinking` для `google-direct/*` (там `thinkingConfig`, другой формат), для GPT (действие не доказано), другие бюджеты (пул их не различает).

## Проверки
`scripts/test_thinking_low.py` (бюджет только пулу-Gemini, звено за звеном, `max_tokens` ≥ 2000, прочие параметры не утекают, пустой блок `thinking` в ответе и SDK, `sync_create`, дедуп CLI/бот), поправки в `test_model_fallback.py`/`test_gemini_models.py`/`test_dedup_fallback.py`. Стенд — чек-лист.
Влияние на контекст: system/память/история не менялись; меняется только параметр вызова и запас `max_tokens`.
