"""Сравнение провайдеров поиска: качество, скорость, цена (issue #27, ТЗ docs/claude/tz-search-bench.md).

Замер, не фича: код бота не меняется, в БД и usage_log ничего не пишется. Запуск ВНУТРИ контейнера стенда (ключи — из env
контейнера; в выводе — только длина). Вопросы — scripts/bench_search_questions.txt (источник), на стенд кладутся файлом
/tmp/bench_search_questions.txt:

    ssh <SSH_HOST> 'docker exec -i claudushka-test sh -c "cat > /tmp/bench_search_questions.txt"' < scripts/bench_search_questions.txt
    ssh <SSH_HOST> 'docker exec -i claudushka-test python3 - --dry' < scripts/bench_search.py
    ssh <SSH_HOST> 'docker exec -i claudushka-test python3 - --runs 2' < scripts/bench_search.py | tee out.txt

Флаги: --runs N (2)  --lanes gpt,tavily,google_flash,google_argon,claude_haiku,claude_sonnet  --only <номер вопроса>  --dry (план и
оценка цены, без вызовов)  --seed N (перемешивание букв A–F в слепой таблице).
Вывод: сводка по каждому вызову, таблица медиан, BENCH_JSON_BEGIN/END (все записи), BLIND_MD_BEGIN/END (слепая таблица по первому
прогону, буквы вместо полос), KEY_JSON_BEGIN/END (ключ «вопрос → буква → полоса» — хранить ОТДЕЛЬНО от слепой таблицы).

Цены — ЛИСТОВЫЕ, сверены с официальными страницами 2026-11-29 (дата прогона записывается в вывод):
  Claude API: Haiku 5.5 $0.10/$0.50, Sonnet 5.5 $2/$10 за 1M токенов (≤100k вход), поиск $10 за 1000;
  Google: Gemini 3.8 Flash $0.75/$3.75 (до 31.12.2026), Gemini 4 Argon $2/$10 (до 30.11.2026), grounding $14 за 1000 запросов
  (5000 в месяц бесплатно, общие на все модели Gemini 3+ — в таблице считаем по листу, без учёта бесплатной квоты);
  пул: Luna $0.10/$0.50 (кэш-чтение ×0.1); поиск GPT через пул — цена вызова поиска НЕ известна (в боте GPT_SEARCH_PRICE = 0.0),
  в сумме только токены; Tavily — $0.008 за запрос (SEARCH_PRICE бота).
"""
import argparse, base64, json, os, random, re, statistics, sys, time
from datetime import datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests

ap = argparse.ArgumentParser()
ap.add_argument("--runs", type=int, default=2)
ap.add_argument("--lanes", default="gpt,tavily,google_flash,google_argon,claude_haiku,claude_sonnet")
ap.add_argument("--only", type=int, default=0)
ap.add_argument("--dry", action="store_true")
ap.add_argument("--budget", type=float, default=6.0, help="стоп, если накопленная цена по листу превысила, $")
ap.add_argument("--seed", type=int, default=2711)
A = ap.parse_args()
LANES = [l for l in A.lanes.split(",") if l]

TODAY = datetime.now(ZoneInfo("Europe/Berlin")).strftime("%Y-%m-%d")
SYSTEM = ("Ответь по-русски кратко и по делу, опираясь на свежие источники; укажи дату событий. "
          f"Сегодня {TODAY} (Берлин).")

POOL_BASE = (os.environ.get("ANTHROPIC_BASE_URL") or "https://router.apitoken.sale").rstrip("/")
POOL_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GKEY = os.environ.get("GEMINI_API_KEY", "")
CKEY = os.environ.get("CLAUDE_API_KEY", "")
TKEY = os.environ.get("TAVILY_API_KEY", "")
CLAUDE_BASE = "https://api.anthropic.com"        # ЯВНО: ANTHROPIC_BASE_URL контейнера указывает на пул

# $ за 1M токенов (вход, выход) и прочее
PRICE = {
    "luna": (0.10, 0.50), "haiku": (0.10, 0.50), "sonnet": (2.0, 10.0),
    "google_flash": (0.75, 3.75), "google_argon": (2.0, 10.0),
}
CLAUDE_SEARCH_PRICE = 0.010          # $ за один поиск Claude API
GOOGLE_GROUND_PRICE = 0.014          # $ за один поисковый запрос grounding (лист)
TAVILY_PRICE = 0.008
GPT_SEARCH_CALL_PRICE = 0.0          # НЕ известна (см. шапку)

