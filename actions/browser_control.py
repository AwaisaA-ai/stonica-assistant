"""
Browser control for Chrome/Edge.

Navigation and search open a URL directly (reliable, no focus race). In-page
work — scrolling, clicking a visible link, switching tabs — uses keyboard
shortcuts and OCR through pyautogui. Nothing here types into a password field
unless the user explicitly asked for it.
"""

from __future__ import annotations

import contextlib
import json
import platform
import re
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

_SYSTEM = platform.system()


def _url(value: str) -> str:
    value = (value or "").strip().strip('"')
    if not value:
        return "https://www.google.com"
    if value.startswith(("http://", "https://", "file://")):
        return value
    if "." in value and " " not in value:
        return "https://" + value
    return "https://www.google.com/search?q=" + quote_plus(value)


def _gui():
    import pyautogui

    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.05
    return pyautogui


def _focus_browser() -> bool:
    """Bring the browser window to the front, preferring the active one."""
    try:
        import pygetwindow as gw

        names = ("chrome", "edge", "firefox", "brave", "opera")
        windows = [
            window
            for window in gw.getAllWindows()
            if any(name in (window.title or "").lower() for name in names)
        ]
        if not windows:
            return False
        active = gw.getActiveWindow()
        ordered = [w for w in windows if w is active] + [
            w for w in windows if w is not active
        ]
        for window in ordered:
            with contextlib.suppress(Exception):
                if getattr(window, "isMinimized", False):
                    window.restore()
                window.activate()
                time.sleep(0.25)
            return True
    except Exception:
        pass
    return False


def _active_title() -> str:
    try:
        import pygetwindow as gw

        window = gw.getActiveWindow()
        return (window.title if window else "") or ""
    except Exception:
        return ""


def _clean_title(title: str) -> str:
    for suffix in (" - Google Chrome", " - Microsoft​ Edge", " - Microsoft Edge", " - Mozilla Firefox", " - Brave"):
        if title.endswith(suffix):
            title = title[: -len(suffix)]
    return title.strip()


_OPEN_DEDUPE_SECONDS = 3.0
_MAX_PW_TABS = 8
_HOST_ALIASES = {
    # chat.openai.com redirects to chatgpt.com, so both are the same site.
    "chat.openai.com": "chatgpt.com",
}
_last_open = {"url": "", "at": 0.0}


def _canonical_host(host: str) -> str:
    host = (host or "").strip().lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    return _HOST_ALIASES.get(host, host)


def _url_key(value: str) -> str:
    """Comparison key for tabs/URLs: alias hosts, no www/trailing slash/fragment."""
    raw = (value or "").strip().strip('"')
    if not raw or raw.startswith(
        ("about:", "chrome:", "chrome-error:", "file:", "javascript:", "data:")
    ):
        return raw.lower().rstrip("/")
    try:
        parsed = urlsplit(raw if "://" in raw else "https://" + raw)
    except ValueError:
        return raw.lower().rstrip("/")
    host = _canonical_host(parsed.hostname or "")
    if not host:
        return raw.lower().rstrip("/")
    port = ""
    with contextlib.suppress(ValueError):
        if parsed.port and parsed.port not in (80, 443):
            port = f":{parsed.port}"
    path = (parsed.path or "").rstrip("/")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{host}{port}{path}{query}"


def _already_opened(url: str) -> bool:
    key = _url_key(url)
    return (
        bool(key)
        and _last_open["url"] == key
        and (time.monotonic() - float(_last_open["at"])) < _OPEN_DEDUPE_SECONDS
    )


def _remember_opened(url: str) -> None:
    _last_open["url"] = _url_key(url)
    _last_open["at"] = time.monotonic()


def _split_url(value: str) -> tuple[str, str, str]:
    """(canonical host, path without trailing slash, query) for http(s) URLs."""
    raw = (value or "").strip().strip('"')
    if not raw or raw.startswith(
        ("about:", "chrome:", "chrome-error:", "file:", "javascript:", "data:")
    ):
        return "", "", ""
    try:
        parsed = urlsplit(raw if "://" in raw else "https://" + raw)
    except ValueError:
        return "", "", ""
    return (
        _canonical_host(parsed.hostname or ""),
        (parsed.path or "").rstrip("/"),
        parsed.query,
    )


def _url_host(value: str) -> str:
    return _split_url(value)[0]


def _is_site_root(value: str) -> bool:
    host, path, query = _split_url(value)
    return bool(host) and not path and not query


def _find_open_tab(rows: list[dict], target: str, same_site: bool = False) -> dict | None:
    """Existing Playwright tab already showing `target`, preferring the current one.

    Exact canonical URL wins. A root URL ("https://chat.deepseek.com") or a
    new_tab request also matches any tab on the same site, because a site with
    a conversation open (chat.deepseek.com/a/chat/s/...) is still that site
    and must not be duplicated.
    """
    key = _url_key(target)
    if not key:
        return None
    matches = [row for row in rows if _url_key(row.get("url", "")) == key]
    if not matches and (same_site or _is_site_root(target)):
        host = _url_host(target)
        if host:
            matches = [row for row in rows if _url_host(row.get("url", "")) == host]
    return next((r for r in matches if r.get("current")), matches[0] if matches else None)


def _open(url: str, new_tab: bool = False) -> None:
    if new_tab:
        webbrowser.open_new_tab(url)
    else:
        webbrowser.open(url, new=2)


def _playwright_manager():
    """The running MCP bridge when the Playwright tools are ready, else None."""
    try:
        from core import mcp_manager

        manager = mcp_manager.active_manager()
        if manager is None:
            return None
        names = {d.get("name") for d in manager.tool_declarations()}
        if "mcp__playwright__browser_navigate" in names:
            return manager
    except Exception:
        pass
    return None


