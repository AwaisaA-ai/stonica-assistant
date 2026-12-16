"""STAGE 2: implement the approved plan, file by file."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from actions import _project_common as pc


def _select_tasks(plan: dict, selection: str) -> list[dict]:
    tasks = plan.get("tasks", [])
    selection = (selection or "all").strip().lower()
    if selection in ("all", ""):
        return tasks
    wanted: set[int] = set()
    for part in selection.split(","):
        part = part.strip()
        if "-" in part:
            with contextlib.suppress(Exception):
                start, end = part.split("-", 1)
                wanted.update(range(int(start), int(end) + 1))
        elif part.isdigit():
            wanted.add(int(part))
    return [t for t in tasks if int(t.get("id", -1)) in wanted]


# Shared assets are the contract every page depends on, so they go into the
# build context first. index.html leads the pages.
_CONTRACT_PRIORITY = {
    ".css": 0,
    ".js": 1,
    ".jsx": 1,
    ".ts": 1,
    ".tsx": 1,
    ".py": 1,
    ".json": 2,
    ".html": 3,
    ".htm": 3,
}
_CONTRACT_EXTENSIONS = tuple(_CONTRACT_PRIORITY)


def _contract_paths(project: Path, limit: int = 8) -> list[str]:
    if not project.exists():
        return []
    paths = [
        str(path.relative_to(project)).replace("\\", "/")
        for path in project.rglob("*")
        if path.is_file()
        and path.suffix.lower() in _CONTRACT_EXTENSIONS
        and path.name not in ("plan.json", "last_result.json", "package-lock.json")
        and not any(part in pc.SKIP_DIRS for part in path.relative_to(project).parts)
    ]

    def rank(rel: str) -> tuple[int, int, str]:
        suffix = Path(rel).suffix.lower()
        is_page = suffix in (".html", ".htm")
        index_first = 0 if Path(rel).name.lower() in ("index.html", "index.htm") else 1
        return (_CONTRACT_PRIORITY.get(suffix, 9), index_first if is_page else 0, rel.lower())

    return sorted(paths, key=rank)[:limit]


def _write_prompt(project_name: str, plan: dict, task: dict, context: str = "") -> str:
    files = "\n".join(f"- {f.get('path')}: {f.get('purpose', '')}" for f in plan.get("files", []))
    design = plan.get("design") or {}
    pages = plan.get("pages") or []
    web = bool(design) or str(plan.get("language", "")).lower() in pc.WEB_LANGUAGES
    extra = ""
    if context:
        extra += f"""
ALREADY WRITTEN FILES (their names, ids, exports and structure are the contract:
reuse them exactly, never invent a parallel naming scheme):
{context}
"""
    if web:
        design_text = ""
        if isinstance(design, dict) and design:
            design_text = (
                f"\nDESIGN SYSTEM: {json.dumps(design, ensure_ascii=False)}\n"
            )
        pages_text = ""
        if pages:
            pages_text = "\nPAGES AND SECTIONS:\n" + "\n".join(
                f"- {page.get('path')}: {page.get('title', '')} -> "
                + "; ".join(str(s) for s in (page.get("sections") or []))
                for page in pages if isinstance(page, dict)
            )
        extra += f"""{design_text}{pages_text}

WEB DESIGN SKILL (follow it exactly):
{pc.web_design_skill(include_tokens=False)}

WEBSITE QUALITY BAR (this must look like a paid professional build):
- Semantic HTML5 landmarks (header/nav/main/section/footer), exactly one <h1> per page.
- Every page links the shared stylesheet(s) and script(s) from the plan - no page left unstyled.
- Responsive mobile-first CSS with real breakpoints; a working mobile menu (accessible button + aria-expanded).
- Accessible: alt text, labelled controls, visible :focus-visible styles, good contrast, skip link, prefers-reduced-motion.
- Real, specific copy for the user's subject - never lorem ipsum, TODO, "placeholder" or fake filler.
- Assets: inline SVG icons and CSS gradients/patterns only; never reference an image file that does not exist.
- Use CSS custom properties for the palette, a spacing scale and the font pairing from the plan.
- Tasteful motion: hover transitions, scroll reveals via IntersectionObserver, all disabled under prefers-reduced-motion.
- Working JavaScript (nav toggle, form validation, small interactions) with no console errors.
- Every file must be complete and the site must work by opening index.html directly.
"""
    return f"""Write the complete code for one task of the project '{project_name}'.

PROJECT SUMMARY: {plan.get('summary', '')}
LANGUAGE: {plan.get('language', 'python')}
DEPENDENCIES: {', '.join(plan.get('dependencies', [])) or 'standard library only'}

ALL FILES:
{files}
{extra}
TASK {task.get('id')}: {task.get('title')}
{task.get('details', '')}
FILES FOR THIS TASK: {', '.join(task.get('files', []))}

Return ONLY JSON mapping each file path to its full content:
{{"path/to/file.py": "full file content", ...}}

