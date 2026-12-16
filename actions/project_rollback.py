"""
Project rollback: git snapshots so a failed build can be undone cleanly.

Before project_build touches files, project_snapshot inits a git repo (if none
exists) and commits the current state. project_rollback restores the last good
commit, giving the user an undo button for the whole build.
"""

from __future__ import annotations

import contextlib
import subprocess
from pathlib import Path

from actions import _project_common as pc


def _git(project: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(project),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _is_git_repo(project: Path) -> bool:
    return (project / ".git").exists()


def project_snapshot(parameters: dict, player=None, session_memory=None) -> str:
    """Commit the current project state so it can be rolled back later."""
    project = pc.resolve_project(str(parameters.get("project") or ""))
    if not project.exists():
        return f"That project does not exist: {project}"

    message = str(parameters.get("message") or "Stonica snapshot before build")

    with contextlib.suppress(Exception):
        if not _is_git_repo(project):
            result = _git(project, "init")
            if result.returncode != 0:
                return f"git init failed: {(result.stderr or result.stdout).strip()}"
        _git(project, "add", "-A")
        result = _git(project, "commit", "-m", message)
        if result.returncode != 0:
            return f"git commit failed: {(result.stderr or result.stdout).strip()}"
        return f"Snapshot committed at {project}."


def project_rollback(parameters: dict, player=None, session_memory=None) -> str:
    """Restore the project to the last committed (snapshot) state."""
    project = pc.resolve_project(str(parameters.get("project") or ""))
    if not project.exists():
        return f"That project does not exist: {project}"
    if not _is_git_repo(project):
        return "No git history — nothing to roll back to."

    result = _git(project, "reset", "--hard", "HEAD")
    if result.returncode != 0:
        return f"Rollback failed: {(result.stderr or result.stdout).strip()}"

    # Remove untracked files created by a partial build.
    clean = _git(project, "clean", "-fd")
    if clean.returncode != 0:
        print(f"[Rollback] git clean warning: {(clean.stderr or clean.stdout).strip()}")

    log = _git(project, "log", "--oneline", "-1")
    return (
        f"Rolled back {project} to {log.stdout.strip() or 'the last commit'}. "
        "Run project_build again."
    )


def project_history(parameters: dict, player=None, session_memory=None) -> str:
    """List recent git snapshots for a project."""
    project = pc.resolve_project(str(parameters.get("project") or ""))
    if not project.exists():
        return f"That project does not exist: {project}"
    if not _is_git_repo(project):
        return "No git history."

    result = _git(project, "log", "--oneline", "-10")
    if result.returncode != 0:
        return f"Could not read history: {(result.stderr or result.stdout).strip()}"
    lines = result.stdout.strip().splitlines() or ["(no commits yet)"]
    return "\n".join(lines)


TOOL = {
    "name": "project_snapshot",
    "description": (
        "Commits the current project state to git so project_rollback can undo "
        "a bad build. Call this before project_build when the project matters."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
            "message": {"type": "STRING", "description": "Commit message."},
        },
        "required": ["project"],
    },
    "handler": project_snapshot,
}


TOOL_ROLLBACK = {
    "name": "project_rollback",
    "description": (
        "Undoes the last build by resetting the project to its last committed "
        "snapshot. Untracked files from a partial build are removed."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
        },
        "required": ["project"],
    },
    "handler": project_rollback,
}


TOOL_HISTORY = {
    "name": "project_history",
    "description": "Lists recent git snapshots for a project so the user can pick one to roll back to.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
        },
        "required": ["project"],
    },
    "handler": project_history,
}
