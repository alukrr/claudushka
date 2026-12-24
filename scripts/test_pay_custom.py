"""Своё количество звёзд в /pay и кнопка «⭐ Пополнить» под отказами (v3.14.0). Без сети.

    TELEGRAM_BOT_TOKEN=x ANTHROPIC_API_KEY=x python -m pytest scripts/test_pay_custom.py -q
"""
import asyncio
from types import SimpleNamespace

import pytest

from test_stars_topup import ADMIN, G1, USER, env, make_update  # noqa: F401  (env — фикстура)
from test_pay_links import Msg, MsgBot, clean  # noqa: F401  (clean — фикстура)
import bot


class AskBot(MsgBot):
    id = 4242

    def __init__(self):
        super().__init__()
        self.sent = []

    async def send_message(self, **kw):
        self.sent.append(kw)
        return SimpleNamespace(message_id=500 + len(self.sent))


def run_cmd(chat_id, args, tg_bot):
    upd, _ = make_update(USER, chat_id)
    msg = Msg()
    upd.effective_message = upd.message = msg
    asyncio.run(bot.cmd_pay(upd, SimpleNamespace(args=args, bot=tg_bot)))
    return msg.sent


def rows(sent):
    return sent[0][1]["reply_markup"].inline_keyboard


@pytest.mark.parametrize("args", [["300"], ["300⭐"], ["⭐", "300"], ["300", "звёзд"], ["300", "stars"]])
def test_pay_with_amount_makes_one_link(env, args):
    b = MsgBot()
    kb = rows(run_cmd(USER, args, b))
    assert [k["payload"] for k in b.links] == [f"topup:{USER}:300"]
    assert kb[0][0].url and "300 ⭐" in kb[0][0].text and "$3.00" in kb[0][0].text
    assert kb[1][0].callback_data == "pay:custom"


@pytest.mark.parametrize("args", [["0"], ["49"], ["10001"], ["10", "000", "000"], ["999999999"]])
def test_pay_amount_out_of_range(env, args):
    b = MsgBot()
    sent = run_cmd(USER, args, b)
    assert sent[0][0] == bot.PAY_RANGE_MSG and b.links == []


@pytest.mark.parametrize("args", [["-100123", "5"], ["abc"], ["5$"]])
def test_pay_not_a_number_opens_menu(env, args):
    """/topup не-админа передаёт сюда свои аргументы — обычное меню пакетов."""
    b = MsgBot()
    assert len(rows(run_cmd(USER, args, b))) == 5        # 3 пакета + своё + приложение


def press_custom(chat_id, tg_bot, user_id=USER):
    async def answer(*a, **kw):
        pass
    q = SimpleNamespace(message=SimpleNamespace(chat=SimpleNamespace(id=chat_id)),
                        from_user=SimpleNamespace(id=user_id, first_name="Вася <3"), answer=answer)
    asyncio.run(bot.on_pay_custom_button(SimpleNamespace(callback_query=q), SimpleNamespace(bot=tg_bot)))


def test_custom_button_asks_with_force_reply(env):
    bot._pay_ask.clear()
    b = AskBot()
    press_custom(G1, b)
    ask = b.sent[0]
    assert ask["text"].startswith(bot.PAY_ASK_PREFIX) and "tg://user?id=" in ask["text"] and "&lt;3" in ask["text"]
    assert ask["reply_markup"].selective and ask["parse_mode"] == "HTML"
    press_custom(G1, b)                                   # повторное нажатие: прежний вопрос этого человека убран
    assert b.deleted == [(G1, 501)]
    press_custom(USER, b)
    assert "tg://" not in b.sent[-1]["text"]              # в личке без упоминания


def answer_msg(text, asked_text, sender_id=4242, tg_bot=None):
    asked = SimpleNamespace(text=asked_text, from_user=SimpleNamespace(id=sender_id))
    return SimpleNamespace(text=text, reply_to_message=asked, get_bot=lambda: tg_bot or AskBot())


