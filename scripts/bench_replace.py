"""Замер кандидатов на замену Gemini 3.8 Flash / 4 Argon (issue #31), часть 2: лесенка запаса, слепые ответы, слияние фактов.

Запуск ВНУТРИ контейнера прода (ключ из env, в выводе только длина); ничего не пишет в БД (читает копию во временном файле):
    ssh <SSH_HOST> 'docker exec -i claudushka python3 -' < scripts/bench_replace.py > raw.txt
Вывод — человекочитаемая сводка + JSON между маркерами REPLACE_JSON_BEGIN/END. Тексты фактов людей НЕ печатаются:
только числа (сколько было/стало, доля дословных, время, токены). Слепые ответы диалога — выдуманные реплики, не данные людей.
Стоимость — центы (бюджет issue — до $1; скрипт сам останавливается, если оценка превысит BUDGET_USD).
"""
import os, sys, time, json, difflib, statistics
sys.path.insert(0, "/app")
import anthropic

BASE = (os.environ.get("ANTHROPIC_BASE_URL") or "https://router.apitoken.sale").rstrip("/")
KEY = os.environ.get("ANTHROPIC_API_KEY", "")
ac = anthropic.Anthropic(api_key=KEY, base_url=BASE, max_retries=0, timeout=240)
CAND = ["gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon"]
REF = "gpt-6-luna"
# Цена пула за 1M токенов (вход, выход) — apitoken.sale/docs#models на 2026-12-01 (со скидкой 50%, «pay»-колонка).
PRICE = {"gemini-4-hydrogen": (0.75, 3.75), "gemini-4-carbon": (2.0, 10.0), "gemini-4-neon": (1.5, 7.5),
         "gpt-6-luna": (0.05, 0.25)}
BUDGET_USD = 0.60
spent = 0.0
RES = {"ladder": [], "blind": [], "dedup": []}


def short(s, n=160):
    s = (s or "").replace("\n", " ").strip()
    return s[:n] + ("…" if len(s) > n else "")


def call(model, system, user, max_tokens):
    global spent
    t0 = time.monotonic()
    try:
        m = ac.messages.create(model=model, max_tokens=max_tokens, system=system,
                               messages=[{"role": "user", "content": user}])
    except Exception as e:
        return {"err": f"{getattr(e, 'status_code', '')} {short(str(e), 120)}", "total": time.monotonic() - t0}
    p = PRICE[model]
    spent += (m.usage.input_tokens * p[0] + m.usage.output_tokens * p[1]) / 1e6
    text = "".join(getattr(b, "text", "") for b in m.content if b.type == "text")
    return {"text": text, "total": time.monotonic() - t0, "inp": m.usage.input_tokens, "out": m.usage.output_tokens,
            "stop": m.stop_reason}


def over():
    if spent > BUDGET_USD:
        print(f"!! бюджет {BUDGET_USD}$ превышен ({spent:.3f}$) — останавливаюсь")
        return True
    return False


print(f"base={BASE} key_len={len(KEY)}\n")

# ---------- 1. Лесенка запаса: служебный JSON ----------
AUX_SYSTEM = "Ты извлекаешь факты. Ответь ТОЛЬКО JSON без пояснений и без markdown."
AUX_USER = ('Сообщение: «Меня зовут Пётр, я живу в Казани, работаю сварщиком, на выходных еду в Сочи».\n'
            'Верни {"facts": [строки долговременных фактов], "skip": [временное]}')
print("== Лесенка: max_tokens → служебный JSON (по 3 повтора на ступень)")
for m in CAND:
    for mt in (300, 600, 1000, 1500, 2000, 3000):
        runs = [call(m, AUX_SYSTEM, AUX_USER, mt) for _ in range(3)]
        ok = 0
        for r in runs:
            t = (r.get("text") or "").strip().strip("`").removeprefix("json").strip()
            try:
                ok += isinstance(json.loads(t), dict)
            except ValueError:
                pass
        rec = {"model": m, "max_tokens": mt, "json_ok": ok, "of": 3, "out": [r.get("out") for r in runs],
               "errs": sum(1 for r in runs if r.get("err"))}
        RES["ladder"].append(rec)
        print(f"  {m:20} max_tokens={mt:5} json_ok={ok}/3 out={rec['out']} err={rec['errs']}", flush=True)
        if over():
            break
        if ok == 3 and mt >= 600:
            break

