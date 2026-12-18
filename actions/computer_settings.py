"""
System settings by voice: volume, brightness, windows, power, clipboard, media.

Each action degrades to a message when the optional package for that platform is
missing; nothing here is allowed to crash the assistant.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import platform
import subprocess
import time

from core import confirm as _confirm

_SYSTEM = platform.system()


def _log(message: str, player=None) -> None:
    print(f"[Settings] {message}")
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: {message}")


# ─── Volume (using pycaw - Windows Core Audio API) ────────────────────────

def _volume_get() -> int:
    """Get current system volume (0-100)."""
    if _SYSTEM == "Windows":
        try:
            from pycaw.pycaw import AudioUtilities
            devices = AudioUtilities.GetSpeakers()
            return int(round(devices.volume_percent))
        except Exception:
            pass
    return 50


def _volume_set(level: int) -> bool:
    """Set system volume (0-100)."""
    if _SYSTEM == "Windows":
        try:
            from pycaw.pycaw import AudioUtilities
            level = max(0, min(100, int(level)))
            devices = AudioUtilities.GetSpeakers()
            devices.volume_percent = float(level)
            return True
        except Exception:
            pass
    # Keyboard fallback
    try:
        import pyautogui
        pyautogui.press("volumeup" if level > 50 else "volumedown", presses=5)
        return True
    except Exception:
        pass
    return False


def _volume_mute(mute: bool = True) -> bool:
    """Mute/unmute system volume."""
    if _SYSTEM == "Windows":
        try:
            from pycaw.pycaw import AudioUtilities
            devices = AudioUtilities.GetSpeakers()
            ev = devices.EndpointVolume
            ev.SetMute(1 if mute else 0, None)
            return True
        except Exception:
            pass
    try:
        import pyautogui
        pyautogui.press("volumemute")
        return True
    except Exception:
        pass
    return False


def _volume_change(change: str) -> str:
    """Change volume up/down by step."""
    if _SYSTEM == "Windows":
        try:
            from pycaw.pycaw import AudioUtilities
            devices = AudioUtilities.GetSpeakers()
            current = devices.volume_percent
            step = 8 if change == "up" else -8
            new_level = max(0, min(100, int(current) + step))
            devices.volume_percent = float(new_level)
            return f"Volume {'up' if step > 0 else 'down'} to {new_level}%."
        except Exception:
            pass
    try:
        import pyautogui
        key = "volumeup" if change == "up" else "volumedown"
        pyautogui.press(key, presses=3)
        return f"Volume {change}."
    except Exception:
        pass
    return "Volume control is unavailable on this machine."


# ─── Brightness (using WMI) ──────────────────────────────────────────────
#
# Two traps lived here and both made the panel jump to 1% while the tool said
# "Brightness set to 80%":
#
# 1. The COM signature is WmiSetBrightness(Timeout, Brightness). PowerShell maps
#    the arguments in that order, but pywin32's WMI client dispatches the
#    in-parameters as Brightness, Timeout — so the python call has to be written
#    swapped. Passing (1, 80) to pywin32 sets brightness to 1, not 80.
# 2. pywin32 caches the instance it already read, so re-reading on the same
#    connection returns the value from before the write and "verifies" a change
#    that never happened.
#
# So: write through PowerShell, read through a fresh process, then verify.

def _brightness_read() -> int | None:
    """Read the current panel brightness, or None when WMI cannot report it."""
    if _SYSTEM == "Windows":
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightness | "
                 "Select-Object -First 1 -ExpandProperty CurrentBrightness)"],
                capture_output=True, text=True, timeout=10,
            )
            out = result.stdout.strip()
            if out.isdigit():
                return int(out)
        except Exception:
            pass
        try:
            import wmi
            c = wmi.WMI(namespace="root/WMI")
            for monitor in c.WmiMonitorBrightness():
                return int(monitor.CurrentBrightness)
        except Exception:
            pass
    return None


def _brightness_write(level: int) -> bool:
    """Apply a brightness level. True only when WMI accepted the write."""
    if _SYSTEM != "Windows":
        return False
    level = max(0, min(100, int(level)))
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "$ErrorActionPreference='Stop'; "
             "(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)."
             f"WmiSetBrightness(1,{level})"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0 and not result.stderr.strip():
            return True
    except Exception:
        pass
    # pywin32 fallback: arguments are swapped on purpose (see note above).
    try:
        import wmi
        c = wmi.WMI(namespace="root/WMI")
        for monitor in c.WmiMonitorBrightnessMethods():
            monitor.WmiSetBrightness(level, 1)
            return True
    except Exception:
        pass
    return False


def _brightness_get() -> int:
    """Get current screen brightness (0-100)."""
    value = _brightness_read()
    return 50 if value is None else value


def _brightness_set(level: int) -> bool:
    """Set screen brightness (0-100) and confirm the panel really moved."""
    level = max(0, min(100, int(level)))
    if not _brightness_write(level):
        return False
    for _ in range(4):
        current = _brightness_read()
        if current is not None and abs(current - level) <= 2:
            return True
        time.sleep(0.15)
    return False


def _brightness_change(change: str) -> str:
    """Change brightness up/down by step."""
    current = _brightness_read()
    if current is None:
        return "Brightness control is unavailable on this machine."
    step = 10 if change == "up" else -10
    target = max(0, min(100, current + step))
    if not _brightness_set(target):
        return f"I could not change the brightness (it is still {current}%)."
    actual = _brightness_read()
    return f"Brightness {'up' if step > 0 else 'down'} to {actual if actual is not None else target}%."


# ─── Bluetooth ────────────────────────────────────────────────────────────
#
# The Windows 11 Settings switch is NOT the PnP device state. A device can sit
# at Status "OK" while the Settings page still says "Bluetooth is turned off" —
# which is exactly why the old code (and the first version of this fix) kept
# answering "Bluetooth is On." while the toggle stayed grey. The switch is a
# radio, controlled through Windows.Devices.Radios, the same API the Settings
# app uses. Everything below goes through that API first.

_RADIO_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime | Out-Null
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioState, Windows.System.Devices, ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioAccessStatus, Windows.System.Devices, ContentType=WindowsRuntime] | Out-Null

function Get-Radio {
    $list = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) `
        ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
    $list | Where-Object { $_.Kind -eq '%KIND%' } | Select-Object -First 1
}

$radio = Get-Radio
if (-not $radio) { 'notfound'; return }

if ('%TARGET%' -ne '') {
    $access = Await ($radio.SetStateAsync([Windows.Devices.Radios.RadioState]::'%TARGET%')) `
        ([Windows.Devices.Radios.RadioAccessStatus])
    if ($access -ne 'Allowed') { 'denied'; return }
    Start-Sleep -Milliseconds 900
    $radio = Get-Radio
    if (-not $radio) { 'notfound'; return }
}

$radio.State.ToString().ToLower()
"""


