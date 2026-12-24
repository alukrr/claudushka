"""Поиск после перехода служебки на Haiku 5.5 (ТЗ docs/claude/tz-search-decision.md, инцидент 2026-12-12): разбор решения «искать?»,
промпт, лог пустого поиска Claude, пометка «(по поиску: …)» в истории. Без сети."""
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "x")
os.environ.setdefault("ANTHROPIC_API_KEY", "x")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
_orig_mkdir = Path.mkdir
Path.mkdir = lambda self, *a, **k: None if str(self).replace("\\", "/") == "/app/data" else _orig_mkdir(self, *a, **k)
import api_errors  # noqa: E402
import bot  # noqa: E402
Path.mkdir = _orig_mkdir

parse = api_errors.parse_search_decision


# --- 1. разбор решения -------------------------------------------------------------------------------------------

# Три полных ответа Haiku 5.5 «Поиск нужен…» дословно из лога прода 2026-12-12 (между пояснением и запросом — пустая строка)
LIVE_FULL = [
    ("Поиск нужен. Пользователь утверждает, что Гран-при Бахрейна проходит в Малайзии 2–4 октября 2026 года, а такие сведения "
     "о расписании Формулы-1 лучше проверить.\n\nЗапрос: Formula 1 Bahrain Grand Prix 2026 Malaysia",
     "Formula 1 Bahrain Grand Prix 2026 Malaysia"),
    ("Поиск нужен. Пользователь утверждает недавнее событие: перенос этапа Гран-при Бахрейна на Сепанг из-за событий на Ближнем "
     "Востоке, и сегодня 2026-12-12.\n\nПоисковый запрос: Bahrain Grand Prix moved Sepang 2026",
     "Bahrain Grand Prix moved Sepang 2026"),
    ("Поиск нужен. В сообщении говорится о недавнем теракте в Израиле («попытка нападения», «Терры»), а речь идёт о событии, "
     "которое может быть свежим, и я о нём не знаю.\n\nНУЖЕН_ПОИСК: теракт Израиль 2026 нападение",
     "теракт Израиль 2026 нападение"),
]


@pytest.mark.parametrize("raw, expected", LIVE_FULL)
def test_live_full_answers_verbatim(raw, expected):
    assert parse(raw) == expected


@pytest.mark.parametrize("raw, expected", [
    ("Поиск нужен.\nНУЖЕН_ПОИСК: курс евро сегодня", "курс евро сегодня"),
    ("нужен_поиск — weather Berlin", "weather Berlin"),
    # живые ответы Haiku 5.5 с прода (дословно из лога 2026-12-12)
    ("Поиск нужен: пользователь просит показать самые громкие новости за неделю, а текущая дата 2026-12-12.\n\n"
     "news headlines week December 5-11 2026", "news headlines week December 5-11 2026"),
    ("Поисковый запрос: новости за последние 5 дней 2026 декабря", "новости за последние 5 дней 2026 декабря"),
    ("Ищу: ополчение Грузия 2008 вторжение России", "ополчение Грузия 2008 вторжение России"),
    # варианты по ТЗ
    ("Запрос — курс евро сегодня", "курс евро сегодня"),
    ("Search query: Bahrain Grand Prix 2026 date", "Bahrain Grand Prix 2026 date"),
    ("query: Trump war 2026", "Trump war 2026"),
    ("Поиск нужен.\nПользователь утверждает, что Гран-при Бахрейна проходит в Малайзии 2–4 октября, это надо проверить.\n\n"
     "Поисковый запрос: Формула 1 Гран-при Бахрейна 2026 дата", "Формула 1 Гран-при Бахрейна 2026 дата"),
    ("Search needed: the user asks about the weather.\nweather Berlin today", "weather Berlin today"),
    ("Нужен поиск\n«курс доллара сегодня»", "курс доллара сегодня"),
    # прежние кейсы: голый запрос, кавычки
    ("курс евро сегодня", "курс евро сегодня"),
    ("'Trump war Persian Gulf 2026'", "Trump war Persian Gulf 2026"),
    ("\"бензин цена Германия 2026\"", "бензин цена Германия 2026"),
    ("Nobel prize 2026", "Nobel prize 2026"),            # не «NO»
    ("NOAA hurricane forecast 2026", "NOAA hurricane forecast 2026"),
])
def test_valid_decisions(raw, expected):
    assert parse(raw) == expected


