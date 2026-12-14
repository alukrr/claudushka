"""Замер служебных вызовов: Claude Haiku 5.5 (сейчас DEFAULT_MODEL_ID) против Gemini 3.1 Flash-Lite у Google (`lite`).

Замер, не фича: код бота не меняется, рабочая база не пишется, usage_log не пишется. Вопрос Алексея (2026-12-14): переводить ли
служебку на Flash-Lite, если по листу он в 2,5–3 раза дороже Haiku ($0.25/$1.50 против $0.10/$0.50 за 1M), — сравнить время,
цену и качество на одних и тех же запросах.

Как устроено. Скрипт импортирует bot.py контейнера и зовёт НАСТОЯЩИЕ функции бота (should_search, _extract_private_raw,
extract_all_participants_memory, generate_captcha_question, check_captcha_answer, _rewrite_prompt) и настоящие сборщики входа
(build_abuse_payload, build_activity_input, build_reaction_input) — промпты не копируются. `bot.sync_create` подменяется: вызов уходит
в выбранную модель через `kwargs_for_model` + `_messages_create` (тот же путь, что звено фолбэка Haiku → Lite), время и токены пишутся
в отчёт, в usage_log — ничего. Перевод «нарисуй» (draw_translate) живёт внутри большого хендлера — его system скопирован ниже.

База: снимок /app/data/claudushka.db (sqlite backup API, исходник только читается) → отдельная копия в /tmp на каждую модель
(групповое извлечение пишет факты в копию — так видно, ЧТО модель записала бы; копии удаляются в конце). Реальные данные: личные треды
(--private N самых длинных), группы (--groups N самых активных за 30 дней): извлечение памяти, проверка травли, активности, реакции.
Синтетика: решение «искать?» (с ожидаемым ответом), перевод промпта рисования, переписывание промпта, капча.

Запуск — внутри контейнера, где есть ключи и база (прод, только чтение; или стенд с копией базы):

    ssh <SSH_HOST> 'docker exec -i claudushka python3 - --dry' < scripts/bench_service.py
    ssh <SSH_HOST> 'docker exec -i claudushka python3 - --list-models' < scripts/bench_service.py
    ssh <SSH_HOST> 'docker exec -i claudushka python3 - --runs 2' < scripts/bench_service.py | tee bench-service.txt

Флаги: --runs N (2, синтетика и реальные — по N раз на модель)  --private N (4)  --groups N (4)  --only task1,task2  --budget $ (1.0)
--show (печатать ответы на РЕАЛЬНЫХ данных — факты о людях; по умолчанию только счётчики)  --dry (план, без вызовов)  --list-models.
Вывод: строка на вызов, сводка по задачам (медиана/p90 времени, цена, согласие с ожидаемым или между моделями), прогноз месячной цены
служебки по usage_log за 30 дней, BENCH_JSON_BEGIN/END.
"""
import argparse, asyncio, json, os, shutil, sqlite3, statistics, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, "/app")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "bench")

ap = argparse.ArgumentParser()
ap.add_argument("--runs", type=int, default=2)
ap.add_argument("--private", type=int, default=4)
ap.add_argument("--groups", type=int, default=4)
ap.add_argument("--only", default="")
ap.add_argument("--budget", type=float, default=1.0)
ap.add_argument("--show", action="store_true")
ap.add_argument("--dry", action="store_true")
ap.add_argument("--list-models", action="store_true")
ap.add_argument("--db", default="/app/data/claudushka.db")
A = ap.parse_args()

import bot  # noqa: E402
import db  # noqa: E402
import api_errors  # noqa: E402

HAIKU = bot.MODELS["haiku"]["id"]
LITE = bot.MODELS["lite"]["id"]
LANES = {"haiku": HAIKU, "lite": LITE}
ONLY = {t for t in A.only.split(",") if t}


def want(task: str) -> bool:
    return not ONLY or task in ONLY


