"""
Groq as the coding brain.

The Live conversation stays on Gemini because it needs the realtime audio
socket. Writing whole files is a different job: it is one long, deterministic
text completion with no audio, and it is the part that used to burn the Gemini
text quota and stall. Groq serves those requests over a plain OpenAI-compatible
HTTP endpoint, which keeps the live session untouched while the project
pipeline still has a fast, generous model to call.

Every function here degrades quietly: with no key, no network or an exhausted
quota it returns "" and the caller falls back to Gemini.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    _BASE = Path(sys.executable).parent
else:
    _BASE = Path(__file__).resolve().parent.parent

_KEY_FILE = _BASE / "config" / "api_keys.json"
_URL = "https://api.groq.com/openai/v1/chat/completions"

# Ordered: the models this key can actually reach. Groq retires models often,
# so a discovery pass at the end picks up whatever replaced them, and anything
# that answers 404 is remembered as retired for the rest of the process.
MODELS = (
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
)
DEFAULT_TIMEOUT_MS = 120_000
MAX_TOKENS = 8_000

CODER_SYSTEM = (
    "You are a senior software engineer writing production files. Follow the "
    "request exactly. Never add greetings, explanations, apologies or markdown "
    "fences around structured output. If the request asks for JSON, return one "
    "valid JSON object with every string properly escaped. If it asks for code, "
    "return complete runnable files with no placeholders, no TODOs and no "
    "truncation - a file that stops mid-line is worse than a shorter file. "
    "A stylesheet is only complete when it defines the custom properties, a "
    "reset, typography, every component class the markup uses, hover/focus "
    "states and responsive breakpoints."
)

_LAST_ERROR = ""
_RETIRED: set[str] = set()

_DISCOVERED: list[str] | None = None
_NON_CHAT = ("whisper", "guard", "orpheus", "allam", "tts", "embed", "moderation")


def last_error() -> str:
    return _LAST_ERROR


def api_key() -> str:
    key = (os.environ.get("GROQ_API_KEY") or "").strip()
    if key:
        return key
    try:
        data = json.loads(_KEY_FILE.read_text(encoding="utf-8-sig"))
        return str(data.get("groq_api_key") or "").strip()
    except Exception:
        return ""


def available() -> bool:
    return len(api_key()) > 15


def _discover(key: str, timeout: float) -> list[str]:
    """Chat models this key can actually use, fetched once per process."""
    global _DISCOVERED
    if _DISCOVERED is not None:
        return _DISCOVERED
    try:
        import requests

        response = requests.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=timeout,
        )
        if response.status_code != 200:
            _DISCOVERED = []
            return _DISCOVERED
        ids = [str(m.get("id") or "") for m in response.json().get("data", [])]
        _DISCOVERED = [
            model
            for model in ids
            if model and not any(word in model.lower() for word in _NON_CHAT)
        ]
    except Exception as exc:
        print(f"[Groq] model discovery failed: {exc}")
        _DISCOVERED = []
    return _DISCOVERED


def text(
    prompt: str,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    system: str = CODER_SYSTEM,
    temperature: float = 0.2,
) -> str:
    """One completion from the first Groq model that answers. "" on failure."""
    global _LAST_ERROR
    key = api_key()
    if not key:
        _LAST_ERROR = "no Groq API key configured"
        return ""

    try:
        import requests
    except Exception as exc:  # pragma: no cover - requests is a dependency
        _LAST_ERROR = f"requests unavailable: {exc}"
        return ""

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    candidates = list(MODELS)
    tried: set[str] = set()
    for model in candidates:
        if model in tried or model in _RETIRED:
            continue
        tried.add(model)
        body = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": MAX_TOKENS,
        }
        try:
            response = requests.post(
                _URL,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=max(15.0, timeout_ms / 1000.0),
            )
        except Exception as exc:
            _LAST_ERROR = f"{model}: {type(exc).__name__}: {exc}"[:200]
            print(f"[Groq] {_LAST_ERROR}")
            continue

        if response.status_code == 200:
            try:
                payload = response.json()
                content = payload["choices"][0]["message"]["content"] or ""
            except Exception as exc:
                _LAST_ERROR = f"{model}: bad reply: {exc}"[:200]
                print(f"[Groq] {_LAST_ERROR}")
                continue
            content = content.strip()
            if content:
                _LAST_ERROR = ""
                print(f"[Groq] {model} answered ({len(content)} chars)")
                return content
            _LAST_ERROR = f"{model}: empty completion"
            continue

        # 429 / 404 / 400 / 413 usually mean this model is rate-limited, retired,
        # unsupported for the request, or request too large; try the next one
        # instead of failing. For 413 (request too large), fall back immediately.
        snippet = (response.text or "")[:200]
        _LAST_ERROR = f"{model}: HTTP {response.status_code} {snippet}"
        print(f"[Groq] {_LAST_ERROR}")

        if response.status_code == 404:
            _RETIRED.add(model)
            # Model retired or not enabled for this key: add whatever the
            # account can actually use and keep going.
            for extra in _discover(key, 20.0):
                if extra not in candidates and extra not in _RETIRED:
                    candidates.append(extra)
        elif response.status_code == 413:
            # Request too large - no point trying other Groq models, they'll all
            # have similar limits. Fall back to Gemini immediately.
            return ""
    return ""