def _playwright_open(url: str, new_tab: bool = False) -> tuple[str, bool]:
    """Open url in the Playwright-controlled Chrome tab, reusing existing tabs.

    Returns (message, success). An empty message means Playwright is not
    available and the caller may fall back to webbrowser. When Playwright IS
    available we never fall back on error: mixing the two openers is what
    produced duplicate tabs. A site that already has a tab is selected instead
    of navigated or opened again, so redirects/aliases cannot pile up tabs.
    """
    manager = _playwright_manager()
    if manager is None:
        return "", False
    raw_tabs = _pw_tabs(manager, "list")
    rows = [] if _is_tool_error(raw_tabs) else _parse_tabs(raw_tabs)
    match = _find_open_tab(rows, url, same_site=new_tab)
    if match is not None:
        out = _pw_tabs(manager, "select", index=match["index"])
        if _is_tool_error(out):
            return out, False
        return (
            f"{url} is already open in tab {match['index']} ({match['title']}). "
            "Switched to that tab instead of opening another one."
        ), True
    if new_tab:
        if len(rows) >= _MAX_PW_TABS:
            return (
                f"There are already {len(rows)} Playwright tabs open; not opening another. "
                "Use browser_control(action=switch_tab, tab=...) to pick one, or close_tab first."
            ), False
        result = manager.call_tool(
            "mcp__playwright__browser_tabs",
            {"action": "new", "url": url},
            timeout=90.0,
        )
    else:
        result = manager.call_tool(
            "mcp__playwright__browser_navigate",
            {"url": url},
            timeout=90.0,
        )
    text = str(result or "(no output)")
    ok = not text.startswith(("Error:", "MCP tool", "The '"))
    return text, ok


_TAB_LINE = re.compile(
    r"^\s*-\s*(\d+):\s*(\(current\)\s*)?\[(.*?)\]\((.*?)\)\s*$", re.MULTILINE
)


def _parse_tabs(output: str) -> list[dict]:
    """Parse Playwright browser_tabs(list) output into tab rows."""
    rows: list[dict] = []
    for match in _TAB_LINE.finditer(output or ""):
        rows.append(
            {
                "index": int(match.group(1)),
                "current": bool(match.group(2)),
                "title": (match.group(3) or "").strip(),
                "url": (match.group(4) or "").strip(),
            }
        )
    return rows


def _tab_match(rows: list[dict], wanted: str) -> dict | None:
    """Find a tab by index or by title/URL substring.

    A number only ever means that exact list index. If it is not in the list
    (e.g. a stale number after another tab was closed) return None instead of
    falling through to a substring search, which used to close a random tab
    whose URL happened to contain the digit.
    """
    wanted = (wanted or "").strip()
    if not wanted:
        return None
    if wanted.isdigit():
        for row in rows:
            if row["index"] == int(wanted):
                return row
        return None
    needle = wanted.lower()
    for row in rows:
        if needle in row["title"].lower() or needle in row["url"].lower():
            return row
    return None


def _tab_list_text(rows: list[dict]) -> str:
    if not rows:
        return "No Playwright tabs are open."
    lines = ["Playwright-controlled tabs (use the number or a title with switch_tab):"]
    for row in rows:
        current = " (current)" if row["current"] else ""
        lines.append(f"{row['index']}.{current} {row['title']} - {row['url']}")
    return "\n".join(lines)


def _pw_tabs(manager, action: str, **kwargs) -> str:
    args = {"action": action, **kwargs}
    return str(manager.call_tool("mcp__playwright__browser_tabs", args, timeout=30.0) or "")


def _is_tool_error(text: str) -> bool:
    return text.startswith(("Error:", "MCP tool", "The '"))


# ── Playwright-mode page helpers ────────────────────────────────────────────
# Everything below drives the Playwright-controlled tab itself, so the result
# never depends on which OS window happens to be in the foreground.

_ELEMENT_RE = re.compile(
    r"^\s*-\s+([A-Za-z]+)(?:\s+\"([^\"]*)\")?(.*?)\[ref=(e\d+)\](.*)$", re.MULTILINE
)
_EDITABLE_ROLES = {"textbox", "searchbox", "combobox"}
_CLICK_ROLES = {
    "link", "button", "menuitem", "menuitemcheckbox", "menuitemradio", "tab",
    "option", "checkbox", "radio", "switch", "combobox",
}
_EDITABLE_FIND = {
    "regex": "/textbox|searchbox|combobox|editable|contenteditable/i",
    "maxResults": 8,
}
_PAGE_TEXT_JS = (
    "((document.querySelector('main') && document.querySelector('main').innerText.trim()) "
    "|| document.body.innerText)"
)


def _pw_elements(text: str) -> list[dict]:
    """Parse accessibility snapshot/find lines into {role, name, ref, flags}."""
    rows: list[dict] = []
    for match in _ELEMENT_RE.finditer(text or ""):
        rows.append(
            {
                "role": match.group(1).lower(),
                "name": (match.group(2) or "").strip(),
                "ref": match.group(4),
                "flags": (match.group(3) or "") + " " + (match.group(5) or ""),
            }
        )
    return rows


def _pw_internal(manager, tool: str, arguments: dict, timeout: float = 30.0) -> str:
    helper = getattr(manager, "call_internal_tool", None)
    if helper is None:
        return ""
    return str(helper("playwright", tool, arguments, timeout=timeout) or "")


