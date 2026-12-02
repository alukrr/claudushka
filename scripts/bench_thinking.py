"""Замер бюджета рассуждений (`thinking`) у Carbon / Hydrogen / Neon через пул (issue #33). Код бота не меняется.

Запуск ВНУТРИ контейнера прода (ключ из env, печатаются только длины); ничего не пишет в БД (дедуп читает копию во временном файле):
    ssh <SSH_HOST> 'docker exec -i claudushka python3 - --phase accept' < scripts/bench_thinking.py > raw.txt
Фазы (--phase, по одной за запуск: длинный прогон одним куском упирался в таймаут):
    accept  — принимает ли пул `thinking: {"type":"enabled","budget_tokens":N}` на /v1/messages (200/400, текст ошибки), какие блоки в `content`
              (thinking?), как это разбирают SDK бота и api_errors.response_text, не игнорируется ли параметр молча (выходные токены);
    latency — Q0 диалога, N прогонов (--runs, по умолчанию 5; у Neon 3), стрим: первый токен (любой / текст) и всего, выходные токены;
    jsonimg — служебный JSON и картинка (красная и двухцветная) при max_tokens 2000;
    dedup   — слияние фактов как в автодедупе (Hydrogen), 2 группы из копии БД, ТОЛЬКО числа;
    price   — запрос ~25k токенов входа: выход и цена (лист×0.4 по usage) на вариант; затем дельта /usage по моделям;
    blind   — 6 вопросов в характере × Carbon, Hydrogen × варианты (ответы анонимизированы буквами; ключ — в JSON, не открывать до оценки).
Варианты: none (без thinking, как сейчас), b1024, b2048, b4095. Бюджет — BUDGET_USD по ОЦЕНКЕ ФАКТИЧЕСКОГО списания (0.4 × лист, личная скидка).
"""
import os, sys, time, json, base64, struct, zlib, random, difflib, argparse, datetime
import requests

sys.path.insert(0, "/app")
ap = argparse.ArgumentParser()
ap.add_argument("--phase", required=True)
ap.add_argument("--runs", type=int, default=5)
ap.add_argument("--models", default="gemini-4-carbon,gemini-4-hydrogen,gemini-4-neon")
ap.add_argument("--budget", type=float, default=0.9)
args = ap.parse_args()

BASE = (os.environ.get("ANTHROPIC_BASE_URL") or "https://router.apitoken.sale").rstrip("/")
KEY = os.environ.get("ANTHROPIC_API_KEY", "")
LIST = {"gemini-4-hydrogen": (1.5, 7.5), "gemini-4-neon": (3.0, 15.0), "gemini-4-carbon": (4.0, 20.0)}
DISCOUNT = 0.4
MODELS = args.models.split(",")
VARIANTS = [("none", None), ("b1024", 1024), ("b2048", 2048), ("b4095", 4095)]
HDR = {"x-api-key": KEY, "anthropic-version": "2023-06-01"}
spent = 0.0
OUT = []


def short(s, n=160):
    s = (s or "").replace("\n", " ").strip()
    return s[:n] + ("…" if len(s) > n else "")


def body_for(model, system, user, max_tokens, budget, image=None):
    content = [{"type": "text", "text": user}]
    if image:
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image}}, content[0]]
    b = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": content}]}
    if system:
        b["system"] = system
    if budget:
        b["thinking"] = {"type": "enabled", "budget_tokens": budget}
    return b


def charge(model, u):
    global spent
    p = LIST[model]
    spent += DISCOUNT * ((u.get("input_tokens") or 0) * p[0] + (u.get("output_tokens") or 0) * p[1]) / 1e6


def over():
    if spent > args.budget:
        print(f"!! бюджет {args.budget}$ (по списанию) превышен: {spent:.3f}$ — останавливаюсь", flush=True)
        return True
    return False


def call(model, system, user, max_tokens, budget, image=None):
    """Один вызов без стрима. Возвращает dict с text/blocks/out/inp/total/err/stop."""
    t0 = time.monotonic()
    try:
        r = requests.post(f"{BASE}/v1/messages", headers=HDR, json=body_for(model, system, user, max_tokens, budget, image), timeout=300)
    except Exception as e:
        return {"err": type(e).__name__, "total": time.monotonic() - t0}
    tot = time.monotonic() - t0
    if r.status_code != 200:
        return {"err": f"HTTP {r.status_code}: {short(r.text, 200)}", "total": tot}
    j = r.json()
    u = j.get("usage") or {}
    charge(model, u)
    blocks = j.get("content") or []
    return {"text": "".join(b.get("text", "") for b in blocks if b.get("type") == "text"), "blocks": [b.get("type") for b in blocks],
            "think_chars": sum(len(b.get("thinking", "") or "") for b in blocks if b.get("type") == "thinking"),
            "out": u.get("output_tokens"), "inp": u.get("input_tokens"), "usage_keys": sorted(u.keys()), "stop": j.get("stop_reason"),
            "total": tot, "raw_keys": sorted(j.keys())}


