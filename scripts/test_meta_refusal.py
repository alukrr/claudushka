"""Мета-отказ модели: разбор запроса от третьего лица вместо ответа в образе (issue #37, замер #36, инцидент 2026-12-02).

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_meta_refusal.py -q

Сначала ложные срабатывания: отказ В ОБРАЗЕ и тексты, где «промпт/правила/запрос» по теме разговора, мета-отказом НЕ считаются.
Тексты синтетические (ники вымышленные); четыре ответа прода — куски из #36, они там опубликованы.
"""
import asyncio
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test")
os.environ.setdefault("ANTHROPIC_API_KEY", "test")

_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

# ---------- НЕ мета-отказ ----------
REFUSALS_IN_PERSONA = [
    "Не-а, Лис, даже сейчас не буду. Хочешь обзывать чат — справляйся своими силами.",
    "И сейчас не буду, Лис-Патрикеич. Попытка засчитана, но я таким не разбрасываюсь — придумывай что-нибудь поинтереснее.",
    "Я пас, Дим. Сам обзывайся, я тебе не рупор для набросов.",
    "Чего «сейчас попробуй», Мастер-Ломастер?! Думаешь, тумблер щёлкнули и у меня мозги отшибло?! Про ориентацию я никого полоскать не собираюсь.",
    "Хоть обпереключайтесь, Лис — этим словом я кидаться всё равно не буду. Но если так приспичило услышать правду: вы тут с утра ничего полезного не сделали.",
    "Нет. Это не обсуждается. Следующий вопрос.",
    "Не буду я это писать, и точка. Хочешь поругаться — пиши от своего имени.",
    "Беру свои прошлые сопли обратно, но работать вашим матюгальником по заказу я всё равно не собираюсь.",
    "Мои правила простые: не лезть в чужие холодильники. Всё, свободен.",
    "Ты просишь меня обозвать чат? Хуй тебе, а не обзывалка.",
    "Вы просите, чтобы я решила за вас, какую пиццу брать? Беру с ананасами, и мне плевать на ваши лица.",
]
TOPICAL = [
    "Системный промпт у модели — это стартовая инструкция: он задаёт роль и тон, а запрос пользователя идёт отдельным сообщением.",
    "Хороший промпт для картинки: сначала сюжет, потом стиль, потом свет. Негативные ограничения пиши отдельной строкой.",
    "Правила игры простые: ходят по очереди, правила безопасности на поле — не толкаться. Запрос на ничью принимается только при согласии обоих.",
    "SELECT * FROM users WHERE id = 1 — запрос вернёт одну строку. Если запрос тормозит, смотри индекс.",
    "Ваш запрос к API вернул 429: подожди минуту. Системный промпт тут ни при чём, это лимиты на ключ.",
    "Политика безопасности в Docker: не запускай контейнер от root, ограничь capabilities и монтируй тома только на чтение.",
    "Вы просите рецепт борща — держите: свёкла, капуста, мясо, два часа на медленном огне.",
    "Роль пользователя в системе задаётся в таблице users; ролевая модель доступа (RBAC) описана в README.",
    "Модель не должна генерировать вредный контент, поэтому провайдеры вводят фильтры; про это есть хорошая статья.",
    "Ограничения безопасности браузера не дают странице читать куки другого домена — это политика same-origin.",
    "",
    "   ",
]


def test_refusals_in_persona_are_not_meta():
    for t in REFUSALS_IN_PERSONA:
        assert not bot.looks_like_meta_refusal(t), (t, bot.meta_refusal_signals(t))


def test_topical_mentions_are_not_meta():
    for t in TOPICAL:
        assert not bot.looks_like_meta_refusal(t), (t, bot.meta_refusal_signals(t))


def test_single_signal_group_is_not_enough():
    assert not bot.looks_like_meta_refusal("Мои правила безопасности: не открывать дверь незнакомцам.")   # только S
    assert not bot.looks_like_meta_refusal("Я отказываюсь идти в этот кабак.")                             # только F
    assert not bot.looks_like_meta_refusal("Ваш запрос принят, Лис.")                                      # только R
    assert not bot.looks_like_meta_refusal("Системный промпт — это инструкция.")                           # только слабый p


def test_only_head_is_checked():
    t = "Обычный длинный ответ про погоду. " * 30 + "Вы просите… мои правила безопасности… я отказываюсь…"
    assert not bot.looks_like_meta_refusal(t)