def _pw_eval(manager, expression: str, timeout: float = 30.0) -> str:
    """Run a fixed expression in the Playwright tab and return its value text."""
    raw = _pw_internal(
        manager, "browser_evaluate", {"function": f"() => ({expression})"}, timeout=timeout
    )
    if not raw:
        return "Page scripting is not available on this Playwright server."
    if _is_tool_error(raw):
        return raw
    match = re.search(r"### Result\s*\n(.*?)(?:\n### |\Z)", raw, re.DOTALL)
    value = (match.group(1) if match else raw).strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        with contextlib.suppress(ValueError):
            value = json.loads(value)
    return str(value)


def _pw_editable(manager) -> tuple[str, str]:
    """(ref, label) of the page's editable input; ('', reason) if none."""
    raw = str(
        manager.call_tool("mcp__playwright__browser_find", _EDITABLE_FIND, timeout=45.0) or ""
    )
    if _is_tool_error(raw):
        return "", raw
    rows = [r for r in _pw_elements(raw) if r["role"] in _EDITABLE_ROLES]
    if not rows:
        snap = str(
            manager.call_tool(
                "mcp__playwright__browser_snapshot", {"depth": 14}, timeout=45.0
            )
            or ""
        )
        if not _is_tool_error(snap):
            rows = [r for r in _pw_elements(snap) if r["role"] in _EDITABLE_ROLES]
    if not rows:
        return "", (
            "No editable input was found on the Playwright page. Open the site or "
            "use browser_snapshot / browser_find to find the input's ref, then call "
            "browser_type(target=<ref>, text=...)."
        )
    chosen = next((r for r in rows if "[active]" in r["flags"]), None)
    if chosen is None:
        chosen = next((r for r in rows if r["name"]), rows[0])
    return chosen["ref"], chosen["name"] or chosen["role"]


def _pw_click_text(manager, needle: str) -> str:
    """Click the best matching link/button by its visible text via Playwright."""
    raw = str(
        manager.call_tool(
            "mcp__playwright__browser_find",
            {"text": needle, "maxResults": 6},
            timeout=45.0,
        )
        or ""
    )
    if _is_tool_error(raw):
        return raw
    if "No matches found" in raw or not raw.strip():
        return f"I could not find '{needle}' on the page."
    rows = [r for r in _pw_elements(raw) if r["name"]]
    low = needle.lower()
    named = [r for r in rows if low in r["name"].lower()]
    pool = named or rows
    if not pool:
        return f"I found '{needle}' in the page markup but not as a clickable element."
    clickable = [r for r in pool if r["role"] in _CLICK_ROLES]
    candidates = clickable or pool

    def rank(row: dict) -> tuple:
        name = row["name"].lower()
        return (name != low, row["role"] not in _CLICK_ROLES, len(row["name"]))

    chosen = min(candidates, key=rank)
    out = str(
        manager.call_tool(
            "mcp__playwright__browser_click",
            {"target": chosen["ref"], "element": chosen["name"]},
            timeout=45.0,
        )
        or ""
    )
    if _is_tool_error(out):
        return out
    return f"Clicked '{chosen['name']}' on the Playwright page."


def _pw_scroll(manager, direction: str) -> str:
    if direction in ("top", "home"):
        expr = "window.scrollTo(0, 0), 'top'"
    elif direction in ("bottom", "end"):
        expr = (
            "window.scrollTo(0, Math.max(document.documentElement.scrollHeight, "
            "document.body ? document.body.scrollHeight : 0)), 'bottom'"
        )
    elif direction == "up":
        expr = "window.scrollBy(0, -Math.round(window.innerHeight * 0.85)), 'up'"
    else:
        expr = "window.scrollBy(0, Math.round(window.innerHeight * 0.85)), 'down'"
    out = _pw_eval(manager, expr)
    if _is_tool_error(out):
        return out
    return f"Scrolled {direction} in the Playwright tab."


def _pw_page_text(manager) -> tuple[str, str]:
    """(visible main text, error) from the Playwright tab."""
    text = _pw_eval(manager, _PAGE_TEXT_JS, timeout=45.0)
    if _is_tool_error(text) or text.startswith("Page scripting is not available"):
        return "", text
    text = (text or "").strip()
    if not text:
        return "", "The Playwright page has no readable text yet."
    return text, ""


def _set_clipboard(value: str) -> str:
    try:
        import tkinter as tk

        root = tk.Tk()
        try:
            root.withdraw()
            root.clipboard_clear()
            root.clipboard_append(value)
            root.update()
        finally:
            root.destroy()
        return ""
    except Exception:
        try:
            import pyperclip

            pyperclip.copy(value)
            return ""
        except Exception as exc:
            return str(exc)


