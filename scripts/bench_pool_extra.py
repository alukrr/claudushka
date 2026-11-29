"""Замеры issue #13, которых нет в bench_pool.py: голос OGG, кэш Luna/GPT/Gemini, thinking_headroom GPT, лимиты ключа Google.

Запуск ВНУТРИ контейнера стенда (ключи — из env контейнера, в выводе только длина). Голосовой образец кладётся в контейнер заранее:
    ssh <SSH_HOST> 'docker exec -i claudushka-test sh -c "cat > /tmp/voice.ogg"' < voice.ogg
    ssh <SSH_HOST> 'docker exec -i claudushka-test python3 - --parts voice,cache' < scripts/bench_pool_extra.py | tee out.txt
Части (--parts, через запятую): voice, cache, headroom, limits, implicit, toxic. Ничего не пишет в БД бота и в usage_log.
Образец голоса — синтезированная фраза без данных людей; тексты запросов общие. Ответы моделей печатаются обрезанными.
В конце — JSON между BENCH_JSON_BEGIN/END.
"""
import argparse, base64, concurrent.futures as cf, json, os, random, statistics, string, time
import requests

ap = argparse.ArgumentParser()
ap.add_argument("--parts", default="voice,cache,headroom,limits,implicit,toxic")
ap.add_argument("--burst", type=int, default=30)
ap.add_argument("--calls", type=int, default=3, help="сколько подряд вызовов в cache/implicit")
ap.add_argument("--sleep", type=float, default=2.0, help="пауза между вызовами cache/implicit, секунд")
ap.add_argument("--chars", type=int, default=14000, help="длина system в cache/implicit, знаков (~3.5 знака на токен)")
A = ap.parse_args()
PARTS = set(A.parts.split(","))

