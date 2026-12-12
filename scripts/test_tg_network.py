"""Сбои связи с Telegram (ТЗ docs/claude/tz-tg-network.md): повтор только при НЕОТПРАВЛЕННОМ запросе, токен не в логе,
второстепенное (индикатор, пассивное медиа) не обрывает главное. Без сети: httpx.MockTransport."""
import asyncio
import logging
import os
import sys
from pathlib import Path

import httpx
import pytest
from telegram.error import NetworkError, TimedOut
from telegram.request._requestdata import RequestData

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

TOKEN = "123456:SECRET-TOKEN"
URL = f"https://api.telegram.org/bot{TOKEN}/sendMessage"


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def make(effects):
    """Запрос с MockTransport: effects — список (исключение | (status, json)) по порядку вызовов."""
    calls = []

    def handler(request):
        calls.append(request)
        e = effects[min(len(calls) - 1, len(effects) - 1)]
        if isinstance(e, Exception):
            raise e
        return httpx.Response(e[0], json=e[1])

    req = bot.RetryingHTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(handler)})
    return req, calls


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    sleeps = []

    async def fake_sleep(d):
        sleeps.append(d)
    monkeypatch.setattr(bot.asyncio, "sleep", fake_sleep)
    return sleeps


OK = (200, {"ok": True, "result": {"message_id": 1}})


def post(req, data=None):
    return run(req.post(URL, request_data=data))


def test_connect_error_twice_then_ok(no_sleep, caplog):
    req, calls = make([httpx.ConnectError("boom"), httpx.ConnectError("boom"), OK])
    with caplog.at_level(logging.WARNING):
        assert post(req) == {"message_id": 1}
    assert len(calls) == 3 and no_sleep == [0.5, 1.5]
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "sendMessage" in text and TOKEN not in text and "SECRET" not in text and text.count("повтор") == 2


def test_connect_error_thrice_raises_network_error():
    req, calls = make([httpx.ConnectError("boom")])
    with pytest.raises(NetworkError) as ei:
        post(req)
    assert len(calls) == 3 and not isinstance(ei.value, TimedOut)


def test_connect_timeout_is_retried():
    req, calls = make([httpx.ConnectTimeout("t"), OK])
    assert post(req) == {"message_id": 1} and len(calls) == 2


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("r"), httpx.WriteTimeout("w"), httpx.RemoteProtocolError("p"),
                                 httpx.ReadError("e"), httpx.PoolTimeout("pool")])
def test_after_send_errors_not_retried(exc):
    req, calls = make([exc])
    with pytest.raises(NetworkError):
        post(req)
    assert len(calls) == 1


def test_http_error_status_not_retried():
    req, calls = make([(502, {"ok": False, "description": "Bad Gateway"})])
    with pytest.raises(NetworkError):
        post(req)
    assert len(calls) == 1


def test_multipart_bytes_retried_stream_not():
    from telegram import InputFile
    from telegram.request._requestparameter import RequestParameter
    data = RequestData([RequestParameter.from_input("photo", InputFile(b"abc", filename="a.png"))])
    assert bot._multipart_resendable(data) is True
    req, calls = make([httpx.ConnectError("x"), OK])
    assert post(req, data) == {"message_id": 1} and len(calls) == 2

    class Stream:
        multipart_data = {"photo": ("a.png", object(), "image/png")}
    assert bot._multipart_resendable(Stream()) is False


def test_main_uses_retrying_request_for_regular_requests_only():
    import inspect
    src = inspect.getsource(bot.main)
    assert ".request(RetryingHTTPXRequest())" in src and "get_updates_request" not in src


def test_typing_swallows_errors():
    class B:
        async def send_chat_action(self, **k):
            raise NetworkError("httpx.ConnectError")
    run(bot._typing(B(), 1))      # не бросает


def test_passive_photo_download_fails_row_still_written(monkeypatch):
    async def boom(context, photo):
        raise NetworkError("httpx.ConnectError: x")
    monkeypatch.setattr(bot, "_recognize_photo_for_context", boom)
    assert run(bot._passive_photo_row(None, object(), "подпись")) == "[Фото] подпись"
    assert run(bot._passive_photo_row(None, object(), "")) == "[Фото]"

    async def ok(context, photo):
        return "кот"
    monkeypatch.setattr(bot, "_recognize_photo_for_context", ok)
    assert run(bot._passive_photo_row(None, object(), "x")) == "[Фото: кот] x"


def test_passive_media_default_for_video_note():
    async def boom():
        raise TimedOut()
    assert run(bot._passive_media("кружок", boom(), default=(None, None))) == (None, None)
    assert bot._video_note_row_text(None, None) == "[Кружок]"


def _on_error_records(err, caplog):
    class Ctx:
        error = err
    with caplog.at_level(logging.WARNING):
        run(bot.on_error(None, Ctx()))
    return [r for r in caplog.records if r.name == bot.logger.name]


@pytest.mark.parametrize("err", [NetworkError("Bad Gateway"), TimedOut(), NetworkError("httpx.ConnectError: x")])
def test_on_error_network_is_one_line_warning(caplog, err):
    recs = _on_error_records(err, caplog)
    assert len(recs) == 1 and recs[0].levelno == logging.WARNING and recs[0].exc_info is None
    assert "Сбой связи с Telegram" in recs[0].getMessage() and "без чата" in recs[0].getMessage()


@pytest.mark.parametrize("text", ["Can't parse entities", "Message is too long", "Message to be replied not found"])
def test_on_error_bad_request_stays_error_with_traceback(caplog, text):
    # BadRequest — подкласс NetworkError в PTB 22.8, но это ошибка нашего запроса, а не связи
    assert issubclass(bot.BadRequest, NetworkError)
    recs = _on_error_records(bot.BadRequest(text), caplog)
    assert len(recs) == 1 and recs[0].levelno == logging.ERROR and recs[0].exc_info is not None
    assert "Сбой связи" not in recs[0].getMessage()


def test_on_error_bad_request_no_rights_still_warning(caplog):
    recs = _on_error_records(bot.BadRequest("Not enough rights to send text messages"), caplog)
    assert len(recs) == 1 and recs[0].levelno == logging.WARNING and "не дал отправить" in recs[0].getMessage()
