# Чек-лист стенда: `feat/thinking-low` (`thinking` 1024 для Carbon, Neon, Hydrogen, v2.31.0, issue #34)

ТЗ — `docs/claude/tz-thinking-low.md`; замер — `docs/claude/models-and-costs.md`. Прогон — тестеры стенда (два аккаунта `a` и `b`), личка и группа; прод не трогать.
Выкатка: `~/claudushka-test`, `git fetch && git checkout --detach origin/feat/thinking-low`, `docker compose -f docker-compose.test.yml up -d --force-recreate claudushka-test`.
Compose/volume не менялись; на проде — обычный `/update`.

## Прогон
1. **Диалог Carbon до/после.** Сценарий `carbon-default` (ожидания тех же 29 шагов): время ответа в личке и в группе записать и сравнить с 17–45 с до внедрения (чек-лист #32);
   `usage_log`: `gemini-4-carbon`, `dialog`, без `_fallback`; выход ~100–300 токенов вместо ~700–1200; `thinking` в строках = 0 (пул не отдаёт разбивку).
2. **Фото при боевом лимите** — Carbon и Neon (`/neon`): ответ по картинке, не пусто и не 400 (текст в запросе есть).
3. **Фолбэк Carbon → Neon → Sol принудительно** (`scripts/stand_fallback_chain.py carbon-neon` и вариант со вторым звеном): без 400 на звеньях; Neon получает бюджет, Sol — нет (в логе запросов/юнит-тест).
4. **Служебка:** извлечение памяти/профиля, поиск, `/forget` («сувениры» на Neon с бюджетом) — не задеты, JSON не пустой.
5. **Автодедуп:** `/dedup_auto estimate`; прогон Hydrogen на копии базы (группа ~100 фактов, без записи): без обрезки, время/выход с `thinking`; **контрольный прогон Hydrogen** с параметром и без — токены/время (поддержка пула говорит, что не меняет).
6. **Голос:** не менялся — один быстрый прогон (`scripts/stand_fallback_chain.py voice`).
7. **Лог:** нет `400`, нет предупреждений `models:`; `FALLBACK` только в принудительном шаге.

## Перед прокатом на прод
- `git diff --stat main..feat/thinking-low`, LF. Версия **minor v2.31.0**: `git tag -a v2.31.0 -m "thinking low (бюджет 1024) для Carbon, Neon, Hydrogen пула: ответ быстрее в ~2.5 раза"`.
- После выкатки: время ответа Carbon, `usage_log` (выход меньше), нет 400.

## Результат прогона на стенде
_(заполняется после прогона)_