@pytest.mark.parametrize("raw", [
    "NO", "no", "No.", "NO\n\nЯ не могу рисовать.", "'NO'", "NO, поиск не нужен",
    "Поиск не нужен.", "Поиск не нужен: обычная болтовня.\nкурс евро", "Search not needed",
    "", "   \n  ",
])
def test_no_and_empty(raw):
    assert parse(raw) is None


@pytest.mark.parametrize("raw", [
    # болтовня вместо классификации (стенд 2026-09-19) — по-прежнему отсекается
    "Я понимаю, что вы делитесь своим опытом с нами.",
    "Я понимаю, что вы делитесь своим опытом.\n\nЕсли хотите, могу поискать.",
    "Это интересный вопрос, давайте разберёмся вместе с вами подробнее!",
    # объявление решения без запроса / с пояснением вместо запроса
    "Поиск нужен: пользователь спрашивает про новости.",
    "Поиск нужен.\nПользователь просит найти свежие новости за прошлую неделю по теме.",
    "Поиск нужен\n",
    # префикс без запроса
    "Поисковый запрос:",
    "Нужен поиск: курс евро сегодня",     # одна строка с объявлением решения — пояснение без запроса (как «Поиск нужен: …»)
    # слишком длинная строка
    "x " * 60,
    # несколько строк без объявления решения — болтовня
    "курс евро\nа ещё могу рассказать про доллар",
])
def test_invalid_decisions(raw):
    assert parse(raw) is None


def test_invalid_logs_warning_with_raw_head(caplog):
    with caplog.at_level(logging.WARNING):
        parse("Поиск нужен: просто пояснение.")
    assert any("невалидный ответ" in r.getMessage() and "Поиск нужен" in r.getMessage() for r in caplog.records)


def test_no_after_need_marker_does_not_warn(caplog):
    with caplog.at_level(logging.WARNING):
        parse("NO\n\nЯ не могу рисовать")
    assert not caplog.records



# Ответы Haiku 5.5 дословно из лога прода, чат «Москвичи», 14–16.12 (инцидент 2026-12-16). До фикса первые четыре
# выбрасывались или проходили с мусором («**Запрос:**», «WEB_SEARCH:»).
LIVE_1216 = [
    ("Московское метро за последние 5 лет: поиск нужен, так как речь о недавних данных.\n\nметро Москва новые станции 2026",
     "метро Москва новые станции 2026"),
    ("Поиск нужен: пользователь просит проверить, насколько критична ситуация, и явно велит искать. Запрос — про ошибку "
     "синхронизации реестра воинского учёта с СФР и ФНС.\n\n**Запрос:** реестр воинского учёта ошибка синхронизация СФР ФНС 2026",
     "реестр воинского учёта ошибка синхронизация СФР ФНС 2026"),
    ("WEB_SEARCH: российские города метро экономическая целесообразность расчеты 2026",
     "российские города метро экономическая целесообразность расчеты 2026"),
    ("Поиск нужен: вопрос о текущем формировании региональных бюджетов и цифрах за 2026 год, которые пользователь и бот обсуждают."
     "\n\nбюджеты регионов РФ 2026 перераспределение Капитолий", "бюджеты регионов РФ 2026 перераспределение Капитолий"),
    ("Поиск нужен: распределение налогов между Москвой и федеральным бюджетом меняется от года к году, а пользователь спрашивает "
     "о текущей ситуации.\n\nЗапрос: Москва налоги федеральный бюджет отчисления 2026",
     "Москва налоги федеральный бюджет отчисления 2026"),
    ("Поиск нужен: сериалы и фильмы про румынское золото 1916 года, рейтинг выше 7/10.\n\nЛучше ответить не одним словом, а "
     "понятнее: поиск нужен, потому что вопрос про конкретные фильмы и их рейтинги, которые лучше проверить по актуальным данным."
     "\n\nПоисковый запрос: румынское золото 1916 фильм сериал рейтинг", "румынское золото 1916 фильм сериал рейтинг"),
    ("бюджеты регионов 2026", "бюджеты регионов 2026"),
    ("нойз экстремист список 2026", "нойз экстремист список 2026"),
]