def _radio(kind: str, target: str = "") -> str:
    """Read or switch a Windows radio ("WiFi"/"Bluetooth").

    Returns "on", "off", "notfound", "denied" or "unknown". `target` is
    "On"/"Off" to change the radio, or "" to only read it.
    """
    if _SYSTEM != "Windows":
        return "notfound"
    script = _RADIO_SCRIPT.replace("%KIND%", kind).replace("%TARGET%", target)
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, timeout=45,
        )
        lines = [line.strip().lower() for line in result.stdout.splitlines() if line.strip()]
        if not lines:
            return "unknown"
        value = lines[-1]
        if value in ("on", "off", "notfound", "denied"):
            return value
    except Exception:
        pass
    return "unknown"


def _ps_json(command: str, timeout: int = 15):
    """Run PowerShell and parse JSON output, or return None."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True, text=True, timeout=timeout,
        )
        out = result.stdout.strip()
        if result.returncode != 0 or not out:
            return None
        import json
        return json.loads(out)
    except Exception:
        return None


def _bluetooth_devices() -> list[dict]:
    """All Bluetooth-class PnP devices, enabled and disabled."""
    data = _ps_json(
        "Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
        "Select-Object FriendlyName,Status,InstanceId | ConvertTo-Json -Compress"
    )
    if not data:
        return []
    if isinstance(data, dict):
        data = [data]
    return [d for d in data if isinstance(d, dict)]


def _bluetooth_set_state(on: bool) -> bool:
    """Turn the bluetooth radio on/off and report whether it really changed."""
    if _SYSTEM != "Windows":
        return False
    desired = "on" if on else "off"
    state = _radio("Bluetooth", "On" if on else "Off")
    if state in ("on", "off"):
        return state == desired
    if state == "denied":
        return False
    # Fallback for systems without the radio API: PnP enable/disable, verified
    # against the radio afterwards.
    devices = _bluetooth_devices()
    if not devices:
        return False
    action = "Enable-PnpDevice" if on else "Disable-PnpDevice"
    flt = "$_.Status -ne 'OK'" if on else "$_.Status -eq 'OK'"
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"Get-PnpDevice -Class Bluetooth | Where-Object {{{flt}}} | "
             f"{action} -Confirm:$false"],
            capture_output=True, text=True, timeout=30,
        )
    except Exception:
        return False
    deadline = time.time() + 10.0
    while time.time() < deadline:
        state = _radio("Bluetooth")
        if (state == "on") == on:
            return True
        if state in ("unknown", "notfound"):
            break
        time.sleep(0.5)
    return False


def _bluetooth_get_state() -> str:
    """Get bluetooth radio state as Windows Settings shows it."""
    if _SYSTEM != "Windows":
        return "Unknown"
    state = _radio("Bluetooth")
    if state in ("on", "off"):
        return "On" if state == "on" else "Off"
    # No radio API: fall back to the device status, clearly marked as not the
    # Settings switch.
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
             "Where-Object {$_.Status -eq 'OK'} | "
             "Select-Object -First 1 -ExpandProperty Status)"],
            capture_output=True, text=True, timeout=10
        )
        return result.stdout.strip() or "Off"
    except Exception:
        pass
    return "Unknown"


# ─── WiFi ────────────────────────────────────────────────────────────────

def _wifi_adapters() -> list[str]:
    """Names of the wireless adapters on this machine."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetAdapter -ErrorAction SilentlyContinue | "
             "Where-Object {$_.InterfaceDescription -like '*Wireless*' -or "
             "$_.Name -like '*Wi-Fi*' -or $_.InterfaceDescription -like '*802.11*'} | "
             "Select-Object -ExpandProperty Name"],
            capture_output=True, text=True, timeout=10,
        )
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]
    except Exception:
        return []