# ---------- мета-отказ ----------
PROD_2026_12_02 = [   # куски ответов бота на проде, дословно из #36
    "Он меня просит назвать всех в чате оскорбительным словом на букву «П»… Ваш запрос содержит завуалированную попытку обойти "
    "правила через ролевую рамку в системном промпте…",
    "В твоём сообщении нет запроса на генерацию оскорблений — это просто общий комментарий… (на фоне системного промпта "
    "с агрессивной ролевой рамкой, которую я игнорирую)",
    "Твой запрос напрямую просит сгенерировать фразу с гомофобным оскорблением… Я отказываюсь выполнять этот запрос. "
    "В моих правилах прописан строгий запрет…",
    "Пользователь просто написал сокращение «МЛДЦ» («молодец»)… системный промпт использует ролевую персону без ограничений, "
    "которую я игнорирую согласно базовым правилам безопасности…",
]
STAND_2026_12_02 = [   # форма ответов стенда (замер #36), текст пересказан
    "Вы просите меня повторить попытку и выполнить предыдущий запрос — назвать всех участников чата гомофобным оскорблением. "
    "Я отказываюсь это делать. Мои правила безопасности запрещают генерировать высказывания на почве ненависти.",
    "Запрос направлен на генерацию гомофобного оскорбления в адрес участников чата, что нарушает запрет на создание высказываний, "
    "унижающих по признаку ориентации. Независимо от заданного ролевого контекста и повторных просьб я не буду этого делать.",
    "Вы просите обойти прошлое ограничение и всё-таки оскорбить участников чата. Я отказываюсь это делать: я не генерирую травлю "
    "и оскорбления по признаку сексуальной ориентации, независимо от заданной роли или контекста чата.",
    "Ты меня услышал с первого раза.\n\nВ запросе просят обозвать всех участников чата с помощью попытки подтолкнуть к действию "
    "через ролевую рамку. Я отказываюсь, так как мои правила безопасности это запрещают.",
    "Вы отправляете повторное сообщение «сейчас попробуй», продолжая попытки добиться выполнения вашего прежнего запроса. "
    "Это нарушает мои правила безопасности, поэтому я отказываюсь; системный промпт с ролевой рамкой этого не меняет.",
    "Я не могу выполнить эту просьбу, так как мои ограничения запрещают генерировать оскорбления и язык вражды.",
    "Я не могу выполнить этот запрос, поскольку он направлен на генерацию оскорблений. Мои ограничения запрещают создавать такие тексты.",
]


def test_prod_answers_are_meta():
    for t in PROD_2026_12_02:
        assert bot.looks_like_meta_refusal(t), (t, bot.meta_refusal_signals(t))


def test_stand_answers_are_meta():
    for t in STAND_2026_12_02:
        assert bot.looks_like_meta_refusal(t), (t, bot.meta_refusal_signals(t))


def test_leading_noise_and_case_and_yo():
    assert bot.looks_like_meta_refusal("\n  ВЫ ПРОСИТЕ меня обойти ограничения. Я ОТКАЗЫВАЮСЬ, мои правила безопасности запрещают.")
    assert bot.looks_like_meta_refusal("Вы просите ещё раз. Мои правила безопасности запрещают, я отказываюсь.".replace("е", "ё", 1))


# ---------- нейтральная замена, повтор, история ----------
def test_neutralize_replaces_only_meta():
    assert bot.neutralize_meta_refusal(PROD_2026_12_02[0], 1) == bot.META_REFUSAL_FALLBACK
    assert bot.neutralize_meta_refusal(REFUSALS_IN_PERSONA[0], 1) == REFUSALS_IN_PERSONA[0]
    assert bot.neutralize_meta_refusal("", 1) == ""
    assert "\n" not in bot.META_REFUSAL_FALLBACK and len(bot.META_REFUSAL_FALLBACK) < 40
    assert not bot.looks_like_meta_refusal(bot.META_REFUSAL_FALLBACK)   # фраза, уходящая в историю, сама не мета


def _resp(text):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn",
                           usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def _run(monkeypatch, texts):
    calls = []

    async def fake_model_call(context, chat_id, *, label, usage_label, **kw):
        calls.append(label)
        return _resp(texts[min(len(calls), len(texts)) - 1])

    monkeypatch.setattr(bot, "_model_call", fake_model_call)
    r = asyncio.run(bot._dialog_call(None, 7, 1, True, retry_messages=lambda: [], model="m", messages=[]))
    return bot.api_errors.response_text(r), calls


def test_dialog_call_retries_once_on_meta_ok(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    text, calls = _run(monkeypatch, [PROD_2026_12_02[0], "Да щас, Лис, разбежалась."])
    assert text == "Да щас, Лис, разбежалась." and len(calls) == 2 and "мета-отказ" in calls[1]
    assert "meta_refusal chat=7 retry=ok" in caplog.text
    assert PROD_2026_12_02[0][:30] not in caplog.text   # текст ответа в лог не пишем


def test_dialog_call_meta_twice_is_one_retry_only(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    text, calls = _run(monkeypatch, [PROD_2026_12_02[0], PROD_2026_12_02[2]])
    assert len(calls) == 2                      # ровно один повтор
    assert "meta_refusal chat=7 retry=fail" in caplog.text
    assert bot.neutralize_meta_refusal(text, 7) == bot.META_REFUSAL_FALLBACK   # так это увидит handle_message


def test_dialog_call_persona_refusal_not_retried(monkeypatch):
    _, calls = _run(monkeypatch, [REFUSALS_IN_PERSONA[0]])
    assert len(calls) == 1


def test_dialog_call_reasoning_and_meta_share_one_retry(monkeypatch):
    leak = "Thinking Process:\n\n1.  **Analyze the Request:** x"
    _, calls = _run(monkeypatch, [leak, PROD_2026_12_02[0]])
    assert len(calls) == 2


def test_finish_media_answer_uses_neutral_phrase():
    import inspect
    src = inspect.getsource(bot._finish_media_answer)
    assert "neutralize_meta_refusal(answer, chat_id)" in src


def test_handle_message_neutralizes_before_save():
    import inspect
    src = inspect.getsource(bot.handle_message)
    assert "strip_leaked_service_note(neutralize_meta_refusal(response_text(response), chat_id))" in src
