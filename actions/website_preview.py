"""
Serve a generated website locally and screenshot it in a real browser.

The screenshots (desktop + mobile) and any console errors or horizontal
overflow are the evidence that a website actually looks right, not just that
its HTML parses. Uses the system Chrome/Edge through Playwright, so no
browser download is needed.
"""

from __future__ import annotations

import contextlib
import os
import socket
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from actions import _project_common as pc

_CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        pass


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _launch(chromium):
    attempts = [{"channel": "chrome"}, {"channel": "msedge"}]
    attempts += [
        {"executable_path": path} for path in _CHROME_CANDIDATES if Path(path).exists()
    ]
    last_error = None
    for kwargs in attempts:
        try:
            return chromium.launch(headless=True, **kwargs)
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise RuntimeError(f"could not start a browser: {last_error}")


def _pages(project: Path, requested) -> list[str]:
    if isinstance(requested, str) and requested.strip():
        requested = [part.strip() for part in requested.split(",") if part.strip()]
    if isinstance(requested, list) and requested:
        return [str(item).replace("\\", "/").lstrip("/") for item in requested]
    found = []
    for path in pc.web_files(project, "*.html"):
        found.append(path.relative_to(project).as_posix())
    # index first, then the rest alphabetically
    found.sort(key=lambda name: (not name.lower().endswith("index.html"), name))
    return found


def website_preview(parameters: dict, player=None, session_memory=None) -> str:
    project = pc.resolve_project(str(parameters.get("project") or ""))
    if not project.exists():
        return f"That project does not exist: {project}"
    pages = _pages(project, parameters.get("pages"))
    if not pages:
        return f"No HTML pages in {project} yet."

    width = int(parameters.get("width") or 1440)
    height = int(parameters.get("height") or 900)
    mobile = bool(parameters.get("mobile", True))
    open_first = bool(parameters.get("open", False))
    out_dir = project / "preview"
    out_dir.mkdir(parents=True, exist_ok=True)

    port = _free_port()
    handler = lambda *args, **kwargs: _QuietHandler(  # noqa: E731
        *args, directory=str(project), **kwargs
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    shots: list[Path] = []
    problems: list[str] = []
    viewports = [(width, height, "desktop")]
    if mobile:
        viewports.append((390, 844, "mobile"))

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = _launch(playwright.chromium)
            for page_name in pages:
                for vp_width, vp_height, label in viewports:
                    page = browser.new_page(viewport={"width": vp_width, "height": vp_height})
                    console: list[str] = []
                    page.on(
                        "console",
                        lambda msg: (
                            console.append(msg.text)
                            if msg.type == "error" and "Failed to load resource" not in msg.text
                            else None
                        ),
                    )
                    page.on("pageerror", lambda exc: console.append(str(exc)))
                    failed: list[str] = []
                    page.on("requestfailed", lambda req: failed.append(req.url))
                    bad_responses: list[str] = []
                    page.on(
                        "response",
                        lambda resp: (
                            bad_responses.append(f"{resp.status} {resp.url}")
                            if resp.status >= 400 and "favicon.ico" not in resp.url
                            else None
                        ),
                    )
                    url = f"http://127.0.0.1:{port}/{page_name}"
                    try:
                        page.goto(url, wait_until="load", timeout=30_000)
                        page.wait_for_timeout(500)
                        overflow = int(
                            page.evaluate(
                                "() => document.documentElement.scrollWidth - window.innerWidth"
                            )
                            or 0
                        )
                        shot = out_dir / f"{Path(page_name).stem}-{label}.png"
                        page.screenshot(path=str(shot), full_page=True)
                        shots.append(shot)
                        if overflow > 2:
                            problems.append(
                                f"{page_name} ({label}): horizontal overflow {overflow}px"
                            )
                        for entry in console[:5]:
                            problems.append(f"{page_name} ({label}): console error: {entry[:160]}")
                        for entry in bad_responses[:5]:
                            problems.append(f"{page_name} ({label}): HTTP error: {entry[:160]}")
                        for entry in failed[:5]:
                            problems.append(f"{page_name} ({label}): failed request: {entry[:160]}")
                    except Exception as exc:  # noqa: BLE001
                        problems.append(f"{page_name} ({label}): {exc}")
                    finally:
                        with contextlib.suppress(Exception):
                            page.close()
            with contextlib.suppress(Exception):
                browser.close()
    except Exception as exc:  # noqa: BLE001
        return f"Could not run the visual preview: {exc}"
    finally:
        server.shutdown()
        server.server_close()

    lines = [
        f"Previewed {len(pages)} page(s) in {project}",
        "Screenshots saved to preview/:",
    ]
    lines += [f"- {shot.relative_to(project)}" for shot in shots]
    if problems:
        lines += ["", "Problems found:"] + [f"- {item}" for item in problems[:20]]
    else:
        lines.append("")
        lines.append("No layout or console problems found.")

    if open_first and shots:
        with contextlib.suppress(Exception):
            os.startfile(str(shots[0]))  # type: ignore[attr-defined]

    text = "\n".join(lines)
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: previewed {len(pages)} page(s)")
    return text


TOOL = {
    "name": "website_preview",
    "description": (
        "Serves a generated website locally and opens it in a real browser "
        "(headless Chrome/Edge) to screenshot every page at desktop and mobile "
        "widths. Reports horizontal overflow, console errors and failed "
        "requests, and saves the screenshots under preview/. Use after "
        "project_build to actually look at the website."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
            "pages": {"type": "STRING", "description": "Comma-separated page paths (default: all)."},
            "width": {"type": "INTEGER", "description": "Desktop viewport width (default 1440)."},
            "height": {"type": "INTEGER", "description": "Desktop viewport height (default 900)."},
            "mobile": {"type": "BOOLEAN", "description": "Also capture a 390x844 mobile view."},
            "open": {"type": "BOOLEAN", "description": "Open the first screenshot after capture."},
        },
        "required": ["project"],
    },
    "handler": website_preview,
}
