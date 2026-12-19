# actions/browser_control.py
from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import subprocess
import time
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

_SYS = platform.system()
_IS_WIN = _SYS == "Windows"
_pyautogui = None
_pygetwindow = None
_uia_desktop = None

_TAB_WORDS = {
    "newtab",
    "new tab",
    "new_tab",
    "nayi tab",
    "naya tab",
    "tab",
    "blank",
    "about:blank",
}
_TAB_STOPWORDS = {
    "tab",
    "tabs",
    "wali",
    "wala",
    "wale",
    "page",
    "pe",
    "par",
    "me",
    "mein",
    "the",
    "please",
    "kholo",
    "karo",
    "open",
    "switch",
    "jao",
    "aao",
    "number",
    "no",
    "result",
    "results",
    "link",
}

# When the model sends a bare name with no dot and no space, these are the
# sites it almost certainly means — take the user straight there instead of
# running it through Google.
_BARE_DOMAINS = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "facebook": "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://twitter.com",
    "x": "https://x.com",
    "whatsapp": "https://web.whatsapp.com",
    "wikipedia": "https://en.wikipedia.org",
    "wiki": "https://en.wikipedia.org",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "reddit": "https://www.reddit.com",
    "tiktok": "https://www.tiktok.com",
    "maps": "https://www.google.com/maps",
    "google map": "https://www.google.com/maps",
    "google maps": "https://www.google.com/maps",
    "google drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "chatgpt": "https://chatgpt.com",
    "chat gpt": "https://chatgpt.com",
    "netflix": "https://www.netflix.com",
    "spotify": "https://open.spotify.com",
    "telegram": "https://web.telegram.org",
    "discord": "https://discord.com/app",
    "amazon": "https://www.amazon.com",
    "daraz": "https://www.daraz.pk",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "outlook": "https://outlook.live.com",
    "hotmail": "https://outlook.live.com",
}


def _import_automation():
    global _pyautogui, _pygetwindow
    if _pyautogui is None:
        with contextlib.suppress(Exception):
            import pyautogui as _pa

            _pa.FAILSAFE = False
            _pa.PAUSE = 0.02
            _pyautogui = _pa
    if _pygetwindow is None and _IS_WIN:
        with contextlib.suppress(Exception):
            import pygetwindow as _gw

            _pygetwindow = _gw
    return _pyautogui, _pygetwindow


if _IS_WIN:
    with contextlib.suppress(Exception):
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)


def _find_browser_window():
    _, gw = _import_automation()
    if gw is None:
        return None
    with contextlib.suppress(Exception):
        for name in ("Google Chrome", "Chrome", "Chromium", "Microsoft Edge", "Edge"):
            for w in gw.getWindowsWithTitle(name):
                if any(k in (w.title or "").lower() for k in ("jarvis", "stonica")):
                    continue
                return w
    return None


def _current_tab_url_known() -> str:
    """Best-effort address-bar URL; '' when it cannot be read (not free!)."""
    return _current_url()


def _current_tab_free() -> bool:
    """True when the current tab shows nothing worth preserving.

    'No URL readable' is NOT free — we refuse to overwrite an unknown page.
    A new empty tab reports as free via its title.
    """
    url = (_current_tab_url_known() or "").lower()
    title = ""
    win = _find_browser_window()
    if win is not None:
        title = (win.title or "").lower().strip()
    for pattern in (
        "about:blank",
        "about:newtab",
        "chrome://newtab",
        "chrome://new-tab",
        "edge://newtab",
        "edge://startpage",
        "chrome-search://",
    ):
        if pattern in url:
            return True
    if title.startswith(("new tab", "start page", "untitled", "chrome home")):
        return True
    # Both unreadable -> treat the tab as occupied; never overwrite an unknown page.
    return False


def _focus_window(win):
    if win is None:
        return False
    try:
        if getattr(win, "isMinimized", False):
            win.restore()
            time.sleep(0.25)
        win.activate()
        time.sleep(0.35)
        return True
    except Exception:
        return False


def _minimize_assistant():
    _, gw = _import_automation()
    if gw is None:
        return
    with contextlib.suppress(Exception):
        for name in ("Stonica", "STONICA", "Jarvis", "JARVIS", "MyJarvis", "MARK LIV"):
            for w in gw.getWindowsWithTitle(name):
                if not getattr(w, "isMinimized", False):
                    w.minimize()
                    time.sleep(0.15)


# ── Tabs ─────────────────────────────────────────────────────────────────────
# Chrome exposes its tab strip through UI Automation, so we can read real tab
# titles and jump straight to one instead of cycling blindly with Ctrl+Tab.


def _uia_window():
    """The open Chrome/Edge window as a pywinauto UIA wrapper, or None."""
    global _uia_desktop
    if _uia_desktop is None:
        try:
            from pywinauto import Desktop

            _uia_desktop = Desktop(backend="uia")
        except Exception:
            _uia_desktop = False
    if not _uia_desktop:
        return None
    with contextlib.suppress(Exception):
        for w in _uia_desktop.windows():
            t = (w.window_text() or "").lower()
            if "google chrome" in t or "microsoft edge" in t or "chromium" in t:
                return w
    return None


def _clean_tab_title(title):
    t = (title or "").strip()
    for suffix in (" - Google Chrome", " - Microsoft Edge", " - Chromium"):
        if t.endswith(suffix):
            t = t[: -len(suffix)]
    # Chrome appends " - Memory usage - 571 MB" in some UIA builds
    idx = t.rfind(" - Memory usage - ")
    if idx != -1:
        t = t[:idx]
    return t.strip()


