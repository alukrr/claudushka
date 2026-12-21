# ТЗ: Claude Opus 5.6 и Sonnet 5.6 — модели платного чата (`/opus`, `/sonnet`)

Просьба Алексея 2026-12-21. Версия — v3.13.0 (minor). Free, служебные вызовы, поиск, обзор и дефолт платного чата (Argon) НЕ меняются.

## Факты (документация Anthropic, сверено 2026-12-21: pricing, effort, prompt-caching, миграция на 5.6)

- id `claude-opus-5-6`, `claude-sonnet-5-6` (без даты). Лист: Opus $4/$20, Sonnet $2/$10 за MTok; кэш: чтение 0.05×, запись 5m 1.25×, 1h 2×; минимальный
  кэшируемый префикс 512 токенов; окно 1M по ОДНОЙ цене (ступени ×5, как у Haiku, нет); вывод до 128k.
- Рассуждения не выключаются: `thinking: disabled`, `between_tools`, `budget_tokens` → 400 на любом effort. Управление — `output_config.effort`
  (low…max, дефолт API `medium`). Рассуждения идут в вывод и в `max_tokens`.
- `temperature/top_p/top_k`, prefill, принудительный `tool_choice` → 400. `stop_reason: "refusal"` бывает (HTTP 200).
- Opus 5.6 требует 30-дневного хранения данных в организации (при ZDR → 400); Sonnet — нет.
- Блоки thinking бот в историю не кладёт (история — текст), поэтому проверка «правок истории» 5.6 нас не касается.

## Код (bot.py)

1. `MODELS`: записи `sonnet`, `opus` сразу ПОСЛЕ `haiku` (в `/models` группа Claude идёт подряд). Поля: `lane: anthropic`, `provider: anthropic`, label
   «Sonnet 5.6» / «Opus 5.6», цены и множители выше, `context` 1M, `thinking_headroom` 8000, `effort: True`, `thinking_always: True`,
   `exhausted_retry_level: "low"`. Без `tier_*`, без `restricted` (Argon стоит столько же и открыт всем в платном чате).
2. `CLAUDE_DIALOG_EFFORT` (env, дефолт `medium`, допустимы low/medium/high, иначе предупреждение и дефолт — как у `HAIKU_DIALOG_EFFORT`): effort ответов
   моделей с `thinking_always`. `dialog_params`: у них adaptive + этот effort; Haiku — без изменений. `aux_params`: у `thinking_always` — adaptive + `low`
   (НЕ disabled: иначе проба `_probe_model` всегда 400).
3. `kwargs_for_model`: при смене модели (`src != model`) на Claude thinking/output_config ставятся заново из `dialog_params(model)` всегда, а не только при
   смене полосы (Opus → … → Haiku; `disabled` от служебного вызова не должен доехать до 5.6). `fit_prompt_to_tier` — только модели с `tier_threshold`.
   Разовый `thinking_level` для Claude своей модели превращается в `output_config.effort` (и ключ убирается: SDK его не знает); чужой — как раньше, выбрасывается.
4. `thinking_exhausted_retry`: работает и для 5.6; если effort вызова уже равен уровню повтора — повтора нет. Лог — без слова «thinkingLevel» для Claude.
5. `FALLBACK_CHAINS`: `claude-opus-5-6` → Argon → Haiku; `claude-sonnet-5-6` → Neon → Haiku. Первый переход — другой кошелёк. Чужие цепочки не трогать.
6. Команды: `/opus`, `/sonnet` — настоящие (`_set_chat_model`), `/fable` — заглушка с обновлённым текстом. `cmd` у `SETTINGS["model"]`, `/models`, `USER_HELP`,
   `ADMIN_HELP` (цены с наценкой: Opus $4.4/$22, Sonnet $2.2/$11), тексты заглушек.
7. Поправить комментарии, которые стали неправдой («принимает только Haiku» и т.п.).

## Тесты

Новый `scripts/test_claude_56.py` (по образцу `test_claude_lane.py`): реестр и цены (`calc_llm_cost` с кэшем, промпт 150k без ступени), `aux/dialog_params`,
`kwargs_for_model` (Opus→Haiku, Haiku aux→Opus, Argon→…; нет `thinking_level`, `disabled`, sampling), промпт > 95k у Opus не урезается, у Haiku урезается, повтор при
съеденном лимите (уходит effort low, один раз; при effort low — нет), цепочки и отказ `refusal`, команды, free не пускает. Обновить старые тесты и `settings_golden.json`,
где они утверждают прежнее поведение; ничего не отключать.

## Документация

`CLAUDE.md` (индекс, инварианты про модели/фолбэк/ступень, «Версионность»: v3.13.0), `README.md`, `docs/claude/models-and-costs.md` (раздел в начале),
`model-fallback.md`, `prompt-cache.md` (если нужно), `.env.example`, если там есть `HAIKU_DIALOG_EFFORT`; чек-лист `docs/claude/staging-checklist-claude-56.md`, сценарий
`scripts/stand_scenarios/claude-56.txt` (образец — `helium.txt`; в конце вернуть `/argon_g`).