def test_reply_filter():
    ask = f"{bot.PAY_ASK_PREFIX}: ответьте…"
    f = bot.PAY_AMOUNT_REPLY.filter
    assert f(answer_msg("300", ask)) and f(answer_msg(" 300 ⭐️ ", ask)) and f(answer_msg("0", ask))
    assert not f(answer_msg("а сколько это в долларах?", ask))          # не число — обычный разговор
    assert not f(answer_msg("300", "Сколько будет 100+200?"))           # не наш вопрос
    assert not f(answer_msg("300", ask, sender_id=1))                   # вопрос не от бота (скопированный текст)
    assert not f(SimpleNamespace(text="300", reply_to_message=None))


@pytest.mark.parametrize("text,links", [("250", 1), ("0", 0)])
def test_reply_with_amount(env, text, links):
    b = MsgBot()
    upd, _ = make_update(USER, G1)
    msg = Msg()
    msg.text = text
    upd.effective_message = msg
    asyncio.run(bot.on_pay_amount_reply(upd, SimpleNamespace(bot=b)))
    assert len(b.links) == links
    if links:
        assert b.links[0]["payload"] == f"topup:{G1}:250"
    else:
        assert msg.sent[0][0] == bot.PAY_RANGE_MSG


def test_pay_button_is_the_settings_pay_callback():
    data = bot._pay_button_markup().inline_keyboard[0][0].callback_data
    assert bot.parse_settings_callback(data, G1) == ("pay",)


def test_free_tier_notice_has_pay_button_and_command(env, monkeypatch):
    sent = []

    class B:
        async def send_message(self, **kw):
            sent.append(kw)

    monkeypatch.undo()                                    # env подменяет _send_chat_notice — здесь нужна настоящая
    monkeypatch.setattr(bot, "_admin_bot", B())
    asyncio.run(bot._send_chat_notice(USER, bot.TIER_FREE_MSG, bot._pay_button_markup()))
    asyncio.run(bot._send_chat_notice(USER, "без кнопки"))
    assert "/pay" in bot.TIER_FREE_MSG and sent[0]["reply_markup"] and "reply_markup" not in sent[1]


def test_search_hint_points_to_pay_not_to_alexey():
    assert "/pay" in bot.FREE_SEARCH_HINT and "Алексею пополнить" not in bot.FREE_SEARCH_HINT
    assert "/pay" in bot._core_rules()


def test_minimum_and_packs(env, monkeypatch):
    """Ниже минимума — только пакеты: 1 ⭐ не должен включать платный режим (перерасход списывается за счёт владельца)."""
    assert bot._parse_stars_min("") == 50 and bot._parse_stars_min("1") == 1 and bot._parse_stars_min("0") == 50
    assert bot._parse_stars_amount("1 000") == 1000
    assert bot.check_star_payment(f"topup:{USER}:1", USER, "XTR", 1)[0]
    assert bot.check_star_payment(f"topup:{USER}:50", USER, "XTR", 50)[0] is None
    monkeypatch.setattr(bot, "STARS_PACKS", (1, 5, 10))
    assert bot.check_star_payment(f"topup:{USER}:1", USER, "XTR", 1)[0] is None


def test_topup_by_non_admin_keeps_dollars_out_of_stars(env):
    b = MsgBot()
    upd, _ = make_update(USER, USER)
    msg = Msg()
    upd.effective_message = upd.message = msg
    asyncio.run(bot.cmd_topup(upd, SimpleNamespace(args=["500"], bot=b)))
    assert [k["prices"][0].amount for k in b.links] == [100, 200, 500]


def test_custom_question_stays_in_forum_topic(env):
    bot._pay_ask.clear()
    b = AskBot()

    async def answer(*a, **kw):
        pass
    message = SimpleNamespace(chat=SimpleNamespace(id=G1), is_topic_message=True, message_thread_id=77)
    q = SimpleNamespace(message=message, from_user=SimpleNamespace(id=USER, first_name="В"), answer=answer)
    asyncio.run(bot.on_pay_custom_button(SimpleNamespace(callback_query=q), SimpleNamespace(bot=b)))
    assert b.sent[0]["message_thread_id"] == 77
