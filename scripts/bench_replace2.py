"""Замер кандидатов на замену Flash/Argon (issue #31), часть 3: фактическое списание пула, эталон Google напрямую, картинка Hydrogen.

Запуск ВНУТРИ контейнера прода (ключи из env, печатаются только длины); ничего не пишет в БД:
    ssh <SSH_HOST> 'docker exec -i claudushka python3 -' < scripts/bench_replace2.py > raw.txt
1) /usage пула (cost = списано, list_cost = лист провайдера) — по моделям за месяц (в т.ч. Flash/Argon за время работы бота) и ДЕЛЬТА
   вокруг контрольных вызовов кандидатов (два вызова с разным соотношением вход/выход → цена входа и выхода из списания);
2) эталон: Gemini 3.8 Flash и 4 Argon напрямую у Google (`GEMINI_API_KEY`): проверка 402, скорость, служебный JSON, картинка, аудио, слепые ответы;
3) картинка у Hydrogen/Neon/Carbon в обеих полосах при max_tokens 500 и 4000 (пустой ответ мог быть из-за рассуждений, а не слепоты).
Тексты людей не используются. Бюджет — BUDGET_USD по оценке (по листу).
"""
import os, sys, time, json, base64, struct, zlib, datetime
import requests

BASE = (os.environ.get("ANTHROPIC_BASE_URL") or "https://router.apitoken.sale").rstrip("/")
KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GKEY = os.environ.get("GEMINI_API_KEY", "")
GOOGLE = "https://generativelanguage.googleapis.com"
CAND = ["gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon"]
BUDGET_USD = 0.9   # по листу; фактически списывается примерно вдвое меньше
spent = 0.0
RES = {"usage_month": None, "calib": [], "image": [], "google": [], "blind": []}
# Лист Google на 2026-12-01 (из docs/claude/models-and-costs.md): Flash 0.75/3.75, Argon 4/20 (ступень с 2026-12-01)
GLIST = {"gemini-3.8-flash": (0.75, 3.75), "gemini-4-argon": (4.0, 20.0)}
LIST = {"gemini-4-hydrogen": (1.5, 7.5), "gemini-4-neon": (3.0, 15.0), "gemini-4-carbon": (4.0, 20.0)}


def short(s, n=160):
    s = (s or "").replace("\n", " ").strip()
    return s[:n] + ("…" if len(s) > n else "")


def usage(frm, to=None, group_by="model"):
    p = {"from": frm, "group_by": group_by}
    if to:
        p["to"] = to
    r = requests.get(f"{BASE}/usage", headers={"x-api-key": KEY}, params=p, timeout=30)
    if r.status_code != 200:
        return {"err": f"HTTP {r.status_code}: {short(r.text, 120)}"}
    j = r.json()
    j.pop("account", None)
    return j


def rows(u):
    return {(d.get("model")): d for d in u.get("data", [])} if "data" in u else {}


def pool_msg(model, system, user, max_tokens):
    """/v1/messages пула (как в боте): без SDK, только requests."""
    global spent
    t0 = time.monotonic()
    body = {"model": model, "max_tokens": max_tokens, "system": system, "messages": [{"role": "user", "content": user}]}
    try:
        r = requests.post(f"{BASE}/v1/messages", headers={"x-api-key": KEY, "anthropic-version": "2023-06-01"}, json=body,
                          timeout=240)
    except Exception as e:
        return {"err": f"{type(e).__name__}", "total": time.monotonic() - t0}
    if r.status_code != 200:
        return {"err": f"HTTP {r.status_code}: {short(r.text, 120)}", "total": time.monotonic() - t0}
    j = r.json()
    u = j.get("usage") or {}
    text = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
    p = LIST.get(model, (1, 5))
    spent += (u.get("input_tokens", 0) * p[0] + u.get("output_tokens", 0) * p[1]) / 1e6
    return {"text": text, "total": time.monotonic() - t0, "inp": u.get("input_tokens"), "out": u.get("output_tokens"),
            "stop": j.get("stop_reason")}


def native(base, headers, model, system, user, max_tokens, image=None, audio=None, price=None):
    """generateContent: у пула (BASE) или у Google напрямую."""
    global spent
    t0 = time.monotonic()
    parts = [{"text": user}]
    if image:
        parts.append({"inline_data": {"mime_type": "image/png", "data": image}})
    if audio:
        parts.append({"inline_data": {"mime_type": "audio/wav", "data": audio}})
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"maxOutputTokens": max_tokens}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    try:
        r = requests.post(f"{base}/v1beta/models/{model}:generateContent", headers=headers, json=body, timeout=(10, 90))
    except Exception as e:
        return {"err": f"{type(e).__name__}", "total": time.monotonic() - t0}
    if r.status_code != 200:
        return {"err": f"HTTP {r.status_code}: {short(r.text, 140)}", "total": time.monotonic() - t0}
    j = r.json()
    text = ""
    for c in j.get("candidates") or []:
        text += "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts") or [] if not p.get("thought"))
    u = j.get("usageMetadata") or {}
    out = (u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0)
    p = price or LIST.get(model) or GLIST.get(model) or (1, 5)
    spent += ((u.get("promptTokenCount") or 0) * p[0] + out * p[1]) / 1e6
    return {"text": text, "total": time.monotonic() - t0, "inp": u.get("promptTokenCount"), "out": out,
            "thoughts": u.get("thoughtsTokenCount"), "stop": (j.get("candidates") or [{}])[0].get("finishReason")}