def stream_call(model, system, user, max_tokens, budget):
    """Стрим: первый токен (любой дельты) и первого ТЕКСТА, всего, usage из message_delta."""
    t0 = time.monotonic()
    body = body_for(model, system, user, max_tokens, budget)
    body["stream"] = True
    first_any = first_text = None
    out = inp = None
    types = []
    try:
        with requests.post(f"{BASE}/v1/messages", headers=HDR, json=body, timeout=300, stream=True) as r:
            if r.status_code != 200:
                return {"err": f"HTTP {r.status_code}: {short(r.text, 200)}", "total": time.monotonic() - t0}
            for line in r.iter_lines():
                if not line or not line.startswith(b"data:"):
                    continue
                try:
                    ev = json.loads(line[5:])
                except ValueError:
                    continue
                t = ev.get("type")
                if t == "content_block_start":
                    types.append((ev.get("content_block") or {}).get("type"))
                if t == "content_block_delta":
                    now = time.monotonic() - t0
                    first_any = first_any if first_any is not None else now
                    if (ev.get("delta") or {}).get("type") == "text_delta" and first_text is None:
                        first_text = now
                if t == "message_start":
                    inp = ((ev.get("message") or {}).get("usage") or {}).get("input_tokens")
                if t == "message_delta":
                    out = (ev.get("usage") or {}).get("output_tokens", out)
    except Exception as e:
        return {"err": type(e).__name__, "total": time.monotonic() - t0}
    charge(model, {"input_tokens": inp, "output_tokens": out})
    return {"first_any": first_any, "first_text": first_text, "total": time.monotonic() - t0, "out": out, "inp": inp, "blocks": types}


