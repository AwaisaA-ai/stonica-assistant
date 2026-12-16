"""STAGE 3: run the project's real test suite and save the result."""

from __future__ import annotations

import contextlib

from actions import _project_common as pc


def run_tests(parameters: dict, player=None, session_memory=None) -> str:
    project = pc.resolve_project(str(parameters.get("project") or ""))
    if not project.exists():
        return f"That project does not exist: {project}"
    suite = str(parameters.get("suite") or "auto")
    timeout = int(parameters.get("timeout") or 180)

    result = pc.run_tests_for(project, suite=suite, timeout=timeout)
    pc.save_result(project, result)

    output = (result.get("stdout") or "").strip()
    error = (result.get("stderr") or "").strip()
    tail = (output + "\n" + error).strip()[-2500:]
    status = "PASSED" if result.get("ok") else "FAILED"
    summary = (
        f"Tests {status} ({result.get('command')}, exit {result.get('returncode')})\n\n"
        f"{tail or '(no output)'}"
    )
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content(f"TESTS — {status}", summary)
    return summary


TOOL = {
    "name": "run_tests",
    "description": (
        "STAGE 3 of the project workflow. Runs the real checks/tests and saves the "
        "result for project_fix. Websites/static HTML: checks structure, broken "
        "links/assets, JS syntax, console-risk selectors, responsiveness hints. "
        "Python: pytest/compileall. JS projects: npm test/build when available."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
            "suite": {"type": "STRING", "description": "auto | pytest | npm | static | compile | api"},
            "timeout": {"type": "INTEGER", "description": "Timeout in seconds."},
        },
        "required": ["project"],
    },
    "handler": run_tests,
}