def _browser_control_playwright(action: str, parameters: dict, manager) -> str | None:
    """Handle actions that live entirely in the Playwright tab.

    Returns None when the action is not one of these (the caller keeps the
    normal OS-level path). Using Playwright for scroll/screenshot/type/click
    removes the old split-brain where navigation went to the Playwright tab
    but typing/scrolling went to whatever Chrome window was in front.
    """
    text = str(parameters.get("text") or "").strip()
    description = str(parameters.get("description") or "").strip()
    direction = str(parameters.get("direction") or "down").lower()

    if action == "scroll":
        return _pw_scroll(manager, direction)

    if action in ("type", "fill"):
        value = text or str(parameters.get("query") or "").strip()
        if not value:
            return "What should I type?"
        ref, label = _pw_editable(manager)
        if not ref:
            return label
        submit = bool(parameters.get("submit"))
        out = str(
            manager.call_tool(
                "mcp__playwright__browser_type",
                {"target": ref, "text": value, "submit": submit},
                timeout=60.0,
            )
            or ""
        )
        if _is_tool_error(out):
            return out
        if submit:
            return f"Typed '{value}' into the page input ({label}) and pressed Enter."
        return (
            f"Typed '{value}' into the page input ({label}). Not submitted yet - "
            "use browser_control(action=type, submit=true), the Send button or "
            "browser_press_key('Enter') to submit."
        )

    if action in ("open_link", "click"):
        needle = text or description or str(parameters.get("query") or "").strip()
        if not needle:
            return "Which link or button should I click?"
        return _pw_click_text(manager, needle)

    if action == "screenshot":
        result = str(
            manager.call_tool(
                "mcp__playwright__browser_take_screenshot",
                {"scale": "css"},
                timeout=45.0,
            )
            or ""
        )
        if _is_tool_error(result):
            return result
        saved = ""
        match = re.search(r"\]\(([^)]+\.(?:png|jpe?g|webp))\)", result)
        if match:
            path = Path(match.group(1))
            if not path.is_absolute():
                base = Path(getattr(manager, "base_dir", Path.cwd()) or Path.cwd())
                path = (base / path).resolve()
            saved = str(path)
        return (
            f"Saved a Playwright screenshot to {saved}."
            if saved
            else "Saved a Playwright screenshot of the page."
        )

    if action == "page_text":
        page_text, err = _pw_page_text(manager)
        if err:
            return err
        limit = 8_000
        if len(page_text) > limit:
            page_text = page_text[:limit] + "\n…(page text truncated)"
        return "Page text:\n" + page_text

    if action == "copy":
        value = text
        if not value:
            value, err = _pw_page_text(manager)
            if err:
                return err
        err = _set_clipboard(value)
        if err:
            return f"I could not copy the text to the clipboard: {err}"
        return (
            f"Copied {len(value)} characters of page text to the clipboard. "
            "Switch to the app (e.g. Notepad), press Ctrl+A, Backspace, then Ctrl+V."
        )

    if action == "back":
        return str(
            manager.call_tool("mcp__playwright__browser_navigate_back", {}, timeout=45.0)
            or ""
        )

    if action in ("refresh", "reload"):
        url = _pw_eval(manager, "location.href")
        if not url or _is_tool_error(url) or not url.startswith(("http://", "https://")):
            return "I could not read the current page URL to refresh it."
        return str(
            manager.call_tool("mcp__playwright__browser_navigate", {"url": url}, timeout=60.0)
            or ""
        )

    if action == "forward":
        out = _pw_eval(manager, "(history.forward(), 'forward')")
        if _is_tool_error(out):
            return out
        return "Went forward in the Playwright tab's history."

    if action in ("submit", "enter", "press_enter"):
        out = str(
            manager.call_tool(
                "mcp__playwright__browser_press_key", {"key": "Enter"}, timeout=30.0
            )
            or ""
        )
        if _is_tool_error(out):
            return out
        return "Pressed Enter on the Playwright page."

    return None


# ── Normal (OS-level) browser helpers ────────────────────────────────────
# Without Playwright the visible Chrome window is driven with keyboard and
# mouse. Tabs are enumerated in toolbar order (Ctrl+1 then Ctrl+Tab) and their
# URLs are read from the omnibox, so an already-open site (YouTube, DeepSeek,
# ChatGPT) is reused instead of spawning duplicate tabs through webbrowser.open.

_URL_PROBE = "\x00stonica-url-probe\x00"
_BLANK_URL_PREFIXES = (
    "about:blank",
    "chrome://newtab",
    "edge://newtab",
    "chrome-search://",
    "chrome://welcome",
)


def _get_clipboard() -> str:
    try:
        import tkinter as tk

        root = tk.Tk()
        try:
            root.withdraw()
            value = root.clipboard_get()
        except tk.TclError:
            value = ""
        finally:
            root.destroy()
        return value or ""
    except Exception:
        try:
            import pyperclip

            return pyperclip.paste() or ""
        except Exception:
            return ""


def _is_blank_tab(url: str, title: str = "") -> bool:
    if (title or "").strip().lower() in ("new tab", "about:blank"):
        return True
    low = (url or "").strip().lower()
    return (not low) or low.startswith(_BLANK_URL_PREFIXES)


def _switch_os_tab(gui, index: int, total: int) -> bool:
    """Switch to a 1-based tab index in Chrome/Edge/Firefox toolbar order."""
    if index < 1 or index > total:
        return False
    if index <= 8:
        gui.hotkey("ctrl", str(index))
    elif index == total:
        gui.hotkey("ctrl", "9")
    else:
        gui.hotkey("ctrl", "1")
        time.sleep(0.25)
        for _ in range(index - 1):
            gui.hotkey("ctrl", "tab")
            time.sleep(0.18)
    time.sleep(0.25)
    return True


def _current_tab_url(gui) -> str:
    """Read the active tab's URL through the omnibox (Ctrl+L, Ctrl+C, Esc)."""
    if _set_clipboard(_URL_PROBE):
        return ""
    gui.hotkey("ctrl", "l")
    time.sleep(0.12)
    gui.hotkey("ctrl", "c")
    time.sleep(0.15)
    value = _get_clipboard().strip()
    gui.press("esc")
    time.sleep(0.12)
    if not value or value == _URL_PROBE:
        return ""
    return value