@pytest.mark.parametrize("raw, expected", LIVE_1216)
def test_live_1216_answers_verbatim(raw, expected):
    assert parse(raw) == expected


# Формы из лога других чатов: форма дословно, содержимое придумано (тексты чужих чатов в репозиторий не берём).
@pytest.mark.parametrize("raw, expected", [
    ("Пользователь спрашивает про свежие оценки, нужен поиск.\n\n'пузырь ИИ оценки 2026'", "пузырь ИИ оценки 2026"),
    ("«Законопроект о рекламе» — свежая новость, поэтому нужен поиск по текущим данным.\n\nзаконопроект реклама Госдума 2026",
     "законопроект реклама Госдума 2026"),
    ("Поиск нужен. Запрос: курс биткоина 2026", "курс биткоина 2026"),
    ("Что это за закон? Пользователь спорит о фактах, поиск нужен для проверки.\n\nНужен веб-поиск: да.\n\n"
     "Поисковый запрос: закон о VPN Россия 2026", "закон о VPN Россия 2026"),
    ("Бумса поиск: запрос — \"цены на метро Москва 2026\"", "цены на метро Москва 2026"),
])
def test_reasoning_forms_from_log(raw, expected):
    assert parse(raw) == expected


@pytest.mark.parametrize("raw", [
    # дословно из лога «Москвичей»: верный NO не тем форматом — поиска нет и без варнинга
    "Поиск в интернете для этого запроса не нужен: пересказ поста не требует актуальных данных, вся информация уже есть в тексте.",
    "Дзержинский — это, судя по контексту, футболист или фамилия, и вопрос оценочный, скорее мнение, чем факт, требующий свежих "
    "данных. Но если речь о текущей форме или результатах, поиск может понадобиться. Здесь вопрос «хороший или плохой» — "
    "субъективный, поэтому ответ: NO.",
    # форма из лога другого чата, содержимое придумано
    "Это шутка про участника чата, поэтому поиск по этому вопросу здесь не нужен.",
    "Поиск не требуется.",
])
def test_reasoned_no_is_silent(raw, caplog):
    with caplog.at_level(logging.WARNING):
        assert parse(raw) is None
    assert not caplog.records


def test_markdown_bold_stripped_from_query():
    assert parse("**курс евро сегодня**") == "курс евро сегодня"


def test_english_query_ending_with_lowercase_no_kept():
    assert parse("say yes or no") == "say yes or no"


# --- 2. промпт should_search -------------------------------------------------------------------------------------

def test_prompt_forbids_explanations(monkeypatch):
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="NO")], stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    monkeypatch.setattr(bot, "sync_create", fake)
    bot.should_search("привет")
    sys_text = seen["system"]
    assert "Ответ — только JSON" in sys_text and "reason" in sys_text and "query" in sys_text
    assert "Примеры:" in sys_text and sys_text.index("Ответ — только JSON") < sys_text.index("Примеры:")


# --- 3. пустой поиск Claude --------------------------------------------------------------------------------------

def test_search_diag_has_only_types_and_counts():
    blocks = [{"type": "thinking", "thinking": "СЕКРЕТНЫЙ ЗАПРОС"}, {"type": "server_tool_use", "input": {"query": "СЕКРЕТНЫЙ ЗАПРОС"}},
              {"type": "server_tool_use"}, {"type": "web_search_tool_result"}]
    d = bot.claude_search_diag(blocks, "max_tokens")
    assert d == "stop_reason=max_tokens блоки: server_tool_use=2, thinking=1, web_search_tool_result=1"
    assert "СЕКРЕТНЫЙ" not in d
    assert bot.claude_search_diag([], None) == "stop_reason=None блоки: нет"


class _Block:
    def __init__(self, d):
        self.d = d

    def model_dump(self):
        return self.d