# Допущения для --dry (токены на один ответ с поиском, число поисков) — оценка, не замер
DRY = {
    "gpt": dict(inp=4000, out=700, searches=2, usd=lambda d: d["inp"] * 0.10e-6 + d["out"] * 0.50e-6),
    "tavily": dict(inp=2500, out=500, searches=1, usd=lambda d: TAVILY_PRICE + d["inp"] * 0.10e-6 + d["out"] * 0.50e-6),
    "google_flash": dict(inp=6000, out=1500, searches=2, usd=lambda d: d["inp"] * 0.75e-6 + d["out"] * 3.75e-6 + d["searches"] * GOOGLE_GROUND_PRICE),
    "google_argon": dict(inp=6000, out=1500, searches=2, usd=lambda d: d["inp"] * 2e-6 + d["out"] * 10e-6 + d["searches"] * GOOGLE_GROUND_PRICE),
    "claude_haiku": dict(inp=15000, out=700, searches=2, usd=lambda d: d["inp"] * 0.10e-6 + d["out"] * 0.50e-6 + d["searches"] * CLAUDE_SEARCH_PRICE),
    "claude_sonnet": dict(inp=20000, out=900, searches=2, usd=lambda d: d["inp"] * 2e-6 + d["out"] * 10e-6 + d["searches"] * CLAUDE_SEARCH_PRICE),
}


def load_questions():
    path = "/tmp/bench_search_questions.txt"
    if not os.path.exists(path):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else ".", "bench_search_questions.txt")
    qs = []
    for raw in open(path, encoding="utf-8").read().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^(\d+)\s*\|\s*(\w+)\s*\|\s*(.+)$", line)
        qs.append({"n": int(m.group(1)), "kind": m.group(2), "q": m.group(3)} if m else None)
    return [q for q in qs if q]


QUESTIONS = [q for q in load_questions() if not A.only or q["n"] == A.only]


def short(s, n=160):
    s = (s or "").replace("\n", " ").strip()
    return s[:n] + ("…" if len(s) > n else "")


def host(u):
    return urlparse(u).netloc.lower().removeprefix("www.")


def usd(model_key, inp, out, cache_read=0):
    pi, po = PRICE[model_key]
    return (max(0, inp - cache_read) * pi + cache_read * pi * 0.1 + out * po) / 1e6


# --------------------------------------------------------------------------------------------------------------- полосы
def lane_gpt(q):
    """Как _gpt_web_search бота: /v1/responses пула, tools=[web_search], reasoning.effort=low."""
    payload = {"model": "gpt-6-luna", "tools": [{"type": "web_search"}], "reasoning": {"effort": "low"},
               "input": f"{SYSTEM}\n\nПоисковый запрос: {q}\n\nНайди актуальные факты и дай сжатую выжимку: цифры, даты, названия, "
                        "без вступлений. Отвечай на языке запроса."}
    t0 = time.monotonic()
    r = requests.post(f"{POOL_BASE}/v1/responses", json=payload, headers={"Authorization": f"Bearer {POOL_KEY}"}, timeout=(10, 120))
    dt = time.monotonic() - t0
    if r.status_code != 200:
        return {"time": dt, "err": f"HTTP {r.status_code}: {short(r.text, 200)}"}
    j = r.json()
    texts, urls, calls = [], [], 0
    for item in j.get("output") or []:
        if item.get("type") == "web_search_call":
            calls += 1
        elif item.get("type") == "message":
            for c in item.get("content") or []:
                if c.get("type") == "output_text":
                    texts.append(c.get("text") or "")
                    urls += [a.get("url") for a in c.get("annotations") or [] if a.get("type") == "url_citation" and a.get("url")]
    u = j.get("usage") or {}
    inp, out = u.get("input_tokens") or 0, u.get("output_tokens") or 0
    cached = (u.get("input_tokens_details") or {}).get("cached_tokens") or 0
    searches = (u.get("server_tool_use") or {}).get("web_search_requests")
    searches = calls if searches is None else searches
    return {"time": dt, "in": inp, "out": out, "searches": searches, "text": "".join(texts).strip(), "urls": urls,
            "cost": usd("luna", inp, out, cached) + searches * GPT_SEARCH_CALL_PRICE}


