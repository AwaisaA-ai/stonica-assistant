"""Create, run, pause and remove autonomous background bots."""

from __future__ import annotations

import contextlib

from core import bot_engine, gemini

_TASKS = {
    "morning_brief": (
        "Write a short morning briefing for the user: today's date and day, the "
        "weather in their city if known, any overdue follow-ups, and the one "
        "thing to do first. Keep it under 90 words, Roman script."
    ),
    "followup_radar": (
        "List CRM follow-ups that are overdue or due today, with client name and "
        "what is pending. If there are none, say so in one line."
    ),
    "reply_sla": (
        "Check the WhatsApp inbox for messages older than two hours that still "
        "have no reply. Name the chats, newest first. Do not send anything."
    ),
}


def _summary(bot: dict) -> str:
    minutes = max(1, int(bot.get("every_seconds", 3600) // 60))
    state = "paused" if bot.get("paused") else "active"
    return f"#{bot['id']} {bot['name']} — every {minutes}m, {state}, next {bot.get('next_run', '?')[:16]}"


def bots(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list").strip().lower()
    name = str(parameters.get("name") or "").strip()
    task = str(parameters.get("task") or "").strip().lower()
    schedule = str(parameters.get("schedule") or "1 hour").strip()
    channel = str(parameters.get("channel") or "console").strip()
    bot_id = parameters.get("id")

    if action == "list":
        items = bot_engine.list_bots()
        if not items:
            return "No bots are running."
        return "\n".join(_summary(bot) for bot in items)

    if action == "create":
        prompt = _TASKS.get(task)
        if not prompt:
            return f"Unknown task '{task}'. Use one of: {', '.join(_TASKS)}."
        label = name or task
        result = bot_engine.create(label, prompt, schedule)
        if not result.get("ok"):
            return f"Could not create the bot: {result.get('error')}"
        return (
            f"Created bot #{result['id']} '{label}' — {task}, schedule {schedule}, "
            f"channel {channel}."
        )

    if action in ("run", "pause", "resume", "remove"):
        target = None
        if bot_id is not None:
            target = next((b for b in bot_engine.list_bots() if b["id"] == int(bot_id)), None)
        elif name:
            target = next(
                (b for b in bot_engine.list_bots() if name.lower() in b["name"].lower()),
                None,
            )
        if target is None:
            return "I could not find that bot."
        if action == "run":
            answer = gemini.text(
                target["prompt"], tier=gemini.SMART, timeout_ms=45_000, default=""
            )
            if player is not None and answer:
                with contextlib.suppress(Exception):
                    player.write_log(f"BOT: {target['name']}: {answer[:300]}")
            return answer or "The bot ran but returned nothing."
        if action == "remove":
            bot_engine.delete(target["id"])
            return f"Removed bot #{target['id']}."
        bot_engine.set_paused(target["id"], action == "pause")
        return f"Bot #{target['id']} {'paused' if action == 'pause' else 'resumed'}."

    return f"Unknown bots action '{action}'."


TOOL = {
    "name": "bots",
    "description": (
        "Autonomous scheduled bots: morning_brief, followup_radar, reply_sla. "
        "Actions: list, create, run, pause, resume, remove."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "list | create | run | pause | resume | remove"},
            "name": {"type": "STRING", "description": "Bot name."},
            "task": {"type": "STRING", "description": "morning_brief | followup_radar | reply_sla"},
            "schedule": {"type": "STRING", "description": "daily 08:00 | hourly | interval 30m"},
            "channel": {"type": "STRING", "description": "console or whatsapp:<chat>"},
            "id": {"type": "NUMBER", "description": "Bot id."},
        },
        "required": [],
    },
    "handler": bots,
}