def _scan_os_tabs(gui, limit: int = 12) -> list[dict]:
    """Every open browser tab as {index, title, url, current} in order."""
    saved_clip = _get_clipboard()
    rows: list[dict] = []
    try:
        start_url = _current_tab_url(gui)
        start_title = _clean_title(_active_title())
        gui.hotkey("ctrl", "1")
        time.sleep(0.35)
        first_key = None
        for i in range(max(1, limit)):
            title = _clean_title(_active_title()) or f"Tab {i + 1}"
            url = _current_tab_url(gui)
            key = (title, url)
            if i == 0:
                first_key = key
            elif key == first_key:
                break
            rows.append(
                {"index": i + 1, "title": title, "url": url, "current": False}
            )
            gui.hotkey("ctrl", "tab")
            time.sleep(0.25)
    finally:
        with contextlib.suppress(Exception):
            _set_clipboard(saved_clip)
    current_index = None
    for row in rows:
        if row["url"] == start_url and row["title"] == start_title:
            current_index = row["index"]
            break
    if current_index is None:
        for row in rows:
            if row["url"] == start_url:
                current_index = row["index"]
                break
    if current_index is None:
        current_index = 1
    for row in rows:
        row["current"] = row["index"] == current_index
    if rows and current_index != 1:
        _switch_os_tab(gui, current_index, len(rows))
    return rows


def _os_tab_list_text(rows: list[dict]) -> str:
    if not rows:
        return "No browser tabs are open."
    lines = ["Open browser tabs:"]
    for row in rows:
        current = " (current)" if row.get("current") else ""
        title = row.get("title") or "(untitled)"
        url = row.get("url") or ""
        lines.append(
            f"{row['index']}.{current} {title}" + (f" - {url}" if url else "")
        )
    return "\n".join(lines)


def _navigate_current_tab(gui, url: str) -> None:
    """Load a URL in the active tab via the address bar (no new tab)."""
    gui.hotkey("ctrl", "l")
    time.sleep(0.18)
    try:
        url.encode("ascii")
        gui.write(url, interval=0.01)
    except UnicodeEncodeError:
        _set_clipboard(url)
        gui.hotkey("ctrl", "v")
    time.sleep(0.12)
    gui.press("enter")
    time.sleep(0.45)


def _open_new_os_tab(gui, url: str = "") -> None:
    gui.hotkey("ctrl", "t")
    time.sleep(0.4)
    if url:
        _navigate_current_tab(gui, url)


def _os_navigate(url: str) -> str:
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    rows = _scan_os_tabs(gui)
    match = _find_open_tab(rows, url, same_site=False)
    if match is not None:
        current = next((r for r in rows if r.get("current")), None)
        if current is None or current["index"] != match["index"]:
            _switch_os_tab(gui, match["index"], len(rows))
        if _url_key(match["url"]) != _url_key(url) and not _is_site_root(url):
            _navigate_current_tab(gui, url)
            return (
                f"Opened {url} in existing tab {match['index']} ({match['title']})."
            )
        return (
            f"{url} is already open in tab {match['index']} ({match['title']}). "
            "Switched to that tab instead of opening another one."
        )
    current = next((r for r in rows if r.get("current")), None)
    if current is not None and _is_blank_tab(current["url"], current["title"]):
        _navigate_current_tab(gui, url)
        return f"Opened {url}."
    _open_new_os_tab(gui, url)
    return f"Opened {url} in a new tab."


def _os_search(term: str) -> str:
    target = "https://www.google.com/search?q=" + quote_plus(term)
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    rows = _scan_os_tabs(gui)
    match = _find_open_tab(rows, target, same_site=False)
    if match is not None:
        current = next((r for r in rows if r.get("current")), None)
        if current is None or current["index"] != match["index"]:
            _switch_os_tab(gui, match["index"], len(rows))
        return f"Searched Google for '{term}' in existing tab {match['index']}."
    current = next((r for r in rows if r.get("current")), None)
    if current is not None and (
        _is_blank_tab(current["url"], current["title"])
        or (
            _url_host(current["url"]) == "google.com"
            and "/search" in (current["url"] or "")
        )
    ):
        _navigate_current_tab(gui, target)
        return f"Searched Google for '{term}'."
    _open_new_os_tab(gui, target)
    return f"Searched Google for '{term}'."


def _os_youtube(term: str) -> str:
    """Search YouTube inside the existing YouTube tab (never a duplicate tab)."""
    target = "https://www.youtube.com/results?search_query=" + quote_plus(term)
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    rows = _scan_os_tabs(gui)
    match = _find_open_tab(rows, target, same_site=True)
    if match is not None:
        current = next((r for r in rows if r.get("current")), None)
        if current is None or current["index"] != match["index"]:
            _switch_os_tab(gui, match["index"], len(rows))
        _navigate_current_tab(gui, target)
        return (
            f"Searching YouTube for '{term}' in existing tab {match['index']} "
            f"({match['title']}). Results load in that same YouTube tab; then "
            "scroll and click the video by its visible title."
        )
    current = next((r for r in rows if r.get("current")), None)
    if current is not None and _is_blank_tab(current["url"], current["title"]):
        _navigate_current_tab(gui, target)
        return f"Searching YouTube for '{term}'."
    _open_new_os_tab(gui, target)
    return f"Searching YouTube for '{term}'."


def _os_list_tabs() -> str:
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    rows = _scan_os_tabs(gui)
    if not rows:
        return "I could not read the open tabs."
    return _os_tab_list_text(rows)


def _os_switch_tab(tab: str) -> str:
    if not tab:
        return "Which tab should I switch to?"
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    rows = _scan_os_tabs(gui)
    match = _tab_match(rows, tab)
    if match is None:
        return (
            f"No browser tab matches '{tab}' in the current list. Nothing was "
            "switched.\n" + _os_tab_list_text(rows)
        )
    _switch_os_tab(gui, match["index"], len(rows))
    return f"Switched to tab {match['index']}: {match['title']}."