def _wifi_set_state(on: bool) -> bool:
    """Turn the WiFi radio on/off and report whether it really changed."""
    if _SYSTEM != "Windows":
        return False
    desired = "on" if on else "off"
    state = _radio("WiFi", "On" if on else "Off")
    if state in ("on", "off"):
        return state == desired
    if state == "denied":
        return False
    # Fallback: the network adapter (works on adapters without a radio object).
    names = _wifi_adapters()
    if not names:
        return False
    action = "Enable-NetAdapter" if on else "Disable-NetAdapter"
    changed = False
    for name in names:
        safe = name.replace("'", "''")
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"$ErrorActionPreference='Stop'; {action} -Name '{safe}' -Confirm:$false"],
                capture_output=True, text=True, timeout=25,
            )
            if result.returncode == 0 and not result.stderr.strip():
                changed = True
        except Exception:
            continue
    return changed


def _wifi_get_state() -> str:
    """Get WiFi radio state as Windows Settings shows it."""
    if _SYSTEM != "Windows":
        return "Unknown"
    state = _radio("WiFi")
    if state in ("on", "off"):
        return "On" if state == "on" else "Off"
    names = _wifi_adapters()
    if not names:
        return "Unknown"
    try:
        safe = names[0].replace("'", "''")
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-NetAdapter -Name '{safe}' -ErrorAction SilentlyContinue | "
             "Select-Object -First 1 -ExpandProperty Status)"],
            capture_output=True, text=True, timeout=10
        )
        return result.stdout.strip() or "Disconnected"
    except Exception:
        pass
    return "Unknown"


# ─── Window management ───────────────────────────────────────────────────

# ShowWindow constants and the one message that asks a window to close.
_SW_MINIMIZE = 6
_SW_MAXIMIZE = 3
_SW_RESTORE = 9
_SW_SHOW = 5
_WM_CLOSE = 0x0010