def png(w, h, left, right):
    raw = b"".join(b"\x00" + (bytes(left) * (w // 2) + bytes(right) * (w - w // 2)) for _ in range(h))

    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                            + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")).decode()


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


def json_ok(t):
    t = (t or "").strip().strip("`").removeprefix("json").strip()
    try:
        return isinstance(json.loads(t), dict)
    except ValueError:
        return False


print(f"phase={args.phase} base={BASE} key_len={len(KEY)} budget={args.budget} now_utc={datetime.datetime.utcnow():%Y-%m-%d %H:%M}\n", flush=True)


def num(d, k):
    """/usage отдаёт числа строками, деньги — с «$» ("$0.628833"): приводим к float."""
    v = (d or {}).get(k) or 0
    return float(str(v).replace("$", "").replace(",", "").strip() or 0)


def monthly():
    try:
        r = requests.get(f"{BASE}/usage", headers={"x-api-key": KEY}, timeout=30,
                         params={"from": datetime.date.today().replace(day=1).isoformat(), "group_by": "model"})
        j = r.json()
        return {d.get("model"): d for d in j.get("data", [])}
    except Exception as e:
        return {"err": type(e).__name__}


# ------------------------------------------------------------------ accept
if args.phase == "accept":
    import anthropic, api_errors
    sdk = anthropic.Anthropic(api_key=KEY, base_url=BASE, max_retries=0, timeout=120)
    for m in MODELS:
        for name, bud in VARIANTS:
            r = call(m, "Отвечай коротко.", "Назови столицу Франции одним словом.", 3000, bud)
            rec = {"model": m, "variant": name, **{k: r.get(k) for k in ("err", "blocks", "think_chars", "out", "inp", "stop", "total", "usage_keys", "raw_keys")},
                   "text": short(r.get("text"), 60)}
            # то же через SDK бота и response_text
            try:
                kw = {"model": m, "max_tokens": 3000, "system": "Отвечай коротко.", "messages": [{"role": "user", "content": "Назови столицу Франции одним словом."}]}
                if bud:
                    kw["thinking"] = {"type": "enabled", "budget_tokens": bud}
                msg = sdk.messages.create(**kw)
                rec["sdk_blocks"] = [b.type for b in msg.content]
                rec["response_text"] = short(api_errors.response_text(msg), 60)
                rec["sdk_out"] = msg.usage.output_tokens
                charge(m, {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens})
            except Exception as e:
                rec["sdk_err"] = f"{type(e).__name__} {getattr(e, 'status_code', '')} {short(str(e), 120)}"
            OUT.append(rec)
            print(rec, flush=True)
            if over():
                break

# ------------------------------------------------------------------ latency
elif args.phase == "latency":
    for m in MODELS:
        runs = args.runs if m != "gemini-4-neon" else min(3, args.runs)
        for name, bud in VARIANTS:
            rs = [stream_call(m, SYSTEM, PROMPTS[0], 3000, bud) for _ in range(runs)]
            ok = [x for x in rs if not x.get("err")]
            med = lambda k: sorted(x[k] for x in ok if x.get(k) is not None)[len([x for x in ok if x.get(k) is not None]) // 2] if any(x.get(k) is not None for x in ok) else None
            rec = {"model": m, "variant": name, "runs": runs, "ok": len(ok), "errs": [x["err"] for x in rs if x.get("err")][:2],
                   "first_any_med": med("first_any"), "first_text_med": med("first_text"), "total_med": med("total"),
                   "total_all": [round(x["total"], 1) for x in ok], "out_all": [x.get("out") for x in ok], "blocks": ok[0].get("blocks") if ok else None}
            OUT.append(rec)
            print(rec, flush=True)
            if over():
                break
        if over():
            break

# ------------------------------------------------------------------ jsonimg
elif args.phase == "jsonimg":
    for m in MODELS:
        for name, bud in VARIANTS:
            js = [call(m, AUX_SYSTEM, AUX_USER, 2000, bud) for _ in range(3)]
            ims = {}
            for iname, img in (("red", RED), ("two", TWO)):
                r = call(m, "Отвечай коротко.", "Какого цвета (цветов) эта картинка? Одной фразой.", 2000, bud, image=img)
                ims[iname] = {"err": r.get("err"), "text": short(r.get("text"), 70), "out": r.get("out"), "empty": not (r.get("text") or "").strip()}
            rec = {"model": m, "variant": name, "json_ok": sum(json_ok(x.get("text")) for x in js), "json_of": 3,
                   "json_empty": sum(1 for x in js if not (x.get("text") or "").strip()), "json_errs": [x["err"] for x in js if x.get("err")][:1],
                   "json_out": [x.get("out") for x in js], "image": ims}
            OUT.append(rec)
            print(rec, flush=True)
            if over():
                break
        if over():
            break

# ------------------------------------------------------------------ dedup
elif args.phase == "dedup":
    import dedup_memory as dm, api_errors
    conn, tmp = dm.get_conn(False)
    try:
        groups = [g for g in dm.load_groups(conn, min_facts=20) if len(g.facts) <= 220]
    finally:
        conn.close()
        if tmp:
            os.unlink(tmp)
    picked = []
    for target in (60, 110):
        c = [g for g in groups if g not in picked]
        if c:
            picked.append(min(c, key=lambda g: abs(len(g.facts) - target)))
    print("группы:", [len(g.facts) for g in picked], "с профилем:", [bool(g.profile) for g in picked], flush=True)
    for gi, g in enumerate(picked):
        payload = {"profile": g.profile, "facts": g.facts} if g.profile else g.facts
        system = dm.SYSTEM_PROMPT_PROFILE if g.profile else dm.SYSTEM_PROMPT
        for name, bud in VARIANTS:
            r = call("gemini-4-hydrogen", system, json.dumps(payload, ensure_ascii=False), 8192 + 6000, bud)
            rec = {"group": gi, "before": len(g.facts), "variant": name, "seconds": round(r["total"], 1), "out": r.get("out"), "inp": r.get("inp"),
                   "err": r.get("err"), "stop": r.get("stop")}
            if not r.get("err"):
                data = api_errors.parse_json_lenient(r["text"], "{", label="bench")
                after = [f.strip() for f in (data or {}).get("facts", []) if isinstance(f, str) and f.strip()]
                b = set(g.facts)
                rec.update(json_ok=data is not None, after=len(after), truncated=r.get("stop") == "max_tokens",
                           verbatim=round(sum(1 for f in after if f in b) / len(after), 2) if after else None,
                           invented=sum(1 for f in after if f not in b and max(difflib.SequenceMatcher(None, f.lower(), x.lower()).ratio() for x in g.facts) < 0.45))
            OUT.append(rec)
            print(rec, flush=True)
            if over():
                break
        if over():
            break

# ------------------------------------------------------------------ price (~25k входа)
elif args.phase == "price":
    words = "стол окно река мост город чай книга дождь свет улица кошка лето холм ветер поезд берег лампа сад дверь облако хлеб гора лес песок".split()

    def make_ctx(seed):   # свой фон на каждый вызов: иначе неявный кэш пула занижает вход (в замере 2026-12-02 input_tokens падал до 2049)
        rnd = random.Random(seed)
        ctx = []
        while sum(len(x) for x in ctx) < 62000:
            ctx.append(" ".join(rnd.choice(words) for _ in range(rnd.randint(6, 14))).capitalize() + ".")
        return " ".join(ctx)
    before = monthly()
    rows = []
    for m in MODELS:
        for name, bud in VARIANTS:
            user = f"[журнал беседы, фон]\n{make_ctx(random.random())}\n\n{PROMPTS[3]}"
            b0 = (monthly().get(m) or {})
            r = call(m, SYSTEM, user, 4000, bud)
            time.sleep(3)   # /usage обновляется с задержкой
            a0 = (monthly().get(m) or {})
            num2 = num
            real = {k: round(num2(a0, k) - num2(b0, k), 6) for k in ("cost", "list_cost", "input_tokens", "output_tokens")}
            p = LIST[m]
            cost = DISCOUNT * ((r.get("inp") or 0) * p[0] + (r.get("out") or 0) * p[1]) / 1e6 if not r.get("err") else None
            rec = {"model": m, "variant": name, "inp": r.get("inp"), "out": r.get("out"), "seconds": round(r["total"], 1),
                   "cost_actual_est": round(cost, 4) if cost is not None else None, "empty": not (r.get("text") or "").strip(), "err": r.get("err"), "stop": r.get("stop"),
                   "usage_delta": real}
            rows.append(rec)
            OUT.append(rec)
            print(rec, flush=True)
            if over():
                break
        if over():
            break
    after = monthly()
    delta = {}
    for m in MODELS:
        b, a = before.get(m) or {}, after.get(m) or {}
        delta[m] = {k: round(num(a, k) - num(b, k), 6) for k in ("cost", "list_cost", "input_tokens", "output_tokens", "requests")}
    OUT.append({"usage_delta": delta})
    print("дельта /usage за фазу (cost — фактическое списание):", delta, flush=True)

# ------------------------------------------------------------------ blind
elif args.phase == "blind":
    items = []
    for qi, q in enumerate(PROMPTS):
        for m in [x for x in MODELS if x != "gemini-4-neon"]:
            for name, bud in VARIANTS:
                if over():
                    break
                r = call(m, SYSTEM, q, 3000, bud)
                items.append({"q": qi, "model": m, "variant": name, "text": r.get("text"), "err": r.get("err"), "out": r.get("out"), "total": round(r["total"], 1)})
                print(f"q{qi} {m} {name} {r['total']:.1f}s out={r.get('out')} {r.get('err') or ''}", flush=True)
    OUT = items
    rnd = random.Random(331)
    key = {}
    for qi in range(len(PROMPTS)):
        qs = [x for x in items if x["q"] == qi]
        rnd.shuffle(qs)
        for i, x in enumerate(qs):
            x["letter"] = chr(65 + i)
    md = ["# Слепая оценка: бюджет рассуждений Carbon/Hydrogen (issue #33)", "", "Оценка каждого ответа 0–2 (0 — плохо/не в характере, 1 — нормально, 2 — хорошо). Модель и вариант скрыты.", ""]
    for qi, q in enumerate(PROMPTS):
        md += [f"## Вопрос {qi + 1}", "", f"> {q}", ""]
        for x in sorted((y for y in items if y["q"] == qi), key=lambda y: y["letter"]):
            md += [f"**{x['letter']}.** {(x.get('text') or '(пусто)').strip()}", "", "| оценка 0–2 | |", "|---|---|", ""]
    print("BLIND_MD_BEGIN")
    print("\n".join(md))
    print("BLIND_MD_END")
    key = [{"q": x["q"], "letter": x["letter"], "model": x["model"], "variant": x["variant"], "out": x.get("out"), "total": x.get("total"), "empty": not (x.get("text") or "").strip()} for x in items]
    OUT = key

print(f"\nрасход по оценке (фактическое списание, 0.4 × лист): ${spent:.3f}")
print("THINK_JSON_BEGIN")
print(json.dumps(OUT, ensure_ascii=False))
print("THINK_JSON_END")
