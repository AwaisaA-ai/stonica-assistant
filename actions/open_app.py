"""
Open any application on the machine.

Resolution order: an app that is already running (bring it forward), an
explicit alias / executable on PATH, a Store app from the Start menu's AppID
list, a Start Menu shortcut, then a protocol handler. A launch only reports
success when the window actually shows up.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path

_SYSTEM = platform.system()
_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_START_APPS_CACHE = _DATA_DIR / "start_apps.json"
_START_APPS_TTL = 6 * 3600

_ALIASES = {
    "chrome": {"Windows": "chrome", "Darwin": "Google Chrome", "Linux": "google-chrome"},
    "google chrome": {"Windows": "chrome", "Darwin": "Google Chrome", "Linux": "google-chrome"},
    "firefox": {"Windows": "firefox", "Darwin": "Firefox", "Linux": "firefox"},
    "edge": {"Windows": "msedge", "Darwin": "Microsoft Edge", "Linux": "microsoft-edge"},
    "brave": {"Windows": "brave", "Darwin": "Brave Browser", "Linux": "brave-browser"},
    "safari": {"Windows": "msedge", "Darwin": "Safari", "Linux": "firefox"},
    "opera": {"Windows": "opera", "Darwin": "Opera", "Linux": "opera"},
    "whatsapp": {"Windows": "WhatsApp", "Darwin": "WhatsApp", "Linux": "whatsapp"},
    "telegram": {"Windows": "Telegram", "Darwin": "Telegram", "Linux": "telegram"},
    "discord": {"Windows": "Discord", "Darwin": "Discord", "Linux": "discord"},
    "slack": {"Windows": "Slack", "Darwin": "Slack", "Linux": "slack"},
    "zoom": {"Windows": "Zoom", "Darwin": "zoom.us", "Linux": "zoom"},
    "teams": {"Windows": "msteams", "Darwin": "Microsoft Teams", "Linux": "teams"},
    "skype": {"Windows": "skype", "Darwin": "Skype", "Linux": "skype"},
    "signal": {"Windows": "signal", "Darwin": "Signal", "Linux": "signal"},
    "spotify": {"Windows": "Spotify", "Darwin": "Spotify", "Linux": "spotify"},
    "vlc": {"Windows": "vlc", "Darwin": "VLC", "Linux": "vlc"},
    "netflix": {"Windows": "Netflix", "Darwin": "Netflix", "Linux": "firefox"},
    "vscode": {"Windows": "code", "Darwin": "Visual Studio Code", "Linux": "code"},
    "vs code": {"Windows": "code", "Darwin": "Visual Studio Code", "Linux": "code"},
    "visual studio code": {"Windows": "code", "Darwin": "Visual Studio Code", "Linux": "code"},
    "code": {"Windows": "code", "Darwin": "Visual Studio Code", "Linux": "code"},
    "terminal": {"Windows": "wt", "Darwin": "Terminal", "Linux": "x-terminal-emulator"},
    "cmd": {"Windows": "cmd.exe", "Darwin": "Terminal", "Linux": "bash"},
    "powershell": {"Windows": "powershell.exe", "Darwin": "Terminal", "Linux": "bash"},
    "postman": {"Windows": "Postman", "Darwin": "Postman", "Linux": "postman"},
    "figma": {"Windows": "Figma", "Darwin": "Figma", "Linux": "figma"},
    "blender": {"Windows": "blender", "Darwin": "Blender", "Linux": "blender"},
    "word": {"Windows": "winword", "Darwin": "Microsoft Word", "Linux": "libreoffice --writer"},
    "excel": {"Windows": "excel", "Darwin": "Microsoft Excel", "Linux": "libreoffice --calc"},
    "powerpoint": {"Windows": "powerpnt", "Darwin": "Microsoft PowerPoint", "Linux": "libreoffice --impress"},
    "libreoffice": {"Windows": "soffice", "Darwin": "LibreOffice", "Linux": "libreoffice"},
    "notepad": {"Windows": "notepad.exe", "Darwin": "TextEdit", "Linux": "gedit"},
    "textedit": {"Windows": "notepad.exe", "Darwin": "TextEdit", "Linux": "gedit"},
    "explorer": {"Windows": "explorer.exe", "Darwin": "Finder", "Linux": "nautilus"},
    "file explorer": {"Windows": "explorer.exe", "Darwin": "Finder", "Linux": "nautilus"},
    "calculator": {"Windows": "calc.exe", "Darwin": "Calculator", "Linux": "gnome-calculator"},
    "calc": {"Windows": "calc.exe", "Darwin": "Calculator", "Linux": "gnome-calculator"},
    "paint": {"Windows": "mspaint.exe", "Darwin": "Preview", "Linux": "gimp"},
    "snipping tool": {"Windows": "SnippingTool.exe", "Darwin": "Screenshot", "Linux": "gnome-screenshot"},
    "settings": {"Windows": "ms-settings:", "Darwin": "System Settings", "Linux": "gnome-control-center"},
    "task manager": {"Windows": "taskmgr.exe", "Darwin": "Activity Monitor", "Linux": "gnome-system-monitor"},
    "steam": {"Windows": "steam", "Darwin": "Steam", "Linux": "steam"},
    "epic games": {"Windows": "com.epicgames.launcher", "Darwin": "Epic Games Launcher", "Linux": "epicgameslauncher"},
    "obs": {"Windows": "obs64", "Darwin": "OBS", "Linux": "obs"},
    "camera": {"Windows": "microsoft.windows.camera:", "Darwin": "Photo Booth", "Linux": "cheese"},
}

_START_MENUS = [
    Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
]


def _log(message: str, player=None) -> None:
    print(f"[OpenApp] {message}")
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: {message}")


def _find_shortcut(name: str) -> str | None:
    wanted = name.lower().replace(".lnk", "")
    for root in _START_MENUS:
        if not root or not root.exists():
            continue
        for path in root.rglob("*.lnk"):
            if wanted in path.stem.lower():
                return str(path)
    return None


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def _start_apps(refresh: bool = False) -> dict[str, str]:
    """Normalised app name -> AppID for everything in the Windows Start menu.

    Store apps (WhatsApp, the Store build of Spotify, ...) have no .exe on PATH
    and no .lnk shortcut; the AppID list is the only reliable way to launch
    them, and it is much faster than guessing at ``start`` verbs.
    """
    if not refresh:
        with contextlib.suppress(Exception):
            cached = json.loads(_START_APPS_CACHE.read_text(encoding="utf-8"))
            if time.time() - float(cached.get("at") or 0) < _START_APPS_TTL:
                cache = cached.get("apps")
                if isinstance(cache, dict) and cache:
                    return {str(k): str(v) for k, v in cache.items()}

    apps: dict[str, str] = {}
    if _SYSTEM == "Windows":
        command = (
            "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
            "Get-StartApps | ForEach-Object { \"$($_.Name)`t$($_.AppID)\" }"
        )
        with contextlib.suppress(Exception):
            done = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for line in (done.stdout or "").splitlines():
                name, _, app_id = line.partition("\t")
                name, app_id = name.strip(), app_id.strip()
                if not name or not app_id:
                    continue
                key = _norm(name)
                if key:
                    apps.setdefault(key, app_id)
        if apps:
            with contextlib.suppress(Exception):
                _DATA_DIR.mkdir(parents=True, exist_ok=True)
                _START_APPS_CACHE.write_text(
                    json.dumps({"at": time.time(), "apps": apps}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
    return apps


def _match_start_app(name: str) -> str | None:
    key = _norm(name)
    if not key:
        return None
    apps = _start_apps()
    if key in apps:
        return apps[key]
    best: tuple[int, str] | None = None
    for app_name, app_id in apps.items():
        if key in app_name or (len(app_name) >= 4 and app_name in key):
            score = abs(len(app_name) - len(key))
            if best is None or score < best[0]:
                best = (score, app_id)
    if best:
        return best[1]
    # A newly installed app will not be in the cache yet: refresh once.
    apps = _start_apps(refresh=True)
    return apps.get(key)


def _launch(target: str) -> bool:
    try:
        if _SYSTEM == "Windows":
            os.startfile(target)  # type: ignore[attr-defined]
            return True
    except Exception:
        pass
    try:
        if _SYSTEM == "Darwin":
            subprocess.Popen(["open", "-a", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen([target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _launch_app_id(app_id: str) -> bool:
    """Start a Store/UWP app through the shell's AppsFolder namespace."""
    if _SYSTEM != "Windows":
        return False
    try:
        subprocess.Popen(
            ["explorer.exe", f"shell:AppsFolder\\{app_id}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except Exception:
        return False


def _open_titles() -> list[str]:
    with contextlib.suppress(Exception):
        import pygetwindow as gw

        return [str(w.title or "") for w in gw.getAllWindows() if str(w.title or "").strip()]
    return []


def _title_is_app(title: str, hint: str) -> bool:
    """Strict match for the "already running" check, so a browser tab called
    "code review" never gets mistaken for Visual Studio Code."""
    normalised = _norm(title)
    return (
        normalised == hint
        or normalised.startswith(hint + " ")
        or normalised.endswith(" " + hint)
    )


def _activate(title_hint: str) -> bool:
    with contextlib.suppress(Exception):
        import pygetwindow as gw

        for window in gw.getAllWindows():
            if _title_is_app(window.title, title_hint):
                with contextlib.suppress(Exception):
                    if window.isMinimized:
                        window.restore()
                with contextlib.suppress(Exception):
                    window.activate()
                return True
    return False


def _visible(hints: list[str], before: list[str], timeout: float) -> bool:
    """Wait until a window matching the app, or any new window, appears."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        titles = _open_titles()
        for title in titles:
            normalised = _norm(title)
            if any(hint in normalised for hint in hints):
                return True
            if title not in before:
                return True
        time.sleep(0.35)
    return False


def open_app(parameters: dict, player=None, session_memory=None) -> str:
    raw = str(parameters.get("app_name") or "").strip()
    if not raw:
        return "Which application should I open?"

    key = raw.lower()
    # "Recycle bin kholo" / "open the Recycle Bin" must only open the window.
    # It used to run Clear-RecycleBin here, so asking to OPEN the folder wiped
    # it without any confirmation. Emptying is a separate, confirmed action.
    if "recycle" in key or "trash bin" in key:
        from actions import computer_settings as _settings_tool

        wants_empty = any(
            word in key
            for word in ("empty", "clear", "clean", "khali", "khaali", "saaf")
        )
        if wants_empty:
            return _settings_tool.empty_recycle_bin()
        return _settings_tool.open_recycle_bin()

    target = _ALIASES.get(key, {}).get(_SYSTEM, raw)

    hints: list[str] = []
    for candidate in (raw, target, Path(raw).stem):
        normalised = _norm(candidate)
        if len(normalised) >= 4 and normalised not in hints:
            hints.append(normalised)

    def done(launched: bool) -> str:
        if launched:
            if _visible(hints, before, 12.0):
                message = f"Opening {raw}."
            else:
                message = (
                    f"I ran {raw} but no window appeared yet. "
                    "It may still be loading; check the taskbar."
                )
        else:
            message = (
                f"I could not find '{raw}' on this computer. Check the spelling, "
                "or tell me the exact name as it appears in the Start menu."
            )
        _log(message, player)
        return message

    # 0. Already running: bring the window forward instead of a second copy.
    #    Protocol targets (ms-settings:) are skipped: their names are generic.
    if ":" not in target:
        for hint in hints:
            for title in _open_titles():
                if _title_is_app(title, hint) and _activate(hint):
                    message = f"{raw} is already open."
                    _log(message, player)
                    return message

    before = _open_titles()

    # 1. Explicit alias / executable on PATH.
    found = shutil.which(target)
    if found and _launch(found):
        return done(True)

    # 2. Store / UWP app resolved from the Start menu AppID list.
    app_id = _match_start_app(target) or _match_start_app(raw)
    if app_id and _launch_app_id(app_id):
        return done(True)

    # 3. Start Menu shortcut.
    shortcut = _find_shortcut(target) or _find_shortcut(raw)
    if shortcut and _launch(shortcut):
        return done(True)

    # 4. A protocol handler (ms-settings:, microsoft.windows.camera:).
    if ":" in target and not Path(target).exists():
        with contextlib.suppress(Exception):
            if _SYSTEM == "Windows":
                os.startfile(target)  # type: ignore[attr-defined]
                return done(True)

    # 5. The platform verb, for a plain path or bundle name.
    if _launch(target):
        return done(True)

    return done(False)


TOOL = {
    "name": "open_app",
    "description": (
        "Opens any desktop application on this computer (Notepad, VS Code, "
        "Chrome, Spotify, Calculator, Explorer, Settings). Use this whenever "
        "the user says open / kholo / launch / start an app. Never use it for a "
        "website — use browser_control for that."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "app_name": {
                "type": "STRING",
                "description": "Application name, e.g. 'chrome', 'notepad', 'vs code'.",
            }
        },
        "required": ["app_name"],
    },
    "handler": open_app,
}