# ---------- 2. Слепые ответы диалога ----------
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
print("\n== Слепые ответы диалога (6 вопросов × 3 кандидата + Luna как опорная)")
for qi, q in enumerate(PROMPTS):
    for m in CAND + [REF]:
        if over():
            break
        r = call(m, SYSTEM, q, 3000)
        RES["blind"].append({"q": qi, "model": m, "text": r.get("text"), "err": r.get("err"),
                             "total": round(r["total"], 2), "out": r.get("out")})
        print(f"  q{qi} {m:20} {r['total']:.1f}s out={r.get('out')} {r.get('err') or ''}", flush=True)

# ---------- 3. Слияние фактов как в автодедупе (без записи, тексты не печатаются) ----------
print("\n== Слияние фактов (SYSTEM_PROMPT из dedup_memory.py; группы из копии БД; печатаются только числа)")
import dedup_memory as dm
conn, tmp = dm.get_conn(False)
try:
    groups = [g for g in dm.load_groups(conn, min_facts=20) if len(g.facts) <= 220]
finally:
    conn.close()
    if tmp:
        os.unlink(tmp)
picked = []
for target in (25, 70, 150):
    c = [g for g in groups if g not in picked]
    if c:
        picked.append(min(c, key=lambda g: (abs(len(g.facts) - target), bool(g.profile) is False)))
print(f"  групп-кандидатов {len(groups)}, взято {len(picked)}: размеры {[len(g.facts) for g in picked]}, "
      f"с профилем {[bool(g.profile) for g in picked]}")


def verbatim_share(before, after):
    b = set(before)
    return round(sum(1 for f in after if f in b) / len(after), 2) if after else None


def invented(before, after):
    """Сколько итоговых фактов совсем не похожи ни на один исходный (difflib < 0.45) — признак выдумки."""
    n = 0
    for f in after:
        if f in before:
            continue
        if max(difflib.SequenceMatcher(None, f.lower(), x.lower()).ratio() for x in before) < 0.45:
            n += 1
    return n


for gi, g in enumerate(picked):
    payload = {"profile": g.profile, "facts": g.facts} if g.profile else g.facts
    system = dm.SYSTEM_PROMPT_PROFILE if g.profile else dm.SYSTEM_PROMPT
    for m in ["gemini-4-hydrogen", "gemini-4-neon"]:
        if over():
            break
        r = call(m, system, json.dumps(payload, ensure_ascii=False), 8192 + 4000)
        rec = {"group": gi, "model": m, "before": len(g.facts), "profile": bool(g.profile),
               "seconds": round(r["total"], 1), "inp": r.get("inp"), "out": r.get("out"), "err": r.get("err"),
               "stop": r.get("stop")}
        if not r.get("err"):
            import api_errors
            data = api_errors.parse_json_lenient(r["text"], "{", label="bench")
            after = [f.strip() for f in (data or {}).get("facts", []) if isinstance(f, str) and f.strip()]
            rec.update(json_ok=data is not None, after=len(after), verbatim=verbatim_share(g.facts, after),
                       invented=invented(g.facts, after) if after else None, truncated=r.get("stop") == "max_tokens")
        RES["dedup"].append(rec)
        print(f"  группа{gi} {m:20} {rec}", flush=True)

print(f"\nрасход по оценке (по ценам пула): ${spent:.3f}")
print("REPLACE_JSON_BEGIN")
print(json.dumps(RES, ensure_ascii=False))
print("REPLACE_JSON_END")
