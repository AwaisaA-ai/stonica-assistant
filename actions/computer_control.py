"""
Direct mouse/keyboard control and screen reading.

Everything goes through pyautogui, imported lazily so the rest of the assistant
still starts on a machine where it is not installed. `screen_find` uses OCR to
turn a visible phrase into coordinates, which is how the model clicks a named
button without knowing where it is.
"""

from __future__ import annotations

import contextlib
import os
import random
import string
import time
from pathlib import Path


def _pyautogui():
    import pyautogui

    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.03
    return pyautogui


_PLAYWRIGHT_KEYS = {
    "enter": "Enter",
    "return": "Enter",
    "tab": "Tab",
    "esc": "Escape",
    "escape": "Escape",
    "backspace": "Backspace",
    "delete": "Delete",
    "del": "Delete",
    "space": "Space",
    "up": "ArrowUp",
    "down": "ArrowDown",
    "left": "ArrowLeft",
    "right": "ArrowRight",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pagedown": "PageDown",
    "f5": "F5",
    "insert": "Insert",
}


def _active_browser_title() -> str:
    """Title of the foreground window when it is a web browser, else ''."""
    try:
        import pygetwindow as gw

        window = gw.getActiveWindow()
        title = ((window.title if window else "") or "").strip()
    except Exception:
        return ""
    low = title.lower()
    suffixes = (
        "google chrome",
        "microsoft edge",
        "microsoft\u200b edge",
        "mozilla firefox",
        "brave",
        "opera",
    )
    return title if any(low.endswith(name) for name in suffixes) else ""


def _route_to_playwright(action: str, parameters: dict) -> str | None:
    """Send browser-page input to the Playwright tab while it is connected.

    Without this, `computer_control` typed/pressed/scrolled in whichever OS
    window happened to be in front even though the page was being driven in
    the Playwright-controlled tab (blind typing, Enter going to another app,
    empty screenshots). Returns None when no delegation applies.
    """
    try:
        from actions import browser_control as bc

        manager = bc._playwright_manager()
    except Exception:
        manager = None
    if manager is None:
        return None

    if action in ("type", "smart_type", "paste"):
        value = str(parameters.get("text") or "")
        if not value:
            return None
        return bc.browser_control({"action": "type", "text": value})

    if action in ("click", "double_click", "right_click"):
        label = str(parameters.get("description") or parameters.get("text") or "").strip()
        if label:
            return bc.browser_control({"action": "click", "text": label})
        return (
            "The browser page is controlled by Playwright, so screen-coordinate "
            "clicks can hit a different tab. Use browser_snapshot / browser_find "
            "and browser_click(target=<ref>), or browser_control(action=click, "
            "text='<visible text>')."
        )

    if action == "scroll":
        return bc.browser_control(
            {"action": "scroll", "direction": str(parameters.get("direction") or "down")}
        )

    if action in ("press", "key"):
        key = str(parameters.get("key") or "").strip().lower()
        mapped = _PLAYWRIGHT_KEYS.get(key)
        if not mapped:
            return None
        out = str(
            manager.call_tool(
                "mcp__playwright__browser_press_key", {"key": mapped}, timeout=30.0
            )
            or ""
        )
        if out.startswith(("Error:", "MCP tool", "The '")):
            return out
        return f"Pressed {parameters.get('key')} on the Playwright page."
    return None


def _log(message: str, player=None) -> None:
    print(f"[Computer] {message}")
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: {message}")


def _find_text(text: str):
    """Return (x, y) of the first OCR match for `text`, or None."""
    from core import ocr

    gui = _pyautogui()
    image = gui.screenshot()
    hit = ocr.find(image, text)
    return (int(hit["x"]), int(hit["y"])) if hit else None


def _random_value(kind: str) -> str:
    kind = (kind or "text").lower()
    if kind == "name":
        return random.choice(["Usman", "Ali", "Sara", "Hamza", "Ayesha", "Bilal"])
    if kind == "email":
        return "".join(random.choices(string.ascii_lowercase, k=8)) + "@example.com"
    if kind == "city":
        return random.choice(["Lahore", "Karachi", "Islamabad", "Peshawar", "Multan"])
    if kind == "number":
        return str(random.randint(1, 9999))
    if kind == "phone":
        return "+92" + "".join(random.choices(string.digits, k=10))
    return "".join(random.choices(string.ascii_letters + string.digits, k=10))


