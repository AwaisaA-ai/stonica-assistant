"""
Take one screenshot and describe it. Read-only: never clicks or types.
"""

from __future__ import annotations

import contextlib

from actions._vision import capture_camera, capture_screen, describe


def look_at_screen(parameters: dict, player=None, session_memory=None) -> str:
    question = str(parameters.get("question") or "Describe what is on screen.").strip()
    angle = str(parameters.get("angle") or "screen").strip().lower()
    try:
        if angle == "camera":
            image, mime = capture_camera()
        else:
            image, mime = capture_screen()
    except Exception as exc:
        return f"I could not capture the {angle}: {exc}"
    answer = describe(image, mime, question)
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: looked at the {angle}")
    return answer


TOOL = {
    "name": "look_at_screen",
    "description": (
        "Takes a fresh screenshot (or a webcam frame) and answers a question "
        "about what is visible. Use for 'screen pe kya hai', 'is error ko parho', "
        "'what does this say'. It never clicks anything."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "question": {"type": "STRING", "description": "What to look for or answer."},
            "angle": {"type": "STRING", "description": "screen (default) or camera"},
        },
        "required": [],
    },
    "handler": look_at_screen,
}