# ---------- список моделей Google (проверка id) ----------
if A.list_models:
    import requests
    key = os.environ.get("GEMINI_API_KEY", "")
    print(f"GEMINI_API_KEY: {'есть' if key else 'НЕТ'} (длина {len(key)})")
    url, names, token = "https://generativelanguage.googleapis.com/v1beta/models", [], ""
    while True:
        r = requests.get(url, headers={"x-goog-api-key": key}, params={"pageSize": 1000, **({"pageToken": token} if token else {})}, timeout=30)
        r.raise_for_status()
        js = r.json()
        names += [m.get("name", "") + "  " + ",".join(m.get("supportedGenerationMethods") or []) for m in js.get("models", [])]
        token = js.get("nextPageToken") or ""
        if not token:
            break
    for n in sorted(names):
        if any(w in n for w in ("lite", "banana", "image", "flash", "argon", "neon")):
            print(" ", n)
    print(f"всего моделей: {len(names)}; в боте: lite={bot.MODELS['lite']['api_model']}, banana3={bot.BANANA3_MODEL}, banana={bot.BANANA_MODEL}")
    sys.exit(0)

# ---------- снимок базы ----------
SRC = Path(A.db)
TMP = Path(tempfile.mkdtemp(prefix="bench_service_"))
import atexit  # noqa: E402
atexit.register(shutil.rmtree, TMP, True)   # копии базы с личными данными не остаются в /tmp контейнера даже при падении
SNAP = TMP / "snap.db"
src = sqlite3.connect(f"file:{SRC}?mode=ro", uri=True)
dst = sqlite3.connect(SNAP)
src.backup(dst)
src.close()
dst.close()
db.DB_PATH = SNAP

# ---------- синтетика ----------
# (текст, reply_context, нужен ли поиск)
SEARCH_CASES = [
    ("какой сейчас курс евро к рублю?", "", True),
    ("погода в Люнебурге на выходных", "", True),
    ("кто выиграл вчерашний матч Бавария — Дортмунд?", "", True),
    ("цена биткоина сегодня", "", True),
    ("что там с выборами в Нидерландах, уже посчитали?", "", True),
    ("загугли, когда выходит новый сезон Severance", "", True),
    ("слышали, Deutsche Bahn опять бастует? до какого числа?", "", True),
    ("сколько сейчас стоит Deutschlandticket?", "", True),
    ("какие свежие новости про ИИ-регулирование в ЕС?", "", True),
    ("проверь, правда ли что Python 3.15 уже вышел", "", True),
    ("как дела, Клодушка?", "", False),
    ("ахаха, ну ты и выдала", "Я бы на твоём месте не спорила с котом.", False),
    ("Петя опять опоздал, как обычно", "", False),
    ("расскажи анекдот про программистов", "", False),
    ("напиши стишок на день рождения маме", "", False),
    ("ты вообще за кого, за кошек или за собак?", "", False),
    ("сколько будет 17 умножить на 23?", "", False),
    ("объясни, как работает TCP handshake", "", False),
    ("мне кажется, ты не права", "Земля круглая, это давно доказано.", False),
    ("доброе утро всем ☕", "", False),
    ("переведи на немецкий: я опоздаю на 10 минут", "", False),
    ("ну и кто тут самый умный?", "", False),
]
DRAW_CASES = [
    "кота в космическом шлеме на фоне Сатурна",
    "Клодушку в виде рыжей лисы с ноутбуком",
    "наш чат как экипаж пиратского корабля, акварель",
    "закат над Эльбой в Гамбурге, фотореализм",
    "дракона, который пьёт кофе в берлинском кафе",
    "смешного ежа-DevOps, который чинит сервер",
]
DRAW_SYSTEM = (   # копия system из _draw_and_send_impl (label draw_translate)
    "Convert the user's image request to a direct English image-generation prompt. "
    "Always start with 'Create a picture of ' or 'A photo of ' or 'An illustration of '. "
    "Be concise and concrete. Return ONLY the final prompt, no explanations."
)
REWRITE_CASES = [
    "a cat astronaut saturn helmet",
    "кот космонавт",
    "pirate ship crew friends watercolor",
]
CAPTCHA_GEN_CASES = ["привет всем!", "Hello, is this the right group?", "Hallo zusammen, ich bin neu hier"]
CAPTCHA_CHECK_CASES = [
    ("Закончи поговорку: тише едешь — ...", "дальше будешь", True),
    ("Закончи поговорку: тише едешь — ...", "asdkjh qwe", False),
    ("Что общего между облаком и Amazon?", "и то и другое хранит данные, AWS это облако", True),
    ("Name a programming language named after a snake", "Python", True),
    ("Name a programming language named after a snake", "Click here to claim your prize: http://x.example", False),
]

