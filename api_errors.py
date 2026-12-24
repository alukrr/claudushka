"""Обработка ошибок Anthropic API: классификация, ретраи, сообщения пользователю.

Общий модуль для bot.py (Telegram) и whatsapp.py — чтобы поведение не разъехалось
между сервисами.

Инвариант: пользователь НИКОГДА не видит сырой текст исключения. Транзиентные ошибки
(529 overloaded / 5xx, 429, обрыв связи) переживаем ретраями молча, окончательные —
объясняем по-человечески. Полный traceback уходит в logger.error.

Проверено на anthropic 0.43.0 и заново на 1.7.0 (2026-09-19, обновление зависимостей).
Поля Usage/Message (cache_creation_input_tokens, cache_read_input_tokens, stop_reason,
content) и базовые классы исключений (RateLimitError/AuthenticationError/
PermissionDeniedError/BadRequestError/NotFoundError/APIConnectionError/APITimeoutError)
не изменились. НО: до 1.x единственным классом под весь 5xx (включая 529 overloaded)
был anthropic.InternalServerError — с 1.x у 529/503/504 появились СВОИ классы
(OverloadedError/ServiceUnavailableError/DeadlineExceededError), и это СЁСТРЫ
InternalServerError под APIStatusError, а не её подклассы. isinstance-проверки по
InternalServerError молча переставали ловить 529 — самый частый транзиентный статус
Anthropic. Классификация 5xx теперь идёт по `exc.status_code >= 500`, не по имени
класса — см. is_retryable/user_message ниже.
"""

import asyncio
import json
import re
import logging
import time

import anthropic

logger = logging.getLogger(__name__)

# Паузы между повторами транзиентной ошибки (сек). Длина кортежа = число ретраев.
RETRY_DELAYS = (2, 6, 15)

# Не чаще одного письма админу про пустой баланс в полчаса: 2026-08-03 таких ошибок
# прилетело 41 штука за два часа — без кулдауна это 41 сообщение в личку подряд.
# Кулдаун раздельный по кошельку ("claude" / "google"): пустой баланс Claude Console не должен глушить пустую предоплату Google и наоборот.
BALANCE_ALERT_COOLDOWN = 1800
# Страницы пополнения — в алерты админу (2026-12-19, адреса по документации поставщиков, живьём не открывались):
# Google AI Studio — кнопка «Buy credits» (ai.google.dev/gemini-api/docs/billing); Claude Console — Billing (support.claude.com/en/articles/8977456);
# fal.ai — Billing, туда же при блокировке аккаунта за нулевой баланс (fal.ai/docs/faq).
GOOGLE_TOPUP_URL = "https://aistudio.google.com/billing"
CLAUDE_TOPUP_URL = "https://platform.claude.com/spending/billing"
FAL_TOPUP_URL = "https://fal.ai/dashboard/billing"
_last_balance_alert: dict[str, float] = {}
BALANCE_ALERT_TEXTS = {
    "claude": "💸 Кончился баланс (или лимит трат) Claude API — Claude Console.\n"
              "Запросы к Claude не проходят, бот ответил отказом или ушёл на Gemini. Пополни: " + CLAUDE_TOPUP_URL,
    "google": "💸 Кончилась предоплата Google AI Studio — HTTP 402.\n"
              "Запросы к Google не проходят, бот ответил отказом. Пополни: " + GOOGLE_TOPUP_URL,
}
_admin_notifier = None


def set_admin_notifier(fn) -> None:
    """Зарегистрировать способ достучаться до админа: корутина одного аргумента (текст).

    Хук, а не прямой вызов бота: api_errors общий для Telegram и WhatsApp и ничего
    не знает ни про Application, ни про ADMIN_IDS. Не зарегистрирован — просто молчим.
    """
    global _admin_notifier
    _admin_notifier = fn


async def _alert_admin_balance(exc: BaseException) -> None:
    """Сказать админу, что кончились деньги и ГДЕ (Claude Console или Google AI Studio). Пользователь этого сам не починит."""
    if _admin_notifier is None:
        return
    source = "google" if is_google_native_error(exc) else "claude"
    now = time.monotonic()
    if now - _last_balance_alert.get(source, -BALANCE_ALERT_COOLDOWN) < BALANCE_ALERT_COOLDOWN:
        return
    _last_balance_alert[source] = now
    try:
        await _admin_notifier(f"{BALANCE_ALERT_TEXTS[source]}\n({str(exc)[:200]})")
    except Exception as notify_exc:
        logger.error(f"не смогла уведомить админа о балансе: {notify_exc}")

PROMPT_TOO_LONG_MARKER = "prompt is too long"

# Нейтральная подсказка: /clear чистит историю диалога, /forget — память этого чата (в личке полная очистка — /forget all).
# Вес промпта бывает и там и там (инцидент 2026-07-26 — память), поэтому по умолчанию
# называем оба. Ветки восстановления подставляют свою, более точную.
CLEAR_HINT_DEFAULT = "Напиши /clear, а если не поможет — /forget (в личке — /forget all)."


