"""STAGE 4: fix the exact failure from the last test run."""

from __future__ import annotations

import contextlib
import re
from pathlib import Path

from actions import _project_common as pc

_PATH_RE = re.compile(
    r"[\w][\w./\\-]*\.(?:html?|css|jsx?|tsx?|py|json|md|txt|ya?ml|toml|sql|sh|ps1)",
    re.IGNORECASE,
)


def _fix_paths(project: Path, failure_text: str, planned: list[str], limit: int = 8) -> list[str]:
    """Files the error actually mentions first, then the rest of the plan."""
    ordered: list[str] = []

    def add(value: str) -> None:
        rel = str(value or "").replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        rel = rel.lstrip("/")
        if rel and rel not in ordered and (project / rel).is_file():
            ordered.append(rel)

    for match in _PATH_RE.findall(failure_text):
        add(match)
    for rel in planned:
        add(str(rel))
    if not ordered:
        for path in sorted(project.rglob("*")):
            if path.is_file() and not any(part in pc.SKIP_DIRS for part in path.parts):
                add(str(path.relative_to(project)))
    return ordered[:limit]


def project_fix(parameters: dict, player=None, session_memory=None) -> str:
    project = pc.resolve_project(str(parameters.get("project") or ""))
    if not project.exists():
        return f"That project does not exist: {project}"
    failure = pc.last_result(project)
    if not failure:
        return "There is no saved test failure. Run_tests first."

    plan = pc.load_plan(project) or {}
    planned = [f.get("path") for f in plan.get("files", []) if f.get("path")]
    if not planned:
        planned = [
            str(p.relative_to(project))
            for p in project.rglob("*")
            if p.is_file() and not any(part in pc.SKIP_DIRS for part in p.parts)
        ][:20]

    failure_text = "\n".join(
        str(failure.get(key) or "") for key in ("command", "stdout", "stderr")
    )
    paths = _fix_paths(project, failure_text, planned)
    context = pc.read_files(project, paths, max_chars=6000)

    design_block = ""
    design = plan.get("design") or {}
    if isinstance(design, dict) and design:
        import json as _json
        design_block = f"\nDESIGN SYSTEM (keep this): {_json.dumps(design, ensure_ascii=False)}\n"

    contract_block = ""
    if pc.is_website(project):
        contract_paths = [p for p in pc._contract_paths(project, limit=8) if p not in paths]
        contract = pc.read_files(project, contract_paths, max_chars=4000) if contract_paths else ""
        if contract:
            contract_block = (
                "\nOTHER PROJECT FILES (class names / ids / links are a contract; keep them consistent):\n"
                + contract
                + "\n"
            )

    prompt = f"""The project '{project.name}' failed its test run.

COMMAND: {failure.get('command', '')}
EXIT: {failure.get('returncode', '?')}
STDOUT:
{(failure.get('stdout') or '')[-3000:]}

STDERR:
{(failure.get('stderr') or '')[-3000:]}
{design_block}{contract_block}
FILES TO INSPECT/FIX:
{context}

Fix the real cause. Return ONLY JSON mapping each changed file path to its
complete corrected content. Do not return unchanged files, explanations or
markdown. Keep every existing feature working. For websites, keep HTML/CSS/JS
class names, ids and linked asset paths consistent across files.
"""
    payload = pc.generate_code_json(prompt, timeout_ms=120_000)
    if not isinstance(payload, dict) or not payload:
        return "I could not produce a fix from that failure."

    written = []
    for relative, content in payload.items():
        if isinstance(content, str):
            ok, message = pc.safe_write(project, relative, content, overwrite=True)
            if ok:
                written.append(message)
    if not written:
        return "The fix produced no writable files."
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: fixed {len(written)} file(s)")
    return (
        f"Applied a fix to {len(written)} file(s):\n"
        + "\n".join(f"- {name}" for name in written)
        + "\n\nRun_tests again to confirm."
    )


TOOL = {
    "name": "project_fix",
    "description": (
        "STAGE 4 of the project workflow. Reads the last failing run and rewrites "
        "only the files needed to fix it. Follow with run_tests."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
        },
        "required": ["project"],
    },
    "handler": project_fix,
}