class _Client:
    def __init__(self, blocks, stop):
        self.calls = []
        self.messages = self
        self._r = SimpleNamespace(
            content=[_Block(b) for b in blocks], stop_reason=stop,
            usage=SimpleNamespace(input_tokens=100, output_tokens=50, cache_creation_input_tokens=0, cache_read_input_tokens=0,
                                  server_tool_use=SimpleNamespace(web_search_requests=2)))

    def create(self, **kw):
        self.calls.append(kw)
        return self._r


def test_empty_text_logs_stop_reason_and_block_types_and_has_headroom(monkeypatch, caplog):
    blocks = [{"type": "thinking", "thinking": "..."}, {"type": "web_search_tool_result", "content": []}]
    client = _Client(blocks, "max_tokens")
    monkeypatch.setattr(bot, "claude_search_client", client)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: None)
    with caplog.at_level(logging.WARNING):
        text, urls, errors = bot._claude_search_call("запрос ЗАПРОС-123")
    assert text == ""
    msgs = [r.getMessage() for r in caplog.records]
    assert any("текста нет" in m and "stop_reason=max_tokens" in m and "thinking=1" in m for m in msgs)
    assert not any("ЗАПРОС-123" in m for m in msgs)
    # запас на рассуждения Haiku 5.5: max_tokens больше видимого бюджета
    assert client.calls[0]["max_tokens"] == bot.SEARCH_HAIKU_MAX_TOKENS + bot._headroom(bot.SEARCH_HAIKU_MODEL)
    assert client.calls[0]["max_tokens"] > bot.SEARCH_HAIKU_MAX_TOKENS


def test_text_present_no_empty_log(monkeypatch, caplog):
    client = _Client([{"type": "text", "text": "Курс 1.09"}], "end_turn")
    monkeypatch.setattr(bot, "claude_search_client", client)
    monkeypatch.setattr(bot, "_record_usage", lambda *a, **k: None)
    with caplog.at_level(logging.WARNING):
        assert bot._claude_search_call("q")[0] == "Курс 1.09"
    assert not any("текста нет" in r.getMessage() for r in caplog.records)


# --- 4. пометка «(по поиску: …)» в истории -------------------------------------------------------------------------

def test_note_domains_limit_and_length():
    src = [("bfm.ru", "https://bfm.ru/a"), ("www.rg.ru", "https://www.rg.ru/b"), ("bfm.ru", "https://bfm.ru/c"),
           ("tass.ru", "https://tass.ru/d"), ("lenta.ru", "https://lenta.ru/e")]
    assert bot.search_history_note("результаты", src) == "(по поиску: bfm.ru, rg.ru, tass.ru)"
    long_src = [(f"очень-длинное-имя-сайта-{i}.example.com", f"https://x{i}.example.com") for i in range(3)]
    note = bot.search_history_note("результаты", long_src)
    assert len(note) <= bot.SEARCH_NOTE_MAX_CHARS and note.startswith("(по поиску")
    assert bot.search_history_note("результаты", ["https://www.dw.com/x"]) == "(по поиску: dw.com)"


def test_note_without_sources_and_without_search():
    assert bot.search_history_note("результаты Tavily", []) == "(по поиску)"
    assert bot.search_history_note("", [("a.ru", "https://a.ru")]) == ""


def test_with_search_note_only_for_nonempty():
    assert bot.with_search_note("Ответ", "(по поиску: a.ru)") == "Ответ\n(по поиску: a.ru)"
    assert bot.with_search_note("Ответ", "") == "Ответ"
    assert bot.with_search_note("", "(по поиску)") == ""


@pytest.mark.parametrize("text, expected", [
    ("Ответ про новости\n(по поиску: bfm.ru, rg.ru)", "Ответ про новости"),
    ("Ответ про новости (по поиску: bfm.ru)", "Ответ про новости"),
    ("Ответ\n\n(по поиску)\n", "Ответ"),
    ("(по поиску: dw.com)\nОтвет", "Ответ"),
])
def test_leaked_note_is_stripped(text, expected):
    out, leaked = bot.strip_leaked_service_note(text)
    assert (out, leaked) == (expected, True)


