"""
System settings control: volume, brightness, bluetooth, wifi, power, etc.

This module is the older, voice-facing name for the same capability that
``computer_settings`` implements. It keeps the action names the model already
knows but forwards every real operation to that one implementation, so a fix
lands in both places and the two tools can never disagree again.

Only the parts with no equivalent there live here: the bluetooth/wifi listings
and hibernate.
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess

from actions.computer_settings import computer_settings as _computer_settings


def _log(message: str, player=None) -> None:
    print(f"[SystemSettings] {message}")
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: {message}")


def _run_ps(command: str, timeout: int = 20) -> tuple[bool, str]:
    """Run PowerShell and return (success, stdout).

    stderr counts as failure: PowerShell still exits 0 on a non-terminating
    error, which is how a no-op used to be reported as success.
    """
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return (
            result.returncode == 0 and not result.stderr.strip(),
            result.stdout.strip(),
        )
    except Exception as exc:
        return False, str(exc)


# ─── Bluetooth listing ─────────────────────────────────────────────────────

def _bluetooth_list_paired() -> list[dict]:
    """List Bluetooth-class PnP devices with their real state."""
    ok, out = _run_ps(
        "Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
        "Select-Object FriendlyName,Status,InstanceId | ConvertTo-Json -Compress"
    )
    if not ok or not out:
        return []
    try:
        devices = json.loads(out)
    except Exception:
        return []
    if isinstance(devices, dict):
        devices = [devices]
    return [
        {
            "name": d.get("FriendlyName") or d.get("Name") or "",
            "id": d.get("InstanceId", ""),
            "status": "On" if d.get("Status") == "OK" else (d.get("Status") or "Off"),
        }
        for d in devices
        if isinstance(d, dict)
    ]


# ─── WiFi listing ──────────────────────────────────────────────────────────

_SSID_RE = re.compile(r"^SSID\s+\d+\s*:\s*(.*)$")
_BSSID_RE = re.compile(r"^BSSID\s+\d+\s*:\s*(.*)$")


def _wifi_list_networks() -> list[dict]:
    """List visible WiFi networks by parsing netsh output.

    The old version piped the text through ``ConvertTo-Json`` first, which turns
    the whole listing into one quoted line: every SSID failed to parse and the
    tool answered "No WiFi networks found." even with a dozen networks around.
    """
    ok, out = _run_ps("netsh wlan show networks mode=bssid", timeout=25)
    if not ok or not out:
        return []

    networks: list[dict] = []
    current: dict | None = None
    last_bssid: dict | None = None

    for raw in out.splitlines():
        line = raw.strip()
        if not line:
            continue
        ssid = _SSID_RE.match(line)
        if ssid:
            current = {"ssid": ssid.group(1).strip()}
            networks.append(current)
            last_bssid = None
            continue
        if current is None:
            continue

        bssid = _BSSID_RE.match(line)
        if bssid:
            last_bssid = {"bssid": bssid.group(1).strip()}
            current.setdefault("bssids", []).append(last_bssid)
            continue

        if ":" not in line:
            continue
        key, _, raw_value = line.partition(":")
        key = key.strip().lower()
        value = raw_value.strip()

        if key.startswith("network type"):
            current["type"] = value
        elif key == "authentication":
            current["auth"] = value
        elif key == "encryption":
            current["encryption"] = value
        elif key == "signal" and last_bssid is not None:
            last_bssid["signal"] = value
            current.setdefault("signal", value)
        elif key == "signal":
            current["signal"] = value
        elif key == "radio type":
            current["radio"] = value

    return networks


# ─── Power (only hibernate is missing upstream) ─────────────────────────────

def _hibernate() -> bool:
    ok, _ = _run_ps("shutdown /h")
    return ok


# ─── Main Handler ──────────────────────────────────────────────────────────

_AVAILABLE = (
    "volume_get, volume_set, volume_mute, volume_unmute, "
    "brightness_get, brightness_set, brightness_up, brightness_down, "
    "bluetooth_get, bluetooth_on, bluetooth_off, bluetooth_list, "
    "wifi_get, wifi_on, wifi_off, wifi_list, "
    "shutdown, restart, sleep, hibernate, lock"
)


def system_settings(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "").strip().lower().replace(" ", "_")
    level = parameters.get("level", parameters.get("value"))

    if not action:
        return f"Available actions: {_AVAILABLE}"

    try:
        if action == "bluetooth_list":
            devices = _bluetooth_list_paired()
            if not devices:
                return "No bluetooth devices found."
            lines = ["Bluetooth devices:"]
            for d in devices:
                lines.append(f"  • {d['name']} ({d['status']})")
            _log("Listed bluetooth devices", player)
            return "\n".join(lines)

        if action == "wifi_list":
            networks = _wifi_list_networks()
            if not networks:
                return "No WiFi networks found."
            lines = ["Available WiFi networks:"]
            for n in networks:
                ssid = n.get("ssid") or "Hidden"
                extras = [n.get("signal", ""), n.get("auth", "")]
                extra = "".join(f" [{e}]" if e else "" for e in extras)
                lines.append(f"  • {ssid}{extra}")
            _log("Listed WiFi networks", player)
            return "\n".join(lines)

        if action == "hibernate":
            ok = _hibernate()
            msg = "Hibernating." if ok else "Failed to hibernate."
            _log(msg, player)
            return msg

        # Everything else is the one implementation in computer_settings.
        payload = {"action": action, "value": level}
        for key in ("target", "app", "application", "app_name", "window", "window_name", "title", "name", "description"):
            if key in parameters:
                payload[key] = parameters[key]
        result = _computer_settings(
            payload,
            player=player,
            session_memory=session_memory,
        )
        _log(str(result), player)
        return result

    except Exception as exc:
        return f"System settings failed: {exc}"


TOOL = {
    "name": "system_settings",
    "description": (
        "Alias of computer_settings with the same actions: volume_get, volume_set, "
        "volume_mute, volume_unmute, brightness_get, brightness_set (level 0-100), "
        "brightness_up, brightness_down, bluetooth_get, bluetooth_on, bluetooth_off, "
        "bluetooth_list, wifi_get, wifi_on, wifi_off, wifi_list, "
        "window maximize/minimize/restore/focus/close/minimize_all/restore_all "
        "(pass target='chrome' etc.), "
        "shutdown, restart, sleep, hibernate, lock."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "Action to perform."},
            "level": {"type": "INTEGER", "description": "Volume or brightness level (0-100)."},
            "value": {"type": "STRING", "description": "Same as level, kept for the other tool's schema."},
            "target": {
                "type": "STRING",
                "description": "App name or window title for window actions.",
            },
        },
        "required": ["action"],
    },
    "handler": system_settings,
}