def is_prompt_too_long(exc: BaseException) -> bool:
    """400 с 'prompt is too long' — особый случай: лечится обрезкой промпта, не ретраем.

    Смотрим и на текст исключения, и на exc.body: SDK обычно кладёт тело ответа в
    сообщение (`Error code: 400 - {...}`), но в ветке «ответ закрыт до чтения» строит
    голое `Error code: 400` с body=None. Проверять только str(exc) — терять восстановление.
    """
    if not isinstance(exc, anthropic.BadRequestError):
        return False
    if PROMPT_TOO_LONG_MARKER in str(exc).lower():
        return True
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        message = body.get("error", {}).get("message", "") if isinstance(body.get("error"), dict) else ""
        return PROMPT_TOO_LONG_MARKER in str(message).lower()
    return False


SAFETY_BLOCK_MARKER = "blocked by provider safety policy"


def is_safety_block(exc: BaseException) -> bool:
    """400 «blocked by provider safety policy» — фильтр провайдера модели режет ЗАПРОС целиком.

    Не баг запроса и не «переформулируй»: триггер сидит в контексте (system/история), а не в
    реплике пользователя. Инцидент 2026-10-30: дневной обзор «Вестник» с матом лежал в
    `group_messages` и блокировал каждый ответ чата. Ретрай и фолбэк не помогают (см. should_fallback).
    """
    if not isinstance(exc, anthropic.BadRequestError):
        return False
    return SAFETY_BLOCK_MARKER in f"{exc} {getattr(exc, 'body', '')}".lower()


# Полоса Claude API (bot.claude_api_create): ловит исключения SDK и ставит на них атрибут `lane = "anthropic"` — так отличаем свою
# ошибку от ошибки Google (у той в теле type=google_native) и от прочих. Кошелёк Claude: 402 `billing_error` (проблема с платёжными данными,
# docs/api/errors) ИЛИ 400 `invalid_request_error` с текстом про баланс/лимит трат — так приходит пустой предоплаченный баланс и достигнутый
# spend limit организации/воркспейса (официально задокументирован только лимит трат → 400; текст про «credit balance is too low» —
# по обращениям пользователей, в доках API его нет; проверить на стенде, список маркеров правится здесь).
CLAUDE_LANE = "anthropic"
CLAUDE_BALANCE_MARKERS = ("credit balance", "plans & billing", "plans and billing", "spend limit", "specified api usage limits",
                          "usage limits")


def is_claude_api_error(exc: BaseException) -> bool:
    """Ошибку вернул Claude API напрямую (полоса `anthropic`): атрибут lane, который ставит bot.claude_api_create."""
    return getattr(exc, "lane", None) == CLAUDE_LANE


def is_claude_balance(exc: BaseException) -> bool:
    """Ошибка Claude API про деньги: 402, либо 400 с маркером баланса/лимита трат (CLAUDE_BALANCE_MARKERS)."""
    if not is_claude_api_error(exc):
        return False
    status = getattr(exc, "status_code", None) or 0
    if status == 402:
        return True
    if status in (400, 422):
        text = f"{exc} {getattr(exc, 'body', '')}".lower()
        return any(m in text for m in CLAUDE_BALANCE_MARKERS)
    return False


def is_insufficient_balance(exc: BaseException) -> bool:
    """Кончились деньги: 402 (Google — предоплата AI Studio; Claude API — billing_error) либо Claude 400 с маркером баланса
    (is_claude_balance). Чей кошелёк — решает is_google_native_error / is_claude_api_error.

    У 402 своего класса в SDK нет (не входит в маппинг), прилетает голый APIStatusError, поэтому смотрим на status_code. Отличать
    важно: ретраить бессмысленно, а пользователю «что-то сломалось на моей стороне» — враньё, чинит это только пополнение баланса.
    """
    return getattr(exc, "status_code", None) == 402 or is_claude_balance(exc)


# Ошибка ПОСРЕДИ стрима приходит SSE-событием `error` при HTTP 200: SDK 1.7.0 (проверено) бросает
# обычный APIStatusError со status_code=200 и телом {"error": {"type": ...}} — по status_code её не
# отличить от успеха, поэтому смотрим на тип в теле.
_STREAM_RETRYABLE_ERRORS = ("overloaded_error", "api_error", "rate_limit_error")


def stream_error_type(exc: BaseException) -> str | None:
    """Тип ошибки из тела APIStatusError ('overloaded_error' и т.п.) или None."""
    if not isinstance(exc, anthropic.APIStatusError):
        return None
    body = getattr(exc, "body", None)
    err = body.get("error") if isinstance(body, dict) else None
    return err.get("type") if isinstance(err, dict) else None


