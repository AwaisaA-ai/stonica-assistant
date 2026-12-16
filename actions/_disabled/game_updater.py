"""
Steam and Epic: list, install, update and schedule.

Steam exposes URL verbs (`steam://install/<id>`, `steam://update/<id>`), which
are the supported way to drive it without the client SDK. Installed games are
read from appmanifest_*.acf, so the answer comes from the disk, not a guess.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import subprocess
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

_SYSTEM = platform.system()
_ROOT = Path(__file__).resolve().parent.parent
_TASK = "Stonica_GameUpdate"


def _steam_roots() -> list[Path]:
    roots = []
    if _SYSTEM == "Windows":
        with contextlib.suppress(Exception):
            import winreg

            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
            path = winreg.QueryValueEx(key, "SteamPath")[0]
            roots.append(Path(path))
    for candidate in (
        Path("C:/Program Files (x86)/Steam"),
        Path("C:/Program Files/Steam"),
        Path.home() / ".steam" / "steam",
        Path.home() / "Library" / "Application Support" / "Steam",
    ):
        if candidate.exists():
            roots.append(candidate)
    return list(dict.fromkeys(roots))


def _libraries() -> list[Path]:
    libraries = []
    for root in _steam_roots():
        libraries.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            with contextlib.suppress(Exception):
                text = vdf.read_text(encoding="utf-8", errors="replace")
                for match in re.finditer(r'"path"\s+"([^"]+)"', text):
                    libraries.append(Path(match.group(1)))
    return list(dict.fromkeys(libraries))


def _steam_games() -> list[dict]:
    games = []
    for library in _libraries():
        folder = library / "steamapps"
        if not folder.exists():
            continue
        for manifest in folder.glob("appmanifest_*.acf"):
            with contextlib.suppress(Exception):
                text = manifest.read_text(encoding="utf-8", errors="replace")
                app_id = re.search(r'"appid"\s+"(\d+)"', text)
                name = re.search(r'"name"\s+"([^"]+)"', text)
                state = re.search(r'"StateFlags"\s+"(\d+)"', text)
                if app_id and name:
                    games.append(
                        {
                            "app_id": app_id.group(1),
                            "name": name.group(1),
                            "state": int(state.group(1)) if state else 4,
                            "platform": "steam",
                        }
                    )
    return games


def _epic_games() -> list[dict]:
    manifests = Path("C:/ProgramData/Epic/EpicGamesLauncher/Data/Manifests")
    games = []
    if manifests.exists():
        for item in manifests.glob("*.item"):
            with contextlib.suppress(Exception):
                data = json.loads(item.read_text(encoding="utf-8"))
                name = data.get("DisplayName")
                if name:
                    games.append({"app_id": data.get("AppName", ""), "name": name, "state": 4, "platform": "epic"})
    return games


def _all_games(platform_name: str) -> list[dict]:
    platform_name = (platform_name or "both").lower()
    games = []
    if platform_name in ("steam", "both"):
        games.extend(_steam_games())
    if platform_name in ("epic", "both"):
        games.extend(_epic_games())
    return games


def _match(games: list[dict], name: str) -> list[dict]:
    if not name:
        return []
    lowered = name.lower()
    return [game for game in games if lowered in game["name"].lower()]


def _state(game: dict) -> str:
    state = game.get("state", 4)
    if state & 4:
        return "installed"
    if state & 1024:
        return "updating"
    return "not installed"


def game_updater(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list").strip().lower()
    platform_name = str(parameters.get("platform") or "both").strip().lower()
    name = str(parameters.get("game_name") or "").strip()
    app_id = str(parameters.get("app_id") or "").strip()

    try:
        if action == "list":
            games = _all_games(platform_name)
            if not games:
                return "No Steam or Epic games were found on this machine."
            return "\n".join(
                f"{game['name']} [{game['platform']}, {_state(game)}]"
                + (f" id={game['app_id']}" if game["app_id"] else "")
                for game in sorted(games, key=lambda g: g["name"].lower())[:80]
            )

        if action in ("update", "install"):
            games = _all_games(platform_name)
            matches = _match(games, name)
            targets = []
            if app_id:
                targets = [{"app_id": app_id, "name": name or app_id, "platform": "steam"}]
            elif matches:
                targets = matches
            elif action == "install" and name:
                webbrowser.open("steam://store/" + name.replace(" ", "%20"))
                return f"Opened the Steam store for '{name}' — pick the game to install."
            else:
                return f"I could not find '{name}' in the installed libraries."

            for target in targets[:5]:
                verb = "install" if action == "install" else "update"
                if target.get("platform") == "epic":
                    subprocess.Popen(["cmd", "/c", "start", "com.epicgames://launcher"])
                    continue
                webbrowser.open(f"steam://{verb}/{target['app_id']}")
            names = ", ".join(t["name"] for t in targets[:5])
            return f"Asked {platform_name.title()} to {action} {names}."

        if action == "download_status":
            games = _all_games(platform_name)
            matches = _match(games, name) if name else games
            if not matches:
                return "No matching game is installed."
            return "\n".join(f"{g['name']}: {_state(g)}" for g in matches[:10])

        if action == "schedule":
            hour = int(parameters.get("hour") or 3)
            minute = int(parameters.get("minute") or 0)
            games = _all_games(platform_name)
            matches = _match(games, name)
            ids = [g["app_id"] for g in matches if g.get("platform") == "steam"]
            if app_id:
                ids = [app_id]
            if not ids:
                return "I need a Steam game name or app_id to schedule."
            script = _ROOT / "data" / "steam_update.bat"
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text(
                "\n".join(f"start steam://update/{gid}" for gid in ids) + "\n",
                encoding="utf-8",
            )
            command = f'"{script}"'
            result = subprocess.run(
                [
                    "schtasks", "/Create", "/TN", _TASK, "/TR", command,
                    "/SC", "DAILY", "/ST", f"{hour:02d}:{minute:02d}", "/F",
                ],
                capture_output=True, text=True,
            )
            if result.returncode != 0:
                return f"Could not schedule it: {(result.stderr or result.stdout).strip()}"
            return f"Scheduled a daily update at {hour:02d}:{minute:02d}."

        if action == "cancel_schedule":
            subprocess.run(["schtasks", "/Delete", "/TN", _TASK, "/F"], capture_output=True, text=True)
            return "Cancelled the scheduled game update."

        return f"Unknown game action '{action}'."
    except Exception as exc:
        return f"Game updater failed: {exc}"


TOOL = {
    "name": "game_updater",
    "description": (
        "The only tool for Steam/Epic requests: list, install, update, "
        "download_status, schedule and cancel_schedule. Uses Steam's own URL verbs."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "update | install | list | download_status | schedule | cancel_schedule"},
            "platform": {"type": "STRING", "description": "steam | epic | both"},
            "game_name": {"type": "STRING", "description": "Game name (partial match)."},
            "app_id": {"type": "STRING", "description": "Steam AppID."},
            "hour": {"type": "INTEGER", "description": "Hour 0-23."},
            "minute": {"type": "INTEGER", "description": "Minute 0-59."},
            "shutdown_when_done": {"type": "BOOLEAN", "description": "Shut down when done."},
        },
        "required": [],
    },
    "handler": game_updater,
}