# Everyday / Roman-Urdu names mapped to executable names, so "krom maximize
# karo" works without the user knowing that the process is chrome.exe.
_WINDOW_ALIASES = {
    "browser": ("chrome", "msedge", "brave", "firefox", "opera", "vivaldi"),
    "internet": ("chrome", "msedge", "brave", "firefox"),
    "google": ("chrome",),
    "krom": ("chrome",),
    "crome": ("chrome",),
    "chrome": ("chrome",),
    "edge": ("msedge",),
    "firefox": ("firefox",),
    "brave": ("brave",),
    "whatsapp": ("whatsapp",),
    "vatsapp": ("whatsapp",),
    "whats app": ("whatsapp",),
    "notepad": ("notepad",),
    "note pad": ("notepad",),
    "explorer": ("explorer",),
    "files": ("explorer",),
    "file manager": ("explorer",),
    "folder": ("explorer",),
    "code": ("code",),
    "vs code": ("code",),
    "vscode": ("code",),
    "word": ("winword",),
    "excel": ("excel",),
    "powerpoint": ("powerpnt",),
    "spotify": ("spotify",),
    "discord": ("discord",),
    "telegram": ("telegram",),
    "settings": ("systemsettings",),
    "calculator": ("calculatorapp", "calculator", "calc"),
    "calc": ("calculatorapp", "calculator", "calc"),
    "camera": ("windowscamera", "camera"),
    "photos": ("photos",),
    "vlc": ("vlc",),
    "terminal": ("windowsterminal", "wt", "conhost"),
    "cmd": ("cmd",),
    "command prompt": ("cmd",),
    "powershell": ("powershell", "pwsh"),
    "task manager": ("taskmgr",),
    "stonica": ("python", "pythonw"),
}

_SKIP_TITLES = {
    "program manager",
    "windows input experience",
    "microsoft text input application",
    "default ime",
    "taskbar",
}
_SKIP_PROCS = {"textinputhost.exe", "searchapp.exe", "shellexperiencehost.exe"}
_WS_EX_TOOLWINDOW = 0x00000080
_DWMWA_CLOAKED = 14


def _norm(text: str) -> str:
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def _proc_name(pid: int) -> str:
    try:
        import psutil

        return psutil.Process(pid).name()
    except Exception:
        return ""


def _windows() -> list[dict]:
    """Every visible top-level window: hwnd, title, process name."""
    if _SYSTEM != "Windows":
        return []
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return []

    found: list[dict] = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value.strip()
            if not title or title.lower() in _SKIP_TITLES:
                return True
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc = _proc_name(pid.value)
            if proc.lower() in _SKIP_PROCS:
                return True
            # Hidden helper / tool windows and cloaked UWP shells are not the
            # window a person means by "the Chrome window".
            try:
                if user32.GetWindowLongW(hwnd, -20) & _WS_EX_TOOLWINDOW:
                    return True
            except Exception:
                pass
            try:
                cloaked = ctypes.c_int(0)
                ctypes.windll.dwmapi.DwmGetWindowAttribute(
                    ctypes.c_void_p(hwnd),
                    _DWMWA_CLOAKED,
                    ctypes.byref(cloaked),
                    ctypes.sizeof(cloaked),
                )
                if cloaked.value:
                    return True
            except Exception:
                pass
            found.append(
                {"hwnd": hwnd, "title": title, "pid": pid.value, "proc": proc}
            )
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(proto(callback), 0)
    except Exception:
        return []
    return found


def _window_state(hwnd) -> str:
    user32 = ctypes.windll.user32
    try:
        if user32.IsIconic(hwnd):
            return "minimized"
        if user32.IsZoomed(hwnd):
            return "maximized"
    except Exception:
        pass
    return "normal"


