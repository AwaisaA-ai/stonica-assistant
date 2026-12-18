"""
Web search for the assistant.

Two backends, tried in order:

  1. Gemini grounding (the Google Search tool) - the best answers, but the free
     tier frequently has no grounding quota at all, and then every call comes
     back as 429 RESOURCE_EXHAUSTED.
  2. DuckDuckGo (`ddgs`) - needs no key and has no quota. The live results are
     handed to a plain Gemini turn to be written up; if even that fails the raw
     results are returned, so the user still gets real links instead of a
     browser tab.

`mode` changes the prompt rather than the plumbing: news asks for the last 24
hours, price asks for a number with a source, compare builds a table.
"""

from __future__ import annotations

import contextlib
import time

from core import gemini

MAX_RESULTS = 8
_GROUNDING_PARK_SECONDS = 600.0
_grounding_parked_until = 0.0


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
        return f"Latest news about: {query}. Newest first, each item with its date."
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


def _grounded(prompt: str) -> str:
    """Backend 1: Google grounding through the REST ladder.

    Grounding quota is refused outright on many plans, so one failure parks the
    backend for ten minutes and searches go straight to DuckDuckGo - still one
    tool call, just faster.
    """
    global _grounding_parked_until
    if time.monotonic() < _grounding_parked_until:
        return ""
    answer = ""
    with contextlib.suppress(Exception):
        answer = gemini.text(
            prompt,
            tier=gemini.SEARCH,
            config=_config(),
            timeout_ms=20_000,
            default="",
        )
    if not answer:
        _grounding_parked_until = time.monotonic() + _GROUNDING_PARK_SECONDS
    return answer


def _ddg_rows(query: str, mode: str) -> list[dict]:
    """Backend 2: live DuckDuckGo results, no key and no quota."""
    try:
        from ddgs import DDGS
    except Exception as exc:
        print(f"[WebSearch] ddgs is not installed: {exc}")
        return []

    def run(kind: str) -> list[dict]:
        rows: list[dict] = []
        with contextlib.suppress(Exception):
            with DDGS(timeout=15) as ddgs:
                if kind == "news":
                    rows = list(ddgs.news(query, max_results=MAX_RESULTS) or [])
                else:
                    rows = list(ddgs.text(query, max_results=MAX_RESULTS) or [])
        return rows

    rows = run("news" if mode == "news" else "text")
    if not rows:
        # The other endpoint often covers what the first one misses.
        rows = run("text" if mode == "news" else "news")
    return rows


def _field(row: dict, *names: str) -> str:
    for name in names:
        value = str(row.get(name) or "").strip()
        if value:
            return value
    return ""


def _sources_block(rows: list[dict]) -> str:
    lines = []
    for index, row in enumerate(rows, 1):
        title = _field(row, "title")
        url = _field(row, "url", "href")
        date = _field(row, "date")[:10]
        body = _field(row, "body", "snippet")
        head = f"[{index}] {title}"
        if date:
            head += f" ({date})"
        lines.append(f"{head}\n{url}\n{body}")
    return "\n\n".join(lines)


def _write_up(query: str, mode: str, items: list, aspect: str, rows: list[dict]) -> str:
    """Turn raw results into an answer with a plain (un-grounded) model call."""
    from google.genai import types

    instruction = _prompt(query, mode, items, aspect)
    config = types.GenerateContentConfig(
        system_instruction=(
            "Answer only from the numbered search results you are given. Cite the "
            "numbers you used, like [1]. Never invent a name, date, number or "
            "price that is not in the results; if they do not answer the "
            "question, say so plainly. Prefer the most recent dated items. Keep it "
            "short: a few lines or bullets unless the question asks for detail. "
            "Write in Latin script only."
        )
    )
    answer = ""
    with contextlib.suppress(Exception):
        answer = gemini.text(
            f"{instruction}\n\nSearch results:\n\n{_sources_block(rows)}",
            tier=gemini.TEXT,
            config=config,
            timeout_ms=30_000,
            default="",
        )
    return answer


def _raw_answer(query: str, rows: list[dict]) -> str:
    """Last resort: show the sources themselves, still useful."""
    lines = [f"Search results for '{query}':"]
    for index, row in enumerate(rows[:5], 1):
        title = _field(row, "title")
        url = _field(row, "url", "href")
        date = _field(row, "date")[:10]
        head = f"{index}. {title}"
        if date:
            head += f" ({date})"
        lines.append(f"{head}\n   {url}")
    return "\n".join(lines)


def web_search(parameters: dict, player=None, session_memory=None) -> str:
    query = str(parameters.get("query") or "").strip()
    if not query:
        return "What should I search for?"
    mode = str(parameters.get("mode") or "search").strip().lower()
    items = parameters.get("items") or []
    aspect = str(parameters.get("aspect") or "").strip()

    answer = _grounded(_prompt(query, mode, items, aspect))

    if not answer:
        rows = _ddg_rows(query, mode)
        if rows:
            answer = _write_up(query, mode, items, aspect, rows) or _raw_answer(query, rows)

    if not answer:
        # Both backends are down. Opening a tab here used to duplicate the tab
        # when the model also called browser_control; let the user ask for a
        # browser search explicitly instead.
        return (
            "I could not reach any search service right now (Gemini grounding "
            "and DuckDuckGo both failed). Nothing was opened in the browser. "
            f"Try again, or ask me to open a Google search for '{query}'."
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
        "Searches the web for current facts, news, prices, people, products or "
        "comparisons. Returns a written answer with sources. Modes: search, "
        "news, research, price, compare."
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