def is_retryable(exc: BaseException) -> bool:
    """Переживаемые сами по себе: перегруз сервиса, рейт-лимит, сетевой обрыв/таймаут.

    5xx проверяем по status_code, НЕ isinstance(exc, InternalServerError): с anthropic
    1.x 529/503/504 получили свои классы (OverloadedError/ServiceUnavailableError/
    DeadlineExceededError), и это СЁСТРЫ InternalServerError под APIStatusError, а не
    её подклассы — до 1.x единственным классом под весь 5xx был InternalServerError,
    и старая проверка молча переставала ретраить именно 529 (самый частый транзиентный
    статус Anthropic). Найдено и починено при обновлении зависимостей (ТЗ-4, 2026-09-19).
    """
    if isinstance(exc, anthropic.APIStatusError) and (getattr(exc, "status_code", 0) or 0) >= 500:
        return True
    if stream_error_type(exc) in _STREAM_RETRYABLE_ERRORS:
        return True
    return isinstance(exc, (anthropic.RateLimitError, anthropic.APIConnectionError))


# Нативная полоса Google (bot.google_native_create → _google_status_error): тело ошибки {"error": {"type": "google_native"}}.
GOOGLE_NATIVE_ERROR_TYPE = "google_native"
# 400 от Google — повод для фолбэка, только если в тексте ключ/биллинг/доступ. Проверено вживую 2026-11-25: НЕВЕРНЫЙ ключ даёт
# HTTP 400 «API key not valid. Please pass a valid API key.» (status INVALID_ARGUMENT, reason API_KEY_INVALID), а запрос БЕЗ ключа —
# 403 «Permission denied on the service.» (PERMISSION_DENIED). Конец предоплаты — 402 (прод 2026-12-01), потолок расходов — 429 (2026-11-29):
# оба повод всегда, маркеры не нужны (docs/claude/model-fallback.md, #10).
GOOGLE_KEY_BILLING_MARKERS = ("api key", "billing", "permission")


def is_google_native_error(exc: BaseException) -> bool:
    """Ошибку вернул Google напрямую (нативная полоса): тело `{"error": {"type": "google_native"}}`."""
    if not isinstance(exc, anthropic.APIStatusError):
        return False
    body = getattr(exc, "body", None)
    err = body.get("error") if isinstance(body, dict) else None
    return isinstance(err, dict) and err.get("type") == GOOGLE_NATIVE_ERROR_TYPE


def should_fallback(exc: BaseException, next_model: str | None = None) -> bool:
    """Модель недоступна — пора отвечать следующим звеном цепочки (docs/claude/model-fallback.md). Повод зависит от того,
    КТО вернул ошибку.

    Claude API (lane=anthropic): деньги (402, 400 с маркером баланса/лимита трат), 401/403/404 (ключ, доступ, модель), 429, 5xx/529, обрыв и
    таймаут — ДА; прочие 400/422 — нет. Google напрямую: 401/402/403/429 ВСЕГДА (ключ/биллинг/предоплата/квота), 400 — если в тексте
    GOOGLE_KEY_BILLING_MARKERS, 5xx/обрыв — да. Остальное: 5xx/429/обрыв/404 — да.
    НЕ переключаем (у любого поставщика): `prompt is too long` (его лечит обрезка), safety-блок, прочие 400/422 (баг запроса).
    next_model оставлен в сигнатуре для вызывающих (кошельки разных поставщиков раздельные, правила от следующего звена больше не зависят).
    Отказ модели `stop_reason="refusal"` — не исключение, его обрабатывает _FallbackRun.advance_refusal."""
    status = getattr(exc, "status_code", None) or 0
    if is_prompt_too_long(exc) or is_safety_block(exc):
        return False
    if is_claude_api_error(exc):
        if is_claude_balance(exc) or status in (401, 402, 403, 404):
            return True
        if status in (400, 422):
            return False
        return is_retryable(exc)
    if is_google_native_error(exc):
        if status in (401, 402, 403, 429):      # раньше проверки баланса: у Google свой кошелёк (инцидент 2026-12-01)
            return True
        if status in (400, 422):
            text = f"{exc} {getattr(exc, 'body', '')}".lower()
            return any(m in text for m in GOOGLE_KEY_BILLING_MARKERS)
    if isinstance(exc, anthropic.BadRequestError) or status in (400, 422):
        return False
    if is_retryable(exc):
        return True
    return status == 404


def fallback_topup_hint(key: str) -> str:
    """Строка со ссылкой «куда пополнять» к алерту о фолбэке: только когда причина — кончились деньги (`google_balance` — предоплата
    AI Studio, `claude_balance` — баланс или лимит трат Claude Console). Квота, ключ, «не отвечает» — без ссылки."""
    url = {"google_balance": GOOGLE_TOPUP_URL, "claude_balance": CLAUDE_TOPUP_URL}.get(key)
    return f"\nПополнить: {url}" if url else ""


