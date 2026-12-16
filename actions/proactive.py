"""
One short, useful nudge — not a notification stream.

Reads the clock, open follow-ups and saved projects, then asks the model for a
single sentence worth interrupting for. If nothing is genuinely useful, it stays
quiet instead of inventing a reason to talk.
"""

from __future__ import annotations

import contextlib
from datetime import datetime

from core import business_db, gemini


def _context() -> str:
    now = datetime.now()
    lines = [f"Now: {now.strftime('%A, %d %B %Y, %I:%M %p')}"]
    with contextlib.suppress(Exception):
        stats = business_db.stats()
        lines.append(
            f"CRM: {stats.get('clients', 0)} clients, {stats.get('quotes', 0)} quotes, "
            f"{stats.get('followups', 0)} follow-ups."
        )
        due = [f for f in business_db.list_followups(due_only=True) if not f.get("done")]
        if due:
            lines.append("Due follow-ups: " + "; ".join(
                f"{f.get('client', '?')}: {f.get('what', '')}" for f in due[:5]
            ))
    return "\n".join(lines)


def proactive(parameters: dict, player=None, session_memory=None) -> str:
    focus = str(parameters.get("focus") or "").strip()
    prompt = (
        "You are Stonica. Based on the context, give ONE short proactive suggestion "
        "that would genuinely help right now. If nothing is worth saying, reply "
        "exactly: NOTHING. No greeting, no explanation, Roman script, max 25 words.\n\n"
        + _context()
        + (f"\nUser focus: {focus}" if focus else "")
    )
    answer = gemini.text(prompt, tier=gemini.SMART, timeout_ms=25_000, default="NOTHING").strip()
    if not answer or answer.upper().startswith("NOTHING"):
        return "Nothing needs your attention right now."
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: {answer}")
    return answer


TOOL = {
    "name": "proactive",
    "description": "Suggests one genuinely useful next action based on the time, CRM and follow-ups.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "focus": {"type": "STRING", "description": "Optional area to focus on."},
        },
        "required": [],
    },
    "handler": proactive,
}
