"""
Browser control for Chrome/Edge.

Navigation and search open a URL directly (reliable, no focus race). In-page
work — scrolling, clicking a visible link, switching tabs — uses keyboard
shortcuts and OCR through pyautogui. Nothing here types into a password field
unless the user explicitly asked for it.
"""

from __future__ import annotations

import contextlib
import platform
import re
import time
import webbrowser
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
    try:
        import pygetwindow as gw

        for window in gw.getAllWindows():
            title = (window.title or "").lower()
            if any(name in title for name in ("chrome", "edge", "firefox", "brave", "opera")):
                with contextlib.suppress(Exception):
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
    """Find a tab by index or by title/URL substring."""
    wanted = (wanted or "").strip()
    if not wanted:
        return None
    if wanted.isdigit():
        for row in rows:
            if row["index"] == int(wanted):
                return row
    needle = wanted.lower()
    for row in rows:
        if needle in row["title"].lower() or needle in row["url"].lower():
            return row
    return None


def _pw_tabs(manager, action: str, **kwargs) -> str:
    args = {"action": action, **kwargs}
    return str(manager.call_tool("mcp__playwright__browser_tabs", args, timeout=30.0) or "")


def _is_tool_error(text: str) -> bool:
    return text.startswith(("Error:", "MCP tool", "The '"))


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
        if action in ("navigate", "go", "open"):
            target = _url(url or query)
            if _already_opened(target):
                return f"{target} was already opened a moment ago."
            result, ok = _playwright_open(target)
            if result:
                if ok:
                    _remember_opened(target)
                return result
            _open(target)
            _remember_opened(target)
            return f"Opened {target}."

        if action in ("new_tab", "tab"):
            target = _url(url or query) if (url or query) else "https://www.google.com"
            if _already_opened(target):
                return f"{target} was already opened a moment ago."
            result, ok = _playwright_open(target, new_tab=True)
            if result:
                if ok:
                    _remember_opened(target)
                return result
            _open(target, new_tab=True)
            _remember_opened(target)
            return f"Opened a new tab at {target}."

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
            _open(target)
            _remember_opened(target)
            return f"Searched Google for '{term}'."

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
            _open(target)
            _remember_opened(target)
            return f"Searching YouTube for '{term}'."

        if action in ("list_tabs", "tabs"):
            manager = _playwright_manager()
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
                lines = [
                    "Playwright-controlled tabs (use the number or a title with switch_tab):"
                ]
                for row in rows:
                    current = " (current)" if row["current"] else ""
                    lines.append(f"{row['index']}.{current} {row['title']} - {row['url']}")
                return "\n".join(lines)
            if not _focus_browser():
                return "No browser window is open."
            gui = _gui()
            titles = []
            seen = set()
            for _ in range(12):
                title = _clean_title(_active_title())
                if title and title not in seen:
                    seen.add(title)
                    titles.append(title)
                gui.hotkey("ctrl", "tab")
                time.sleep(0.18)
            if not titles:
                return "I could not read the open tabs."
            return "Open tabs:\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(titles, 1))

        if action in ("switch_tab", "close_tab"):
            tab = str(parameters.get("tab") or "").strip()
            manager = _playwright_manager()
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
                    return f"Switched to tab {match['index']}: {match['title']}."
                if not rows:
                    return "No Playwright tabs are open. Nothing was closed."
                if tab:
                    match = _tab_match(rows, tab)
                    if match is None:
                        return (
                            f"I could not find a Playwright tab matching '{tab}'. "
                            "Nothing was closed."
                        )
                else:
                    match = next((r for r in rows if r["current"]), rows[0])
                out = _pw_tabs(manager, "close", index=match["index"])
                if _is_tool_error(out):
                    return out
                return f"Closed tab {match['index']}: {match['title']}."
            if not _focus_browser():
                return "No browser window is open."
            gui = _gui()
            if action == "switch_tab":
                if not tab:
                    return "Which tab should I switch to?"
                if tab.isdigit():
                    gui.hotkey("ctrl", str(int(tab)))
                    return f"Switched to tab {tab}."
                for _ in range(12):
                    gui.hotkey("ctrl", "tab")
                    if tab.lower() in _active_title().lower():
                        return f"Switched to {_clean_title(_active_title())}."
                return f"I could not find a tab matching '{tab}'."
            if tab.isdigit():
                gui.hotkey("ctrl", str(int(tab)))
                time.sleep(0.2)
            elif tab:
                found = False
                for _ in range(12):
                    gui.hotkey("ctrl", "tab")
                    if tab.lower() in _active_title().lower():
                        found = True
                        break
                if not found:
                    return f"I could not find a tab matching '{tab}'. Nothing was closed."
            gui.hotkey("ctrl", "w")
            return "Closed the tab."

        if action == "scroll":
            if not _focus_browser():
                return "No browser window is open."
            gui = _gui()
            if direction in ("top", "home"):
                gui.hotkey("ctrl", "home")
            elif direction in ("bottom", "end"):
                gui.hotkey("ctrl", "end")
            else:
                gui.press("pagedown" if direction == "down" else "pageup", presses=2)
            return f"Scrolled {direction}."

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
            if not _focus_browser():
                return "No browser window is open."
            needle = text or description or query
            if not needle:
                return "Which link should I open?"
            try:
                point = _find_text(needle)
            except Exception as exc:
                return f"I cannot read the page right now: {exc}"
            if point is None:
                return f"I could not see '{needle}' on the page."
            gui = _gui()
            clicks = 2 if int(parameters.get("clicks") or 1) == 2 else 1
            gui.click(point[0], point[1], clicks=clicks)
            return f"Clicked '{needle}'."

        if action in ("type", "fill"):
            if not _focus_browser():
                return "No browser window is open."
            value = text or query
            if not value:
                return "What should I type?"
            gui = _gui()
            gui.write(value, interval=0.02)
            return "Typed into the page."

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
    from core import ocr

    gui = _gui()
    hit = ocr.find(gui.screenshot(), needle)
    return (int(hit["x"]), int(hit["y"])) if hit else None


TOOL = {
    "name": "browser_control",
    "description": (
        "Controls the web browser for navigation and window-level work: "
        "navigate, new_tab, search, youtube, list_tabs, switch_tab, close_tab, "
        "scroll, back, forward, refresh, screenshot, close, maximize. When "
        "Playwright MCP is connected, navigate/new_tab/search/youtube open in the "
        "same Chrome tab that the mcp__playwright__browser_* tools control, and "
        "list_tabs/switch_tab/close_tab operate on those Playwright-controlled "
        "tabs only. A site already open in a Playwright tab is reused (switched "
        "to) instead of opened again. A blank/about:blank snapshot means no page "
        "is open in the Playwright tab: call browser_control(action=navigate, "
        "url=...) instead of switch_tab. To go to a site the user has open in "
        "another Chrome tab, navigate to that site's URL in the Playwright tab "
        "(same profile, same logins). One request needs only one navigate call. "
        "Use new_tab only when the user explicitly asks for a new tab; never "
        "open sites the user did not ask for. For in-page DOM work (type in a "
        "chat box, click a button, fill a form, read the page) use the "
        "mcp__playwright__browser_* tools: snapshot first; if the snapshot is "
        "truncated or the input box is not visible, use browser_find and pass "
        "the ref it returns to browser_type or browser_click - never type "
        "blindly with computer_control."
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
        },
        "required": ["action"],
    },
    "handler": browser_control,
}