def _os_user_name() -> str:
    """Name of whoever is running the app on this machine.

    No hardcoded person: the profile name comes from config (Setup overlay)
    and falls back to the Windows/OS login name, so the project behaves the
    same on any PC and any user account.
    """
    try:
        from memory import config_manager

        name = (config_manager.get_user_name() or "").strip()
        if name:
            return name
    except Exception:
        pass
    try:
        import getpass

        return (getpass.getuser() or "").strip()
    except Exception:
        return (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip()


def _user_data() -> dict:
    """Profile fields the assistant knows about the current user."""
    return {
        "name": _os_user_name(),
        "email": "",
        "city": "",
        "phone": "",
    }


def computer_control(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "").strip().lower()
    if not action:
        return "Which computer action should I perform?"

    # While Playwright controls the browser, browser-page input must go to that
    # page, not to blind OS keystrokes in whichever window is in front.
    if action in (
        "type", "smart_type", "paste", "click", "double_click", "right_click",
        "scroll", "press", "key",
    ) and _active_browser_title():
        routed = _route_to_playwright(action, parameters)
        if routed is not None:
            _log(routed, player)
            return routed

    try:
        gui = _pyautogui()
    except Exception as exc:
        return f"Mouse/keyboard control is unavailable: {exc}"

    try:
        if action in ("type", "smart_type", "paste"):
            text = str(parameters.get("text") or "")
            if not text:
                return "There was no text to type."
            clear = parameters.get("clear_first", True)
            if clear:
                gui.hotkey("ctrl", "a")
                gui.press("delete")
            if action == "paste":
                with contextlib.suppress(Exception):
                    import pyperclip

                    pyperclip.copy(text)
                    gui.hotkey("ctrl", "v")
                    _log("Pasted the text.", player)
                    return "Pasted the text."
            gui.write(text, interval=0.01)
            _log("Typed the text.", player)
            return f"Typed {len(text)} characters."

        if action in ("click", "double_click", "right_click"):
            x, y = parameters.get("x"), parameters.get("y")
            if x is None or y is None:
                return "I need x and y coordinates for that click."
            clicks = 2 if action == "double_click" or int(parameters.get("clicks") or 1) == 2 else 1
            button = "right" if action == "right_click" else "left"
            gui.click(int(x), int(y), clicks=clicks, button=button)
            return f"Clicked at {x}, {y}."

        if action == "move":
            x, y = parameters.get("x"), parameters.get("y")
            if x is None or y is None:
                return "I need x and y coordinates to move the mouse."
            gui.moveTo(int(x), int(y), duration=0.2)
            return f"Moved the mouse to {x}, {y}."

        if action == "hotkey":
            keys = str(parameters.get("keys") or "")
            parts = [k.strip().lower() for k in keys.replace("+", " ").split() if k.strip()]
            if not parts:
                return "Which keys should I press together?"
            gui.hotkey(*parts)
            return f"Pressed {'+'.join(parts)}."

        if action in ("press", "key"):
            key = str(parameters.get("key") or "").strip()
            if not key:
                return "Which key should I press?"
            gui.press(key.lower())
            return f"Pressed {key}."

        if action == "scroll":
            direction = str(parameters.get("direction") or "down").lower()
            amount = int(parameters.get("amount") or 3)
            sign = -1 if direction in ("down", "up") and direction == "down" else 1
            if direction == "up":
                sign = 1
            gui.scroll(sign * amount * 120)
            return f"Scrolled {direction}."

        if action == "wait":
            seconds = float(parameters.get("seconds") or 1.0)
            time.sleep(max(0.0, min(30.0, seconds)))
            return f"Waited {seconds:g} seconds."

        if action == "screenshot":
            path = str(parameters.get("path") or "").strip()
            if not path:
                folder = Path.home() / "Desktop"
                folder.mkdir(parents=True, exist_ok=True)
                path = str(folder / time.strftime("Screenshot_%Y%m%d_%H%M%S.png"))
            image = gui.screenshot()
            image.save(path)
            return f"Saved a screenshot to {path}."

        if action == "focus_window":
            title = str(parameters.get("title") or "").strip()
            if not title:
                return "Which window should I focus?"
            try:
                import pygetwindow as gw

                matches = [w for w in gw.getAllWindows() if title.lower() in w.title.lower()]
                if not matches:
                    return f"No window matching '{title}' is open."
                matches[0].activate()
                return f"Focused {matches[0].title}."
            except Exception as exc:
                return f"I could not focus that window: {exc}"

        if action in ("screen_find", "screen_click"):
            description = str(parameters.get("description") or parameters.get("text") or "").strip()
            if not description:
                return "What should I look for on screen?"
            from core import ocr

            try:
                hit = ocr.find(gui.screenshot(), description)
            except ocr.OcrUnavailable as exc:
                return f"I cannot read the screen right now: {exc}"
            if hit is None:
                return f"I could not find '{description}' on screen."
            x, y = int(hit["x"]), int(hit["y"])
            if action == "screen_click":
                gui.click(x, y)
                return f"Clicked '{description}' at {x}, {y}."
            return f"'{description}' is at {x}, {y}."

        if action == "random_data":
            value = _random_value(str(parameters.get("type") or "text"))
            with contextlib.suppress(Exception):
                import pyperclip

                pyperclip.copy(value)
            return f"Generated: {value}"

        if action == "user_data":
            field = str(parameters.get("field") or "name").lower()
            value = _user_data().get(field, "")
            return value or "That field is not stored."

        return f"Unknown computer action '{action}'."
    except Exception as exc:
        return f"Computer control failed: {exc}"


TOOL = {
    "name": "computer_control",
    "description": (
        "Direct mouse and keyboard control for apps and the desktop: type, "
        "click, double_click, right_click, hotkey, press (alias: key), scroll, "
        "move, wait, screenshot, focus_window, screen_find, screen_click, "
        "random_data, user_data. When a browser window is in front and "
        "Playwright is connected, type/click/scroll/key are forwarded to the "
        "Playwright page automatically; otherwise use browser_control or the "
        "mcp__playwright__browser_* tools for browser pages."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "The control action to perform."},
            "text": {"type": "STRING", "description": "Text to type."},
            "x": {"type": "INTEGER", "description": "X coordinate."},
            "y": {"type": "INTEGER", "description": "Y coordinate."},
            "keys": {"type": "STRING", "description": "Key combination, e.g. ctrl+c."},
            "key": {"type": "STRING", "description": "Single key, e.g. enter."},
            "direction": {"type": "STRING", "description": "up or down."},
            "amount": {"type": "INTEGER", "description": "Scroll amount."},
            "seconds": {"type": "NUMBER", "description": "Seconds to wait."},
            "title": {"type": "STRING", "description": "Window title."},
            "description": {"type": "STRING", "description": "Visible element description."},
            "type": {"type": "STRING", "description": "Random data type."},
            "field": {"type": "STRING", "description": "name | email | city | phone"},
            "clear_first": {"type": "BOOLEAN", "description": "Clear before typing."},
            "path": {"type": "STRING", "description": "Screenshot path."},
        },
        "required": ["action"],
    },
    "handler": computer_control,
}
