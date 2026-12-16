"""
Small code-writing helper.

Used by dev_agent and project_build for a single file, and by code_helper for
review. It is deliberately not an autonomous agent: it generates, writes, and
optionally runs tests — the caller decides what to do with the result.
"""

from __future__ import annotations

import re
from pathlib import Path

from core import gemini


def _strip_fences(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines)
    return text.strip()


def generate(instruction: str, language: str = "python", context: str = "") -> str:
    prompt = (
        f"Write {language} code for this request. Return ONLY the code, no "
        f"explanation, no markdown fences.\n\nREQUEST:\n{instruction}\n"
    )
    if context:
        prompt += f"\nEXISTING CONTEXT:\n{context[:6000]}\n"
    return _strip_fences(gemini.text(prompt, tier=gemini.SMART, timeout_ms=60_000))


def write_file(path: str | Path, content: str) -> str:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Wrote {len(content.splitlines())} lines to {target}"


def review(code: str) -> str:
    prompt = (
        "Review this code. List only real defects (bugs, crashes, security "
        "issues) as short bullets, then one line saying whether it is safe to "
        "run. Be concrete; do not praise.\n\n" + (code or "")[:12000]
    )
    return gemini.text(prompt, tier=gemini.SMART, timeout_ms=45_000, default="No review available.")


def fix(code: str, error: str, language: str = "python") -> str:
    prompt = (
        f"This {language} code failed with the error below. Return ONLY the "
        f"corrected code, no fences, no explanation.\n\nERROR:\n{error[:3000]}\n\n"
        f"CODE:\n{code[:12000]}"
    )
    return _strip_fences(gemini.text(prompt, tier=gemini.SMART, timeout_ms=60_000))


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return slug or "project"
