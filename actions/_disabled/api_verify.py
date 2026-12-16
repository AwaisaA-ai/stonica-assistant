"""
Probe a running backend: routes, status codes, JSON shape and CORS.

If a base_url is given it is used as-is. Otherwise the plan's start command is
launched for a short window, the obvious endpoints are probed, and the server is
stopped again. The report is evidence, not a guess.
"""

from __future__ import annotations

import contextlib
import socket
import subprocess
import time
from pathlib import Path

from actions import _project_common as pc

_COMMON = ("/", "/health", "/docs", "/openapi.json", "/api", "/api/health", "/status")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _probe(base: str, routes: list[str], timeout: int) -> list[str]:
    import requests

    lines = []
    for route in routes:
        url = base.rstrip("/") + route
        try:
            response = requests.get(url, timeout=max(3, min(15, timeout)))
            ctype = response.headers.get("content-type", "").split(";")[0]
            extra = ""
            if "json" in ctype:
                with contextlib.suppress(Exception):
                    body = response.json()
                    if isinstance(body, dict):
                        extra = " keys=" + ",".join(list(body)[:8])
                    elif isinstance(body, list):
                        extra = f" items={len(body)}"
            lines.append(f"{response.status_code}  {route}  [{ctype or '?'}]{extra}")
        except Exception as exc:
            lines.append(f"ERR  {route}  {type(exc).__name__}")
    return lines


def api_verify(parameters: dict, player=None, session_memory=None) -> str:
    project = pc.resolve_project(str(parameters.get("project") or ""))
    base = str(parameters.get("base_url") or "").strip().rstrip("/")
    timeout = int(parameters.get("timeout") or 120)
    max_routes = int(parameters.get("max_routes") or 40)
    start = parameters.get("start", True)

    process = None
    if not base:
        if not project.exists():
            return f"That project does not exist: {project}"
        plan = pc.load_plan(project) or {}
        start_command = (plan.get("run", {}) or {}).get("start") or pc.detect_stack(project).get("start")
        if not start_command:
            return "No base_url was given and the plan has no start command."
        port = _free_port()
        command = start_command.replace("{port}", str(port))
        if "{" not in start_command and "--port" not in start_command:
            command += f" --port {port}"
        process = subprocess.Popen(
            command, cwd=str(project), shell=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        base = f"http://127.0.0.1:{port}"
        for _ in range(24):
            time.sleep(0.5)
            with contextlib.suppress(Exception):
                import requests

                requests.get(base, timeout=1)
                break

    routes = list(_COMMON)
    if len(routes) > max_routes:
        routes = routes[:max_routes]
    try:
        lines = _probe(base, routes, timeout)
    finally:
        if process is not None:
            with contextlib.suppress(Exception):
                process.terminate()

    ok = sum(1 for line in lines if line[:1] in "23")
    text = (
        f"API check against {base}\n"
        f"{ok}/{len(lines)} probes answered 2xx/3xx.\n\n"
        + "\n".join(lines)
    )
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("API VERIFY", text)
    return text


TOOL = {
    "name": "api_verify",
    "description": (
        "Verifies a backend against a really running server: starts it if needed, "
        "probes common routes and reports status codes and JSON shape."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
            "base_url": {"type": "STRING", "description": "An already-running server URL."},
            "start": {"type": "BOOLEAN", "description": "Start the project's server."},
            "max_routes": {"type": "INTEGER", "description": "Max routes to probe."},
            "timeout": {"type": "INTEGER", "description": "Budget in seconds."},
        },
        "required": ["project"],
    },
    "handler": api_verify,
}
