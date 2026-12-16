"""Open the browser with a Google weather search for the requested city."""

from __future__ import annotations

import contextlib
import webbrowser
from urllib.parse import quote_plus


def _log(message: str, player=None) -> None:
    print(f"[Weather] {message}")
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"Stonica: {message}")


def weather_action(parameters: dict, player=None, session_memory=None) -> str:
    city = parameters.get("city")
    when = parameters.get("time", "today")
    if not isinstance(city, str) or not city.strip():
        message = "Sir, the city is missing for the weather report."
        _log(message, player)
        return message

    city = city.strip()
    when = (when or "today").strip()
    query = f"weather in {city} {when}"
    url = f"https://www.google.com/search?q={quote_plus(query)}"
    try:
        if not webbrowser.open(url):
            raise RuntimeError("the browser did not accept the request")
    except Exception as exc:
        message = f"Sir, I couldn't open the browser for the weather: {exc}"
        _log(message, player)
        return message

    message = f"Showing the weather for {city}, {when}, sir."
    _log(message, player)
    if session_memory is not None:
        with contextlib.suppress(Exception):
            session_memory.set_last_search(query=query, response=message)
    return message


TOOL = {
    "name": "weather_report",
    "description": "Shows the weather report for a city by opening a Google weather search.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "city": {"type": "STRING", "description": "City name"},
            "time": {"type": "STRING", "description": "today, tomorrow, this week"},
        },
        "required": ["city"],
    },
    "handler": weather_action,
}
