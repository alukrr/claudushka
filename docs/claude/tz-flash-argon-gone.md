# ТЗ: пул убрал Flash и Argon — дефолт paid Carbon, Hydrogen служебная, голос на Flash-Lite у Google (issue #32, v2.30.0)

Статус: **сделано** (ветка `feat/carbon-default`), стенд пройден 2026-12-02 — `docs/claude/staging-checklist-carbon-default.md`.
Основание: замер и слепая оценка #31 (`docs/claude/bench/2026-12-01-*`, сводка в `docs/claude/models-and-costs.md`), решение Алексея 2026-12-02.

## Что случилось
2026-12-01 пул убрал `gemini-3.8-flash` и `gemini-4-argon` (404 без списания). Бот жил на фолбэке (Google напрямую, +10% листа, со счёта AI Studio,
у которого в тот же день кончилась предоплата — #30). Пул списывает Алексею 40% листа (личная скидка), Google — 100%+10%: пул по возможности основной.

## Решения
| Что | Решение | Почему |
|---|---|---|
| Дефолт платного чата | `PAID_DEFAULT_MODEL_KEY = "carbon"` (`gemini-4-carbon`, лист $4/$20) | лучший в слепой оценке (9 из 12 у Алексея); минус принят осознанно: ответ ~18–20 с |
| Flash / Argon пула | убраны из `MODELS`, цены — `LEGACY_PRICES` | старые строки `usage_log` |
| `/flash`, `/argon` | выбирают `flash_g` / `argon_g` + строка «пул убрал модель, работаю через Google» | не заглушка: явный выбор Argon сохраняет смысл; убрать можно отдельным релизом |
| Миграция `chat_models` | `flash_argon_gone`: Flash → Carbon, Argon → `google-direct/gemini-4-argon` | Flash выбирали как «дефолт»; Argon — осознанно |
| Hydrogen | `SERVICE_MODELS` (цена $1.5/$7.5, запас 4000), не в `MODELS` | не модель чата: слабее всех в слепой оценке; иначе пришлось бы прятать в `/models`, настройках, мини-приложении |
| Автодедуп | `DEDUP_AUTO_MODEL_ID` = Hydrogen; в `dedup_memory.py` алиасы `hydrogen carbon neon luna`, запас 6000 | замер #31: 113 фактов → 48 без обрезки и выдумок; Neon обрезался |
| `/forget` («сувениры») | `FORGET_PICK_MODEL_ID` = Neon пула | Argon пула нет; Neon в 3.7 раза дешевле Argon у Google, тот же кошелёк, есть фолбэк на Google |
| Дневной обзор | `argon_g`, не менялось | — |
| Голос | основной Flash-Lite у Google (метка `voice`), запасной Hydrogen пула (`voice_fallback`) | пул убрал Flash; Flash-Lite у Google жив и принимает ogg/opus |
| Фолбэк | Carbon → Neon пула → Sol; Neon → Neon у Google → Sol; Luna → Flash у Google → Hydrogen; нативные → Neon пула → GPT | `docs/claude/model-fallback.md`; Hydrogen вместо Neon у Luna: быстрее и дешевле для служебки |

## Не делали (требует решения Алексея)
- `carbon_g` (Carbon у Google напрямую) — у Google Carbon в боте нет; цепочка Carbon заканчивается пулом и GPT.
- Учёт по 40% (сейчас по листу, завышает расход пула ×2.5) — отдельное решение о наценке.
- Удаление `/flash` и `/argon` — после того, как люди привыкнут.

## Проверки
Юнит: `test_fallback_chain.py` (цепочки, нет мёртвых id, Carbon 404/529 → Neon), `test_gemini_models.py` (реестр, миграция, `/flash` `/argon` `/carbon`, Hydrogen не выбирается,
запас), `test_voice_direct_fallback.py` (порядок голоса), `test_dedup_*`, `test_settings_registry.py` (эталон модели: carbon, neon). Стенд — чек-лист.
Влияние на контекст: system/память/история не менялись; меняется только модель по умолчанию (дороже ×~2.7 по листу, чем Flash; для чата Алексея по списанию ≈ $0.048 за типичный запрос).