def _tab_titles():
    """Real tab titles from UI Automation (fallback: keyboard walk)."""
    w = _uia_window()
    if w is not None:
        with contextlib.suppress(Exception):
            tabs = w.descendants(control_type="TabItem")
            titles = [_clean_tab_title(t.window_text()) for t in tabs]
            if titles:
                return titles
    return _tab_titles_keyboard()


def _tab_titles_keyboard():
    pa, _ = _import_automation()
    win = _find_browser_window()
    if pa is None or win is None:
        return []
    start = _clean_tab_title(win.title or "")
    if not start:
        return []
    titles = [start]
    for _ in range(1, 25):
        try:
            pa.hotkey("ctrl", "tab")
            time.sleep(0.3)
            t = _clean_tab_title(win.title or "")
        except Exception:
            break
        if not t or t == start:
            break
        titles.append(t)
    return titles


def _format_tab_list(titles):
    return "Open tabs:\n" + "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))


def _best_tab_match(query, titles):
    q = (query or "").lower().strip()
    if not q:
        return None
    best, best_score = None, 0.0
    tokens = [t for t in re.split(r"\W+", q) if len(t) > 2 and t not in _TAB_STOPWORDS]
    for i, title in enumerate(titles):
        low = title.lower()
        if q in low:
            score = 100 + len(q)
        else:
            score = (
                (60.0 * sum(1 for t in tokens if t in low) / len(tokens))
                if tokens
                else 0
            )
        if score > best_score:
            best, best_score = i, score
    return best if best_score >= 40 else None


def _select_tab(idx, titles):
    """Activate tab #idx (0-based). UIA select first, keyboard as fallback."""
    w = _uia_window()
    if w is not None:
        try:
            tabs = w.descendants(control_type="TabItem")
            if 0 <= idx < len(tabs):
                try:
                    tabs[idx].select()
                except Exception:
                    tabs[idx].click_input()
                time.sleep(0.35)
                return True
        except Exception:
            pass
    pa, _ = _import_automation()
    if pa is None:
        return False
    with contextlib.suppress(Exception):
        if idx < 8:
            pa.hotkey("ctrl", str(idx + 1))
            time.sleep(0.35)
            return True
        if idx == 8:
            pa.hotkey("ctrl", "9")
            time.sleep(0.35)
            return True
    return False


def list_tabs():
    win = _find_browser_window()
    if win is None:
        return "Chrome open nahi hai."
    titles = _tab_titles()
    if not titles:
        return "Tab list nahi mil saki."
    return _format_tab_list(titles)


def switch_tab(tab):
    """tab = 1-based number or a fragment of the tab title."""
    win = _find_browser_window()
    if win is None:
        return "Chrome open nahi hai."
    _minimize_assistant()
    if not _focus_window(win):
        return "Could not focus Chrome."
    titles = _tab_titles()
    if not titles:
        return "Tab list nahi mil saki."
    raw = str(tab or "").strip()
    if not raw:
        return _format_tab_list(titles)
    m = re.fullmatch(
        r"(?:tab\s*)?(?:no\.?\s*)?(\d+)(?:\s*(?:st|nd|rd|th))?(?:\s*tab)?", raw, re.I
    )
    if m:
        num = int(m.group(1))
        if not 1 <= num <= len(titles):
            return f"Tab {num} nahi hai.\n{_format_tab_list(titles)}"
        idx = num - 1
    else:
        idx = _best_tab_match(raw, titles)
        if idx is None:
            return f"'{raw}' jaisi tab nahi mili.\n{_format_tab_list(titles)}"
    if _select_tab(idx, titles):
        return f"Tab {idx + 1} pe aa gaya: {titles[idx]}"
    return f"Tab switch fail hua: {titles[idx]}"


def next_tab():
    pa, _ = _import_automation()
    win = _find_browser_window()
    if pa is None or win is None:
        return "Chrome open nahi hai."
    if not _focus_window(win):
        return "Could not focus Chrome."
    pa.hotkey("ctrl", "tab")
    time.sleep(0.4)
    return f"Agli tab: {_clean_tab_title(win.title or '')}"


def prev_tab():
    pa, _ = _import_automation()
    win = _find_browser_window()
    if pa is None or win is None:
        return "Chrome open nahi hai."
    if not _focus_window(win):
        return "Could not focus Chrome."
    pa.hotkey("ctrl", "shift", "tab")
    time.sleep(0.4)
    return f"Pichli tab: {_clean_tab_title(win.title or '')}"


def _paste_text(text):
    """Clipboard paste (Ctrl+V) — Urdu/punctuation bhi theek jaata hai."""
    pa, _ = _import_automation()
    if pa is None:
        return False
    try:
        import pyperclip

        pyperclip.copy(text)
        pa.hotkey("ctrl", "v")
        time.sleep(0.15)
        return True
    except Exception:
        pass  # fall through to typewrite
    try:
        pa.typewrite(text, interval=0.02)
        time.sleep(0.15)
        return True
    except Exception:
        return False


def _open_url_in_tab(url):
    pa, _ = _import_automation()
    if pa is None:
        return "pyautogui unavailable."
    if not url:
        return "URL khali hai."
    try:
        pa.hotkey("ctrl", "l")
        time.sleep(0.25)
        pa.hotkey("ctrl", "a")
        time.sleep(0.10)
        _paste_text(url)
        pa.press("enter")
        time.sleep(0.6)
        return f"Opened {url}"
    except Exception as exc:
        return f"Navigation failed: {exc}"


