"""Perception layer.

Turns one JPEG frame into structured observations. This module knows about
vision models; it knows nothing about how memory is stored. Swapping the
provider - or replacing the whole file with a detector + embedding pipeline -
must not require changing the memory service.
"""

import base64
import io
import json
import os
import re

import requests
from PIL import Image

MAX_EDGE = 1024
JPEG_QUALITY = 82

INSTRUCTIONS = """You are the perception layer of a home visual-memory system.

Look at the image and report only what you can actually see. Answer with JSON
and nothing else, in exactly this shape:

{
  "summary": "one short sentence describing the scene",
  "observations": [
    {
      "object": "<one of the registered objects, copied exactly>",
      "place": "<one of the registered places, copied exactly, or null>",
      "person": "<one of the registered people, copied exactly, or null>",
      "confidence": 0.0,
      "detail": "<short note on where exactly, or null>"
    }
  ]
}

Rules:
- Report an object only if you can see it in this image. An empty
  "observations" list is a correct and useful answer.
- Copy names exactly from the registered lists below. Do not invent new names.
- If a registered object is being held or worn by a person, set "person" and
  leave "place" null unless you can also tell which place they are in.
- "confidence" is your own certainty from 0.0 to 1.0. Be honest; low
  confidence is more useful than a confident guess.
"""


def normalize_image(data: bytes) -> bytes:
    """Downscale and re-encode a frame before it is stored or sent anywhere."""
    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((MAX_EDGE, MAX_EDGE))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


def build_prompt(registry) -> str:
    """The prompt is generated from the registry, so the model can only name
    things the system has been asked to watch."""
    def names(items):
        return ", ".join(i["name"] for i in items) or "(none registered)"

    return "\n".join([
        INSTRUCTIONS,
        "Registered objects: " + names(registry.get("objects", [])),
        "Registered places: " + names(registry.get("places", [])),
        "Registered people: " + names(registry.get("people", [])),
        os.getenv("VLM_PROMPT_EXTRA", "").strip(),
    ]).strip()


def _extract_json(text):
    """Models like to wrap JSON in prose or code fences. Dig it out."""
    if not text:
        return None

    fenced = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    candidate = fenced.group(1) if fenced else text

    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end <= start:
        return None

    try:
        return json.loads(candidate[start:end + 1])
    except json.JSONDecodeError:
        return None


def _clean(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "unknown", "n/a"}:
        return None
    return text


def _confidence(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return min(max(number, 0.0), 1.0)


def parse_observations(raw_text):
    """Return (summary, observations). Never raises: unparseable output is
    still worth keeping as a summary."""
    data = _extract_json(raw_text)
    if not isinstance(data, dict):
        return (raw_text or "").strip(), []

    summary = _clean(data.get("summary")) or ""
    observations = []

    for item in data.get("observations") or []:
        if not isinstance(item, dict):
            continue
        name = _clean(item.get("object"))
        if not name:
            continue
        observations.append({
            "object": name,
            "place": _clean(item.get("place")),
            "person": _clean(item.get("person")),
            "confidence": _confidence(item.get("confidence")),
            "detail": _clean(item.get("detail")),
        })

    return summary, observations


# --------------------------------------------------------------------------
# Providers
# --------------------------------------------------------------------------

def _timeout():
    return float(os.getenv("VLM_TIMEOUT", "120"))


def _max_tokens():
    return int(os.getenv("VLM_MAX_TOKENS", "400"))


def _ask_openai_compatible(base_url, api_key, image_bytes, prompt, model):
    """Works for OpenAI, OpenRouter, and anything else speaking the same
    /chat/completions vision schema."""
    b64 = base64.b64encode(image_bytes).decode("ascii")
    response = requests.post(
        base_url.rstrip("/") + "/chat/completions",
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8000",
            "X-Title": "ESP32-CAM Visual Memory",
        },
        json={
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + b64},
                    },
                ],
            }],
            "max_tokens": _max_tokens(),
            "temperature": 0,
        },
        timeout=_timeout(),
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


def _ask_ollama(image_bytes, prompt, model):
    base = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    b64 = base64.b64encode(image_bytes).decode("ascii")
    response = requests.post(
        base + "/api/generate",
        json={
            "model": model,
            "prompt": prompt,
            "images": [b64],
            "format": "json",
            "stream": False,
            "options": {"temperature": 0},
        },
        timeout=_timeout(),
    )
    response.raise_for_status()
    return response.json().get("response", "")


_mock_step = 0


def _ask_mock(registry):
    """Offline stand-in so the whole pipeline can be run and demoed without a
    model. Walks the first registered object around the registered places."""
    global _mock_step

    objects = registry.get("objects", [])
    places = registry.get("places", [])
    if not objects:
        return json.dumps({"summary": "No objects registered yet.",
                           "observations": []})

    obj = objects[_mock_step % len(objects)]["name"]
    place = places[_mock_step % len(places)]["name"] if places else None
    _mock_step += 1

    return json.dumps({
        "summary": "Mock perception: {} appears to be at {}.".format(
            obj, place or "an unregistered spot"),
        "observations": [{
            "object": obj,
            "place": place,
            "person": None,
            "confidence": 0.5,
            "detail": "generated by the mock provider, not a real detection",
        }],
    })


def interpret(image_bytes, registry):
    """Run the configured model over one frame.

    Always returns a dict; transport and model failures come back as `error`
    so the frame and its evidence are still recorded.
    """
    provider = os.getenv("VLM_PROVIDER", "mock").strip().lower()
    model = os.getenv("VLM_MODEL", "").strip()
    prompt = build_prompt(registry)

    result = {
        "provider": provider,
        "model": model or None,
        "summary": "",
        "raw_text": "",
        "observations": [],
        "error": None,
    }

    try:
        if provider == "mock":
            result["model"] = "mock"
            raw = _ask_mock(registry)

        elif provider in {"openrouter", "openai"}:
            if provider == "openrouter":
                key = os.getenv("OPENROUTER_API_KEY", "").strip()
                base = os.getenv("OPENROUTER_BASE_URL",
                                 "https://openrouter.ai/api/v1")
                key_name = "OPENROUTER_API_KEY"
            else:
                key = os.getenv("OPENAI_API_KEY", "").strip()
                base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
                key_name = "OPENAI_API_KEY"

            if not key:
                raise RuntimeError(
                    "{} is not set in laptop/.env".format(key_name))
            if not model:
                raise RuntimeError("VLM_MODEL is not set in laptop/.env")

            raw = _ask_openai_compatible(base, key, image_bytes, prompt, model)

        elif provider == "ollama":
            if not model:
                raise RuntimeError("VLM_MODEL is not set in laptop/.env")
            raw = _ask_ollama(image_bytes, prompt, model)

        else:
            raise RuntimeError(
                "Unknown VLM_PROVIDER {!r}. Use mock, openrouter, openai, "
                "or ollama.".format(provider))

    except Exception as exc:
        result["error"] = "{}: {}".format(type(exc).__name__, exc)
        return result

    result["raw_text"] = raw
    result["summary"], result["observations"] = parse_observations(raw)
    return result