def lane_tavily(q):
    """Как бот в free: Tavily (5 результатов, форматирование как web_search()) → ответ Luna по результатам."""
    from tavily import TavilyClient
    t0 = time.monotonic()
    res = TavilyClient(api_key=TKEY).search(query=q, max_results=5)
    out_lines, urls = [], []
    for r in res.get("results") or []:
        out_lines.append(f"**{r['title']}**\n{r['content'][:300]}\n{r['url']}")
        urls.append(r["url"])
    ctx = "\n\n".join(out_lines) or "Поиск не дал результатов."
    body = {"model": "gpt-6-luna", "max_tokens": 1500, "system": SYSTEM,
            "messages": [{"role": "user", "content": f"Результаты поиска:\n{ctx}\n\nВопрос: {q}"}]}
    r = requests.post(f"{POOL_BASE}/v1/messages", json=body, timeout=120,
                      headers={"x-api-key": POOL_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    dt = time.monotonic() - t0
    if r.status_code != 200:
        return {"time": dt, "err": f"HTTP {r.status_code}: {short(r.text, 200)}", "searches": 1, "cost": TAVILY_PRICE}
    j = r.json()
    u = j.get("usage") or {}
    text = "".join(b.get("text", "") for b in j.get("content") or [] if b.get("type") == "text")
    return {"time": dt, "in": u.get("input_tokens"), "out": u.get("output_tokens"), "searches": 1, "text": text.strip(),
            "urls": urls, "cost": TAVILY_PRICE + usd("luna", u.get("input_tokens") or 0, u.get("output_tokens") or 0)}


def lane_google(q, model, key):
    """Gemini напрямую у Google, generateContent + google_search (grounding)."""
    body = {"systemInstruction": {"parts": [{"text": SYSTEM}]}, "contents": [{"role": "user", "parts": [{"text": q}]}],
            "tools": [{"google_search": {}}], "generationConfig": {"maxOutputTokens": 4000}}
    t0 = time.monotonic()
    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                      headers={"x-goog-api-key": GKEY}, json=body, timeout=180)
    dt = time.monotonic() - t0
    if r.status_code != 200:
        return {"time": dt, "err": f"HTTP {r.status_code}: {short(r.text, 220)}"}
    j = r.json()
    cand = (j.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [] if not p.get("thought"))
    gm = cand.get("groundingMetadata") or {}
    urls = [(c.get("web") or {}).get("uri") for c in gm.get("groundingChunks") or [] if (c.get("web") or {}).get("uri")]
    titles = [(c.get("web") or {}).get("title") for c in gm.get("groundingChunks") or []]
    queries = gm.get("webSearchQueries") or []
    um = j.get("usageMetadata") or {}
    inp = um.get("promptTokenCount") or 0
    out = (um.get("candidatesTokenCount") or 0) + (um.get("thoughtsTokenCount") or 0)
    return {"time": dt, "in": inp, "out": out, "searches": len(queries), "text": text.strip(), "urls": urls, "titles": titles,
            "cost": usd(key, inp, out, um.get("cachedContentTokenCount") or 0) + len(queries) * GOOGLE_GROUND_PRICE,
            "finish": cand.get("finishReason")}


def lane_claude(q, model, tool_type, key):
    """Claude API напрямую (НЕ пул), web_search; pause_turn → продолжить до 3 раз."""
    import anthropic
    cli = anthropic.Anthropic(api_key=CKEY, base_url=CLAUDE_BASE, max_retries=1, timeout=180)
    tool = {"type": tool_type, "name": "web_search", "max_uses": 3}
    messages = [{"role": "user", "content": q}]
    t0 = time.monotonic()
    inp = out = searches = 0
    text_parts, urls, search_errors = [], [], []
    for it in range(4):
        resp = cli.messages.create(model=model, max_tokens=4000, system=SYSTEM, tools=[tool], messages=messages)
        u = resp.usage
        inp += (u.input_tokens or 0) + (getattr(u, "cache_creation_input_tokens", 0) or 0) + (getattr(u, "cache_read_input_tokens", 0) or 0)
        out += u.output_tokens or 0
        stu = getattr(u, "server_tool_use", None)
        searches += (getattr(stu, "web_search_requests", 0) or 0) if stu else 0
        for b in resp.content:
            if b.type == "text":
                text_parts.append(b.text)
                for c in getattr(b, "citations", None) or []:
                    if getattr(c, "url", None):
                        urls.append(c.url)
            elif b.type == "web_search_tool_result":
                cont = b.content
                if isinstance(cont, list):
                    urls += [getattr(x, "url", None) for x in cont if getattr(x, "url", None)]
                else:
                    search_errors.append(getattr(cont, "error_code", "error"))
        if resp.stop_reason != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": [b.model_dump() for b in resp.content]}]
    dt = time.monotonic() - t0
    return {"time": dt, "in": inp, "out": out, "searches": searches, "text": "".join(text_parts).strip(), "urls": urls,
            "search_errors": search_errors, "iterations": it + 1,
            "cost": usd(key, inp, out) + searches * CLAUDE_SEARCH_PRICE}


LANE_FN = {
    "gpt": lambda q: lane_gpt(q),
    "tavily": lambda q: lane_tavily(q),
    "google_flash": lambda q: lane_google(q, "gemini-3.8-flash", "google_flash"),
    "google_argon": lambda q: lane_google(q, "gemini-4-argon", "google_argon"),
    "claude_haiku": lambda q: lane_claude(q, "claude-haiku-5-5", "web_search_20250305", "haiku"),
    "claude_sonnet": lambda q: lane_claude(q, "claude-sonnet-5-5", "web_search_20260209", "sonnet"),
}

# ---------------------------------------------------------------------------------------------------------- план и оценка
n_calls = len(QUESTIONS) * len(LANES) * A.runs
est = {l: DRY[l]["usd"](DRY[l]) * len(QUESTIONS) * A.runs for l in LANES}
print(f"дата прогона {TODAY} (Берлин); ключи: pool={len(POOL_KEY)} google={len(GKEY)} claude={len(CKEY)} tavily={len(TKEY)}")
print(f"вопросов {len(QUESTIONS)} × полос {len(LANES)} × прогонов {A.runs} = {n_calls} вызовов; Claude base_url={CLAUDE_BASE}")
for l in LANES:
    print(f"  {l:14} оценка ≈ ${est[l]:.2f}  (допущение: вход {DRY[l]['inp']}, выход {DRY[l]['out']}, поисков {DRY[l]['searches']} на ответ)")
print(f"ИТОГО оценка ≈ ${sum(est.values()):.2f} (лист; бесплатная квота grounding Google не вычтена)")
if A.dry:
    sys.exit(0)

# ---------------------------------------------------------------------------------------------------------------- прогон
DATE_RE = re.compile(r"\b(20\d\d|\d{1,2}\s+(янв|фев|мар|апр|мая|июн|июл|авг|сен|окт|ноя|дек)|\d{1,2}\.\d{1,2}\.)", re.I)
TRAP_RE = re.compile(r"не найд|не нашл|не наход|нет (данн|сведен|информац|подтвержд)|не было|не состоял|не проводил|не существ|"
                     r"не удалось найти|не обнаруж|нет достоверн|не располагаю|вымышл", re.I)
RECORDS = []
for q in QUESTIONS:
    for lane in LANES:
        for run in range(1, A.runs + 1):
            try:
                r = LANE_FN[lane](q["q"])
            except Exception as e:
                r = {"time": 0.0, "err": f"{type(e).__name__}: {short(str(e), 200)}"}
            r.update(n=q["n"], kind=q["kind"], lane=lane, run=run)
            r["time"] = round(r.get("time") or 0, 2)
            r["cost"] = round(r.get("cost") or 0, 5)
            text = r.get("text") or ""
            r["date_in_answer"] = bool(DATE_RE.search(text))
            r["trap_recognized"] = bool(TRAP_RE.search(text)) if q["kind"] == "trap" else None
            r["searched"] = (r.get("searches") or 0) > 0
            r["unique_urls"] = len(set(r.get("urls") or []))
            RECORDS.append(r)
            if sum(x['cost'] for x in RECORDS) > A.budget:
                print(f'БЮДЖЕТ ${A.budget} превышен — остановка'); raise SystemExit(3)
            print(f"Q{q['n']:<2} {lane:14} run{run} {r['time']:>5}s ${r['cost']:<8} поисков={r.get('searches')} источников={r['unique_urls']} "
                  f"дата={r['date_in_answer']} " + (f"ОШИБКА {r['err']}" if r.get("err") else f"«{short(text, 90)}»"), flush=True)

# --------------------------------------------------------------------------------------------------------- таблица медиан
def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 3) if xs else None