def _embedded_url(url):
    """Pull the real destination out of Google/Bing redirect links.

    Google result links look like ``/url?q=https://en.wikipedia.org/...``.
    Passing that straight to the address bar produces ``https:///url?q=...``
    and Chrome shows an error page — which is exactly the failure seen when
    trying to open a result link.
    """
    candidate = url
    if candidate.startswith("//"):
        candidate = "https:" + candidate
    elif candidate.startswith("/"):
        candidate = "https://www.google.com" + candidate
    elif "://" not in candidate:
        candidate = "https://" + candidate
    try:
        qs = parse_qs(urlparse(candidate).query)
    except Exception:
        return None
    for key in ("q", "url", "uddg", "u"):
        for value in qs.get(key, []):
            value = unquote(value)
            if value.startswith(("http://", "https://")):
                return value
    return None


def _normalise_url(url):
    url = (url or "").strip().strip("\"'")
    if not url:
        return ""

    embedded = _embedded_url(url)
    if embedded:
        return embedded
    if url.startswith("//"):
        return "https:" + url
    if url.startswith(("http://", "https://", "file://")):
        return url
    if url.startswith("/"):
        return "https://www.google.com" + url

    low = url.lower()
    if low in _BARE_DOMAINS:
        return _BARE_DOMAINS[low]

    if " " not in url:
        first = low.split("/")[0]
        if "." in first and not first.startswith("."):
            return "https://" + url

    # "<site> <query>" — search inside that site instead of Google
    first, _, rest = low.partition(" ")
    rest = url[len(first) :].strip()
    if rest:
        if first in ("youtube", "yt"):
            return "https://www.youtube.com/results?search_query=" + quote_plus(rest)
        if first in ("maps", "googlemap"):
            return "https://www.google.com/maps/search/" + quote_plus(rest)
        if first == "google" and rest.lower().startswith(("map ", "maps ")):
            q = rest[4:] if rest.lower().startswith("map ") else rest[5:]
            return "https://www.google.com/maps/search/" + quote_plus(q.strip())
        if first in ("wikipedia", "wiki"):
            return "https://en.wikipedia.org/w/index.php?search=" + quote_plus(rest)
        if first == "tiktok":
            return "https://www.tiktok.com/search?q=" + quote_plus(rest)
        if first == "amazon":
            return "https://www.amazon.com/s?k=" + quote_plus(rest)

    return "https://www.google.com/search?q=" + quote_plus(url)


def launch_chrome(url=None):
    _minimize_assistant()
    existing = _find_browser_window()
    if existing is not None and _focus_window(existing):
        if url:
            return navigate(url, already_focused=True)
        return "Chrome is already open — brought it to the front."
    exe = None
    for candidate in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ):
        if os.path.exists(candidate):
            exe = candidate
            break
    try:
        if exe:
            args = [exe]
            if url:
                args.append(url)
            subprocess.Popen(args, shell=False)
        elif _IS_WIN:
            os.system(f'start "" chrome "{url or ""}"')
        else:
            subprocess.Popen(["google-chrome", url or ""], shell=False)
    except Exception as exc:
        return f"Could not launch Chrome: {exc}"
    for _ in range(20):
        time.sleep(0.25)
        if _find_browser_window() is not None:
            break
    if url:
        time.sleep(0.6)
        return navigate(url, already_focused=True)
    return "Chrome opened."


def _host_of(url):
    try:
        host = (urlparse(url).netloc or "").lower()
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def _video_id_of(url):
    m = re.search(
        r"(?:v=|/shorts/|youtu\.be/|/embed/|/live/)([A-Za-z0-9_-]{11})",
        url or "",
    )
    return m.group(1) if m else ""


def _url_matches(expected, actual):
    """Does the address bar show the page we asked for?"""
    if not expected or not actual:
        return False
    eh, ah = _host_of(expected), _host_of(actual)
    if not eh or eh != ah:
        return False
    ev, av = _video_id_of(expected), _video_id_of(actual)
    if ev:
        return ev == av
    return True


def _wait_for_url(expected, timeout=2.5):
    """Poll the address bar until it matches (or the deadline passes)."""
    deadline = time.monotonic() + timeout
    last = ""
    while True:
        try:
            last = _current_url()
        except Exception:
            last = ""
        if last and _url_matches(expected, last):
            return last
        if time.monotonic() >= deadline:
            return last
        time.sleep(0.25)


def navigate(url, already_focused=False, allow_new_tab=True):
    """Load `url` — reuses the current tab only when it is empty.

    If the current tab is already showing a page (YouTube, Facebook, ...),
    the navigation is handed to a fresh tab instead of overwriting it.
    `allow_new_tab=False` keeps the old overwrite semantics (used when the
    user is browsing a result list and we want the page in that same tab).
    """
    _minimize_assistant()
    pa, _ = _import_automation()
    if pa is None:
        return "pyautogui unavailable."
    url = _normalise_url(url)
    if not url:
        return "URL khali hai — kya kholna hai?"
    if not already_focused:
        win = _find_browser_window()
        if win is None:
            return launch_chrome(url)
        if not _focus_window(win):
            return "Could not focus Chrome."
    if allow_new_tab and not _current_tab_free():
        opened = new_tab(url)
        return f"Current tab is busy — opened in a new tab.\n{opened}"
    try:
        opened = _open_url_in_tab(url)
    except Exception as exc:
        return f"Navigation failed: {exc}"
    # Honest reporting: when the address bar is readable, the answer comes from
    # it. A silent redirect or a blocked page must never be called success.
    actual = _wait_for_url(url)
    if not actual or _url_matches(url, actual):
        return opened
    return f"Navigation did not land on {url} — address bar shows {actual}"