# ---------- реальные данные ----------
def top_private(n: int) -> list[int]:
    return [t["user_id"] for t in sorted(db.backfill_threads(), key=lambda t: -t["rows"])[:n]]


def top_groups(n: int) -> list[int]:
    c = db.get_conn()
    since = int(time.time()) - 30 * 86400
    rows = c.execute("SELECT chat_id, COUNT(*) n FROM group_messages WHERE hidden = 0 AND timestamp >= ? AND is_bot = 0 "
                     "GROUP BY chat_id ORDER BY n DESC LIMIT ?", (since, n)).fetchall()
    c.close()
    return [r["chat_id"] for r in rows]


# ---------- вызов модели с учётом ----------
RECS: list[dict] = []
SPENT = [0.0]
CUR = {"lane": None, "task": None, "case": None, "run": 0}


class BudgetStop(BaseException):
    pass


def _cost(model_used: str, resp) -> tuple[float, dict]:
    u = getattr(resp, "usage", None)
    if u is None:
        return 0.0, {}
    inp, out = u.input_tokens or 0, u.output_tokens or 0
    cw = getattr(u, "cache_creation_input_tokens", 0) or 0
    cr = getattr(u, "cache_read_input_tokens", 0) or 0
    return bot.calc_llm_cost(model_used, inp, out, cw, 0, cr), {"in": inp, "out": out, "cw": cw, "cr": cr}


def bench_sync_create(**kwargs):
    """Подмена bot.sync_create: тот же контракт (kwargs как у бота), модель — CUR['lane'], без фолбэка и без usage_log."""
    label = kwargs.pop("label", "aux")
    kwargs.pop("max_hops", None)
    if SPENT[0] >= A.budget:
        raise BudgetStop(f"бюджет ${A.budget} исчерпан")
    target = LANES[CUR["lane"]]
    kw = bot.kwargs_for_model(kwargs, target)
    rec = {"task": CUR["task"], "case": CUR["case"], "run": CUR["run"], "lane": CUR["lane"], "label": label, "max_tokens": kw.get("max_tokens")}
    t0 = time.perf_counter()
    try:
        resp = bot._messages_create(bot.claude_client, kw)
    except Exception as e:
        rec.update(sec=round(time.perf_counter() - t0, 2), error=f"{type(e).__name__}: {str(e)[:200]}", cost=0.0)
        RECS.append(rec)
        raise
    rec["sec"] = round(time.perf_counter() - t0, 2)
    cost, tok = _cost(bot._billed_model(target, resp), resp)
    SPENT[0] += cost
    rec.update(cost=cost, **tok, stop=getattr(resp, "stop_reason", None), text=bot.response_text(resp),
               truncated=bool(api_errors.was_truncated(resp)))
    RECS.append(rec)
    return resp


bot.sync_create = bench_sync_create   # aux_create зовёт sync_create по имени модуля — подмена работает и для async-путей


def run_case(task: str, case, fn):
    """fn() — вызов функции бота; возвращает итог (для сравнения). Ошибка модели — в запись, дальше."""
    CUR.update(task=task, case=case)
    try:
        out = fn()
        if asyncio.iscoroutine(out):
            out = asyncio.run(out)
    except BudgetStop:
        raise
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    if RECS and RECS[-1]["task"] == task and RECS[-1]["case"] == case and RECS[-1]["lane"] == CUR["lane"]:
        RECS[-1]["outcome"] = out
    return out