@pytest.mark.parametrize("text", [
    "Обычный ответ", "Я ищу (по поиску Google) и нахожу много", "Ответ (по поиску в интернете ничего нет) и дальше текст",
])
def test_ordinary_text_untouched(text):
    assert bot.strip_leaked_service_note(text) == (text, False)


def test_core_rules_mention_note():
    assert "(по поиску: …)" in bot._core_rules()


def test_history_save_sites_use_note():
    """handle_message: пометка добавляется к saved_text ДО записи, и обе ветки (группа, личка) пишут именно saved_text;
    в Telegram уходит assistant_text (без пометки)."""
    import inspect
    src = inspect.getsource(bot.handle_message)
    assert "saved_text = with_search_note(saved_text, search_history_note(search_results, search_sources))" in src
    assert src.index("with_search_note(saved_text") < src.index('db.save_message(user_id, "assistant", saved_text)')
    assert 'db.save_group_message(chat_id, context_bot_id, "Клодушка", saved_text, is_bot=True)' in src
    assert 'db.save_group_message(chat_id, context_bot_id, "Клодушка", assistant_text, is_bot=True)' not in src
    assert "chunks = [assistant_text[i:i + 4096]" in src


def test_prompt_asks_to_search_disputed_facts(monkeypatch):
    """Инцидент 2026-12-16 («Москвичи»): спор о цифрах и законах должен идти в поиск, NO — только когда проверять нечего."""
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="NO")], stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    monkeypatch.setattr(bot, "sync_create", fake)
    bot.should_search("а давай посчитаем")
    sys_text = seen["system"]
    assert "проверяемый факт" in sys_text and "«давай посчитаем»" in sys_text
    assert "NO — только когда проверять нечего" in sys_text
    assert len(sys_text) < 3000   # служебный вызов на каждое адресованное сообщение — промпт держим коротким


# --- structured output (v3.14.1) ---------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ('{"reason": "факт", "search": true, "query": "курс евро сегодня"}', "курс евро сегодня"),
    ('```json\n{"reason": "факт", "search": true, "query": "«курс евро»"}\n```', "курс евро"),
    ('{"reason": "поиск не нужен, это шутка", "search": false, "query": ""}', None),
    ('{"reason": "поиск нужен", "search": false, "query": "x"}', None),
    ('{"reason": "r", "search": true, "query": ""}', None),
    ('{"reason": "r", "search": true, "query": "NO"}', None),
    ('{"reason": "r"}', None),
    ('{broken', None),
])
def test_json_decision(raw, expected):
    assert parse(raw) == expected


def test_json_decision_long_query_is_cut_by_word():
    got = parse('{"search": true, "query": "' + "слово " * 60 + '"}')
    assert got and len(got) <= api_errors.SEARCH_DECISION_MAX_QUERY_CHARS and got.endswith("слово")


def test_should_search_asks_for_json_schema(monkeypatch):
    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"reason": "r", "search": true, "query": "q w"}')])
    monkeypatch.setattr(bot, "sync_create", fake)
    assert bot.should_search("что там") == "q w"
    assert seen["output_config"]["effort"] == "low"
    assert seen["output_config"]["format"] == {"type": "json_schema", "schema": bot.SEARCH_DECISION_SCHEMA}
    assert seen["thinking"] == {"type": "disabled"}
    google = bot.kwargs_for_model(seen, bot.MODELS["lite"]["id"])   # звено фолбэка: схемы нет, держимся на промпте
    assert "output_config" not in google and "JSON" in google["system"]


@pytest.mark.parametrize("raw, expected", [   # звено фолбэка без схемы
    ("false", None), ("search: false", None), ('"false"', None), ("search=false, query ''", None),
    ('Ответ: {"search": true, "query": "курс евро"}', "курс евро"),
    ('Вот JSON:\n{"reason": "r", "search": true, "query": "курс евро"}', "курс евро"),
    ('```JSON\n{"search": true, "query": "курс евро"}\n```', "курс евро"),
    ('[{"search": true, "query": "a b"}]', "a b"),
    ('{"search": true, "query": "сайт \\"Москвичи\\""}', 'сайт "Москвичи"'),
])
def test_json_decision_without_schema(raw, expected):
    assert parse(raw) == expected