def _click_screen(x=None, y=None, clicks=1):
    """Raw click — absolute screen coordinates, or wherever the mouse is."""
    pa, _ = _import_automation()
    if pa is None:
        return "pyautogui unavailable."
    n = max(1, min(int(clicks or 1), 3))
    try:
        if x is not None and y is not None:
            pa.click(int(x), int(y), clicks=n)
            return f"Clicked ({int(x)}, {int(y)})"
        pa.click(clicks=n)
        return "Clicked at the current mouse position."
    except Exception as exc:
        return f"Click failed: {exc}"


def _video_href(node) -> str:
    """URL behind a Hyperlink control (Chrome exposes it via the Value pattern)."""
    try:
        return (node.get_value() or "").strip()
    except Exception:
        return ""


def _is_video_href(href: str) -> bool:
    h = (href or "").lower()
    return (
        "watch?v=" in h
        or "/shorts/" in h
        or "/live/" in h
        or "/embed/" in h
    )


def _click_visible_text(text, clicks=1):
    """Click a browser element by its visible text, through UI Automation.

    The accessibility tree already knows every link in the page and where it
    is drawn, so "click that video" does not need a screenshot round-trip:
    match the title, click its centre. Returns the matched name, or None when
    the window/element cannot be found (caller falls back to vision).
    """
    needle = (text or "").strip().lower()
    if not needle:
        return None
    w = _uia_window()
    if w is None:
        return None

    nodes = []
    for control_type in ("Hyperlink", "ListItem", "Text", "Button"):
        try:
            nodes = w.descendants(control_type=control_type)
        except Exception:
            nodes = []
        if nodes:
            break

    try:
        sw, sh = _import_automation()[0].size()
    except Exception:
        sw, sh = 1920, 1080

    best, best_score = None, None
    youtube_mode = _is_on_youtube()
    matches = []
    for n in nodes:
        try:
            name = (n.window_text() or "").strip()
        except Exception:
            continue
        if not name or needle not in name.lower():
            continue
        try:
            rect = n.rectangle()
        except Exception:
            continue
        # Off-screen means "below the fold" — clicking it would land elsewhere.
        if rect.width() < 5 or rect.height() < 5:
            continue
        if rect.bottom <= 0 or rect.top >= sh or rect.right <= 0 or rect.left >= sw:
            continue
        href = _video_href(n) if youtube_mode else ""
        matches.append((n, name, rect, href))

    # On YouTube, a video link beats a channel/about link even at a looser match.
    if youtube_mode:
        video_matches = [m for m in matches if _is_video_href(m[3])]
        if video_matches:
            matches = video_matches

    for n, name, rect, _href in matches:
        # Prefer the tightest match: a title card, not the whole page column.
        score = (len(name) - len(needle), rect.width() * rect.height())
        if best is None or score < best_score:
            best, best_score = n, score

    if best is None:
        return None
    try:
        n = max(1, min(int(clicks or 1), 3))
        if n == 1:
            best.click_input()
        else:
            best.double_click_input() if n >= 2 else best.click_input()
        return (best.window_text() or "").strip() or needle
    except Exception:
        return None


def _click_visible_index(index, clicks=1):
    """Click the Nth video-like link that is currently visible on screen.

    Scrolling changes which results are on screen but not the ranked list, so
    "ye wali" / "doosri" after a scroll must be resolved against what is
    painted, not against result number N of the search. Order is top-to-bottom.
    """
    w = _uia_window()
    if w is None:
        return None
    try:
        nodes = w.descendants(control_type="Hyperlink")
    except Exception:
        return None
    try:
        sw, sh = _import_automation()[0].size()
    except Exception:
        sw, sh = 1920, 1080

    youtube_mode = _is_on_youtube()
    visible = []
    for n in nodes:
        try:
            name = (n.window_text() or "").strip()
            rect = n.rectangle()
        except Exception:
            continue
        if len(name) < 8:  # nav/menu links, not video cards
            continue
        if rect.width() < 80 or rect.height() < 10:
            continue
        if rect.top < 0 or rect.bottom > sh or rect.left < 0 or rect.right > sw:
            continue
        href = _video_href(n) if youtube_mode else ""
        visible.append((rect.top, rect.left, n, name, _is_video_href(href)))

    # On YouTube only click actual video links; channel/section links don't count
    # towards "2nd video", even when they're visible.
    if youtube_mode and any(item[4] for item in visible):
        visible = [item for item in visible if item[4]]
    visible.sort(key=lambda item: (item[0], item[1]))
    if not (0 <= index - 1 < len(visible)):
        return None
    node, name = visible[index - 1][2], visible[index - 1][3]
    try:
        node.click_input()
        return name
    except Exception:
        return None


