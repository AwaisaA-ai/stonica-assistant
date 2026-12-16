"""Compare two screenshots pixel-wise and report what changed."""

from __future__ import annotations

import contextlib
from pathlib import Path


def compare(before: str, after: str) -> str:
    from PIL import Image, ImageChops

    first, second = Path(before).expanduser(), Path(after).expanduser()
    if not first.exists():
        return f"The baseline screenshot does not exist: {first}"
    if not second.exists():
        return f"The second screenshot does not exist: {second}"
    try:
        a = Image.open(first).convert("RGB")
        b = Image.open(second).convert("RGB")
    except Exception as exc:
        return f"Could not open the images: {exc}"
    if a.size != b.size:
        return (
            f"The screenshots have different sizes ({a.size[0]}x{a.size[1]} vs "
            f"{b.size[0]}x{b.size[1]}), so the page layout changed."
        )
    diff = ImageChops.difference(a, b)
    box = diff.getbbox()
    if box is None:
        return "The two screenshots are pixel-identical — nothing changed."
    gray = diff.convert("L")
    histogram = gray.histogram()
    changed = sum(histogram[16:])
    total = a.size[0] * a.size[1]
    percent = 100.0 * changed / max(1, total)
    left, top, right, bottom = box
    return (
        f"The screenshots differ: about {percent:.2f}% of pixels changed, "
        f"in the region x={left}..{right}, y={top}..{bottom}."
    )


def screenshot_diff(parameters: dict, player=None, session_memory=None) -> str:
    before = str(parameters.get("before") or "").strip()
    after = str(parameters.get("after") or "").strip()
    if not before or not after:
        return "I need both screenshot paths to compare them."
    result = compare(before, after)
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: {result}")
    return result


TOOL = {
    "name": "screenshot_diff",
    "description": "Compares two screenshots and reports whether they are identical and where they differ.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "before": {"type": "STRING", "description": "Path of the baseline screenshot"},
            "after": {"type": "STRING", "description": "Path of the later screenshot"},
        },
        "required": ["before", "after"],
    },
    "handler": screenshot_diff,
}
