"""
Live system read-out: CPU, RAM, disk, GPU and temperature.

`snapshot_text()` is the function main.py calls for the inline system_status
tool; the TOOL below exposes the same reading to the model by voice.
"""

from __future__ import annotations

import contextlib
import platform
from datetime import datetime


def _gpu() -> tuple[float | None, str]:
    try:
        import pynvml

        pynvml.nvmlInit()
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        util = float(pynvml.nvmlDeviceGetUtilizationRates(handle).gpu)
        name = pynvml.nvmlDeviceGetName(handle)
        if isinstance(name, bytes):
            name = name.decode("utf-8", "replace")
        return util, str(name)
    except Exception:
        return None, ""


def snapshot() -> dict:
    out = {
        "cpu": None, "ram": None, "ram_used": None, "ram_total": None,
        "disk": None, "disk_free": None, "gpu": None, "gpu_name": "",
        "temp": None, "uptime": None,
    }
    try:
        import psutil

        out["cpu"] = float(psutil.cpu_percent(interval=0.35))
        mem = psutil.virtual_memory()
        out["ram"] = float(mem.percent)
        out["ram_used"] = mem.used / (1024 ** 3)
        out["ram_total"] = mem.total / (1024 ** 3)
        with contextlib.suppress(Exception):
            root = "C:\\" if platform.system() == "Windows" else "/"
            disk = psutil.disk_usage(root)
            out["disk"] = float(disk.percent)
            out["disk_free"] = disk.free / (1024 ** 3)
        with contextlib.suppress(Exception):
            out["uptime"] = float(psutil.boot_time())
        temps = getattr(psutil, "sensors_temperatures", lambda: {})()
        for entries in (temps or {}).values():
            if entries:
                out["temp"] = float(entries[0].current or 0.0)
                break
    except Exception:
        pass
    util, name = _gpu()
    out["gpu"], out["gpu_name"] = util, name
    return out


def snapshot_text() -> str:
    data = snapshot()
    parts = [f"Platform: {platform.system()} {platform.release()}"]
    if data["cpu"] is not None:
        parts.append(f"CPU: {data['cpu']:.0f}%")
    if data["ram"] is not None:
        parts.append(
            f"RAM: {data['ram']:.0f}% ({data['ram_used']:.1f} of {data['ram_total']:.1f} GB)"
        )
    if data["disk"] is not None:
        parts.append(f"Disk: {data['disk']:.0f}% used, {data['disk_free']:.1f} GB free")
    if data["gpu"] is not None:
        parts.append(f"GPU: {data['gpu']:.0f}%" + (f" ({data['gpu_name']})" if data["gpu_name"] else ""))
    if data["temp"]:
        parts.append(f"Temperature: {data['temp']:.0f} C")
    if data["uptime"]:
        import time

        seconds = max(0, int(time.time() - data["uptime"]))
        hours, minutes = seconds // 3600, (seconds % 3600) // 60
        parts.append(f"Uptime: {hours}h {minutes}m")
    parts.append(f"Checked at {datetime.now().strftime('%H:%M:%S')}")
    return "\n".join(parts)


def system_status(parameters: dict, player=None, session_memory=None) -> str:
    text = snapshot_text()
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log("SYS: " + text.replace("\n", " · "))
    return text


# The tool declaration is intentionally disabled: the same reading is already
# exposed to the model as the core ``system_status`` tool. This module stays
# because ``system_status`` imports ``snapshot_text`` from it.
TOOL = None