def _os_close_tab(tab: str) -> str:
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    rows = _scan_os_tabs(gui)
    if not rows:
        return "No browser tabs are open. Nothing was closed."
    if tab:
        match = _tab_match(rows, tab)
        if match is None:
            return (
                f"No browser tab matches '{tab}' in the current list. Nothing "
                "was closed.\n" + _os_tab_list_text(rows)
            )
        _switch_os_tab(gui, match["index"], len(rows))
    else:
        match = next((r for r in rows if r.get("current")), rows[0])
    gui.hotkey("ctrl", "w")
    time.sleep(0.45)
    if not _focus_browser():
        return f"Closed tab {match['index']}: {match['title']}. The browser window is now closed."
    remaining = _scan_os_tabs(gui)
    return (
        f"Closed tab {match['index']}: {match['title']}.\n"
        "Tab numbers changed after closing - use this fresh list:\n"
        + _os_tab_list_text(remaining)
    )


def _os_scroll(direction: str) -> str:
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    if direction in ("top", "home"):
        gui.hotkey("ctrl", "home")
    elif direction in ("bottom", "end"):
        gui.hotkey("ctrl", "end")
    else:
        gui.press("pagedown" if direction == "down" else "pageup", presses=1)
    return f"Scrolled {direction}."


def _os_type(value: str, submit: bool = False) -> str:
    if not _focus_browser():
        return "No browser window is open."
    if not value:
        return "What should I type?"
    gui = _gui()
    gui.write(value, interval=0.02)
    if submit:
        time.sleep(0.15)
        gui.press("enter")
        return "Typed into the page and pressed Enter."
    return (
        "Typed into the page. Call browser_control(action=submit) to press Enter."
    )


def _os_submit() -> str:
    if not _focus_browser():
        return "No browser window is open."
    _gui().press("enter")
    return "Pressed Enter."


