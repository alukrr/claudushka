"""Прогон цепочки фолбэка вживую НА СТЕНДЕ (docs/claude/staging-checklist-fallback-chain.md, issue #5). Не для прода и не для pytest.

Запуск (из каталога стенда, контейнер тестового бота; отдельный процесс, ходит в настоящий пул и к Google по ключам из .env.test):
    docker cp scripts/stand_fallback_chain.py claudushka-test:/tmp/ && docker exec claudushka-test python3 /tmp/stand_fallback_chain.py two-hops
Сценарии:
    two-hops   — несуществующая модель пула (404) → Flash у Google с НЕВЕРНЫМ ключом (400 «API key not valid») → GPT Terra. Цепочку и ключ
                 подменяем только в этом процессе; бот стенда не трогаем.
    google-key — модель чата /flash_g с неверным ключом Google → Flash пула (если жив; иначе дальше Terra).
    carbon-neon — (#32) Carbon недоступен (404) → настоящий Neon пула.
    carbon-neon-sol — (#34) Carbon 404 → Neon (синтетический 529) → Sol: параметры каждого звена, без 400.
    hydrogen-control — (#34) Hydrogen на группе ~100 фактов: 3 вызова без thinking и 3 с ним (токены/время).
    voice      — (#32) голос: Google Flash-Lite, затем с неверным ключом Google — Hydrogen пула (файл STAND_VOICE).
    real       — просто вызов STAND_MODEL (по умолчанию gemini-4-carbon) как есть: нормальный путь для сравнения времени.
Печатает: по звеньям (по логу FALLBACK), модель ответа, время, последние строки usage_log (метка *_fallback). Тексты алертов админам в
этом процессе уходят в лог («бот ещё не поднят») — их видно в выводе. Расход — копейки со счёта пула/Google.
"""
import asyncio
import logging
import os
import sys
import time

sys.path.insert(0, "/app")
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
import api_errors  # noqa: E402
import bot  # noqa: E402
import db  # noqa: E402

CHAT = int(os.environ.get("STAND_CHAT", "-1"))   # чат для учёта расхода в usage_log стенда (любой отрицательный id)
HI = [{"role": "user", "content": "Ответь одним словом: привет."}]


async def ask(model: str):
    bot.usage_ctx.set((CHAT, "group", None))
    t0 = time.monotonic()
    try:
        r = await bot.call_claude(None, CHAT, label="stand_chain", usage_label="dialog", model=model,
                                  max_tokens=bot.out_tokens(model, 60), system="Ты бот. Отвечай кратко.", messages=HI)
        print(f"ОТВЕТ model={r.model!r} текст={api_errors.response_text(r)[:80]!r} за {time.monotonic() - t0:.1f} с")
    except Exception as e:  # noqa: BLE001
        print(f"ОШИБКА {type(e).__name__} HTTP {getattr(e, 'status_code', None)} за {time.monotonic() - t0:.1f} с: {str(e)[:200]}")


def tail():
    c = db.get_conn()
    try:
        for r in c.execute("SELECT ts, label, model, input, output, cost_usd FROM usage_log WHERE chat_id = ? ORDER BY ts DESC LIMIT 3", (CHAT,)):
            print("usage_log:", tuple(r))
    finally:
        c.close()