def fallback_reason(exc: BaseException, google: bool | None = None, lane: str | None = None) -> tuple[str, str]:
    """(ключ причины, текст для админа) — почему звено цепочки не ответило. Ключ — для кулдауна алертов по причине:
    «Google без денег» не должен глушить «Claude лежит». Поставщика определяет `lane` ("google" | "anthropic"), иначе метка исключения
    (lane/тело ошибки), иначе флаг `google` (обрыв/таймаут тела не имеют — вызывающий знает поставщика по id модели)."""
    status = getattr(exc, "status_code", None)
    what = status or type(exc).__name__
    if lane is None:
        lane = CLAUDE_LANE if is_claude_api_error(exc) else ("google" if (google if google is not None else is_google_native_error(exc)) else None)
    if lane == CLAUDE_LANE:
        if getattr(exc, "claude_refusal", False):
            return "claude_refusal", "Claude API: модель отказалась отвечать (refusal)"
        if is_claude_balance(exc):
            return "claude_balance", f"Claude API: кончился баланс или лимит трат в Claude Console (HTTP {status})"
        if status in (401, 403):
            return "claude_key", f"Claude API: ключ или доступ (HTTP {status})"
        if status == 429:
            return "claude_quota", "Claude API: лимит запросов (HTTP 429)"
        return "claude_down", f"Claude API не отвечает ({what})"
    if lane == "google":
        text = f"{exc} {getattr(exc, 'body', '')}".lower()
        if status == 402:
            return "google_balance", "Google: кончилась предоплата AI Studio (HTTP 402)"
        if status == 429:
            return "google_quota", f"Google: кончились деньги или квота (HTTP {status})"
        if status in (401, 403) or (status in (400, 422) and any(m in text for m in GOOGLE_KEY_BILLING_MARKERS)):
            return "google_key", f"Google: ключ или биллинг (HTTP {status})"
        return "google_down", f"Google не отвечает ({what})"
    return "other_down", f"сбой ({what})"


def user_message(exc: BaseException, default: str | None = None, clear_hint: str = CLEAR_HINT_DEFAULT) -> str:
    """Что показать пользователю. В характере Клодушки, коротко, без JSON и traceback.

    clear_hint — как пользователю сбросить историю. В Telegram это /clear,
    в WhatsApp команд нет, поэтому текст задаёт вызывающая сторона.
    """
    if (isinstance(exc, anthropic.APIStatusError) and (getattr(exc, "status_code", 0) or 0) >= 500) \
            or stream_error_type(exc) in ("overloaded_error", "api_error"):
        return "Сервис перегружен, я не виновата. Попробуй через минуту."
    if isinstance(exc, anthropic.RateLimitError):
        return "Слишком часто. Притормози на минутку — я не резиновая."
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return "Проблема с доступом к сервису. Это чинит Алексей, не ты."
    if is_insufficient_balance(exc):      # раньше BadRequestError: пустой баланс Claude приходит как 400
        return ("Деньги на API кончились, я на мели. Алексею уже стукнула — "
                "скиньтесь ему на токены, что ли, а то чо как эти.")
    if is_prompt_too_long(exc):
        return f"Контекст переполнен — я больше не влезаю в собственную память. {clear_hint}"
    if is_safety_block(exc):
        return ("Фильтр модели заблокировал запрос — дело не в твоём вопросе, а в чём-то в "
                "истории или памяти чата. Переформулировать не поможет, пусть Алексей посмотрит.")
    if isinstance(exc, anthropic.BadRequestError):
        return "Запрос не прошёл: он API не понравился. Попробуй переформулировать."
    if isinstance(exc, anthropic.NotFoundError):
        # Важно не путать с 529: «модели нет» и «сервис перегружен» требуют разных действий.
        return "Такой модели нет."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Не достучалась до сервиса. Попробуй ещё раз."
    if isinstance(exc, anthropic.APIStatusError):
        return "Сервис ответил ошибкой. Попробуй позже."
    return default or "Что-то сломалось на моей стороне. Попробуй ещё раз."


def response_text(response) -> str:
    """Текст из ответа API — перебором блоков, а НЕ `response.content[0].text`.

    `content` — список блоков, и первым может идти не текст. У пятого поколения
    адаптивное мышление включено по умолчанию, поэтому `content[0]` — thinking-блок
    (при `display="omitted"` вообще с пустым текстом), и обращение к `.text` падало
    с AttributeError. Для пользователя это выглядело как «что-то сломалось на моей
    стороне», хотя запрос прошёл успешно.

    Пустая строка — легальный результат: отказ модели (`stop_reason="refusal"`),
    только thinking, или упёрлись в max_tokens. Вызывающая сторона обязана это проверить.
    """
    parts = []
    for block in getattr(response, "content", None) or []:
        if getattr(block, "type", None) == "text":
            text = getattr(block, "text", "")
            if text:
                parts.append(text)
    return "\n".join(parts).strip()


def response_debug(response) -> str:
    """Компактная диагностика ответа для лога, когда текста не оказалось."""
    blocks = [getattr(b, "type", "?") for b in getattr(response, "content", None) or []]
    usage = getattr(response, "usage", None)
    out = getattr(usage, "output_tokens", "?") if usage else "?"
    return (f"stop_reason={getattr(response, 'stop_reason', None)} "
            f"blocks={blocks} output_tokens={out} model={getattr(response, 'model', '?')}")