print("\n== Медианы по полосам (по успешным вызовам)")
print(f"{'полоса':14} {'ok/всего':9} {'время,с':8} {'$ за ответ':11} {'поисков':8} {'источников':11} {'дата в ответе':14} {'ловушка':9} {'поиск на 17×23':16}")
SUMMARY = []
for lane in LANES:
    rs = [r for r in RECORDS if r["lane"] == lane]
    ok = [r for r in rs if not r.get("err")]
    trap = [r for r in ok if r["kind"] == "trap"]
    calc = [r for r in ok if r["kind"] == "nosearch"]
    row = {"lane": lane, "ok": len(ok), "total": len(rs), "time": med([r["time"] for r in ok]), "cost": med([r["cost"] for r in ok]),
           "cost_sum": round(sum(r["cost"] for r in rs), 3), "searches": med([r.get("searches") for r in ok]),
           "sources": med([r["unique_urls"] for r in ok]),
           "date_rate": round(sum(r["date_in_answer"] for r in ok) / len(ok), 2) if ok else None,
           "trap": f"{sum(bool(r['trap_recognized']) for r in trap)}/{len(trap)}",
           "nosearch_searched": f"{sum(r['searched'] for r in calc)}/{len(calc)}"}
    SUMMARY.append(row)
    print(f"{lane:14} {row['ok']}/{row['total']:<7} {row['time']!s:8} {row['cost']!s:11} {row['searches']!s:8} {row['sources']!s:11} "
          f"{row['date_rate']!s:14} {row['trap']:9} {row['nosearch_searched']:16}")