def png(w, h, left, right):
    raw = b"".join(b"\x00" + (bytes(left) * (w // 2) + bytes(right) * (w - w // 2)) for _ in range(h))
    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                            + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")).decode()


def wav(sec=1, rate=16000):
    d = b"\x00\x00" * rate * sec
    return base64.b64encode(b"RIFF" + struct.pack("<I", 36 + len(d)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
                            + b"data" + struct.pack("<I", len(d)) + d).decode()


RED = png(64, 64, (220, 20, 20), (220, 20, 20))
TWO = png(64, 64, (30, 60, 220), (240, 200, 20))   # слева синий, справа жёлтый
SYSTEM = ("Ты Клодушка — ироничная, остроумная участница дружеского чата. Отвечай по-русски, коротко, "
          "с лёгкой иронией, обращайся по имени.")
PROMPTS = [
    "Алексей: Клодушка, объясни в трёх предложениях, зачем DevOps-инженеру Docker Compose без Dockerfile?",
    "Марта: Клодушка, мы с Кириллом поспорили: можно ли варить пасту в холодной воде? Рассуди нас.",
    "Игорь: Клодушка, у меня дедлайн завтра, а я второй час выбираю шрифт для презентации. Скажи что-нибудь жестокое, но полезное.",
    "Алексей: Клодушка, в чём разница между TCP и UDP? Только без занудства, пожалуйста.",
    "Ольга: Клодушка, посоветуй, что подарить коллеге-программисту на день рождения, бюджет 30 евро.",
    "Игорь: Клодушка, а ты умеешь обижаться? Только честно.",
]
AUX_SYSTEM = "Ты извлекаешь факты. Ответь ТОЛЬКО JSON без пояснений и без markdown."
AUX_USER = ('Сообщение: «Меня зовут Пётр, я живу в Казани, работаю сварщиком, на выходных еду в Сочи».\n'
            'Верни {"facts": [строки долговременных фактов], "skip": [временное]}')
POOLH = {"x-goog-api-key": KEY}
GH = {"x-goog-api-key": GKEY}


def json_ok(t):
    t = (t or "").strip().strip("`").removeprefix("json").strip()
    try:
        return isinstance(json.loads(t), dict)
    except ValueError:
        return False


print(f"base={BASE} key_len={len(KEY)} gemini_key_len={len(GKEY)} now_utc={datetime.datetime.utcnow():%Y-%m-%d %H:%M}\n")

ONLY_G = "--only-google" in sys.argv
# ---------- 1. /usage: что реально списывалось ----------
print("== /usage пула за месяц по моделям (cost = списано, list = лист провайдера)")
month = {"err": "пропущено"} if ONLY_G else usage("2026-11-01")
RES["usage_month"] = month
if "err" in month:
    print(" ", month["err"])
else:
    print("  balance:", month.get("balance", {}).get("balance"), "status:", month.get("balance", {}).get("status"))
    for d in month.get("data", []):
        c, l = float(d["cost_nano"]) / 1e9, float(d.get("list_cost_nano", 0) or 0) / 1e9 if "list_cost_nano" in d else None
        lc = d.get("list_cost")
        print(f"  {d['model']:24} req={d['requests']:6} cost={d['cost']} list={lc} in={d.get('input_tokens')} out={d.get('output_tokens')}")

# ---------- 1b. Контрольные вызовы: цена входа и выхода из дельты /usage ----------
BIGIN = ("Вот список, запомни его и ответь одним словом «ок»: " + "; ".join(f"пункт {i}: купить {i} яблок и {i*3} груш" for i in range(1, 700)))
SMALLIN = "Напиши подробный рассказ на 600 слов про кота-программиста, без вступлений."
print("\n== Контрольные вызовы: дельта /usage вокруг одного вызова (вход-тяжёлый, выход-тяжёлый)")
for m in ([] if ONLY_G else CAND):
    for label, user, mt in (("вход", BIGIN, 4000), ("выход", SMALLIN, 3500)):
        if spent > BUDGET_USD:
            break
        u0 = rows(usage("2026-12-01")).get(m, {})
        r = pool_msg(m, "Отвечай по-русски.", user, mt)
        time.sleep(4)
        u1 = rows(usage("2026-12-01")).get(m, {})
        dc = (float(u1.get("cost_nano", 0)) - float(u0.get("cost_nano", 0))) / 1e9
        dl = None
        if "list_cost_nano" in u1:
            dl = (float(u1.get("list_cost_nano", 0)) - float(u0.get("list_cost_nano", 0))) / 1e9
        rec = {"model": m, "kind": label, "resp_in": r.get("inp"), "resp_out": r.get("out"), "err": r.get("err"),
               "usage_d_requests": u1.get("requests", 0) - u0.get("requests", 0),
               "usage_d_in": (u1.get("input_tokens", 0) or 0) - (u0.get("input_tokens", 0) or 0),
               "usage_d_out": (u1.get("output_tokens", 0) or 0) - (u0.get("output_tokens", 0) or 0),
               "d_cost": round(dc, 6), "d_list": dl if dl is None else round(dl, 6),
               "d_list_str": (u1.get("list_cost"), u0.get("list_cost"))}
        RES["calib"].append(rec)
        print("  ", rec, flush=True)

# ---------- 3. Картинка у кандидатов ----------
print("\n== Картинка у кандидатов: красная и двухцветная, max_tokens 500 / 4000, обе полосы пула")
for m in ([] if ONLY_G else CAND):
    for mt in (500, 4000):
        for name, img, q in (("красная", RED, "Какого цвета картинка? Одним словом."),
                             ("два цвета", TWO, "Какие два цвета на картинке и где какой? Коротко.")):
            if spent > BUDGET_USD:
                break
            r = native(BASE, POOLH, m, SYSTEM, q, mt, image=img)
            rec = {"model": m, "lane": "native", "max_tokens": mt, "img": name, "ans": short(r.get("text"), 60), "err": r.get("err"),
                   "out": r.get("out"), "thoughts": r.get("thoughts"), "stop": r.get("stop"), "s": round(r["total"], 1)}
            RES["image"].append(rec); print("  ", rec, flush=True)
        if m == "gemini-4-hydrogen" or True:
            r = pool_msg(m, SYSTEM, [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": RED}},
                                     {"type": "text", "text": "Какого цвета картинка? Одним словом."}], mt)
            rec = {"model": m, "lane": "messages", "max_tokens": mt, "img": "красная", "ans": short(r.get("text"), 60),
                   "err": r.get("err"), "out": r.get("out"), "stop": r.get("stop"), "s": round(r["total"], 1)}
            RES["image"].append(rec); print("  ", rec, flush=True)

# ---------- 2. Эталон: Google напрямую ----------
print("\n== Эталон Google напрямую (402 — предоплата кончилась)")
if not GKEY:
    print("  GEMINI_API_KEY не задан")
else:
    for m in ("gemini-3.8-flash", "gemini-4-argon"):
        r = native(GOOGLE, GH, m, SYSTEM, "Скажи «ок».", 300)
        print(f"  {m:20} проба: {r.get('err') or 'HTTP 200 ' + short(r.get('text'), 30)} ({r['total']:.1f}s)", flush=True)
        if r.get("err"):
            RES["google"].append({"model": m, "probe_err": r["err"]})
            continue
        # скорость + слепые ответы
        times = []
        for qi, q in enumerate(PROMPTS):
            if spent > BUDGET_USD:
                break
            r = native(GOOGLE, GH, m, SYSTEM, q, 3000)
            times.append(r["total"])
            RES["blind"].append({"q": qi, "model": m, "text": r.get("text"), "err": r.get("err"), "total": round(r["total"], 2),
                                 "out": r.get("out")})
            print(f"    q{qi} {m} {r['total']:.1f}s out={r.get('out')} {r.get('err') or ''}", flush=True)
        rec = {"model": m, "times": [round(t, 1) for t in times]}
        for mt in (300, 4300):
            a = native(GOOGLE, GH, m, AUX_SYSTEM, AUX_USER, mt)
            rec[f"aux_{mt}"] = {"json_ok": json_ok(a.get("text")), "out": a.get("out"), "err": a.get("err")}
        i = native(GOOGLE, GH, m, SYSTEM, "Какого цвета картинка? Одним словом.", 500, image=RED)
        rec["image"] = i.get("err") or short(i.get("text"), 40)
        a = native(GOOGLE, GH, m, None, "Транскрибируй аудио. Если тишина — ответь «тишина».", 500, audio=wav())
        rec["audio_silence"] = a.get("err") or short(a.get("text"), 60)
        RES["google"].append(rec)
        print("  ", rec, flush=True)

print(f"\nрасход по оценке (по листу): ${spent:.3f}")
u = usage("2026-12-01")
RES["usage_today"] = u
print("== /usage за сегодня по моделям (после замера)")
for d in (u.get("data") or []):
    print(f"  {d['model']:24} req={d['requests']:4} cost={d['cost']} list={d.get('list_cost')} in={d.get('input_tokens')} out={d.get('output_tokens')}")
print("REPLACE2_JSON_BEGIN")
print(json.dumps(RES, ensure_ascii=False))
print("REPLACE2_JSON_END")