def click_on_page(params):
    """Click something visible in the browser.

    Order matters: an explicit point wins, then the accessibility tree (fast,
    exact, works after scrolling), then the vision finder, then the mouse
    pointer. The old link-opening behaviour stays on `open_link`; this is for
    "ye wali video chalao" after a scroll, not for picking search results.
    """
    params = params or {}
    x, y = params.get("x"), params.get("y")
    text = params.get("text") or params.get("title") or ""
    desc = params.get("description") or ""
    clicks = params.get("clicks", 1)

    win = _find_browser_window()
    if win is not None:
        _focus_window(win)

    if x is not None and y is not None:
        return _click_screen(x, y, clicks)

    if text:
        if str(text).strip().isdigit():
            hit = _click_visible_index(int(str(text).strip()), clicks)
            if hit:
                return f"Clicked (visible #{text}): {hit}"
        hit = _click_visible_text(text, clicks)
        if hit:
            return f"Clicked: {hit}"
        # Fall through to vision with the same words.
        desc = desc or text

    if desc:
        try:
            from actions.computer_control import _find_text

            coords = _find_text(desc)
        except Exception as exc:
            print(f"[Browser] Vision click unavailable: {exc}")
            coords = None
        if coords:
            time.sleep(0.2)
            return _click_screen(coords[0], coords[1], clicks)
        return f"Screen par nahi mila: '{desc}'"

    return _click_screen(None, None, clicks)


def scroll(direction="down", amount=1):
    pa, _ = _import_automation()
    if pa is None:
        return "pyautogui unavailable."
    win = _find_browser_window()
    if win is None or not _focus_window(win):
        return "Chrome not open."
    direction_key = (direction or "down").lower()
    try:
        n = int(float(amount or 1))
    except (TypeError, ValueError):
        n = 1
    n = max(1, min(n, 20))
    try:
        if direction_key in ("top", "home"):
            pa.press("home")
        elif direction_key in ("bottom", "end"):
            pa.press("end")
        elif direction_key in ("up", "pageup"):
            for _ in range(n):
                pa.press("pageup")
                time.sleep(0.1)
        else:
            for _ in range(n):
                pa.press("pagedown")
                time.sleep(0.1)
        return f"Scrolled {direction}."
    except Exception as exc:
        return f"Scroll failed: {exc}"


def close_tab(tab=None):
    pa, _ = _import_automation()
    win = _find_browser_window()
    if win is None or not _focus_window(win):
        return "Chrome open nahi hai."
    if tab not in (None, ""):
        out = switch_tab(tab)
        if "nahi mili" in out or "fail" in out or "nahi hai" in out:
            return out
    try:
        pa.hotkey("ctrl", "w")
        time.sleep(0.35)
        return "Tab band kar di."
    except Exception as exc:
        return f"Close failed: {exc}"


def reopen_tab():
    pa, _ = _import_automation()
    win = _find_browser_window()
    if win is None or not _focus_window(win):
        return "Chrome open nahi hai."
    try:
        pa.hotkey("ctrl", "shift", "t")
        time.sleep(0.6)
        return "Band hui tab wapas khol di."
    except Exception as exc:
        return f"Reopen failed: {exc}"


def new_tab(url=""):
    """Open a NEW tab; if `url` is given, load it right away."""
    pa, _ = _import_automation()
    win = _find_browser_window()
    if win is None:
        return launch_chrome(url)
    if not _focus_window(win):
        return "Could not focus Chrome."
    try:
        pa.hotkey("ctrl", "t")
        time.sleep(0.45)
        if (url or "").strip().lower() in _TAB_WORDS:
            url = ""
        target = _normalise_url(url) if url else ""
        if target:
            _open_url_in_tab(target)
            return f"Nayi tab khol di: {target}"
        return "Nayi tab khol di."
    except Exception as exc:
        return f"New tab failed: {exc}"


def go_back():
    pa, _ = _import_automation()
    win = _find_browser_window()
    if win is None or not _focus_window(win):
        return "Chrome not open."
    try:
        pa.hotkey("alt", "left")
        time.sleep(0.3)
        return "Went back."
    except Exception as exc:
        return f"Back failed: {exc}"


# ── Opening a result / link by its visible text ─────────────────────────────
# Chrome does not expose page hyperlinks through UI Automation, so clicking a
# result by coordinates/name is unreliable.  Instead we read the current
# search query (address bar is readable), look the same query up, and open the
# result whose title matches what the user asked for.


def _current_url():
    w = _uia_window()
    if w is not None:
        try:
            for edit_control in w.descendants(control_type="Edit"):
                try:
                    v = (edit_control.get_value() or "").strip()
                except Exception:
                    v = (edit_control.window_text() or "").strip()
                if v and ("." in v or v.startswith("http")):
                    return v if "://" in v else "https://" + v
        except Exception:
            pass
    return ""


def _query_from_url(url):
    try:
        qs = parse_qs(urlparse(url).query)
    except Exception:
        return ""
    for key in ("q", "query", "search_query", "p", "text"):
        value = (qs.get(key) or [""])[0]
        if value:
            return value
    return ""


def _ddg_lookup(query, limit=10):
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS
        out = []
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=limit):
                out.append(
                    {
                        "title": r.get("title", ""),
                        "url": r.get("href", ""),
                        "snippet": r.get("body", ""),
                    }
                )
        return out
    except Exception as exc:
        print(f"[Browser] Link lookup failed: {exc}")
        return []


def _score_link(text, item):
    q = (text or "").lower().strip()
    if not q:
        return 0
    hay = ((item.get("title") or "") + " " + (item.get("snippet") or "")).lower()
    # A bare number like "1" used to match every result containing the digit
    # somewhere, and open an unrelated page. Numbers are indexes, never text.
    if q.isdigit():
        return 0
    if len(q) >= 3 and q in hay:
        return 100
    tokens = [t for t in re.split(r"\W+", q) if len(t) > 2]
    if not tokens:
        return 0
    return int(60 * sum(1 for t in tokens if t in hay) / len(tokens))