def mem_ids(conn) -> tuple[int, int]:
    m = conn.execute("SELECT COALESCE(MAX(id), 0) FROM memory").fetchone()[0]
    try:
        p = conn.execute("SELECT COALESCE(MAX(id), 0) FROM profile_proposals").fetchone()[0]
    except sqlite3.OperationalError:
        p = 0
    return m, p


def group_extract(chat_id: int):
    c = db.get_conn()
    m0, p0 = mem_ids(c)
    c.close()
    bot.extract_all_participants_memory(chat_id)
    c = db.get_conn()
    facts = [r[0] for r in c.execute("SELECT fact FROM memory WHERE id > ?", (m0,)).fetchall()]
    try:
        props = c.execute("SELECT COUNT(*) FROM profile_proposals WHERE id > ?", (p0,)).fetchone()[0]
    except sqlite3.OperationalError:
        props = 0
    # Откат записанного: следующий прогон той же модели должен видеть ту же базу.
    c.execute("DELETE FROM memory WHERE id > ?", (m0,))
    try:
        c.execute("DELETE FROM profile_proposals WHERE id > ?", (p0,))
    except sqlite3.OperationalError:
        pass
    c.commit()
    c.close()
    return {"facts": facts, "profile_proposals": props}


def plan() -> list[tuple]:
    """[(task, case, fn, expected)] — одинаковый для обеих моделей."""
    P = []
    if want("should_search"):
        for i, (t, rc, exp) in enumerate(SEARCH_CASES):
            P.append(("should_search", i, (lambda t=t, rc=rc: bot.should_search(t, rc)), exp))
    if want("draw_translate"):
        for i, t in enumerate(DRAW_CASES):
            P.append(("draw_translate", i, (lambda t=t: bot.response_text(bench_sync_create(
                label="draw_translate", model=bot.DEFAULT_MODEL_ID, **bot.aux_params(), max_tokens=bot.out_tokens(bot.DEFAULT_MODEL_ID, 200),
                system=DRAW_SYSTEM, messages=[{"role": "user", "content": t}]))), None))
    if want("image_prompt_rewrite"):
        for i, t in enumerate(REWRITE_CASES):
            P.append(("image_prompt_rewrite", i, (lambda t=t: bot._rewrite_prompt(t)), None))
    if want("captcha_gen"):
        for i, t in enumerate(CAPTCHA_GEN_CASES):
            P.append(("captcha_gen", i, (lambda t=t: bot.generate_captcha_question(t)), None))
    if want("captcha_check"):
        for i, (q, a, exp) in enumerate(CAPTCHA_CHECK_CASES):
            P.append(("captcha_check", i, (lambda q=q, a=a: bot.check_captcha_answer(q, a)), exp))
    if want("extract_memory"):
        for uid in top_private(A.private):
            rows = db.get_conversation_rows(uid, bot.MEMORY_EXTRACT_EVERY * 2)
            msgs = [{"role": r["role"], "content": r["content"]} for r in rows]
            P.append(("extract_memory", f"u{uid}", (lambda uid=uid, msgs=msgs: (lambda f, u: {"facts": f, "profile_updates": len(u)})(
                *bot._extract_private_raw(uid, msgs))), None))
    groups = top_groups(A.groups)
    for cid in groups:
        if want("extract_chat_memory"):
            P.append(("extract_chat_memory", f"c{cid}", (lambda cid=cid: group_extract(cid)), None))
        entries = db.get_group_transcript(cid, max(bot.ACTIVITY_TRANSCRIPT_LINES, bot.REACTION_TRANSCRIPT_LINES, 12))
        if want("activity_check"):
            payload = bot.build_activity_input(entries[-bot.ACTIVITY_TRANSCRIPT_LINES:])
            if payload:
                P.append(("activity_check", f"c{cid}", (lambda payload=payload, cid=cid: bot._json_flag(bot.response_text(bench_sync_create(
                    label="activity_check", model=bot.DEFAULT_MODEL_ID, **bot.aux_params(), max_tokens=bot.out_tokens(bot.DEFAULT_MODEL_ID, 60),
                    system=bot._ACTIVITY_SYSTEM, messages=[{"role": "user", "content": payload}])), "say", f"bench activity {cid}")), None))
        if want("reaction_check"):
            ent = entries[-bot.REACTION_TRANSCRIPT_LINES:]
            reactions = db.get_reactions_for(cid, [e.get("tg_id") for e in ent])
            payload, kept = bot.build_reaction_input(ent, bot.REACTION_CHOICES, bot.persona_tone(cid), reactions, None)
            if kept:
                def _react(payload=payload, kept=kept, cid=cid):
                    text = bot.response_text(bench_sync_create(
                        label="reaction_check", model=bot.DEFAULT_MODEL_ID, **bot.aux_params(), max_tokens=bot.out_tokens(bot.DEFAULT_MODEL_ID, 60),
                        system=bot._REACTION_SYSTEM, messages=[{"role": "user", "content": payload}]))
                    ch = bot.parse_reaction_choice(text, kept, bot.REACTION_CHOICES, set(), set(), cid, label="bench reaction")
                    return None if not ch else f"{kept.index(ch[0]) + 1}:{ch[1]}"
                P.append(("reaction_check", f"c{cid}", _react, None))
        if want("abuse_check"):
            humans = [i for i, e in enumerate(entries) if not e["is_bot"] and (e["text"] or "").strip()]
            for i in humans[-3:]:
                ctx = [{"is_bot": e["is_bot"], "text": e["text"] or ""} for e in entries[max(0, i - 6):i]]
                payload = bot.build_abuse_payload(ctx, entries[i]["text"])
                P.append(("abuse_check", f"c{cid}m{entries[i]['id']}", (lambda payload=payload, cid=cid: bot._json_verdict(bot.response_text(bench_sync_create(
                    label="abuse_check", model=bot.DEFAULT_MODEL_ID, **bot.aux_params(), max_tokens=bot.out_tokens(bot.DEFAULT_MODEL_ID, 80),
                    system=bot._ABUSE_SYSTEM, messages=[{"role": "user", "content": payload}])), "abuse", f"bench abuse {cid}")[0]), None))
    return P