def main():
    scenario = sys.argv[1] if len(sys.argv) > 1 else "two-hops"
    bot._fallback_until.clear()
    if scenario == "two-hops":
        bot.GEMINI_API_KEY = "bad-key-for-stand-test"
        ghost = "gemini-9-nonexistent"
        bot.FALLBACK_CHAINS[ghost] = ("google-direct/gemini-3.8-flash", "gpt-6.1-terra")
        print("цепочка:", bot.fallback_chain(ghost), "(ключ Google подменён на неверный)")
        asyncio.run(ask(ghost))
    elif scenario == "google-key":
        bot.GEMINI_API_KEY = "bad-key-for-stand-test"
        m = bot.MODELS["flash_g"]["id"]
        print("цепочка:", bot.fallback_chain(m))
        asyncio.run(ask(m))
    elif scenario == "carbon-neon":
        # issue #32: Carbon (дефолт paid) недоступен (404, несуществующая модель с цепочкой Carbon) → НАСТОЯЩИЙ Neon пула → ответ.
        ghost = "gemini-9-nonexistent"
        bot.FALLBACK_CHAINS[ghost] = bot.FALLBACK_CHAINS[bot.MODELS["carbon"]["id"]]
        print("цепочка:", bot.fallback_chain(ghost))
        asyncio.run(ask(ghost))
        bot._fallback_until.pop(ghost, None)
    elif scenario == "carbon-neon-sol":
        # issue #34: Carbon 404 → настоящий Neon пула, Neon «падает» (синтетический 529) → настоящий Sol. Печатает параметры КАЖДОГО звена:
        # thinking у Neon есть (1024), у Sol нет; 400 быть не должно.
        import anthropic, httpx2
        ghost = "gemini-9-nonexistent"
        bot.FALLBACK_CHAINS[ghost] = bot.FALLBACK_CHAINS[bot.MODELS["carbon"]["id"]]
        orig = bot._messages_create

        def spy(sdk, kw):
            print(f"  звено {kw['model']}: thinking={kw.get('thinking')} max_tokens={kw.get('max_tokens')}")
            if kw["model"] == bot.MODELS["neon"]["id"]:
                raise anthropic.APIStatusError("synthetic overload", response=httpx2.Response(529, request=httpx2.Request("POST", "http://x")), body=None)
            return orig(sdk, kw)
        bot._messages_create = spy
        print("цепочка:", bot.fallback_chain(ghost))
        asyncio.run(ask(ghost))
        bot._messages_create = orig
    elif scenario == "hydrogen-control":
        # issue #34: поддержка пула говорит, что thinking у Hydrogen рассуждения не меняет — контрольный замер: 3 вызова с параметром и 3 без, одна группа из копии БД.
        import json as _json, dedup_memory as dm
        conn, tmp = dm.get_conn(False)
        gs = [g for g in dm.load_groups(conn, min_facts=20) if len(g.facts) <= 140]
        conn.close()
        if tmp:
            os.unlink(tmp)
        g = min(gs, key=lambda x: abs(len(x.facts) - 100))
        print("группа фактов:", len(g.facts))
        payload = _json.dumps({"profile": g.profile, "facts": g.facts} if g.profile else g.facts, ensure_ascii=False)
        system = dm.SYSTEM_PROMPT_PROFILE if g.profile else dm.SYSTEM_PROMPT
        m = bot.SERVICE_MODELS["hydrogen"]["id"]
        for name, extra in (("без thinking", {}), ("thinking 1024", {"thinking": {"type": "enabled", "budget_tokens": 1024}})):
            for i in range(3):
                t0 = time.monotonic()
                r = bot.client_noretry.messages.create(model=m, max_tokens=8192 + 3000, system=system, messages=[{"role": "user", "content": payload}], **extra)
                print(f"  {name} #{i + 1}: {time.monotonic() - t0:.1f} с, выход {r.usage.output_tokens}, stop={r.stop_reason}")
        return
    elif scenario == "voice":
        # issue #32: голос. 1) Google жив — ответ Flash-Lite у Google; 2) ключ Google неверный — запасной путь Hydrogen пула.
        # Файл — STAND_VOICE (ogg/opus с речью; по умолчанию /app/data/voice-32.ogg).
        path = os.environ.get("STAND_VOICE", "/app/data/voice-32.ogg")
        data = open(path, "rb").read()
        bot.usage_ctx.set((CHAT, "group", None))
        for name, key in (("Google (основной)", bot.GEMINI_API_KEY), ("ключ Google неверный → пул Hydrogen", "bad-key-for-stand-test")):
            bot.GEMINI_API_KEY = key
            bot._audio_direct_down_until = 0.0
            t0 = time.monotonic()
            text = asyncio.run(bot._transcribe_audio_gemini(data, "audio/ogg"))
            print(f"[{name}] за {time.monotonic() - t0:.1f} с: {text!r}")
        c = db.get_conn()
        try:
            for r in c.execute("SELECT label, model, input, output, thinking, cost_usd FROM usage_log WHERE chat_id = ? AND label LIKE 'voice%' ORDER BY ts DESC LIMIT 2", (CHAT,)):
                print("usage_log:", tuple(r))
        finally:
            c.close()
        return
    elif scenario == "real":
        m = os.environ.get("STAND_MODEL", "gemini-4-carbon")
        print("цепочка:", bot.fallback_chain(m))
        asyncio.run(ask(m))
    else:
        sys.exit(f"неизвестный сценарий {scenario!r}")
    tail()


if __name__ == "__main__":
    main()