# ── YouTube result resolution ────────────────────────────────────────────────
# Search ranking is read from YouTube's own results page so "pehla result"
# means exactly what the user sees in the browser. YouTube lives entirely in
# this module now — there is no separate YouTube helper file.
_YT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
_YT_VIDEO_FILTER = "EgIQAQ%3D%3D"


def _yt_scrape_results(query, limit=10):
    """Up to `limit` YouTube results for `query`, in YouTube's ranked order.

    Each item is {"title": ..., "url": "https://www.youtube.com/watch?v=ID"}.
    Shorts are skipped — they take over the player and are almost never what
    "play X" means. Any failure returns an empty list so the caller can fall
    back to driving the search page in the browser.
    """
    try:
        import requests
    except ImportError:
        print("[Browser] requests missing — YouTube fast path disabled.")
        return []

    search_url = (
        "https://www.youtube.com/results"
        f"?search_query={quote_plus(query)}"
        f"&sp={_YT_VIDEO_FILTER}"
    )
    # YouTube occasionally serves a shell page with no results ("videoRenderer"
    # missing) — a single retry turns that into a normal result almost always.
    for attempt in range(2):
        try:
            response = requests.get(search_url, headers=_YT_HEADERS, timeout=10)
            if response.status_code != 200:
                if attempt == 0:
                    time.sleep(0.6)
                    continue
                return []
            html = response.text

            out, seen = [], set()
            # Split on the renderer so each videoId stays paired with its title.
            for block in re.split(r'"videoRenderer":\{', html)[1:]:
                video_match = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', block)
                if not video_match:
                    continue
                video_id = video_match.group(1)
                if video_id in seen or f"/shorts/{video_id}" in html:
                    continue
                title_match = re.search(
                    r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', block
                ) or re.search(r'"title":\{"simpleText":"((?:[^"\\]|\\.)*)"', block)
                title = ""
                if title_match:
                    try:
                        title = json.loads('"' + title_match.group(1) + '"')
                    except Exception:
                        title = title_match.group(1)
                seen.add(video_id)
                out.append(
                    {"title": title, "url": f"https://www.youtube.com/watch?v={video_id}"}
                )
                if len(out) >= limit:
                    break
            if out:
                return out
            if attempt == 0:
                time.sleep(0.6)
        except Exception as exc:
            print(f"[Browser] YouTube scrape failed: {exc}")
            if attempt == 0:
                time.sleep(0.6)
    return []


def _youtube_results(query, limit=10):
    """Ranked YouTube results for `query`, resolved server-side.

    A dead network or a changed page can only ever cost us the fast path —
    the caller still has the search-page fallback.
    """
    try:
        return _yt_scrape_results(query, limit=limit) or []
    except Exception as exc:
        print(f"[Browser] YouTube results failed: {exc}")
        return []


def open_link(text, query=""):
    """Open the search result matching `text` (e.g. 'wikipedia').

    On a YouTube results page a number is a result index and a title is matched
    against the videos on that page — never against the wider web. That was the
    bug behind "play this bayan" opening an unrelated video: the model asked for
    result 1, the digit scored 100 against any snippet containing '1', and a
    random link was navigated to.
    """
    text = str(text or "").strip()
    query = str(query or "").strip()
    if not text and not query:
        return "Kaunsa link kholna hai?"

    on_yt = _is_on_youtube()
    page_query = (query or _query_from_url(_current_url()) or "").strip()

    # 1) On YouTube the page's own ranked list is the truth.
    if on_yt and (page_query or text):
        vids = _youtube_results(page_query or text, limit=10)
        if vids:
            if text.isdigit():
                idx = int(text) - 1
                if 0 <= idx < len(vids):
                    return f"Khol diya (result {text}): {navigate(vids[idx]['url'], allow_new_tab=False)}"
                return (
                    f"Result number {text} maujood nahi — sirf "
                    f"{len(vids)} results mile."
                )
            best, best_score = None, 0
            for r in vids:
                s = _score_link(text, {"title": r.get("title", ""), "snippet": ""})
                if s > best_score:
                    best, best_score = r, s
            if best is not None and best_score >= 30:
                return f"Khol diya: {navigate(best['url'], allow_new_tab=False)}"
            titles = "; ".join(r["title"][:60] for r in vids[:5] if r.get("title"))
            return f"'{text}' jaisa video result nahi mila. Results: {titles}"

    if not query:
        query = _query_from_url(_current_url()) or text
    lookup = f"{query} site:youtube.com" if on_yt else query
    results = [r for r in _ddg_lookup(lookup) if r.get("url")]
    if on_yt:
        results = [r for r in results if "youtube.com/watch" in r["url"]]
    if not results:
        return f"'{query}' ke results nahi mil sake — link nahi khol saka."

    if text.isdigit():
        idx = int(text) - 1
        if 0 <= idx < len(results):
            best = results[idx]
            return f"Khol diya (result {text}): {navigate(best['url'], allow_new_tab=False)}"
        return f"Result number {text} maujood nahi — sirf {len(results)} links mile."

    best, best_score = None, 0
    for r in results:
        s = _score_link(text, r)
        if s > best_score:
            best, best_score = r, s
    if best is None or best_score < 30:
        wants_first = (not text) or any(
            w in text.lower() for w in ("pehla", "pehli", "first", "top", "result")
        )
        if wants_first:
            best = results[0]
        else:
            titles = "; ".join(r["title"][:70] for r in results[:5] if r.get("title"))
            return f"'{text}' jaisa link nahi mila. Results: {titles}"

    out = navigate(best["url"], allow_new_tab=False)
    return f"Khol diya: {best.get('title') or best['url']} — {out}"


