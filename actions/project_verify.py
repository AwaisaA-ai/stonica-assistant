"""STAGE 5: evidence that the project is actually complete."""

from __future__ import annotations

import contextlib

from actions import _project_common as pc


def project_verify(parameters: dict, player=None, session_memory=None) -> str:
    project = pc.resolve_project(str(parameters.get("project") or ""))
    if not project.exists():
        return f"That project does not exist: {project}"
    timeout = int(parameters.get("timeout") or 180)
    plan = pc.load_plan(project) or {}

    missing = []
    empty = []
    present = 0
    for item in plan.get("files", []):
        relative = item.get("path")
        if not relative:
            continue
        target = project / relative
        if not target.exists():
            missing.append(relative)
        elif target.is_file():
            present += 1
            if not target.read_text(encoding="utf-8", errors="replace").strip():
                empty.append(relative)

    result = pc.run_tests_for(project, suite="auto", timeout=timeout)
    pc.save_result(project, result)

    evidence = [
        f"Project: {project}",
        f"Planned files: {len(plan.get('files', []))} (present: {present})",
        f"Missing files: {', '.join(missing) if missing else 'none'}",
        f"Empty files: {', '.join(empty) if empty else 'none'}",
        f"Test command: {result.get('command')}",
        f"Exit code: {result.get('returncode')}",
        f"Tests: {'PASSED' if result.get('ok') else 'FAILED'}",
    ]
    tail = ((result.get("stdout") or "") + "\n" + (result.get("stderr") or "")).strip()[-1500:]
    if tail:
        evidence.append("Output tail:\n" + tail)

    complete = result.get("ok") and not missing and not empty
    evidence.insert(0, "VERIFIED - the project is complete." if complete else "NOT VERIFIED yet.")
    if pc.is_website(project):
        evidence.append(
            "Website project: run website_preview to see the pages and catch layout problems."
        )
    text = "\n".join(evidence)
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("PROJECT VERIFY", text)
    return text


TOOL = {
    "name": "project_verify",
    "description": (
        "STAGE 5 — final evidence check. Confirms every planned file exists and "
        "runs the tests fresh. Only say the project is done if this passes."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
            "timeout": {"type": "INTEGER", "description": "Timeout in seconds."},
        },
        "required": ["project"],
    },
    "handler": project_verify,
}