def was_truncated(response) -> bool:
    """Ответ обрезан по max_tokens — значит JSON в нём почти наверняка недописан.

    Факт обрезки надо логировать явно: без него ошибка разбора выглядит загадочной
    (инцидент 2026-08-03 — 11% групповых извлечений памяти терялись пять суток молча).
    """
    return getattr(response, "stop_reason", None) == "max_tokens"


def trim_to_last_sentence(text: str) -> str:
    """Обрезает висящее недописанное предложение в конце свободного текста.

    Для JSON-ответов обрыв дошивает `_repair_truncated_json`, но для живого текста
    (обзоры чата, приветствия) это не JSON — обрыв на середине слова просто режем
    до последнего целого предложения. Если целого предложения нет вообще (обрыв
    случился в первом же), возвращает исходный текст как есть — лучше урезанный
    ответ, чем пустой.
    """
    last = max(text.rfind("."), text.rfind("!"), text.rfind("?"), text.rfind("…"))
    if last == -1:
        return text
    return text[:last + 1].strip()


def _repair_truncated_json(text: str, start: int) -> str | None:
    """Дописать закрывающие скобки, отбросив последний недописанный элемент.

    Идём по строке от `start`, следя за стеком скобок и за тем, находимся ли внутри
    строкового литерала (иначе скобка или запятая в тексте факта собьёт разбор).
    Запоминаем последнюю позицию, на которой значение ЗАВЕРШЕНО, — конец закрытого
    контейнера или позицию перед запятой. Оттуда режем и закрываем оставшийся стек.

    None — если ни одного завершённого значения не встретилось (резать не из чего).
    """
    stack: list[str] = []
    in_string = False
    escape = False
    cut: int | None = None
    cut_stack: list[str] = []

    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not stack:
                break
            stack.pop()
            if not stack:
                return text[start:i + 1]  # JSON оказался целым
            cut, cut_stack = i + 1, list(stack)
        elif ch == "," and stack:
            cut, cut_stack = i, list(stack)  # режем ДО запятой, иначе висячая запятая

    if cut is None:
        return None
    return text[start:cut] + "".join(reversed(cut_stack))


def parse_json_lenient(text: str, opener: str = "{", *, label: str = "json"):
    """Разобрать JSON из ответа модели, переживая обрыв по max_tokens.

    `text.find(opener)` + `text.rfind(closer)` в чистом виде — мина: на обрезанном
    ответе rfind находит ВНУТРЕННЮЮ скобку последнего целого элемента, срез выходит
    вида `{"participants": [{...}, {...}` и json.loads падает с «Expecting ',' delimiter».
    Так пять суток молча терялась групповая память (2026-08-03).

    Сначала строгий разбор, при неудаче — досборка через _repair_truncated_json:
    часть фактов лучше, чем ноль. None — разобрать не удалось вообще.
    """
    closer = "}" if opener == "{" else "]"
    start = text.find(opener)
    if start < 0:
        return None

    end = text.rfind(closer) + 1
    if end > start:
        try:
            return json.loads(text[start:end])
        except ValueError:
            pass

    repaired = _repair_truncated_json(text, start)
    if repaired is None:
        logger.warning(f"[{label}] JSON не разобрать даже частично ({len(text)} симв.)")
        return None
    try:
        data = json.loads(repaired)
    except ValueError as exc:
        logger.warning(f"[{label}] досборка JSON не помогла: {exc}")
        return None
    logger.warning(
        f"[{label}] JSON был обрезан, восстановлено {len(repaired)} из {len(text)} симв. "
        f"(последний элемент отброшен)"
    )
    return data


SEARCH_DECISION_MAX_LINE_CHARS = 80
SEARCH_DECISION_MAX_QUERY_CHARS = 150   # запрос из JSON: длиннее — режем по слову (это уже точно запрос, а не болтовня)
SEARCH_DECISION_SENTENCE_MIN_WORDS = 6
# Служебный префикс запроса («Поисковый запрос: …», «Ищу — …», «WEB_SEARCH: …»): срезается (Haiku 5.5 пишет его вопреки промпту,
# инциденты 2026-12-12 и 2026-12-16).
SEARCH_DECISION_PREFIXES = ("поисковый запрос", "запрос", "ищу", "search query", "query", "web_search", "web search",
                            "нужен_поиск", "нужен поиск")