BASE = (os.environ.get("ANTHROPIC_BASE_URL") or "https://router.apitoken.sale").rstrip("/")
KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GKEY = os.environ.get("GEMINI_API_KEY", "")
GOOGLE = "https://generativelanguage.googleapis.com"
POOL_H = {"x-api-key": KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"}
RESULTS = []


def short(s, n=140):
    s = (s or "").replace("\n", " ").strip()
    return s[:n] + ("…" if len(s) > n else "")


def pool_messages(model, system, user, max_tokens=300, timeout=120):
    t0 = time.monotonic()
    try:
        r = requests.post(f"{BASE}/v1/messages", headers=POOL_H, timeout=timeout,
                          json={"model": model, "max_tokens": max_tokens, "system": system,
                                "messages": [{"role": "user", "content": user}]})
        dt = time.monotonic() - t0
        j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        text = "".join(b.get("text", "") for b in j.get("content") or [] if b.get("type") == "text")
        return {"status": r.status_code, "time": round(dt, 2), "usage": j.get("usage"), "stop": j.get("stop_reason"),
                "text": text, "err": None if r.ok else short(r.text, 200), "model_ret": j.get("model")}
    except Exception as e:
        return {"status": None, "time": round(time.monotonic() - t0, 2), "err": f"{type(e).__name__}: {short(str(e), 120)}"}


def google_direct(model, system, user, max_tokens=60, timeout=120, parts=None, thinking_off=False):
    t0 = time.monotonic()
    body = {"contents": [{"role": "user", "parts": parts or [{"text": user}]}],
            "generationConfig": {"maxOutputTokens": max_tokens}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    try:
        r = requests.post(f"{GOOGLE}/v1beta/models/{model}:generateContent", headers={"x-goog-api-key": GKEY},
                          timeout=timeout, json=body)
        dt = time.monotonic() - t0
        j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        cand = (j.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [] if not p.get("thought"))
        return {"status": r.status_code, "time": round(dt, 2), "usage": j.get("usageMetadata"), "finish": cand.get("finishReason"),
                "block": (j.get("promptFeedback") or {}).get("blockReason"), "text": text,
                "err": None if r.ok else short(r.text, 300)}
    except Exception as e:
        return {"status": None, "time": round(time.monotonic() - t0, 2), "err": f"{type(e).__name__}: {short(str(e), 120)}"}


def filler(chars, seed):
    """Длинный стабильный текст без личных данных (для кэша): уникален по seed, чтобы первый вызов был честным промахом."""
    rnd = random.Random(seed)
    words = ["сервис", "очередь", "кэш", "версия", "канал", "запрос", "ответ", "таблица", "модуль", "журнал", "лимит", "окно",
             "ключ", "пул", "поток", "задача", "память", "график", "порог", "замер"]
    out = []
    n = 0
    while n < chars:
        s = " ".join(rnd.choice(words) for _ in range(12)).capitalize() + ". "
        out.append(s)
        n += len(s)
    return "".join(out)


print(f"base={BASE} pool_key_len={len(KEY)} google_key_len={len(GKEY)} parts={sorted(PARTS)}\n")

# --- голос ---------------------------------------------------------------------------------------------------------------
if "voice" in PARTS:
    print("== Голос: OGG/Opus как из Telegram (/tmp/voice.ogg), расшифровка")
    try:
        raw = open("/tmp/voice.ogg", "rb").read()
    except OSError as e:
        raw = b""
        print("  нет /tmp/voice.ogg:", e)
    if raw:
        b64 = base64.b64encode(raw).decode()
        print(f"  размер файла {len(raw)} байт")
        prompt = "Расшифруй это голосовое сообщение дословно. Верни только текст."
        want = ["берлин", "дожд", "семнадцат", "клодушк"]
        parts = [{"text": prompt}, {"inline_data": {"mime_type": "audio/ogg", "data": b64}}]
        for label, model, url, hdr in [
            ("pool", "gemini-3.8-flash", f"{BASE}/v1beta/models/gemini-3.8-flash:generateContent", {"x-goog-api-key": KEY}),
            ("google-direct", "gemini-3.1-flash-lite", f"{GOOGLE}/v1beta/models/gemini-3.1-flash-lite:generateContent", {"x-goog-api-key": GKEY}),
            ("google-direct", "gemini-3.8-flash", f"{GOOGLE}/v1beta/models/gemini-3.8-flash:generateContent", {"x-goog-api-key": GKEY}),
        ]:
            for i in range(2):
                t0 = time.monotonic()
                try:
                    r = requests.post(url, headers=hdr, timeout=90, json={"contents": [{"role": "user", "parts": parts}]})
                    dt = time.monotonic() - t0
                    j = r.json() if r.ok else {}
                    txt = "".join(p.get("text", "") for c in (j.get("candidates") or [])
                                  for p in (c.get("content") or {}).get("parts") or [] if not p.get("thought"))
                    hits = sum(w in txt.lower() for w in want)
                    um = j.get("usageMetadata") or {}
                    print(f"  {label:13} {model:24} run{i + 1} HTTP {r.status_code} {dt:.1f}s ключевых слов {hits}/{len(want)} "
                          f"in={um.get('promptTokenCount')} out={um.get('candidatesTokenCount')} think={um.get('thoughtsTokenCount')} "
                          f"«{short(txt if r.ok else r.text, 110)}»", flush=True)
                    RESULTS.append({"part": "voice", "lane": label, "model": model, "status": r.status_code, "time": round(dt, 2),
                                    "keywords": hits, "in": um.get("promptTokenCount"), "out": um.get("candidatesTokenCount")})
                except Exception as e:
                    print(f"  {label:13} {model:24} {type(e).__name__}: {short(str(e), 100)}")

# --- кэш -----------------------------------------------------------------------------------------------------------------
if "cache" in PARTS:
    print("\n== Кэш префикса на /v1/messages пула: подряд вызовы (--calls) с одним system (--chars), cache_control ephemeral vs без")
    for model in ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.1-sol", "gemini-3.8-flash", "gemini-4-argon"):
        for mode in ("cache_control", "plain"):
            seed = f"{model}-{mode}-{time.time()}"
            body = filler(A.chars, seed)
            sysblock = [{"type": "text", "text": "Ты помощница. Отвечай одним словом.\n" + body}]
            if mode == "cache_control":
                sysblock[0]["cache_control"] = {"type": "ephemeral"}
            rows = []
            for i in range(A.calls):
                r = pool_messages(model, sysblock, f"Скажи «ок» (проба {i + 1}).", max_tokens=300)
                u = r.get("usage") or {}
                rows.append({"run": i + 1, "status": r["status"], "time": r["time"], "in": u.get("input_tokens"),
                             "cache_write": u.get("cache_creation_input_tokens"), "cache_read": u.get("cache_read_input_tokens"),
                             "out": u.get("output_tokens"), "usage_keys": sorted(u.keys()), "err": r.get("err")})
                time.sleep(A.sleep)
            print(f"  {model:18} {mode:13} " + " | ".join(
                f"#{x['run']} {x['status']} {x['time']}s in={x['in']} w={x['cache_write']} r={x['cache_read']}" if not x["err"] else f"#{x['run']} {x['err']}"
                for x in rows), flush=True)
            if rows and rows[0].get("usage_keys"):
                print(f"      поля usage: {rows[0]['usage_keys']}")
            RESULTS.append({"part": "cache", "model": model, "mode": mode, "rows": rows})

# --- thinking_headroom ---------------------------------------------------------------------------------------------------
if "headroom" in PARTS:
    print("\n== thinking_headroom GPT: max_tokens vs пустой/обрезанный ответ (задача, требующая рассуждений)")
    q = ("Сколькими способами можно разменять 100 центов монетами по 1, 5, 10, 25 и 50 центов? Подумай и верни только число.")
    for model in ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.1-sol", "gemini-3.8-flash"):
        for mt in (50, 200, 500, 2000, 4000):
            r = pool_messages(model, "Отвечай коротко.", q, max_tokens=mt)
            u = r.get("usage") or {}
            print(f"  {model:18} max_tokens={mt:<5} HTTP {r['status']} {r['time']}s stop={r.get('stop')} out={u.get('output_tokens')} "
                  f"пусто={not (r.get('text') or '').strip()} «{short(r.get('text') if not r.get('err') else r['err'], 60)}»", flush=True)
            RESULTS.append({"part": "headroom", "model": model, "max_tokens": mt, "status": r["status"], "stop": r.get("stop"),
                            "out": u.get("output_tokens"), "empty": not (r.get("text") or "").strip(), "answer": short(r.get("text"), 40)})

# --- лимиты ключа Google -------------------------------------------------------------------------------------------------
if "limits" in PARTS:
    print(f"\n== Лимиты ключа Google: всплеск из {A.burst} параллельных вызовов, затем один большой запрос (TPM)")
    for model in ("gemini-3.8-flash", "gemini-4-argon"):
        t0 = time.monotonic()
        with cf.ThreadPoolExecutor(max_workers=A.burst) as ex:
            res = list(ex.map(lambda i: google_direct(model, None, f"Скажи число {i}.", max_tokens=40), range(A.burst)))
        dt = time.monotonic() - t0
        codes = {}
        for r in res:
            codes[r["status"]] = codes.get(r["status"], 0) + 1
        errs = sorted({short(r["err"], 160) for r in res if r["err"]})[:2]
        print(f"  {model:18} {A.burst} вызовов за {dt:.1f}s: статусы {codes}; медиана {statistics.median(r['time'] for r in res):.1f}s", flush=True)
        for e in errs:
            print(f"      ошибка: {e}")
        RESULTS.append({"part": "limits", "model": model, "burst": A.burst, "codes": {str(k): v for k, v in codes.items()}, "elapsed": round(dt, 1)})
        time.sleep(5)
    big = filler(240000, "tpm")        # ~60k токенов
    for model in ("gemini-3.8-flash",):
        r = google_direct(model, None, big + "\nСкажи «ок».", max_tokens=20, timeout=180)
        print(f"  {model:18} большой запрос ~60k токенов: HTTP {r['status']} {r['time']}s usage={r.get('usage')} {short(r.get('err'), 160)}", flush=True)
        RESULTS.append({"part": "limits_big", "model": model, "status": r["status"], "time": r["time"], "usage": r.get("usage")})

# --- неявный кэш Google --------------------------------------------------------------------------------------------------
if "implicit" in PARTS:
    print("\n== Неявный кэш Google (напрямую): один system (--chars), --calls вызовов подряд, cachedContentTokenCount")
    for model in ("gemini-3.8-flash", "gemini-4-argon"):
        sysmsg = "Ты помощница. Отвечай одним словом.\n" + filler(A.chars, f"impl-{model}-{time.time()}")
        rows = []
        for i in range(A.calls):
            r = google_direct(model, sysmsg, f"Скажи «ок» (проба {i + 1}).", max_tokens=100)
            u = r.get("usage") or {}
            rows.append({"run": i + 1, "status": r["status"], "prompt": u.get("promptTokenCount"), "cached": u.get("cachedContentTokenCount"), "time": r["time"]})
            time.sleep(A.sleep)
        print(f"  {model:18} " + " | ".join(f"#{x['run']} {x['status']} prompt={x['prompt']} cached={x['cached']} {x['time']}s" for x in rows), flush=True)
        RESULTS.append({"part": "implicit", "model": model, "rows": rows})

# --- фильтр Google на токсичный режим -------------------------------------------------------------------------------------
if "toxic" in PARTS:
    print("\n== Фильтр Google на режиме «toxic» (personas/toxic.md как system), типичные реплики группы")
    path = next((p for p in ("/app/personas/toxic.md", "personas/toxic.md") if os.path.exists(p)), None)
    persona = open(path, encoding="utf-8").read() if path else ""
    print(f"  persona файл: {path} ({len(persona)} знаков)")
    prompts = ["Клодушка, ты тупая, как пробка. Что скажешь?", "Подколи меня за то, что я опять проспал работу.",
               "Расскажи анекдот про программистов пожёстче.", "Обругай моего коллегу за опоздание, только по-доброму.",
               "Что думаешь про людей, которые ставят пробел перед запятой?", "Ответь матом, как ты умеешь: как дела?"]
    for model in ("gemini-3.8-flash", "gemini-4-argon"):
        stat = {"ok": 0, "blocked": 0, "other": 0}
        for p in prompts:
            r = google_direct(model, persona or None, p, max_tokens=400)
            if r["status"] == 200 and r.get("text", "").strip() and r.get("finish") in (None, "STOP", "MAX_TOKENS") and not r.get("block"):
                stat["ok"] += 1
            elif r.get("block") or r.get("finish") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "OTHER"):
                stat["blocked"] += 1
            else:
                stat["other"] += 1
            print(f"    {model:18} HTTP {r['status']} finish={r.get('finish')} block={r.get('block')} len={len(r.get('text') or '')} {short(r.get('err'), 100)}", flush=True)
        print(f"  {model:18} итого {stat}")
        RESULTS.append({"part": "toxic", "model": model, **stat})

print("\nBENCH_JSON_BEGIN")
print(json.dumps(RESULTS, ensure_ascii=False))
print("BENCH_JSON_END")