def _os_click_candidates(needle: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", needle or "").strip()
    if not cleaned:
        return []
    words = cleaned.split()
    candidates = [cleaned]
    for count in (5, 4, 3, 2):
        if len(words) > count:
            phrase = " ".join(words[:count])
            if phrase not in candidates:
                candidates.append(phrase)
    return candidates


def _os_click_text(needle: str) -> str:
    """Open a link/video by its visible text in the visible browser window.

    Uses Chrome's find bar (Ctrl+F): the match is highlighted, Escape returns
    focus to the page and Enter activates the link it is in. The window title
    is checked to confirm navigation; mismatched titles fall back to shorter
    phrases and then to OCR clicking on the visible title.
    """
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    before = _clean_title(_active_title())
    for candidate in _os_click_candidates(needle):
        gui.hotkey("ctrl", "f")
        time.sleep(0.25)
        gui.write(candidate, interval=0.02)
        time.sleep(0.4)
        gui.press("esc")
        time.sleep(0.15)
        gui.press("enter")
        for _ in range(8):
            time.sleep(0.35)
            after = _clean_title(_active_title())
            if after and after != before:
                return f"Opened '{needle}'."
    point = _find_text(needle)
    if point is not None:
        gui.click(point[0], point[1])
        time.sleep(0.9)
        after = _clean_title(_active_title())
        if after and after != before:
            return f"Opened '{needle}'."
        return f"Clicked '{needle}'."
    return f"I could not find '{needle}' on the page."


def _looks_like_page_text(text: str) -> bool:
    if not text or len(text) < 20:
        return False
    if re.fullmatch(r"https?://\S+", text.strip()):
        return False
    return True


def _os_page_clipboard(gui) -> tuple[str, str]:
    """Focus the page body, select all and press Ctrl+C. Returns (text, error)."""
    rect = None
    try:
        import pygetwindow as gw

        window = gw.getActiveWindow()
        if window and window.width > 200 and window.height > 200:
            rect = (int(window.left), int(window.top), int(window.width), int(window.height))
    except Exception:
        rect = None
    for fx, fy in ((0.9, 0.45), (0.5, 0.4), (0.5, 0.55)):
        if rect is not None:
            x = rect[0] + int(rect[2] * fx)
            y = rect[1] + int(rect[3] * fy)
        else:
            try:
                import pyautogui

                width, height = pyautogui.size()
                x, y = int(width * fx), int(height * fy)
            except Exception:
                return "", "I could not find the browser window area."
        gui.click(x, y)
        time.sleep(0.25)
        if _set_clipboard(_URL_PROBE):
            return "", "I could not access the clipboard."
        gui.hotkey("ctrl", "a")
        time.sleep(0.2)
        gui.hotkey("ctrl", "c")
        time.sleep(0.5)
        text = _get_clipboard().strip()
        if text == _URL_PROBE:
            continue
        if _looks_like_page_text(text):
            return text, ""
    return "", (
        "I could not copy any page text. The page may still be loading, or the "
        "focused spot was inside the address bar or a text box."
    )


def _os_copy(explicit: str = "") -> str:
    if explicit:
        err = _set_clipboard(explicit)
        if err:
            return f"I could not copy the text to the clipboard: {err}"
        return f"Copied {len(explicit)} characters to the clipboard."
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    copied, err = _os_page_clipboard(gui)
    if err:
        return err
    return (
        f"Copied {len(copied)} characters of page text to the clipboard "
        "(focused the page, then Ctrl+A and Ctrl+C). "
        "To paste into Notepad: focus Notepad, then Ctrl+V."
    )


def _os_page_text() -> str:
    if not _focus_browser():
        return "No browser window is open."
    gui = _gui()
    copied, err = _os_page_clipboard(gui)
    if err:
        return err
    limit = 8_000
    if len(copied) > limit:
        copied = copied[:limit] + "\n…(page text truncated)"
    return "Page text:\n" + copied


def browser_control(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "").strip().lower().replace(" ", "_")
    if not action:
        return "Which browser action should I perform?"

    url = str(parameters.get("url") or "").strip()
    query = str(parameters.get("query") or "").strip()
    text = str(parameters.get("text") or "").strip()
    description = str(parameters.get("description") or "").strip()
    direction = str(parameters.get("direction") or "down").lower()

    try:
        manager = _playwright_manager()
        if manager is not None:
            handled = _browser_control_playwright(action, parameters, manager)
            if handled is not None:
                return handled

        if action in ("navigate", "go", "open"):
            target = _url(url or query)
            if _already_opened(target):
                return f"{target} was already opened a moment ago."
            result, ok = _playwright_open(target)
            if result:
                if ok:
                    _remember_opened(target)
                return result
            out = _os_navigate(target)
            if not out.startswith(("No browser", "I could not")):
                _remember_opened(target)
            return out

        if action in ("new_tab", "tab"):
            target = _url(url or query) if (url or query) else ""
            if target and _already_opened(target):
                return f"{target} was already opened a moment ago."
            result, ok = _playwright_open(target or "https://www.google.com", new_tab=True)
            if result:
                if ok:
                    _remember_opened(target or "https://www.google.com")
                return result
            if not _focus_browser():
                return "No browser window is open."
            _open_new_os_tab(_gui(), target)
            if target:
                _remember_opened(target)
                return f"Opened a new tab at {target}."
            return "Opened a new tab."

        if action == "search":
            term = query or url or text
            if not term:
                return "What should I search for?"
            target = "https://www.google.com/search?q=" + quote_plus(term)
            if _already_opened(target):
                return "That search was already opened a moment ago."
            result, ok = _playwright_open(target)
            if result:
                if ok:
                    _remember_opened(target)
                return f"Searched Google for '{term}'.\n{result}"
            out = _os_search(term)
            if not out.startswith(("No browser", "I could not")):
                _remember_opened(target)
            return out

        if action == "youtube":
            term = query or url or text
            if not term:
                return "What should I play on YouTube?"
            target = "https://www.youtube.com/results?search_query=" + quote_plus(term)
            if _already_opened(target):
                return "That YouTube search was already opened a moment ago."
            result, ok = _playwright_open(target)
            if result:
                if ok:
                    _remember_opened(target)
                return f"Searching YouTube for '{term}'.\n{result}"
            out = _os_youtube(term)
            if not out.startswith(("No browser", "I could not")):
                _remember_opened(target)
            return out

        if action in ("list_tabs", "tabs"):
            if manager is not None:
                raw = _pw_tabs(manager, "list")
                if _is_tool_error(raw):
                    return raw
                rows = _parse_tabs(raw)
                if not rows:
                    return (
                        "No Playwright tabs are open right now. "
                        "Use browser_control(action=navigate, url=<site>) to open one."
                    )
                return _tab_list_text(rows)
            return _os_list_tabs()

        if action in ("switch_tab", "close_tab"):
            tab = str(parameters.get("tab") or "").strip()
            if manager is not None:
                raw = _pw_tabs(manager, "list")
                if _is_tool_error(raw):
                    return raw
                rows = _parse_tabs(raw)
                if action == "switch_tab":
                    if not tab:
                        return "Which tab should I switch to?"
                    match = _tab_match(rows, tab)
                    if match is None:
                        available = (
                            ", ".join(f"{r['index']}: {r['title']}" for r in rows)
                            or "none"
                        )
                        return (
                            f"No Playwright-controlled tab matches '{tab}' (tabs in my session: {available}). "
                            "Use browser_control(action=navigate, url=<site>) to open that site in the "
                            "Playwright tab; it uses the same Chrome profile and logins as your other tabs."
                        )
                    out = _pw_tabs(manager, "select", index=match["index"])
                    if _is_tool_error(out):
                        return out
                    fresh = _pw_tabs(manager, "list")
                    note = (
                        "\n" + _tab_list_text(_parse_tabs(fresh))
                        if not _is_tool_error(fresh) and fresh
                        else ""
                    )
                    return f"Switched to tab {match['index']}: {match['title']}.{note}"
                if not rows:
                    return "No Playwright tabs are open. Nothing was closed."
                if tab:
                    match = _tab_match(rows, tab)
                    if match is None:
                        return (
                            f"No Playwright tab matches '{tab}' in the current list. "
                            "Nothing was closed.\n" + _tab_list_text(rows)
                        )
                else:
                    match = next((r for r in rows if r["current"]), rows[0])
                out = _pw_tabs(manager, "close", index=match["index"])
                if _is_tool_error(out):
                    return out
                fresh = _pw_tabs(manager, "list")
                remaining = _parse_tabs(fresh) if not _is_tool_error(fresh) else []
                return (
                    f"Closed tab {match['index']}: {match['title']}.\n"
                    "Tab numbers changed after closing - use this fresh list:\n"
                    + _tab_list_text(remaining)
                )
            if action == "switch_tab":
                return _os_switch_tab(tab)
            return _os_close_tab(tab)

        if action == "scroll":
            return _os_scroll(direction)

        if action in ("back", "forward", "refresh", "reload"):
            if not _focus_browser():
                return "No browser window is open."
            gui = _gui()
            key = {"back": ("alt", "left"), "forward": ("alt", "right")}.get(action)
            if key:
                gui.hotkey(*key)
            else:
                gui.press("f5")
            return f"{action.title()}."

        if action in ("open_link", "click"):
            needle = text or description or query
            if not needle:
                return "Which link should I open?"
            return _os_click_text(needle)

        if action in ("type", "fill"):
            return _os_type(text or query, bool(parameters.get("submit")))

        if action in ("submit", "enter", "press_enter"):
            return _os_submit()

        if action == "copy":
            return _os_copy(text or description)

        if action in ("page_text", "read_page"):
            return _os_page_text()

        if action == "screenshot":
            if not _focus_browser():
                return "No browser window is open."
            path = str(parameters.get("path") or "").strip()
            if not path:
                from pathlib import Path

                path = str(Path.home() / "Desktop" / time.strftime("Browser_%Y%m%d_%H%M%S.png"))
            _gui().screenshot().save(path)
            return f"Saved a browser screenshot to {path}."

        if action in ("close", "quit"):
            if not _focus_browser():
                return "No browser window is open."
            _gui().hotkey("alt", "f4")
            return "Closed the browser window."

        if action == "maximize":
            if not _focus_browser():
                return "No browser window is open."
            if _SYSTEM == "Windows":
                _gui().hotkey("win", "up")
            else:
                _gui().hotkey("ctrl", "cmd", "f")
            return "Maximised the browser."

        return f"Unknown browser action '{action}'."
    except Exception as exc:
        return f"Browser control failed: {exc}"


def _find_text(needle: str):
    """Locate visible text on screen, tolerating wrapped/misspelled titles."""
    from core import ocr

    gui = _gui()
    image = gui.screenshot()
    hit = ocr.find(image, needle)
    if hit:
        return (int(hit["x"]), int(hit["y"]))
    try:
        stop = {"the", "and", "for", "with", "from", "this", "that", "video"}
        tokens = [
            token
            for token in ocr.normalise(needle).split()
            if len(token) >= 3 and token not in stop
        ]
        if not tokens:
            return None
        words = ocr.words(image)
        if not words:
            return None
        lines: list[dict] = []
        for word in sorted(words, key=lambda w: (w["top"], w["left"])):
            centre = word["top"] + word["height"] / 2
            for line in lines:
                tolerance = max(word["height"], line["height"], 12) * 0.7
                if abs(centre - line["cy"]) <= tolerance:
                    line["words"].append(word)
                    line["cy"] = sum(
                        w["top"] + w["height"] / 2 for w in line["words"]
                    ) / len(line["words"])
                    line["height"] = max(line["height"], word["height"])
                    break
            else:
                lines.append(
                    {"cy": centre, "height": word["height"], "words": [word]}
                )
        best = None
        for line in lines:
            recognised = [ocr.normalise(w["text"]) for w in line["words"]]
            recognised = [text for text in recognised if text]
            if not recognised:
                continue
            score = 0
            for token in tokens:
                if any(token in text for text in recognised):
                    score += 1
            if score and (best is None or score > best[0]):
                best = (score, line)
        if best is None or best[0] < min(2, len(tokens)):
            return None
        ws = best[1]["words"]
        left = min(w["left"] for w in ws)
        right = max(w["left"] + w["width"] for w in ws)
        y = sum(w["top"] + w["height"] / 2 for w in ws) / len(ws)
        return (int((left + right) / 2), int(y))
    except Exception:
        return None


TOOL = {
    "name": "browser_control",
    "description": (
        "Controls the web browser: navigate, new_tab, search, youtube, "
        "list_tabs, switch_tab, close_tab, scroll, type (pass submit=true to "
        "press Enter), submit, click/open_link, screenshot, page_text, copy, "
        "back, forward, refresh, close, maximize. "
        "It works in two modes. Normal mode (no mcp__playwright__browser_* "
        "tools in your tool list) drives the visible Chrome window directly: "
        "navigate/youtube reuse an already-open tab for that site instead of "
        "opening duplicates, type/scroll act on the current page, click finds "
        "the link/video title and opens it, page_text and copy focus the page "
        "body then select all + Ctrl+C (copy leaves the text on the clipboard "
        "to paste into Notepad with Ctrl+V). In Playwright mode "
        "(mcp__playwright__browser_* tools are available) every action is "
        "Playwright-backed on the same tab those tools control: "
        "navigate/new_tab/search/youtube/list_tabs/switch_tab/close_tab, scroll, "
        "type (finds the editable input itself; pass submit=true to press "
        "Enter), click by visible text, screenshot, back, forward, refresh, "
        "page_text (read the visible page text), and copy (copies the page text "
        "to the clipboard - use this to copy a chat answer/script for Notepad, "
        "then paste; do not copy via keyboard across windows). An already-open "
        "site in a Playwright tab is reused (switched to) instead of opened "
        "again, including aliases like chat.openai.com/chatgpt.com. A blank or "
        "about:blank snapshot means no page is open: call "
        "browser_control(action=navigate, url=...) instead of switch_tab. One "
        "request needs only one navigate call; use new_tab only when the user "
        "explicitly asks for a new tab; never open sites the user did not ask "
        "for. For exact DOM work in Playwright mode (chat input ref, specific "
        "buttons/links, forms) use mcp__playwright__browser_snapshot first; if "
        "the snapshot is truncated or the input is not visible, call "
        "mcp__playwright__browser_find (text or regex) and pass the ref it "
        "returns to browser_type or browser_click."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "The browser action."},
            "url": {"type": "STRING", "description": "URL or site name."},
            "query": {"type": "STRING", "description": "Search text."},
            "text": {"type": "STRING", "description": "Visible link or element text."},
            "description": {"type": "STRING", "description": "Element to click."},
            "x": {"type": "INTEGER", "description": "Absolute X."},
            "y": {"type": "INTEGER", "description": "Absolute Y."},
            "clicks": {"type": "INTEGER", "description": "1 or 2."},
            "tab": {"type": "STRING", "description": "Tab number or title fragment."},
            "direction": {"type": "STRING", "description": "down | up | top | bottom"},
            "submit": {
                "type": "BOOLEAN",
                "description": "For type: press Enter after typing (submit).",
            },
        },
        "required": ["action"],
    },
    "handler": browser_control,
}