REAL = {"extract_memory", "extract_chat_memory", "activity_check", "reaction_check", "abuse_check"}


def short(v, task) -> str:
    if task in REAL and not A.show:
        if isinstance(v, dict) and "facts" in v:
            return f"фактов {len(v['facts'])}" + (f", профиль {v.get('profile_updates', v.get('profile_proposals'))}" if v.get('profile_updates') or v.get('profile_proposals') else "")
        return str(v) if isinstance(v, (bool, type(None))) or task == "reaction_check" else "…"
    s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
    return s.replace("\n", " ")[:160]


def main():
    P = plan()
    print(f"Снимок базы: {SNAP} ({SNAP.stat().st_size // 1024} КБ). Haiku={HAIKU}, Lite={LITE} (api {bot.MODELS['lite']['api_model']}). "
          f"Ключи: CLAUDE {'да' if os.environ.get('CLAUDE_API_KEY') else 'НЕТ'}, GEMINI {'да' if os.environ.get('GEMINI_API_KEY') else 'НЕТ'}")
    counts = {}
    for t, *_ in P:
        counts[t] = counts.get(t, 0) + 1
    print(f"План: {counts}; × {A.runs} прогона × 2 модели = {sum(counts.values()) * A.runs * 2} вызовов; бюджет ${A.budget}")
    if A.dry:
        return
    try:
        for lane in ("haiku", "lite"):
            work = TMP / f"{lane}.db"
            shutil.copy(SNAP, work)
            db.DB_PATH = work
            CUR["lane"] = lane
            for run in range(1, A.runs + 1):
                CUR["run"] = run
                for task, case, fn, exp in P:
                    out = run_case(task, case, fn)
                    r = RECS[-1] if RECS and RECS[-1]["task"] == task and RECS[-1]["case"] == case else {}
                    ok = "" if exp is None else (" ✓" if (bool(out) if not isinstance(out, dict) else False) == exp else " ✗")
                    print(f"[{lane} r{run}] {task:20s} {str(case):14s} {r.get('sec', '-'):>5}s in={r.get('in', '-')} out={r.get('out', '-')} "
                          f"${r.get('cost', 0):.5f}{ok}  {r.get('error') or short(out, task)}", flush=True)
    except BudgetStop as e:
        print(f"СТОП: {e}")
    summary()


