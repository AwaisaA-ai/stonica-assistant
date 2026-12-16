"""
Start Stonica with the operating system.

Windows: a value under HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run.
macOS: a LaunchAgent plist. Linux: a .desktop file in ~/.config/autostart.
All three point at `pythonw main.py` (or `python main.py` where pythonw does not
exist), so the app starts without a console window where the platform allows it.
"""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

from memory import config_manager as cfg

_ROOT = Path(__file__).resolve().parent.parent
_MAIN = _ROOT / "main.py"


def _command() -> str:
    python = sys.executable
    if platform.system() == "Windows":
        candidate = Path(python).with_name("pythonw.exe")
        if candidate.exists():
            python = str(candidate)
    return f'"{python}" "{_MAIN}"'


def is_enabled() -> bool:
    return cfg.get_autostart_enabled()


def enable() -> bool:
    try:
        system = platform.system()
        if system == "Windows":
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            )
            winreg.SetValueEx(key, "Stonica", 0, winreg.REG_SZ, _command())
            winreg.CloseKey(key)
        elif system == "Darwin":
            launch = Path.home() / "Library" / "LaunchAgents" / "com.stonica.assistant.plist"
            launch.parent.mkdir(parents=True, exist_ok=True)
            launch.write_text(
                "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
                "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
                "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
                "<plist version=\"1.0\"><dict>"
                "<key>Label</key><string>com.stonica.assistant</string>"
                "<key>ProgramArguments</key><array>"
                f"<string>{sys.executable}</string><string>{_MAIN}</string>"
                "</array><key>RunAtLoad</key><true/></dict></plist>\n",
                encoding="utf-8",
            )
        else:
            autostart = Path.home() / ".config" / "autostart" / "stonica.desktop"
            autostart.parent.mkdir(parents=True, exist_ok=True)
            autostart.write_text(
                "[Desktop Entry]\nType=Application\nName=Stonica\n"
                f"Exec={_command()}\nX-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
        cfg.save_autostart_enabled(True)
        return True
    except Exception as exc:
        print(f"[Autostart] enable failed: {exc}")
        return False


def disable() -> bool:
    try:
        system = platform.system()
        if system == "Windows":
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            )
            try:
                winreg.DeleteValue(key, "Stonica")
            except FileNotFoundError:
                pass
            winreg.CloseKey(key)
        elif system == "Darwin":
            (Path.home() / "Library" / "LaunchAgents" / "com.stonica.assistant.plist").unlink(
                missing_ok=True
            )
        else:
            (Path.home() / ".config" / "autostart" / "stonica.desktop").unlink(missing_ok=True)
        cfg.save_autostart_enabled(False)
        return True
    except Exception as exc:
        print(f"[Autostart] disable failed: {exc}")
        return False