# Ответ начинается с объявления решения («Поиск нужен. Пояснение… <пустая строка> запрос»): запрос — последняя непустая строка.
SEARCH_DECISION_NEED_MARKERS = ("поиск нужен", "search needed", "нужен поиск")
SEARCH_DECISION_NO_MARKERS = ("поиск не нужен", "search not needed", "не нужен поиск")
_SD_NO_RE = re.compile(r"NO(?![^\W\d_])", re.IGNORECASE)   # «NO», «NO.», «NO, …», но не «Nobel prize 2026» / «NOAA»
_SD_PREFIX_RE = re.compile(r"^(?:" + "|".join(SEARCH_DECISION_PREFIXES) + r")\s*[:\-—–]\s*", re.IGNORECASE)
_SD_QUOTES = " \t'\"«»`"
# Решение «искать» внутри рассуждения, не только в начале («Московское метро за 5 лет: поиск нужен, так как…», «…, поэтому нужен
# поиск по текущим данным», «Нужен веб-поиск: да»). «не нужен поиск» сюда не попадает.
_SD_NEED_ANY_RE = re.compile(r"поиск\s+нужен|(?<!не )нужен\s+(?:веб-|web-)?поиск|search\s+(?:is\s+)?needed", re.IGNORECASE)
# NO последним словом ответа («…поэтому ответ: NO.») — только заглавными, чтобы не ловить «no» в английском запросе.
_SD_NO_TAIL_RE = re.compile(r"(?<![^\W\d_])NO[.!]?[\"'»`]?\s*$")
# Явный префикс запроса В СЕРЕДИНЕ строки («Поиск нужен. Запрос: …», «<имя> поиск: запрос — "…"»): берём текст после последнего.
# Дефис как разделитель здесь не принимаем — «запрос-ответ» не префикс.
_SD_INLINE_RE = re.compile(r"(?<![^\W\d_])(?:поисковый запрос|запрос|search query|query|web_search|web search)\s*[:—–]\s*",
                           re.IGNORECASE)


def _sd_clean(line: str) -> str:
    """Строка ответа → без кавычек/пробелов, без служебного префикса, снова без кавычек."""
    line = line.strip(_SD_QUOTES)
    return _SD_PREFIX_RE.sub("", line, count=1).strip(_SD_QUOTES)


def _sd_inline(line: str) -> str:
    """Текст после ПОСЛЕДНЕГО явного префикса запроса в строке («… Запрос: X» → X); префикса нет — ''."""
    found = list(_SD_INLINE_RE.finditer(line))
    return line[found[-1].end():].strip(_SD_QUOTES) if found else ""


def _sd_marker(line: str, markers: tuple) -> bool:
    """Строка начинается с одного из markers как с целого слова (без учёта регистра)."""
    low = line.lower().lstrip(_SD_QUOTES)
    return any(low.startswith(m) and not (len(low) > len(m) and low[len(m)].isalpha()) for m in markers)


def _sd_says_no(text: str, first: str) -> bool:
    """Модель решила «не искать» — в первой строке, в рассуждении или в конце («ответ: NO»)."""
    if _SD_NO_RE.match(first) or _sd_marker(first, SEARCH_DECISION_NO_MARKERS):
        return True
    low_no = re.search(r"поиск[^.!?\n]{0,60}?\sне\s+(?:нужен|требуется)|не\s+(?:нужен|требуется)\s+(?:веб-|web-)?поиск"
                       r"|search\s+(?:is\s+)?not\s+needed", text, re.IGNORECASE)
    tail_no = re.search(r"(?:ответ|answer|решение)\s*[:\-—–]?\s*[\"'«`]?(?-i:NO)(?![^\W\d_])", text, re.IGNORECASE)
    return bool(low_no or tail_no or _SD_NO_TAIL_RE.search(text))


_SD_BARE_FALSE_RE = re.compile(r"^[\s\"'`]*(?:search\s*[:=]\s*)?false\b", re.IGNORECASE)


def _sd_from_json(text: str, label: str) -> str | None:
    """Решение «искать?» структурированным выводом: {"reason": …, "search": bool, "query": …} → запрос или None."""
    data = parse_json_lenient(text, "{", label=label)
    if not isinstance(data, dict) or "search" not in data:
        logger.warning(f"[{label}] невалидный ответ модели, поиск отменён: {text[:100]!r}")
        return None
    if str(data["search"]).lower() != "true":
        return None
    query = " ".join(str(data.get("query") or "").split())
    for left, right in ('""', "''", "«»", "“”", "``"):   # только парные ВНЕШНИЕ кавычки: «сайт "Москвичи"» не резать
        if len(query) > 1 and query[0] == left and query[-1] == right:
            query = query[1:-1].strip()
    if not query or query.upper() == "NO":
        logger.warning(f"[{label}] поиск нужен, но запроса нет: {text[:100]!r}")
        return None
    if len(query) > SEARCH_DECISION_MAX_QUERY_CHARS:
        query = query[:SEARCH_DECISION_MAX_QUERY_CHARS + 1].rsplit(" ", 1)[0][:SEARCH_DECISION_MAX_QUERY_CHARS]
    return query