def summary():
    print("\n=== Сводка (по листу, без наценки +10%) ===")
    tasks = sorted({r["task"] for r in RECS})
    print(f"{'задача':22s} {'модель':6s} {'n':>3s} {'ошиб':>4s} {'медиана,с':>9s} {'p90,с':>6s} {'$ всего':>9s} {'$ за вызов':>10s} {'вход':>7s} {'выход':>6s}")
    for t in tasks:
        for lane in ("haiku", "lite"):
            rs = [r for r in RECS if r["task"] == t and r["lane"] == lane]
            if not rs:
                continue
            secs = sorted(r["sec"] for r in rs if "error" not in r)
            n_err = sum(1 for r in rs if "error" in r)
            cost = sum(r.get("cost", 0) for r in rs)
            med = statistics.median(secs) if secs else 0
            p90 = secs[min(len(secs) - 1, int(len(secs) * 0.9))] if secs else 0
            ins = statistics.mean([r.get("in", 0) for r in rs if "error" not in r] or [0])
            outs = statistics.mean([r.get("out", 0) for r in rs if "error" not in r] or [0])
            print(f"{t:22s} {lane:6s} {len(rs):3d} {n_err:4d} {med:9.2f} {p90:6.2f} {cost:9.5f} {cost / max(1, len(rs)):10.6f} {ins:7.0f} {outs:6.0f}")
    # Точность там, где ответ известен
    for task, cases in (("should_search", [c[2] for c in SEARCH_CASES]), ("captcha_check", [c[2] for c in CAPTCHA_CHECK_CASES])):
        for lane in ("haiku", "lite"):
            rs = [r for r in RECS if r["task"] == task and r["lane"] == lane and "outcome" in r]
            if rs:
                good = sum(1 for r in rs if (bool(r["outcome"]) if not isinstance(r["outcome"], dict) else None) == cases[r["case"]])
                print(f"точность {task} {lane}: {good}/{len(rs)}")
    # Согласие моделей на реальных данных (первый прогон)
    for task in ("activity_check", "reaction_check", "abuse_check"):
        h = {r["case"]: r.get("outcome") for r in RECS if r["task"] == task and r["lane"] == "haiku" and r["run"] == 1}
        l = {r["case"]: r.get("outcome") for r in RECS if r["task"] == task and r["lane"] == "lite" and r["run"] == 1}
        both = [c for c in h if c in l]
        if both:
            print(f"согласие {task}: {sum(1 for c in both if h[c] == l[c])}/{len(both)}; да у haiku {sum(1 for c in both if h[c])}, у lite {sum(1 for c in both if l[c])}")
    for task in ("extract_memory", "extract_chat_memory"):
        for lane in ("haiku", "lite"):
            rs = [r for r in RECS if r["task"] == task and r["lane"] == lane and isinstance(r.get("outcome"), dict) and "facts" in r["outcome"]]
            if rs:
                nf = [len(r["outcome"]["facts"]) for r in rs]
                bad = sum(1 for r in RECS if r["task"] == task and r["lane"] == lane and (r.get("truncated") or "error" in r or not (r.get("text") or "").strip()))
                print(f"{task} {lane}: фактов в среднем {statistics.mean(nf):.1f} (всего {sum(nf)}), обрезано/пусто/ошибка {bad}")
    forecast()
    print("\nBENCH_JSON_BEGIN")
    keep = [{k: v for k, v in r.items() if A.show or r["task"] not in REAL or k not in ("text", "outcome")} for r in RECS]
    print(json.dumps(keep, ensure_ascii=False, default=str))
    print("BENCH_JSON_END")
    print(f"Потрачено по листу: ${SPENT[0]:.4f}")