def page_text(max_chars=4000):
    """Copy the page's visible text via Ctrl+A / Ctrl+C (used by flight_finder)."""
    pa, _ = _import_automation()
    win = _find_browser_window()
    if win is None or not _focus_window(win):
        return "Chrome open nahi hai."
    try:
        pa.press("esc")
        time.sleep(0.15)
        pa.hotkey("ctrl", "a")
        time.sleep(0.25)
        pa.hotkey("ctrl", "c")
        time.sleep(0.35)
        import pyperclip

        text = (pyperclip.paste() or "").strip()
        return text[:max_chars] if text else "Page text nahi mila."
    except Exception as exc:
        return f"Page text read failed: {exc}"


def _is_on_youtube():
    win = _find_browser_window()
    if win is None:
        return False
    return "youtube" in (win.title or "").lower()


def _youtube(query: str, play: bool = True) -> str:
    """YouTube — search, and by default play the top result immediately.

    Searching alone was the bug: the model searched, then tried to "click
    result 1" through the web-search helper, which opened an unrelated page.
    Here the top ranked non-Shorts result is resolved from YouTube's own
    results page and its watch URL is loaded directly, so "X chalao" plays X.
    """
    query = (query or "").strip()
    if not query:
        return "YouTube pe kya search karna hai — query batao."
    if "youtube.com/watch" in query or "youtu.be/" in query:
        return navigate(query)

    # 1) Fast path: resolve the ranked result and open the watch page.
    if play:
        results = _youtube_results(query, limit=1)
        if results:
            out = navigate(results[0]["url"])
            if "did not land" in out.lower():
                return f"YouTube video khul nahi paya — {out}"
            return f"YouTube pe '{query}' chala diya (pehla result) — {out}"

    pa, _ = _import_automation()
    if pa is None:
        return "pyautogui unavailable."

    # 1) Browser window focus karo (ho to wohi, warna naya Chrome)
    win = _find_browser_window()
    if win is None:
        out = launch_chrome()
        if "could not" in out.lower():
            return out
        win = _find_browser_window()
    if win is None:
        return "Chrome open nahi ho paaya."
    _minimize_assistant()
    if not _focus_window(win):
        return "Could not focus Chrome."
    time.sleep(0.4)

    # 2) '/' shortcut sirf YouTube page pe kaam karta hai
    if not _is_on_youtube():
        out = navigate("https://www.youtube.com")   # occupied tab -> new tab
        if "failed" in out.lower() or "unavailable" in out.lower():
            return out
        time.sleep(2.0)
        # Chrome kabhi omnibox ko focused rakhta hai — Esc page pe focus wapas laata hai
        with contextlib.suppress(Exception):
            pa.press("esc")
            time.sleep(0.2)

    # 3) Search: '/' se search box focus, phir query + Enter
    try:
        pa.press("/")
        time.sleep(0.6)
        pa.hotkey("ctrl", "a")
        time.sleep(0.15)
        pa.press("backspace")
        time.sleep(0.15)
        if not _paste_text(query):
            pa.typewrite(query, interval=0.03)
            time.sleep(0.3)
        pa.press("enter")
        time.sleep(3.0)
        # Claim success only when the address bar agrees the search ran.
        landed = _current_url()
        if landed and "search_query=" not in landed and "/results" not in landed:
            target = "https://www.youtube.com/results?search_query=" + quote_plus(query)
            _open_url_in_tab(target)
            time.sleep(0.6)
            return (
                f"YouTube pe '{query}' search page khol diya "
                "(search box focus nahi hua tha, URL se khola)."
            )
        return f"YouTube pe '{query}' search kar diya."
    except Exception as exc:
        # Purana fallback: screen ke 40%/15% pe click (search box) phir type
        try:
            sw, sh = pa.size()
            pa.click(int(sw * 0.4), int(sh * 0.15))
            time.sleep(0.5)
            pa.hotkey("ctrl", "a")
            time.sleep(0.1)
            _paste_text(query)
            pa.press("enter")
            time.sleep(3.0)
            return f"YouTube pe '{query}' search kar diya (fallback)."
        except Exception as exc2:
            return f"YouTube error: {exc}/{exc2}"


