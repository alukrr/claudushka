"""Разовая проба для шага 1 стенда рисования по референсу (docs/claude/staging-checklist-draw-reference.md): принимает ли модель
картинку в generateContent. Один запрос к Google; ключ — только из окружения (GEMINI_API_KEY), в вывод не попадает.

    GEMINI_API_KEY=... python scripts/probe_draw_reference.py photo.jpg gemini-nano-banana-3 ["make it look like a watercolor painting"]

Печатает: HTTP-статус, пришла ли картинка (и сколько байт), promptTokenCount, thoughtsTokenCount; при ошибке — message ответа
(без ключа). Если пришла картинка — сохраняет рядом как <photo>.<model>.out.<ext> (для просмотра глазами).
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_PROMPT = "make it look like a watercolor painting"
DRAW_REF_PREFIX = ("Use the attached image(s) as the reference: keep the subjects, faces and composition recognizable "
                   "unless asked to change them. ")   # как в bot.py


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        print("GEMINI_API_KEY не задан в окружении")
        return 2
    photo, model = Path(argv[1]), argv[2]
    prompt = argv[3] if len(argv) > 3 else DEFAULT_PROMPT
    data = photo.read_bytes()
    mime = "image/png" if photo.suffix.lower() == ".png" else "image/webp" if photo.suffix.lower() == ".webp" else "image/jpeg"
    payload = {
        "contents": [{"parts": [{"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}},
                                {"text": DRAW_REF_PREFIX + prompt}]}],
        "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {"imageSize": "1K"}},
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            status, body = resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            body = json.loads(e.read())
        except Exception:
            body = {}
    except Exception as e:
        print(f"запрос не прошёл: {type(e).__name__}")
        return 1
    print(f"model={model} http={status}")
    if status != 200:
        print("error:", (body.get("error") or {}).get("message", "?")[:300])
        return 1
    image, texts = None, []
    for part in (body.get("candidates") or [{}])[0].get("content", {}).get("parts", []):
        inline = part.get("inlineData") or part.get("inline_data")
        if inline and not part.get("thought"):
            image = (inline.get("mimeType") or inline.get("mime_type") or "image/png", base64.b64decode(inline["data"]))
        elif "text" in part:
            texts.append(part["text"])
    usage = body.get("usageMetadata") or {}
    print(f"image={'yes, %d bytes, %s' % (len(image[1]), image[0]) if image else 'NO'}")
    print(f"promptTokenCount={usage.get('promptTokenCount')} thoughtsTokenCount={usage.get('thoughtsTokenCount')} "
          f"candidatesTokenCount={usage.get('candidatesTokenCount')}")
    if texts and not image:
        print("text instead of image:", " ".join(texts)[:300])
    if image:
        ext = "jpg" if "jpeg" in image[0] else "png"
        out = photo.with_name(f"{photo.stem}.{model}.out.{ext}")
        out.write_bytes(image[1])
        print(f"saved: {out}")
    return 0 if image else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
