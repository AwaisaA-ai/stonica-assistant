"""
Topics Stonica keeps an eye on in the background.

The topic list lives in data/monitor_topics.json. `check` runs a grounded search
per topic and reports only what is new enough to mention.
"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_FILE = _ROOT / "data" / "monitor_topics.json"


def _load() -> list[str]:
    try:
        data = json.loads(_FILE.read_text(encoding="utf-8"))
        return [str(item) for item in data] if isinstance(data, list) else []
    except Exception:
        return []


def _save(topics: list[str]) -> None:
    _FILE.parent.mkdir(parents=True, exist_ok=True)
    _FILE.write_text(json.dumps(topics, indent=2), encoding="utf-8")


def add_topic(topic: str) -> str:
    topic = (topic or "").strip()
    if not topic:
        return "Which topic should I monitor?"
    topics = _load()
    if topic.lower() not in [t.lower() for t in topics]:
        topics.append(topic)
        _save(topics)
    return f"Now monitoring: {topic}."


def remove_topic(topic: str) -> str:
    topic = (topic or "").strip().lower()
    topics = [t for t in _load() if t.lower() != topic]
    _save(topics)
    return f"Stopped monitoring: {topic}."


def list_topics() -> list[str]:
    return _load()


def background_monitor(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list").strip().lower()
    topic = str(parameters.get("topic") or "").strip()

    if action == "add":
        return add_topic(topic)
    if action == "remove":
        return remove_topic(topic)
    if action == "check":
        topics = [topic] if topic else _load()
        if not topics:
            return "No topics are being monitored."
        from actions.web_search import web_search

        lines = []
        for item in topics[:5]:
            answer = web_search(
                {"query": item, "mode": "news"}, player=None
            )
            lines.append(f"— {item} —\n{answer[:600]}")
        text = f"Monitor check at {datetime.now().strftime('%H:%M')}\n\n" + "\n\n".join(lines)
        if player is not None:
            with contextlib.suppress(Exception):
                player.show_content("MONITOR", text)
        return text

    topics = _load()
    if not topics:
        return "No topics are monitored. Add one with action=add."
    return "Monitoring: " + ", ".join(topics)


# The tool declaration is intentionally disabled: the core ``manage_monitor``
# tool already exposes add/remove/list through these same functions.
TOOL = None