def parse_search_decision(raw: str, *, label: str = "should_search") -> str | None:
    """Разбор ответа should_search на 'NO' или поисковый запрос: терпим к ФОРМЕ, строг к СУТИ.

    С v3.14.1 Claude отвечает JSON по схеме (`_sd_from_json`): свободный текст Haiku не разбирался в ~4% решений (отвечал на сам
    вопрос, писал «Поиск нужен.» без запроса). Разбор текста ниже — для звена фолбэка Google, где схему не передать.

    Модель, классифицирующая нужен ли веб-поиск, иногда вместо NO/запроса отвечает
    болтовнёй вместо классификации (живые случаи со стенда 2026-09-19: "Я понимаю,
    что вы делитесь своим опытом…" или "NO" + пустая строка + "Я не могу рисовать…") — раньше код
    сравнивал только `result.upper() == "NO"`, и любой такой текст целиком уходил в
    Tavily как поисковый запрос, а затем в ответ пользователю как "результаты поиска".
    С v3.0.0 решение принимает Haiku 5.5 и нарушает формат иначе (инциденты 2026-12-12 и 2026-12-16): пишет рассуждение, где
    решение «поиск нужен» стоит в начале ИЛИ в середине строки, а запрос — последней строкой, иногда с префиксом «Запрос:»,
    «WEB_SEARCH:», в Markdown «**Запрос:**»; «не искать» тоже бывает рассуждением («…для этого запроса не нужен», «ответ: NO.»).

    0. Markdown-выделение (** и __) снимается.
    1. Решение «не искать» (`_sd_says_no`): первая строка — NO (отдельное слово) или «Поиск не нужен»; «поиск … не нужен / не
       требуется» в любом месте; «ответ: NO» или NO последним словом → поиска нет, варнинг не нужен (решение принято верно).
    2. Одна строка. Начинается с «Поиск нужен» / «Search needed» / «Нужен поиск»: запрос — только после явного префикса в той же
       строке («Поиск нужен. Запрос: X»), иначе это пояснение без запроса — невалидно. Без объявления — запрос после явного
       префикса в середине строки, иначе вся строка.
    3. Несколько строк: если в первой строке или в рассуждении (все строки, кроме последней) есть решение «поиск нужен», либо
       последняя строка начинается с префикса запроса — запрос из ПОСЛЕДНЕЙ строки. Иначе — болтовня, невалидно.
    4. Кандидат (после среза префикса SEARCH_DECISION_PREFIXES) обязан быть ПОХОЖ на поисковый запрос: не пустой, не длиннее
       SEARCH_DECISION_MAX_LINE_CHARS, не похож на законченное предложение (длиннее SEARCH_DECISION_SENTENCE_MIN_WORDS
       слов и заканчивается на . ! ? …). Не прошло — невалидный ответ, поиска нет, warning с первыми 100 символами сырого ответа.
    """
    body = raw.strip()
    brace = body.find("{")
    if brace >= 0 and (brace == 0 or body.startswith("```") or '"search"' in body):   # «Вот JSON: {…}», ```JSON …```
        return _sd_from_json(body[brace:], label)
    if _SD_BARE_FALSE_RE.match(body):   # звено без схемы ответило одним значением поля
        return None
    text = raw.replace("**", "").replace("__", "")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None
    first = lines[0].strip(_SD_QUOTES)
    if _sd_says_no(text, first):
        return None
    multi = False
    if len(lines) == 1:
        if _sd_marker(first, SEARCH_DECISION_NEED_MARKERS):
            candidate = _sd_inline(first)
        else:
            candidate = _sd_inline(first) or _sd_clean(first)
    else:
        last = lines[-1].strip(_SD_QUOTES)
        decided = (_sd_marker(first, SEARCH_DECISION_NEED_MARKERS) or _SD_NEED_ANY_RE.search("\n".join(lines[:-1]))
                   or _SD_PREFIX_RE.match(last))
        if decided:
            candidate = _sd_inline(last) or _sd_clean(last)
        else:
            candidate, multi = _sd_clean(first), True
    looks_like_sentence = (
        bool(candidate) and candidate[-1] in ".!?…" and len(candidate.split()) > SEARCH_DECISION_SENTENCE_MIN_WORDS
    )
    if (not candidate or len(candidate) > SEARCH_DECISION_MAX_LINE_CHARS or multi or looks_like_sentence
            or _sd_marker(candidate, SEARCH_DECISION_NEED_MARKERS) or _SD_NEED_ANY_RE.search(candidate)):
        logger.warning(f"[{label}] невалидный ответ модели, поиск отменён: {raw[:100]!r}")
        return None
    return candidate


def history_stats(messages: list) -> tuple[int, int]:
    """(символы ТЕКСТА, число картинок).

    base64 изображений в символы НЕ включаем: одна картинка — сотни килобайт,
    метрика распухает и перестаёт соотноситься с токенами. Именно эта цифра нужна
    при разборе инцидентов, поэтому она должна быть честной.
    """
    chars = 0
    imgs = 0
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, str):
            chars += len(content)
            continue
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    chars += len(str(block))
                elif block.get("type") == "text":
                    chars += len(block.get("text", ""))
                elif block.get("type") == "image":
                    imgs += 1
                else:
                    chars += len(str(block.get("content", "")))
        else:
            chars += len(str(content))
    return chars, imgs