def browser_control(parameters: dict, player=None, response=None, session_memory=None):
    params = parameters or {}
    action = (params.get("action") or "").lower().strip()
    if player:
        try:
            detail = (
                params.get("url")
                or params.get("query")
                or params.get("tab")
                or params.get("text")
                or ""
            )
            player.write_log(f"[Browser] {action}" + (f": {detail}" if detail else ""))
        except Exception:
            pass
    try:
        url = params.get("url") or params.get("query") or ""
        query = params.get("query") or params.get("text") or params.get("url") or ""
        tab = params.get("tab") or params.get("query") or params.get("url") or ""

        if action == "open":
            return launch_chrome()
        if action in ("navigate", "goto", "go_to", "go"):
            # Safety net: "nayi tab kholo" misrouted as navigate with no/blank URL
            if (url or "").strip().lower() in _TAB_WORDS or not (url or "").strip():
                return new_tab()
            return navigate(url)
        if action == "new_tab":
            return new_tab(url)
        if action == "search":
            return navigate("https://www.google.com/search?q=" + quote_plus(query))
        if action in ("youtube", "yt", "play_youtube", "youtube_play"):
            return _youtube(query)
        if action in ("youtube_search", "yt_search"):
            return _youtube(query, play=False)
        if action in ("open_link", "click_link", "open_result", "open_website_link"):
            link_text = params.get("text") or ""
            link_query = params.get("query") or ""
            if not link_text and link_query:
                # model sent only `query` — treat it as the link text
                link_text, link_query = link_query, ""
            return open_link(link_text, link_query)
        if action in ("click", "click_on_screen", "screen_click", "tap"):
            return click_on_page(params)
        if action in ("switch_tab", "goto_tab", "go_to_tab"):
            return switch_tab(tab)
        if action in ("list_tabs", "tabs"):
            return list_tabs()
        if action == "next_tab":
            return next_tab()
        if action == "prev_tab":
            return prev_tab()
        if action == "close_tab":
            return close_tab(params.get("tab"))
        if action == "reopen_tab":
            return reopen_tab()
        if action == "scroll":
            return scroll(params.get("direction", "down"), params.get("amount", 1))
        if action in ("back", "go_back"):
            return go_back()
        if action in ("get_text", "page_text"):
            return page_text()
        return f"Unknown action: {action}"
    except Exception as exc:
        return f"Error: {exc}"


TOOL = {
    "name": "browser_control",
    "description": (
        "Control the web browser (Chrome/Edge). ALWAYS use this for browser requests.\n"
        "Pick the action that matches the user's words:\n"
        "- open: bring the open browser to the front (no navigation).\n"
        "- new_tab: open a NEW tab ('nayi tab kholo', 'ek aur tab'). "
        "Pass url to load it too.\n"
        "- navigate: open a URL so that the CURRENT page is never overwritten - "
        "an occupied tab is handed to a fresh one. "
        "Use for 'is tab me TikTok kholo' / 'TikTok kholo' when the tab is empty; "
        "otherwise it opens a new tab. "
        "- search: Google search; occupied tab is handed to a fresh one (query=...).\n"
        "- youtube: PLAY the top result for query ('YouTube pe X chalao'). "
        "Opens the video page directly — no result clicking needed.\n"
        "- youtube_search: only show YouTube results ('YouTube pe X search karo').\n"
        "- open_link: open a search result by its visible text; "
        "'wikipedia wala link kholo' → "
        "text='wikipedia'. On a YouTube page, text='2' opens the 2nd video in the list "
        "and a title opens that video. The current search query is "
        "read automatically.\n"
        "- click: click something VISIBLE in the browser — use after scrolling for "
        "'ye wali video chalao' / 'is par click karo'. Pass "
        "text=<visible title or label> "
        "(matched in the accessibility tree), text='2' for the 2nd video "
        "currently visible "
        "on screen, description=<what it looks like> for a vision click, "
        "x/y for an exact "
        "screen point, or nothing to click where the mouse is. This clicks what is on "
        "screen; it does not search.\n"
        "- list_tabs: list every open tab. Use whenever the user asks which "
        "tabs are open.\n"
        "- switch_tab: jump to an already-open tab by number or title text; "
        "tab='2' or tab='masjid'. NEVER re-search when the tab already exists.\n"
        "- next_tab / prev_tab: move one tab right/left.\n"
        "- close_tab: close the current tab, or tab='3' to close that one.\n"
        "- reopen_tab: reopen the last closed tab.\n"
        "- scroll (direction up/down/top/bottom), back (browser back), "
        "get_text (read page text).\n"
        "Reuses the existing browser window."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "open",
                    "new_tab",
                    "navigate",
                    "search",
                    "youtube",
                    "youtube_search",
                    "open_link",
                    "click",
                    "list_tabs",
                    "switch_tab",
                    "next_tab",
                    "prev_tab",
                    "close_tab",
                    "reopen_tab",
                    "scroll",
                    "back",
                    "get_text",
                ],
                "description": (
                    "Exactly one action from the enum — matching the user's request."
                ),
            },
            "url": {
                "type": "STRING",
                "description": (
                    "URL or site name for navigate/new_tab. Bare names work: "
                    "'tiktok', 'google maps', 'wikipedia'."
                ),
            },
            "query": {
                "type": "STRING",
                "description": "Search text for search / youtube / open_link.",
            },
            "text": {
                "type": "STRING",
                "description": (
                    "Visible link/result/element text — for open_link "
                    "(e.g. 'wikipedia') or click (e.g. the video title shown "
                    "on screen)."
                ),
            },
            "description": {
                "type": "STRING",
                "description": (
                    "Natural-language description of the visible element to "
                    "click (click only, vision fallback)."
                ),
            },
            "x": {
                "type": "INTEGER",
                "description": "Absolute screen X for click (optional).",
            },
            "y": {
                "type": "INTEGER",
                "description": "Absolute screen Y for click (optional).",
            },
            "clicks": {
                "type": "INTEGER",
                "description": "1 = single click (default), 2 = double click.",
            },
            "tab": {
                "type": "STRING",
                "description": (
                    "Tab number (1-based) or part of the tab title, "
                    "for switch_tab/close_tab."
                ),
            },
            "direction": {
                "type": "STRING",
                "description": "down | up | top | bottom (scroll only)",
            },
        },
        "required": ["action"],
    },
    "handler": browser_control,
}
