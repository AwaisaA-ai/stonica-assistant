"""
Drop-in Stonica plugin template.

Copy this file, rename it (no leading underscore), fill in PLUGIN and run().
No other file needs to change - Stonica discovers it at startup.
"""

import contextlib

PLUGIN = {
    "name": "my_plugin",  # snake_case, unique
    "description": (
        "One or two sentences Gemini uses to decide when to call this tool. "
        "Be explicit about trigger phrases and say which other tool NOT to use."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "example_arg": {
                "type": "STRING",
                "description": "What this argument means",
            },
        },
        "required": [],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    """
    parameters: dict of the args Gemini extracted.
    player: the StonicaUI instance - use player.write_log(...) to log. May be None.
    Return a short natural-language string; it is spoken back to the user.
    Never raise: catch your own errors and return a spoken error string.
    """
    example_arg = parameters.get("example_arg", "")
    try:
        result_text = f"Did the thing with {example_arg}."
    except Exception as exc:
        return f"Sir, my_plugin failed: {exc}"
    if player:
        with contextlib.suppress(Exception):
            player.write_log(f"Stonica: {result_text}")
    return result_text
