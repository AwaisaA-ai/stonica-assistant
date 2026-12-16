"""
Autonomous bots.

A bot is a named prompt on a schedule. Once created it runs on its own — the
scheduler thread wakes every 30 seconds, checks due bots, runs them through the
one-shot Gemini ladder, and delivers the result to the activity log (or a
WhatsApp chat when the user explicitly named one).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from core import gemini

_DB = Path(__file__).resolve().parent.parent / "data" / "bots.db"
_LOCK = threading.RLock()
_STARTED = False
_PLAYER = None

_UNITS = {"minute": 60, "hour": 3600, "day": 86400}


def _connect() -> sqlite3.Connection:
    _DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB), timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS bots ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "name TEXT NOT NULL,"
        "prompt TEXT NOT NULL,"
        "every_seconds INTEGER NOT NULL,"
        "next_run TEXT NOT NULL,"
        "paused INTEGER NOT NULL DEFAULT 0,"
        "last_result TEXT)"
    )
    return conn


def create(name: str, prompt: str, every: str = "1 hour") -> dict:
    seconds = parse_interval(every)
    if seconds < 60:
        return {"ok": False, "error": "the shortest interval is one minute"}
    with _LOCK:
        conn = _connect()
        next_run = (datetime.now() + timedelta(seconds=seconds)).isoformat(timespec="seconds")
        cursor = conn.execute(
            "INSERT INTO bots (name, prompt, every_seconds, next_run) VALUES (?, ?, ?, ?)",
            (name.strip() or "bot", prompt.strip(), seconds, next_run),
        )
        conn.commit()
        bot_id = cursor.lastrowid
        conn.close()
    return {"ok": True, "id": bot_id, "next_run": next_run}


def parse_interval(text: str) -> int:
    text = (text or "").strip().lower()
    parts = text.split()
    try:
        if len(parts) >= 2 and parts[1].rstrip("s") in _UNITS:
            return int(float(parts[0]) * _UNITS[parts[1].rstrip("s")])
        return int(float(text))
    except Exception:
        return 3600


def list_bots() -> list[dict]:
    with _LOCK:
        try:
            conn = _connect()
            rows = conn.execute(
                "SELECT id, name, prompt, every_seconds, next_run, paused, last_result "
                "FROM bots ORDER BY id"
            ).fetchall()
            conn.close()
            return [
                {
                    "id": row[0], "name": row[1], "prompt": row[2],
                    "every_seconds": row[3], "next_run": row[4],
                    "paused": bool(row[5]), "last_result": row[6] or "",
                }
                for row in rows
            ]
        except Exception:
            return []


def set_paused(bot_id: int, paused: bool) -> bool:
    with _LOCK:
        conn = _connect()
        conn.execute("UPDATE bots SET paused = ? WHERE id = ?", (1 if paused else 0, bot_id))
        conn.commit()
        conn.close()
    return True


def delete(bot_id: int) -> bool:
    with _LOCK:
        conn = _connect()
        conn.execute("DELETE FROM bots WHERE id = ?", (bot_id,))
        conn.commit()
        conn.close()
    return True


def _deliver(text: str) -> None:
    if _PLAYER is not None and hasattr(_PLAYER, "write_log"):
        try:
            _PLAYER.write_log(f"BOT: {text}")
        except Exception:
            pass
    print(f"[Bots] {text}")


def _run_due() -> None:
    now = datetime.now()
    with _LOCK:
        bots = [b for b in list_bots() if not b["paused"]]
    for bot in bots:
        try:
            due = datetime.fromisoformat(bot["next_run"])
        except Exception:
            continue
        if due > now:
            continue
        answer = gemini.text(bot["prompt"], tier=gemini.SMART, timeout_ms=45_000, default="")
        if answer:
            _deliver(f"{bot['name']}: {answer[:400]}")
        with _LOCK:
            conn = _connect()
            conn.execute(
                "UPDATE bots SET last_result = ?, next_run = ? WHERE id = ?",
                (
                    answer[:1000],
                    (now + timedelta(seconds=bot["every_seconds"])).isoformat(timespec="seconds"),
                    bot["id"],
                ),
            )
            conn.commit()
            conn.close()


def start_scheduler(player=None) -> None:
    global _STARTED, _PLAYER
    _PLAYER = player
    if _STARTED:
        return
    _STARTED = True

    def loop() -> None:
        while True:
            try:
                _run_due()
            except Exception as exc:
                print(f"[Bots] scheduler error: {exc}")
            time.sleep(30)

    threading.Thread(target=loop, daemon=True, name="BotScheduler").start()
    print("[Bots] scheduler started")