def _focus_window(hwnd) -> bool:
    """Bring a window to the front even when Windows refuses plain focus."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    with contextlib.suppress(Exception):
        user32.ShowWindow(hwnd, _SW_RESTORE)
    with contextlib.suppress(Exception):
        if user32.GetForegroundWindow() == hwnd:
            return True
        foreground = user32.GetForegroundWindow()
        foreground_thread = user32.GetWindowThreadProcessId(foreground, None)
        this_thread = kernel32.GetCurrentThreadId()
        user32.AttachThreadInput(this_thread, foreground_thread, True)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.AttachThreadInput(this_thread, foreground_thread, False)
    with contextlib.suppress(Exception):
        if user32.GetForegroundWindow() == hwnd:
            return True
    # Windows blocks focus stealing from a background process. Tapping ALT
    # first, then SwitchToThisWindow, both unlock it in practice.
    with contextlib.suppress(Exception):
        user32.keybd_event(0x12, 0, 0, 0)
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, 2, 0)
    with contextlib.suppress(Exception):
        if user32.GetForegroundWindow() == hwnd:
            return True
    with contextlib.suppress(Exception):
        user32.SwitchToThisWindow(hwnd, True)
    with contextlib.suppress(Exception):
        return user32.GetForegroundWindow() == hwnd
    return False


def _match_windows(target: str) -> list[dict]:
    """Windows matching an app name, a window title, or a Roman-Urdu alias."""
    wins = _windows()
    if not wins:
        return []
    if not target:
        try:
            foreground = ctypes.windll.user32.GetForegroundWindow()
        except Exception:
            foreground = None
        return [w for w in wins if w["hwnd"] == foreground]

    query = _norm(target)
    if not query:
        return []
    aliases = {_norm(k): v for k, v in _WINDOW_ALIASES.items()}
    stems = tuple(aliases.get(query, ()) or ())
    if not stems and query.endswith("exe"):
        stems = (query[:-3],)

    best_score = 0
    matched: list[dict] = []
    for win in wins:
        stem = _norm(os.path.splitext(win["proc"])[0])
        title = _norm(win["title"])
        score = 0
        if stems:
            if stem in stems:
                score = 4
            elif any(stem.startswith(s) or s.startswith(stem) for s in stems if stem):
                score = 3
            elif any(s in title for s in stems):
                score = 2
        else:
            if title == query:
                score = 4
            elif query in title or title in query:
                score = 3
            elif query in stem:
                score = 3
            elif stem == query:
                score = 4
            else:
                try:
                    from difflib import SequenceMatcher

                    if SequenceMatcher(None, query, title).ratio() >= 0.62:
                        score = 1
                except Exception:
                    score = 0
        if score and score > best_score:
            best_score, matched = score, [win]
        elif score and score == best_score:
            matched.append(win)
    return matched[:8]


def _window(action: str, target: str = "") -> str:
    """Maximize / minimize / restore / focus / close any open app window."""
    action = (action or "").strip().lower().replace(" ", "_")
    if action in ("switch_window", "switch"):
        action = "focus"
    elif action.endswith("_window") and action != "minimize_all":
        action = action[: -len("_window")]
    if action in ("show_desktop",):
        action = "minimize_all"
    if action in ("focus_window", "activate_window", "bring_to_front"):
        action = "focus"
    if action in ("toggle_window", "toggle_maximize"):
        action = "toggle"

    if _SYSTEM != "Windows":
        return _window_fallback(action)

    if action == "minimize_all":
        wins = _match_windows(target) if target else _windows()
        if not wins:
            return "No open windows to minimize."
        reduced = 0
        for win in wins:
            try:
                ctypes.windll.user32.ShowWindow(win["hwnd"], _SW_MINIMIZE)
                reduced += 1
            except Exception:
                continue
        if not reduced:
            return "Could not minimize the windows."
        return f"Minimized {reduced} window{'s' if reduced != 1 else ''}."

    if action == "restore_all":
        wins = [w for w in _windows() if _window_state(w["hwnd"]) == "minimized"]
        restored = 0
        for win in wins:
            try:
                ctypes.windll.user32.ShowWindow(win["hwnd"], _SW_RESTORE)
                restored += 1
            except Exception:
                continue
        if not restored:
            return "Nothing was minimized."
        return f"Restored {restored} window{'s' if restored != 1 else ''}."

    wins = _match_windows(target)
    if not wins:
        if target:
            return f"No window matching '{target}' is open."
        return "There is no active window."

    user32 = ctypes.windll.user32
    done, already = [], []
    for win in wins:
        hwnd = win["hwnd"]
        name = win["title"][:38]
        state = _window_state(hwnd)
        try:
            if action == "minimize":
                if state == "minimized":
                    already.append(name)
                    continue
                user32.ShowWindow(hwnd, _SW_MINIMIZE)
            elif action == "maximize":
                if state == "maximized":
                    already.append(name)
                    continue
                _focus_window(hwnd)
                user32.ShowWindow(hwnd, _SW_MAXIMIZE)
            elif action == "restore":
                if state == "normal":
                    already.append(name)
                    continue
                user32.ShowWindow(hwnd, _SW_RESTORE)
            elif action == "toggle":
                user32.ShowWindow(
                    hwnd, _SW_RESTORE if state == "maximized" else _SW_MAXIMIZE
                )
            elif action == "focus":
                if not _focus_window(hwnd):
                    return f"Could not bring '{name}' to the front."
            elif action == "close":
                user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
            else:
                return f"Unknown window action '{action}'."
        except Exception as exc:
            return f"Window {action} failed for '{name}': {exc}"
        done.append(name)

    verb = {
        "minimize": "Minimized",
        "maximize": "Maximized",
        "restore": "Restored",
        "toggle": "Toggled",
        "focus": "Brought to front",
        "close": "Asked to close",
    }.get(action, "Changed")

    if done:
        extra = f" ({len(done)} windows)" if len(done) > 1 else ""
        return f"{verb} '{done[0]}'{extra}."
    if already:
        return f"Already {action}d: '{already[0]}'."
    return f"No window matching '{target}' is open." if target else "There is no active window."


def _window_fallback(action: str) -> str:
    """Non-Windows best effort using whatever the OS allows."""
    try:
        import pygetwindow as gw

        active = gw.getActiveWindow()
        if active is None:
            return "There is no active window."
        if action == "minimize":
            active.minimize()
            return f"Minimized '{active.title}'."
        if action == "maximize":
            active.maximize()
            return f"Maximized '{active.title}'."
        if action == "restore":
            active.restore()
            return f"Restored '{active.title}'."
        if action == "close":
            active.close()
            return f"Closed '{active.title}'."
        return f"Window {action} is not supported on this system."
    except Exception as exc:
        return f"Window control failed: {exc}"


# ─── Power ───────────────────────────────────────────────────────────────

def _power(action: str) -> str:
    if action == "lock":
        if _SYSTEM == "Windows":
            ctypes.windll.user32.LockWorkStation()
            return "Locked."
        if _SYSTEM == "Darwin":
            subprocess.Popen(["pmset", "displaysleepnow"])
            return "Locked."
        subprocess.Popen(["loginctl", "lock-session"])
        return "Locked."
    if action == "sleep":
        if _SYSTEM == "Windows":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        elif _SYSTEM == "Darwin":
            subprocess.Popen(["pmset", "sleepnow"])
        else:
            subprocess.Popen(["systemctl", "suspend"])
        return "Going to sleep."
    if action == "shutdown":
        if _SYSTEM == "Windows":
            subprocess.Popen(["shutdown", "/s", "/t", "5"])
        else:
            subprocess.Popen(["shutdown", "-h", "now"])
        return "Shutting down in five seconds."
    if action == "restart":
        if _SYSTEM == "Windows":
            subprocess.Popen(["shutdown", "/r", "/t", "5"])
        else:
            subprocess.Popen(["shutdown", "-r", "now"])
        return "Restarting in five seconds."
    if action == "cancel":
        if _SYSTEM == "Windows":
            subprocess.Popen(["shutdown", "/a"])
        return "Cancelled the shutdown."
    return f"Unknown power action '{action}'."


# ─── Recycle Bin ─────────────────────────────────────────────────────────

def _clear_recycle_bin_now() -> str:
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode == 0:
            return "Emptied the Recycle Bin."
        return f"Recycle Bin empty (PowerShell exit {result.returncode})."
    except subprocess.TimeoutExpired:
        return "Recycle Bin empty is taking too long; it may still be running."
    except Exception as exc:
        return f"Could not empty the Recycle Bin: {exc}"


def empty_recycle_bin() -> str:
    """Permanently clear the Recycle Bin, only after HUD confirmation."""
    if _SYSTEM != "Windows":
        return "Recycle Bin empty is only supported on Windows."
    return _confirm.request(
        "empty_recycle_bin",
        "Empty the Recycle Bin?",
        "Everything in the Recycle Bin will be deleted permanently. "
        "This cannot be undone.",
        _clear_recycle_bin_now,
    )


def open_recycle_bin() -> str:
    """Show the Recycle Bin window; never changes its contents."""
    if _SYSTEM != "Windows":
        return "Opening the Recycle Bin is only supported on Windows."
    try:
        subprocess.Popen(
            ["explorer.exe", "shell:RecycleBinFolder"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return "Opened the Recycle Bin."
    except Exception as exc:
        return f"Could not open the Recycle Bin: {exc}"


# ─── Main Handler ────────────────────────────────────────────────────────

def computer_settings(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "").strip().lower().replace(" ", "_")
    description = str(parameters.get("description") or "").strip().lower()
    value = parameters.get("value")
    # `level` is what system_settings uses for the same thing; accept both so a
    # call never silently loses its number.
    if value is None:
        value = parameters.get("level")
    if not action and description:
        action = description.replace(" ", "_")
    # Older callers and some models still send minimize_window / maximize_window.
    if action.endswith("_window") and action != "switch_window":
        action = action[: -len("_window")]
    # The model often sends {"action": "window", "value": "maximize"}.
    if action in ("window", "window_action", "window_control") and isinstance(value, str):
        action = value.strip().lower().replace(" ", "_")
        value = None

    # Which window to act on: "chrome", "notepad", a window title, or nothing
    # for the window that is in front right now.
    target = ""
    for key in (
        "target",
        "app",
        "application",
        "app_name",
        "window",
        "window_name",
        "title",
        "name",
    ):
        candidate = parameters.get(key)
        if isinstance(candidate, str) and candidate.strip():
            target = candidate.strip()
            break
    if not target and isinstance(value, str):
        window_actions = {
            "minimize",
            "maximize",
            "restore",
            "close",
            "switch",
            "switch_window",
            "focus",
            "focus_window",
            "activate_window",
            "minimize_all",
            "show_desktop",
            "restore_all",
            "toggle",
            "toggle_window",
            "toggle_maximize",
        }
        raw_action = action.replace("_window", "")
        if action in window_actions or raw_action in window_actions:
            target = value.strip()

    try:
        # ─── Volume ────────────────────────────────────────────────
        if action in ("volume_up", "volume_down"):
            return _volume_change(action.split("_")[-1])

        if action in ("volume_mute", "mute"):
            ok = _volume_mute(True)
            return "Muted." if ok else "Volume mute failed."

        if action in ("volume_unmute", "unmute"):
            ok = _volume_mute(False)
            return "Unmuted." if ok else "Volume unmute failed."

        if action in ("volume_set", "set_volume", "volume_level"):
            try:
                level = int(str(value).strip())
            except Exception:
                return "Give me a volume level from 0 to 100."
            ok = _volume_set(level)
            return f"Volume set to {level}%." if ok else "Failed to set volume."

        if action in ("volume_get", "get_volume"):
            vol = _volume_get()
            return f"System volume is {vol}%."

        # ─── Brightness ──────────────────────────────────────────
        if action in ("brightness_up", "brightness_down"):
            return _brightness_change(action.split("_")[-1])

        if action in ("brightness_set", "set_brightness", "brightness_level"):
            try:
                level = int(str(value).strip())
            except Exception:
                return "Give me a brightness level from 0 to 100."
            if _brightness_set(level):
                actual = _brightness_read()
                return f"Brightness set to {actual if actual is not None else level}%."
            return "Failed to set brightness."

        if action in ("brightness_get", "get_brightness"):
            bri = _brightness_get()
            return f"Screen brightness is {bri}%."

        # ─── Window management ───────────────────────────────────
        if action in (
            "minimize",
            "maximize",
            "restore",
            "close",
            "switch",
            "switch_window",
            "focus",
            "focus_window",
            "activate_window",
            "minimize_all",
            "show_desktop",
            "restore_all",
            "toggle",
            "toggle_window",
            "toggle_maximize",
        ):
            if action in ("switch_window", "switch") and not target:
                import pyautogui

                pyautogui.hotkey("alt", "tab")
                return "Switched window."
            if action in ("switch_window", "switch"):
                action = "focus"
            return _window(action, target)

        # ─── Power ───────────────────────────────────────────────
        if action in ("lock", "sleep", "shutdown", "restart", "cancel_shutdown"):
            power = action.replace("cancel_shutdown", "cancel")
            if power in ("shutdown", "restart"):
                return _confirm.request(
                    f"power_{power}",
                    f"{power.title()} the computer?",
                    f"Stonica is about to {power} this machine. "
                    "Unsaved work in other apps may be lost.",
                    lambda: _power(power),
                )
            return _power(power)

        # ─── Clipboard / typing / keys ───────────────────────────
        if action in ("copy", "paste", "cut", "undo", "redo", "select_all", "save", "find"):
            import pyautogui

            chord = {
                "copy": ("ctrl", "c"), "paste": ("ctrl", "v"), "cut": ("ctrl", "x"),
                "undo": ("ctrl", "z"), "redo": ("ctrl", "y"), "select_all": ("ctrl", "a"),
                "save": ("ctrl", "s"), "find": ("ctrl", "f"),
            }[action]
            pyautogui.hotkey(*chord)
            return f"{action.replace('_', ' ').title()} sent."

        if action in ("type_text", "type"):
            import pyautogui

            text = str(value or "")
            if not text:
                return "There was no text to type."
            pyautogui.write(text, interval=0.01)
            return "Typed the text."

        if action in ("press_key", "press"):
            import pyautogui

            key = str(value or "").strip()
            if not key:
                return "Which key should I press?"
            pyautogui.press(key.lower())
            return f"Pressed {key}."

        if action == "screenshot":
            import pyautogui

            folder = os.path.join(os.path.expanduser("~"), "Desktop")
            path = os.path.join(folder, time.strftime("Screenshot_%Y%m%d_%H%M%S.png"))
            pyautogui.screenshot().save(path)
            return f"Saved a screenshot to {path}."

        # ─── Media keys ──────────────────────────────────────────
        if action in ("play_pause", "next_track", "previous_track", "stop_media"):
            import pyautogui

            key = {
                "play_pause": "playpause", "next_track": "nexttrack",
                "previous_track": "prevtrack", "stop_media": "stop",
            }[action]
            pyautogui.press(key)
            return f"Media {action.replace('_', ' ')}."

        # ─── Wireless (WiFi / Bluetooth) ─────────────────────────
        if action in ("wifi_on", "wifi_off"):
            state = action.endswith("on")
            ok = _wifi_set_state(state)
            return f"WiFi {'on' if state else 'off'}." if ok else "Failed to toggle WiFi."

        if action in ("bluetooth_on", "bluetooth_off"):
            state = action.endswith("on")
            ok = _bluetooth_set_state(state)
            return f"Bluetooth {'on' if state else 'off'}." if ok else "Failed to toggle Bluetooth."

        if action in ("airplane_on", "airplane_off"):
            if _SYSTEM != "Windows":
                return "Airplane mode only wired up on Windows."
            state = "enable" if action.endswith("on") else "disable"
            subprocess.Popen(
                ["powershell", "-NoProfile", "-Command",
                 f"Get-NetAdapter | Where-Object {{$_.Name -like '*Airplane*'}} | {state}-NetAdapter -Confirm:$false"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return f"Airplane mode {state}d."

        if action in ("wifi_get", "bluetooth_get"):
            if action == "wifi_get":
                state = _wifi_get_state()
                return f"WiFi is {state}."
            else:
                state = _bluetooth_get_state()
                return f"Bluetooth is {state}."

        # ─── Task Manager / Recycle Bin ──────────────────────────
        if action in ("open_task_manager", "task_manager"):
            if _SYSTEM == "Windows":
                subprocess.Popen(["taskmgr.exe"])
            return "Opened Task Manager."

        # Opening the Recycle Bin and emptying it are different operations:
        # only empty when the user explicitly asked for it, and only after the
        # HUD confirmation.
        if action in ("recycle_bin", "open_recycle_bin", "recycle_bin_open"):
            return open_recycle_bin()

        if action in ("empty_recycle_bin", "clear_recycle_bin"):
            return empty_recycle_bin()

        if action in ("night_light_on", "night_light_off", "dark_mode", "light_mode"):
            return "That display setting has to be changed in Windows Settings."

        return f"I do not know the setting '{action or description}'."
    except Exception as exc:
        return f"Computer settings failed: {exc}"


TOOL = {
    "name": "computer_settings",
    "description": (
        "Controls the computer: volume_get, volume_set (level 0-100), volume_up, volume_down, "
        "volume_mute, volume_unmute, brightness_get, brightness_set (level 0-100), brightness_up, brightness_down, "
        "wifi_get, wifi_on, wifi_off, bluetooth_get, bluetooth_on, bluetooth_off, "
        "lock, sleep, shutdown, restart, "
        "window control: maximize, minimize, restore, focus, close, toggle_window, "
        "minimize_all (show desktop), restore_all. For any open app pass "
        "target='chrome', 'notepad', 'whatsapp', or a window title; without "
        "target it acts on the window in front. "
        "clipboard copy/paste/cut/undo/redo/select_all/save/find, "
        "type_text, press_key, screenshot, "
        "media play_pause/next_track/previous_track/stop_media, "
        "task_manager, open_recycle_bin (shows the Recycle Bin window), "
        "empty_recycle_bin (permanently clears it - only when the user explicitly "
        "asks to empty or clear the Recycle Bin)"
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "The setting action name."},
            "description": {"type": "STRING", "description": "Natural-language fallback."},
            "value": {"type": "STRING", "description": "Level, text, key name, or app name."},
            "level": {"type": "INTEGER", "description": "Volume or brightness level (0-100). Alias of value."},
            "target": {
                "type": "STRING",
                "description": (
                    "Window to act on for minimize/maximize/restore/focus/close: "
                    "an app name ('chrome', 'notepad', 'whatsapp', 'explorer') or a "
                    "window title. Leave empty for the active window."
                ),
            },
        },
        "required": [],
    },
    "handler": computer_settings,
}