def forecast():
    """Месячная цена служебки по usage_log за 30 дней: токены служебных меток Haiku → цена Haiku и цена Lite (выход пересчитан по замеренному
    отношению out_lite/out_haiku на той же задаче, если замер есть)."""
    c = sqlite3.connect(SNAP)
    since = int(time.time()) - 30 * 86400
    rows = c.execute("SELECT label, COUNT(*), SUM(input), SUM(output), SUM(cache_read), SUM(cache_write), SUM(cost_usd) FROM usage_log "
                     "WHERE kind = 'llm' AND model = ? AND ts >= ? GROUP BY label ORDER BY SUM(cost_usd) DESC", (HAIKU, since)).fetchall()
    first = c.execute("SELECT MIN(ts) FROM usage_log WHERE kind = 'llm' AND model = ? AND ts >= ?", (HAIKU, since)).fetchone()[0]
    c.close()
    # Haiku стала служебной моделью 2026-12-11 (v3.0.0): строк может быть всего за несколько дней — пересчитываем на 30.
    days = max(1.0, (time.time() - first) / 86400) if first else 30.0
    scale = 30.0 / days
    if not rows:
        print("\nПрогноз: в usage_log нет строк Haiku за 30 дней")
        return
    dialog = {"dialog", "activity", "dev", "safety_scan", "daily_review", "forget", "web_search"}   # ответы модели чата, не служебка
    hp, lp = bot.MODELS["haiku"], bot.MODELS["lite"]
    print(f"\n=== Прогноз на 30 дней по usage_log: Haiku-строки за {days:.1f} дн. × {scale:.1f}; лист без наценки ===")
    print(f"{'метка':26s} {'вызовов':>7s} {'вход':>9s} {'выход':>8s} {'$ Haiku':>8s} {'$ Lite':>8s}")
    th = tl = 0.0
    for label, n, inp, out, cr, cw, usd in rows:
        inp, out, cr, cw = inp or 0, out or 0, cr or 0, cw or 0
        base = label.removesuffix("_fallback").removesuffix("_refused")
        mh = [r for r in RECS if r["label"] == base and r["lane"] == "haiku" and "error" not in r]
        ml = [r for r in RECS if r["label"] == base and r["lane"] == "lite" and "error" not in r]
        ratio = (statistics.mean([r["out"] for r in ml]) / max(1, statistics.mean([r["out"] for r in mh]))) if mh and ml else 1.0
        h = (inp * hp["in"] + cr * hp["in"] * hp["cache_read_mult"] + cw * hp["in"] * hp["cache_write_5m_mult"] + out * hp["out"]) / 1e6
        l = ((inp + cr + cw) * lp["in"] + out * ratio * lp["out"]) / 1e6   # у Lite кэш неявный и не гарантирован — консервативно полный вход
        mark = "  (диалог free — не служебка)" if base in dialog else ""
        h, l = h * scale, l * scale
        if not mark:
            th, tl = th + h, tl + l
        print(f"{label:26s} {round(n * scale):7d} {round((inp + cr + cw) * scale):9d} {round(out * scale):8d} {h:8.3f} {l:8.3f}  (выход Lite ×{ratio:.2f}){mark}")
    print(f"ИТОГО служебка за 30 дней: Haiku ${th:.2f}, Lite ≈ ${tl:.2f} (×{tl / th if th else 0:.1f})")


main()