def halve_history(messages: list) -> list | None:
    """Свежая половина истории (лечение 400 prompt is too long).

    Возвращает None, если обрезать нечего — вызывающая сторона НЕ должна повторять
    запрос: он соберётся идентичным и гарантированно получит тот же 400.

    Первым обязан идти user, иначе API вернёт уже другой 400 про чередование ролей.
    Если в свежей половине user-реплики не осталось (хвост из одних assistant) —
    откатываемся к ПОСЛЕДНЕМУ user-сообщению, а не к последнему вообще.
    """
    trimmed = messages[len(messages) // 2:]
    while trimmed and trimmed[0].get("role") != "user":
        trimmed = trimmed[1:]
    if not trimmed:
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].get("role") == "user":
                trimmed = messages[i:]
                break
    if not trimmed or len(trimmed) >= len(messages):
        return None
    return trimmed


def log_api_error(exc: BaseException, *, context_label: str) -> None:
    """Полный traceback в лог. Для 401/403 — явное указание на ключ ПОСТАВЩИКА, чтобы не искать."""
    status = getattr(exc, "status_code", None)
    where = f"[{context_label}]" + (f" HTTP {status}" if status else "")
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        key = "CLAUDE_API_KEY" if is_claude_api_error(exc) else "GEMINI_API_KEY"
        logger.error(
            f"{where} ПРОВЕРЬ {key} (ключ невалиден, отозван или нет прав): {exc}",
            exc_info=True,
        )
    elif is_insufficient_balance(exc):
        what = "ПРЕДОПЛАТУ Google AI Studio (" + GOOGLE_TOPUP_URL + ")" if is_google_native_error(exc) else "БАЛАНС Claude Console (" + CLAUDE_TOPUP_URL + ")"
        logger.error(f"{where} ПОПОЛНИ {what} — запросы не проходят: {exc}", exc_info=True)
    else:
        logger.error(f"{where} {type(exc).__name__}: {exc}", exc_info=True)


async def reply_api_error(
    send,
    exc: BaseException,
    *,
    context_label: str,
    default: str | None = None,
    clear_hint: str = CLEAR_HINT_DEFAULT,
) -> None:
    """Залогировать ошибку и отправить пользователю человеческое сообщение.

    send — корутина одного аргумента (update.message.reply_text,
    functools.partial(send_whatsapp_message, phone) и т.п.).
    default — что сказать, если исключение вообще не от Anthropic API
    (например «Не смогла прочитать файл»).
    """
    log_api_error(exc, context_label=context_label)
    if is_insufficient_balance(exc):
        await _alert_admin_balance(exc)
    try:
        await send(user_message(exc, default, clear_hint))
    except Exception as send_exc:
        logger.error(f"[{context_label}] не смогла отправить сообщение об ошибке: {send_exc}")


async def _sleep_with_keepalive(delay: float, keepalive, label: str) -> None:
    """Пауза между попытками, в течение которой работает keepalive.

    keepalive — корутина, принимающая asyncio.Event и тикающая, пока он не выставлен
    (в боте — обновление «печатает…» каждые 4с). Индикатор Telegram живёт ~5 секунд,
    а пауза бывает 15 — поэтому его надо держать ВО ВРЕМЯ сна, а не дёргать после.
    """
    if keepalive is None:
        await asyncio.sleep(delay)
        return
    stop_event = asyncio.Event()
    task = asyncio.create_task(keepalive(stop_event))
    try:
        await asyncio.sleep(delay)
    finally:
        stop_event.set()
        try:
            await task
        except Exception as keepalive_exc:
            logger.debug(f"[{label}] keepalive failed: {keepalive_exc}")


async def call_with_retry(fn, *, label: str, keepalive=None, delays: tuple = RETRY_DELAYS):
    """Выполнить синхронный вызов API в отдельном потоке, переживая транзиентные ошибки.

    fn — функция без аргументов (обычно functools.partial(client.messages.create, ...)).
    Ретраи наши, а не SDK-шные: SDK умеет max_retries с бэкоффом (проверено в 0.43.0 и
    заново в 1.7.0: ретраит 408/409/429/5xx, задержка 0.5→8с), но это блокирующий sleep
    внутри потока,
    между попытками некому обновить «печатает…» и задержки перемножились бы с нашими.
    Поэтому здесь fn обязан быть построен на клиенте с max_retries=0.

    keepalive — необязательная корутина, принимающая asyncio.Event; работает всю паузу
    между попытками (см. _sleep_with_keepalive).
    """
    attempts = len(delays) + 1
    for attempt in range(1, attempts + 1):
        try:
            return await asyncio.to_thread(fn)
        except Exception as exc:
            if attempt == attempts or not is_retryable(exc):
                raise
            delay = delays[attempt - 1]
            logger.warning(
                f"[{label}] {type(exc).__name__}: повтор через {delay}с "
                f"(попытка {attempt}/{attempts})"
            )
            await _sleep_with_keepalive(delay, keepalive, label)