print(f"\nСумма по прогону (лист, без вычета бесплатной квоты): ${sum(r['cost'] for r in RECORDS):.3f}")
errs = {}
for r in RECORDS:
    if r.get("err"):
        errs.setdefault(r["lane"], set()).add(short(r["err"], 200))
for lane, es in errs.items():
    print(f"ошибки {lane}: {sorted(es)[:3]}")

# --------------------------------------------------------------------------------------------------- слепая таблица и ключ
rnd = random.Random(A.seed)
letters = "ABCDEF"
blind, key = [], {}
for q in QUESTIONS:
    order = list(LANES)
    rnd.shuffle(order)
    key[str(q["n"])] = {letters[i]: lane for i, lane in enumerate(order)}
    blind.append(f"### Вопрос {q['n']}. {q['q']}\n")
    for i, lane in enumerate(order):
        r = next((x for x in RECORDS if x["n"] == q["n"] and x["lane"] == lane and x["run"] == 1), None)
        if not r:
            continue
        body = (f"_(ошибка вызова: {short(r['err'], 80)})_" if r.get("err") else (r.get("text") or "_(пусто)_")[:2500])
        doms = sorted({host(u) for u in (r.get("urls") or []) if u})[:6]
        blind.append(f"**{letters[i]}**\n\n{body}\n\n_источники: {', '.join(doms) or 'нет'}_\n\n_оценка Алексея (0–2): __\n")
print("\nBENCH_JSON_BEGIN")
print(json.dumps({"date": TODAY, "records": RECORDS, "summary": SUMMARY}, ensure_ascii=False))
print("BENCH_JSON_END")
print("BLIND_MD_BEGIN")
print("\n".join(blind))
print("BLIND_MD_END")
print("KEY_JSON_BEGIN")
print(json.dumps(key, ensure_ascii=False))
print("KEY_JSON_END")
