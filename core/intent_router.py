"""
Fast local routing for the handful of commands that should not cost a network
round trip: the time, volume, a screenshot, opening a known app.

Returns a plan dict ``{"name": ..., "args": {...}, "reply": ...}`` or None.
Only unambiguous patterns are routed here; anything else goes to the model.
"""

from __future__ import annotations

import re
from datetime import datetime

_OPEN_APP = re.compile(
    r"^(?:open|kholo|khol|launch|start|chalao)\s+(.+?)(?:\s+(?:kholo|khol|kar|do))?$",
    re.IGNORECASE,
)
_VOLUME_UP = re.compile(r"\b(volume|awaaz|sound)\b.*\b(up|barhao|badhao|increase)\b", re.I)
_VOLUME_DOWN = re.compile(r"\b(volume|awaaz|sound)\b.*\b(down|kam|decrease)\b", re.I)
_MUTE = re.compile(r"\b(mute|silent|awaaz band)\b", re.I)


def route(text: str) -> dict | None:
    lowered = (text or "").strip().lower()
    if not lowered:
        return None

    if re.search(r"\b(what(?:'s| is)? the time|time kya|kitne baje)\b", lowered):
        now = datetime.now().strftime("%I:%M %p").lstrip("0")
        return {"name": "answer", "args": {}, "reply": f"It is {now}."}

    if re.search(r"\b(what(?:'s| is)? the date|aaj ki tareekh|aaj kya din)\b", lowered):
        now = datetime.now().strftime("%A, %d %B %Y")
        return {"name": "answer", "args": {}, "reply": f"Today is {now}."}

    if _MUTE.search(lowered):
        return {"name": "computer_settings", "args": {"action": "mute"}, "reply": "Muting."}
    if _VOLUME_UP.search(lowered):
        return {"name": "computer_settings", "args": {"action": "volume_up"}, "reply": "Turning it up."}
    if _VOLUME_DOWN.search(lowered):
        return {"name": "computer_settings", "args": {"action": "volume_down"}, "reply": "Turning it down."}

    if re.search(r"\b(screenshot|screen shot|screen capture)\b", lowered):
        return {"name": "look_at_screen", "args": {"text": text}, "reply": "Taking a look."}

    match = _OPEN_APP.match(lowered)
    if match:
        target = match.group(1).strip()
        if target and len(target) <= 40 and not target.startswith(("http", "www")):
            return {
                "name": "open_app",
                "args": {"app_name": target},
                "reply": f"Opening {target}.",
            }
    return None