Rules: real, runnable code; no placeholders, no TODOs, no ellipses; include
imports; if a file needs another file from the plan, import it by its path.
"""


def project_build(parameters: dict, player=None, session_memory=None) -> str:
    project = pc.resolve_project(str(parameters.get("project") or ""))
    plan = pc.load_plan(project)
    if plan is None:
        return f"No plan found at {project}. Run project_plan first."

    overwrite = bool(parameters.get("overwrite"))
    selection = str(parameters.get("tasks") or "all")
    tasks = _select_tasks(plan, selection)
    if not tasks:
        available = ", ".join(str(t.get("id")) for t in plan.get("tasks", [])) or "none"
        return f"No tasks matched '{selection}'. Available tasks: {available}."
    written: list[str] = []
    kept: list[str] = []
    errors: list[str] = []

    # Later tasks must see what earlier tasks already wrote, otherwise every
    # file invents its own class names and the website falls apart.
    def contract_context() -> str:
        paths = _contract_paths(project, limit=5)
        return pc.read_files(project, paths, max_chars=3000) if paths else ""

    def build_task(task: dict, context: str) -> tuple[list[str], list[str], list[str]]:
        task_written: list[str] = []
        task_kept: list[str] = []
        task_errors: list[str] = []
        prompt = _write_prompt(plan.get("name", project.name), plan, task, context)
        for attempt in range(2):
            payload = pc.generate_code_json(prompt, timeout_ms=120_000)
            if not isinstance(payload, dict):
                task_errors.append(f"task {task.get('id')}: no code returned")
                continue
            for relative, content in payload.items():
                if not isinstance(content, str):
                    continue
                ok, message = pc.safe_write(project, relative, content, overwrite=overwrite)
                if ok:
                    task_written.append(message)
                elif message.startswith("kept existing"):
                    task_kept.append(message.removeprefix("kept existing").strip())
                else:
                    task_errors.append(message)
            missing = [
                str(rel)
                for rel in task.get("files") or []
                if not (project / str(rel).replace("\\", "/").lstrip("/")).is_file()
            ]
            if not missing:
                break
            if attempt == 0:
                task_errors.append(
                    f"task {task.get('id')}: retrying missing {', '.join(missing)}"
                )
                prompt = (
                    _write_prompt(plan.get("name", project.name), plan, task, context)
                    + "\nRETRY: the previous attempt did not write these required files: "
                    + ", ".join(missing)
                    + ". Return ONLY JSON for those files, complete and runnable."
                )
        return task_written, task_kept, task_errors

    context = contract_context()
    for task in tasks:
        task_written, task_kept, task_errors = build_task(task, context)
        written.extend(task_written)
        kept.extend(task_kept)
        errors.extend(task_errors)
        context = contract_context()

    if parameters.get("install_deps"):
        stack = pc.detect_stack(project)
        if stack.get("install"):
            result = pc.run_command(stack["install"], project, timeout=240)
            errors.append(
                f"install {'ok' if result['ok'] else 'failed'}: {result['stderr'][-300:]}"
            )

    planned = [str(f.get("path")) for f in plan.get("files", []) if f.get("path")]
    present = [rel for rel in planned if (project / rel).is_file()]

    if not written:
        # A repeat build (after a reconnect, or the user asking again) must not
        # look like a failure: the files are already on disk and the next step
        # is testing, not another approval round.
        if present:
            summary = (
                f"Already built: {len(present)} planned file(s) exist in {project}. "
                "Nothing new was written."
            )
            if kept:
                summary += "\nExisting files kept: " + ", ".join(kept[:10])
            summary += "\n\nRun_tests next."
            if player is not None:
                with contextlib.suppress(Exception):
                    player.write_log(f"SYS: already built ({len(present)} files)")
            return summary
        return "I could not write any files. " + "; ".join(errors[:4])

    summary = (
        f"Built {len(written)} file(s) in {project}:\n"
        + "\n".join(f"- {name}" for name in written[:20])
    )
    if kept:
        summary += f"\n\nKept {len(kept)} existing file(s): " + ", ".join(kept[:10])
    if errors:
        summary += "\n\nNotes:\n" + "\n".join(errors[:6])
    if pc.is_website(project):
        # A build without this line leaves the model guessing what to do next,
        # which is how it ends up asking for approval a second time.
        checks = pc.website_checks(project)
        summary += "\n\nWebsite checks: " + ("PASSED" if checks["ok"] else "FAILED")
        if checks["errors"]:
            summary += "\nErrors:\n" + "\n".join(f"- {e}" for e in checks["errors"][:8])
        if checks["warnings"]:
            summary += "\nWarnings:\n" + "\n".join(f"- {w}" for w in checks["warnings"][:6])
        # Save so project_fix can repair build-time website errors even if the
        # user hasn't run run_tests yet.
        if not checks["ok"]:
            pc.save_result(project, {
                "ok": False,
                "returncode": 1,
                "command": "website checks (build)",
                "stdout": pc.format_website_checks(checks),
                "stderr": "",
            })
    summary += "\n\nRun_tests next."
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: built {len(written)} file(s)")
    return summary


TOOL = {
    "name": "project_build",
    "description": (
        "STAGE 2 of the project workflow. Implements the approved plan's tasks "
        "and writes real files (websites get a full design system, responsive "
        "CSS, accessible markup and working JS). Call run_tests afterwards."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "project": {"type": "STRING", "description": "Project name or full path."},
            "tasks": {"type": "STRING", "description": "all, 1,3 or 2-4."},
            "overwrite": {"type": "BOOLEAN", "description": "Rewrite existing files."},
            "install_deps": {"type": "BOOLEAN", "description": "Install dependencies."},
        },
        "required": ["project"],
    },
    "handler": project_build,
}
