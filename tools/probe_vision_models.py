"""Probe which model NAMES the vision proxy (8081) really returns, with ONE tiny synthetic image per model (client only; never real content).

  .venv/bin/python tools/probe_vision_models.py [claude-sonnet-5 claude-opus-5.5 ...]
Prints asked -> HTTP status -> returned `model` field. Put the returned names (exactly) into DARKWATCH_VISION_ALLOW (core/agent_runner.VISION_ALLOW)."""
import base64
import io
import sys

import requests
from PIL import Image, ImageDraw

URL = "http://127.0.0.1:8081/v1/chat/completions"


def main(models):
    im = Image.new("RGB", (320, 80), "white")
    ImageDraw.Draw(im).text((10, 30), "TEST 12345", fill="black")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    for model in models:
        body = {"model": model, "max_tokens": 100, "messages": [{"role": "user", "content": [
            {"type": "text", "text": "Transcribe the text in the image. Reply with the text only."}, {"type": "image_url", "image_url": {"url": uri}}]}]}
        try:
            r = requests.post(URL, json=body, timeout=90, allow_redirects=False)
            j = r.json() if "json" in r.headers.get("content-type", "") else {}
            text = ((j.get("choices") or [{}])[0].get("message") or {}).get("content", "")
            print(f"{model} -> HTTP {r.status_code} | returned model: {j.get('model')!r} | text: {str(text)[:40]!r}")
        except Exception as exc:  # noqa: BLE001
            print(f"{model} -> {type(exc).__name__}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["claude-sonnet-5", "claude-opus-5.5"])
