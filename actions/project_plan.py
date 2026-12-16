"""STAGE 1: turn an idea into a reviewed plan."""

from __future__ import annotations

import contextlib
from pathlib import Path

from actions import _project_common as pc


def _prompt(description: str, language: str, answers: str) -> str:
    return f"""Design a small, runnable software project.

IDEA:
{description}

LANGUAGE: {language}
USER ANSWERS:
{answers or '(none)'}

Return ONLY JSON with this exact shape:
{{
  "name": "short project name",
  "summary": "two sentences",
  "language": "{language}",
  "stack": ["library", "library"],
  "files": [{{"path": "main.py", "purpose": "what it does"}}],
  "tasks": [{{"id": 1, "title": "short", "details": "what to build", "files": ["main.py"]}}],
  "dependencies": ["package==version"],
  "run": {{"install": "command", "start": "command", "test": "command"}}
}}

Rules: 3-8 files, 2-5 tasks, every file appears in a task, commands must work
on the user's platform.
"""


def _website_prompt(description: str, answers: str) -> str:
    skill = pc.web_design_skill()
    return f"""You are the art director and lead engineer for a new website.

BRIEF:
{description}

USER ANSWERS:
{answers or '(none)'}

WEB DESIGN SKILL - follow it exactly:
{skill}

Return ONLY JSON with this exact shape:
{{
  "name": "short site name",
  "summary": "two sentences: what the site is and who it is for",
  "language": "html",
  "site_type": "landing | portfolio | business | restaurant | saas | blog | product | event",
  "design": {{
    "style": "one line art direction",
    "palette": {{"bg": "#hex", "surface": "#hex", "text": "#hex", "muted": "#hex", "accent": "#hex", "accent2": "#hex"}},
    "typography": {{"heading": "font family", "body": "font family"}},
    "layout": "grid, max width, spacing rhythm",
    "motion": "what moves and when"
  }},
  "pages": [{{"path": "index.html", "title": "page title", "sections": ["hero: exact headline idea + CTA", "features: 3 items", "..."]}}],
  "files": [{{"path": "index.html", "purpose": "what it does"}}, {{"path": "assets/css/style.css", "purpose": "shared design system"}}, {{"path": "assets/js/main.js", "purpose": "nav, reveals, form"}}],
  "tasks": [{{"id": 1, "title": "short", "details": "what to build", "files": ["assets/css/style.css"]}}],
  "dependencies": [],
  "run": {{"install": "", "start": "python -m http.server 8000", "test": ""}}
}}

Rules:
- Either 3+ real pages, or one page with 6+ substantial sections. No filler pages.
- Outline every section with concrete content (headlines, features, testimonials, pricing, FAQ, contact details). Use the user's subject; do not invent unrelated brands.
- The design must feel custom and premium: a deliberate palette with real hex values, a font pairing, generous spacing, clear hierarchy and one signature visual detail.
- Files: separate HTML pages, one shared stylesheet (optional per-page CSS), one shared JS file. Icons must be inline SVG; no external image files unless the user provided some.
- Plain HTML/CSS/JS: no framework and no build step.
- Mobile-first responsive, accessible (landmarks, labels, alt text, focus states, contrast) and SEO meta on every page.
- Tasks: 3-6 tasks - shared CSS/JS first, then each page.
"""


def _web_request(description: str, language: str) -> bool:
    return pc.looks_like_website(description, language)


def _summary(plan: dict, project: Path) -> str:
    files = "\n".join(f"- {f.get('path')} - {f.get('purpose', '')}" for f in plan.get("files", []))
    tasks = "\n".join(f"{t.get('id')}. {t.get('title')} - {t.get('details', '')}" for t in plan.get("tasks", []))
    lines = [f"Plan ready for '{plan['name']}' in {project}", "", plan.get("summary", ""), ""]
    design = plan.get("design") or {}
    if isinstance(design, dict) and design:
        lines.append("DESIGN")
        if design.get("style"):
            lines.append(f"- style: {design['style']}")
        palette = design.get("palette") or {}
        if isinstance(palette, dict) and palette:
            lines.append("- palette: " + ", ".join(f"{k} {v}" for k, v in palette.items()))
        typography = design.get("typography") or {}
        if isinstance(typography, dict) and typography:
            lines.append("- type: " + ", ".join(f"{k} {v}" for k, v in typography.items()))
        lines.append("")
    pages = plan.get("pages") or []
    if pages:
        lines.append("PAGES")
        for page in pages:
            if isinstance(page, dict):
                sections = page.get("sections") or []
                lines.append(f"- {page.get('path')}: {page.get('title', '')} ({len(sections)} sections)")
                for section in sections[:8]:
                    lines.append(f"    - {section}")
        lines.append("")
    lines.extend([f"FILES\n{files}", "", f"TASKS\n{tasks}", "", "Approve it and I will build the project."])
    return "\n".join(lines)


def project_plan(parameters: dict, player=None, session_memory=None) -> str:
    description = str(parameters.get("description") or "").strip()
    language = str(parameters.get("language") or "python").strip().lower()
    answers = str(parameters.get("answers") or "").strip()
    name = str(parameters.get("project_name") or "").strip()
    overwrite = bool(parameters.get("overwrite"))

    if not description:
        return "Describe the project in a sentence or two."

    web = _web_request(description, language)
    if web and language in ("python", "", "default"):
        language = "html"

    if web:
        prompt = _website_prompt(description, answers)
    else:
        prompt = _prompt(description, language, answers)

    plan = pc.generate_code_json(prompt)
    if not isinstance(plan, dict) or not plan.get("files"):
        return "The planner did not return a usable plan. Try a more specific description."

    plan = pc.normalize_plan(plan)
    if not plan.get("tasks"):
        return "The planner returned files but no build tasks. Try a more specific description."

    plan["language"] = language
    plan["description"] = description
    slug = pc.slugify(name or plan.get("name") or description)
    project = pc.resolve_project(slug)
    if (project / "plan.json").exists() and not overwrite:
        return (
            f"A plan already exists at {project}. Say 'overwrite' if you want me "
            "to replace it, or give a different project name."
        )

    project.mkdir(parents=True, exist_ok=True)
    plan["name"] = name or plan.get("name") or slug
    pc.save_plan(project, plan)

    summary = _summary(plan, project)
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("PROJECT PLAN", summary)
    return summary


TOOL = {
    "name": "project_plan",
    "description": (
        "STAGE 1 of the project workflow. Turns an idea into PLAN.md + plan.json "
        "under ~/Desktop/StonicaProjects. Use it for software projects and for "
        "websites (it plans pages, sections, design system and content). Show "
        "the plan to the user and wait for approval before project_build."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "description": {"type": "STRING", "description": "What the project should do."},
            "language": {"type": "STRING", "description": "python, javascript, html, etc."},
            "answers": {"type": "STRING", "description": "User answers, one per line."},
            "project_name": {"type": "STRING", "description": "Optional folder name."},
            "overwrite": {"type": "BOOLEAN", "description": "Replace an existing plan."},
        },
        "required": ["description"],
    },
    "handler": project_plan,
}
