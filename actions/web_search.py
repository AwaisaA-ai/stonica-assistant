"""
Grounded web search through Gemini's Google Search tool.

The Live model cannot carry grounding metadata, so this runs on the REST ladder.
`mode` changes the prompt rather than the plumbing: news asks for the last 24
hours, price asks for a number with a source, compare builds a table.
"""

from __future__ import annotations

import contextlib
import webbrowser
from urllib.parse import quote_plus

from core import gemini


def _config():
    from google.genai import types

    return types.GenerateContentConfig(
        tools=[types.Tool(google_search=types.GoogleSearch())],
        system_instruction=(
            "Answer from the search results. Be concrete: names, numbers, dates "
            "and prices must come from the sources. If the sources disagree, say "
            "so. Keep it short unless the question asks for detail. Write in "
            "Latin script only."
        ),
    )


def _prompt(query: str, mode: str, items: list, aspect: str) -> str:
    mode = (mode or "search").lower()
    if mode == "news":
        return f"Latest news about: {query}. Only items from the last 24 hours, with dates."
    if mode == "research":
        return f"Research this thoroughly and give a structured answer with sources: {query}"
    if mode == "price":
        return f"What is the current price of {query}? Give the number, currency, and where it was seen."
    if mode == "compare":
        names = ", ".join(str(i) for i in (items or [])) or query
        return (
            f"Compare {names} on {aspect or 'price, features and reviews'}. "
            "Use a compact table, then one recommendation line."
        )
    return f"Search the web and answer: {query}"


def web_search(parameters: dict, player=None, session_memory=None) -> str:
    query = str(parameters.get("query") or "").strip()
    if not query:
        return "What should I search for?"
    mode = str(parameters.get("mode") or "search").strip().lower()
    items = parameters.get("items") or []
    aspect = str(parameters.get("aspect") or "").strip()

    prompt = _prompt(query, mode, items, aspect)
    answer = ""
    with contextlib.suppress(Exception):
        answer = gemini.text(
            prompt,
            tier=gemini.SEARCH,
            config=_config(),
            timeout_ms=45_000,
            default="",
        )

    if not answer:
        # Grounding is unavailable; still open the search so the user is not stuck.
        url = f"https://www.google.com/search?q={quote_plus(query)}"
        with contextlib.suppress(Exception):
            webbrowser.open(url)
        return (
            "I could not reach the search service, so I opened a Google search "
            f"for '{query}' in the browser."
        )

    if session_memory is not None:
        with contextlib.suppress(Exception):
            session_memory.set_last_search(query=query, response=answer)
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("WEB SEARCH", f"{query}\n\n{answer}")
    return answer


TOOL = {
    "name": "web_search",
    "description": (
        "Searches the web with Google grounding. Use for any question about "
        "current facts, news, prices, people, products or comparisons. Modes: "
        "search, news, research, price, compare."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "Search query or topic."},
            "mode": {"type": "STRING", "description": "search | news | research | price | compare"},
            "items": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Items to compare."},
            "aspect": {"type": "STRING", "description": "price | specs | reviews | features"},
        },
        "required": ["query"],
    },
    "handler": web_search,
}
