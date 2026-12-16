"""Search Google Flights and report the best options."""

from __future__ import annotations

import contextlib
import webbrowser
from urllib.parse import quote_plus


def _date(value: str) -> str:
    return (value or "").strip()


def flight_finder(parameters: dict, player=None, session_memory=None) -> str:
    origin = str(parameters.get("origin") or "").strip()
    destination = str(parameters.get("destination") or "").strip()
    date = _date(parameters.get("date"))
    return_date = _date(parameters.get("return_date"))
    passengers = int(parameters.get("passengers") or 1)
    cabin = str(parameters.get("cabin") or "economy").strip().lower()

    if not origin or not destination or not date:
        return "I need an origin, a destination and a departure date."

    query = f"Flights from {origin} to {destination} on {date}"
    if return_date:
        query += f" returning {return_date}"
    query += f" for {passengers} passenger(s), {cabin} class"
    url = "https://www.google.com/travel/flights?q=" + quote_plus(query)

    with contextlib.suppress(Exception):
        webbrowser.open(url)

    summary = ""
    with contextlib.suppress(Exception):
        from actions.web_search import web_search

        summary = web_search({"query": query, "mode": "search"}, player=None)

    text = f"Opened Google Flights for {origin} → {destination} on {date}."
    if summary:
        text += "\n\n" + summary[:2500]

    if parameters.get("save"):
        with contextlib.suppress(Exception):
            folder = __import__("pathlib").Path.home() / "Desktop"
            path = folder / f"Flights_{origin}_{destination}_{date}.txt".replace(" ", "_")
            path.write_text(text, encoding="utf-8")
            text += f"\n\nSaved to {path}."

    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("FLIGHTS", text)
    return text


TOOL = {
    "name": "flight_finder",
    "description": "Searches Google Flights for the requested route and speaks the best options.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "origin": {"type": "STRING", "description": "Departure city or airport code."},
            "destination": {"type": "STRING", "description": "Arrival city or airport code."},
            "date": {"type": "STRING", "description": "Departure date."},
            "return_date": {"type": "STRING", "description": "Return date."},
            "passengers": {"type": "INTEGER", "description": "Number of passengers."},
            "cabin": {"type": "STRING", "description": "economy | premium | business | first"},
            "save": {"type": "BOOLEAN", "description": "Save results to a text file."},
        },
        "required": ["origin", "destination", "date"],
    },
    "handler": flight_finder,
}
