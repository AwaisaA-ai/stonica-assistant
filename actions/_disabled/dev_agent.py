"""
One-shot project builder for small, single-purpose projects.

Plan, write every file, install dependencies, run it once, and report the
evidence. For anything larger use the staged project_* workflow instead.
"""

from __future__ import annotations

import contextlib

from actions import _project_common as pc


def dev_agent(parameters: dict, player=None, session_memory=None) -> str:
    description = str(parameters.get("description") or "").strip()
    language = str(parameters.get("language") or "python").strip()
    name = str(parameters.get("project_name") or "").strip()
    timeout = int(parameters.get("timeout") or 30)
    if not description:
        return "What should the project do?"

    web = pc.looks_like_website(description, language)
    if web:
        language = "html" if language.lower() in ("python", "") else language
        prompt = f"""Build a small, polished {language} website. Return ONLY JSON:
{{"name": "short name", "summary": "one sentence",
  "files": {{"relative/path": "full file content"}},
  "install": "", "run": ""}}

REQUEST: {description}

WEB DESIGN SKILL (follow it exactly):
{pc.web_design_skill()}

Rules:
- 4-7 files: index.html, assets/css/style.css, assets/js/main.js and extra pages only if asked.
- Premium custom design: deliberate palette, font pairing, spacing scale, responsive @media, mobile nav.
- Semantic and accessible HTML (landmarks, alt text, labels, focus states), real copy for the subject.
- Inline SVG icons and CSS art only - never reference images that do not exist.
- No lorem ipsum, no placeholders, no TODOs, no markdown.
"""
    else:
        prompt = f"""Build a small {language} project. Return ONLY JSON:
{{"name": "short name", "summary": "one sentence",
  "files": {{"relative/path": "full file content"}},
  "install": "command or empty", "run": "command"}}

REQUEST: {description}
Rules: 2-5 files, real runnable code, no placeholders, no markdown.
"""
    payload = pc.generate_code_json(prompt, timeout_ms=120_000)
    if not isinstance(payload, dict) or not payload.get("files"):
        return "I could not generate a usable project."

    slug = pc.slugify(name or payload.get("name") or description)
    project = pc.resolve_project(slug)
    project.mkdir(parents=True, exist_ok=True)
    written = []
    for relative, content in payload["files"].items():
        if isinstance(content, str):
            ok, message = pc.safe_write(project, relative, content, overwrite=True)
            if ok:
                written.append(message)

    if not written:
        return "No files could be written."

    notes = []
    if payload.get("install"):
        result = pc.run_command(payload["install"], project, timeout=240)
        notes.append(f"install: {'ok' if result['ok'] else 'failed'}")
    run_output = ""
    if payload.get("run"):
        result = pc.run_command(payload["run"], project, timeout=timeout)
        run_output = (result.get("stdout") or "") + (result.get("stderr") or "")
        notes.append(f"run: exit {result.get('returncode')}")

    summary = (
        f"Built '{slug}' in {project} ({len(written)} files).\n"
        + "\n".join(f"- {w}" for w in written)
        + ("\n\n" + "; ".join(notes) if notes else "")
        + ("\n\nOutput:\n" + run_output.strip()[-1500:] if run_output.strip() else "")
    )
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("DEV AGENT", summary)
    return summary


TOOL = {
    "name": "dev_agent",
    "description": (
        "Fast ONE-SHOT builder for small projects: writes files, installs and "
        "runs once. For a larger project use project_plan then project_build."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "description": {"type": "STRING", "description": "What the project should do."},
            "language": {"type": "STRING", "description": "Programming language."},
            "project_name": {"type": "STRING", "description": "Optional folder name."},
            "timeout": {"type": "INTEGER", "description": "Run timeout."},
        },
        "required": ["description"],
    },
    "handler": dev_agent,
}
