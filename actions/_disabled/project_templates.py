"""
Canned project templates so the user can start from a proven shape instead of a
blank page. Each template returns files + a run plan that project_build can
consume directly.
"""

from __future__ import annotations

from pathlib import Path

from actions import _project_common as pc

TEMPLATES = {
    "cli": {
        "name": "cli-tool",
        "language": "python",
        "summary": "A small command-line tool with argparse, config file, and tests.",
        "files": {
            "main.py": '''"""
{name} — a small command-line tool.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="{name}")
    parser.add_argument("name", help="who to greet")
    parser.add_argument("--times", type=int, default=1, help="how many times")
    args = parser.parse_args(argv)
    for _ in range(args.times):
        print(f"Hello, {args.name}!")
    return 0


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
''',
            "tests/test_cli.py": '''"""
Tests for {name}.
"""
from main import run


def test_greet_once(capsys):
    run(["World"])
    captured = capsys.readouterr()
    assert "Hello, World!" in captured.out


def test_greet_twice(capsys):
    run(["World", "--times", "2"])
    captured = capsys.readouterr()
    assert captured.out.count("Hello, World!") == 2
''',
            "requirements.txt": "pytest>=7,<9\n",
        },
        "install": "{py} -m pip install -r requirements.txt",
        "run": "{py} main.py World --times 2",
        "test": "{py} -m pytest -q",
    },
    "api": {
        "name": "rest-api",
        "language": "python",
        "summary": "A tiny FastAPI REST API with in-memory items and health check.",
        "files": {
            "main.py": '''"""
{name} — a tiny FastAPI REST API.
"""
from __future__ import annotations

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="{name}")

items: dict[int, dict] = {}
_next_id = 1


class Item(BaseModel):
    name: str
    done: bool = False


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/items")
def list_items():
    return list(items.values())


@app.post("/items")
def create_item(item: Item):
    global _next_id
    items[_next_id] = {"id": _next_id, **item.model_dump()}
    _next_id += 1
    return items[_next_id]


@app.delete("/items/{item_id}")
def delete_item(item_id: int):
    if item_id not in items:
        return {"error": "not found"}
    del items[item_id]
    return {"ok": True}
''',
            "tests/test_api.py": '''"""
Tests for {name}.
"""
from fastapi.testclient import TestClient
from main import app


def test_health():
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_item_crud():
    client = TestClient(app)
    resp = client.post("/items", json={"name": "buy milk"})
    assert resp.status_code == 200
    item_id = resp.json()["id"]
    resp = client.get("/items")
    assert any(i["id"] == item_id for i in resp.json())
    resp = client.delete(f"/items/{item_id}")
    assert resp.status_code == 200
''',
            "requirements.txt": "fastapi>=0.110,<1\nhttpx>=0.27\ntestclient>=1.4\n",
        },
        "install": "{py} -m pip install -r requirements.txt",
        "run": "{py} -m uvicorn main:app --reload",
        "test": "{py} -m pytest -q",
    },
    "website": {
        "name": "landing-page",
        "language": "html",
        "summary": "A responsive, accessible landing page with a design system.",
        "files": {
            "index.html": '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="description" content="{name} — a professional landing page">
<title>{name}</title>
<link rel="stylesheet" href="assets/css/style.css">
</head>
<body>
<header class="site-header">
<nav class="nav">
<a href="#" class="brand">{name}</a>
<button class="nav-toggle" aria-expanded="false" aria-controls="nav-menu">Menu</button>
<ul class="nav-menu" id="nav-menu">
<li><a href="#about">About</a></li>
<li><a href="#contact">Contact</a></li>
</ul>
</nav>
</header>

<main>
<section id="hero" class="hero">
<h1>{name}</h1>
<p>A landing page built for your project.</p>
<a href="#contact" class="button">Get started</a>
</section>
<section id="about" class="about">
<h2>About</h2>
<p>This is a clean, accessible starting point.</p>
</section>
<section id="contact" class="contact">
<h2>Contact</h2>
<form>
<label for="email">Email</label>
<input type="email" id="email" name="email" required>
<button type="submit">Send</button>
</form>
</section>
</main>

<footer class="site-footer">
<p>&copy; {name}. Built with Stonica.</p>
</footer>

<script src="assets/js/main.js"></script>
</body>
</html>''',
            "assets/css/style.css": '''/* Design system for {name} */
:root {
--bg: #070503;
--surface: #120d07;
--text: #f0e4c2;
--muted: #8d7b52;
--accent: #e5b654;
--accent2: #f5dfa0;
--radius: 8px;
}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html {{ scroll-behavior: smooth; }}
body {{
background: var(--bg);
color: var(--text);
font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
line-height: 1.6;
}}
.site-header {{ position: sticky; top: 0; background: rgba(7,5,3,0.9); z-index: 50; }}
.nav {{ display: flex; justify-content: space-between; align-items: center; padding: 1rem 2rem; max-width: 1000px; margin: 0 auto; }}
.brand {{ font-weight: 700; font-size: 1.25rem; letter-spacing: 2px; text-decoration: none; color: var(--accent); }}
.nav-menu {{ display: flex; gap: 1.5rem; list-style: none; }}
.nav-menu a {{ color: var(--text); text-decoration: none; }}
.nav-toggle {{ display: none; background: none; border: 1px solid var(--border); color: var(--text); padding: 0.5rem 1rem; border-radius: var(--radius); cursor: pointer; }}
.hero {{ padding: 6rem 2rem; text-align: center; max-width: 800px; margin: 0 auto; }}
.hero h1 {{ font-size: 3rem; margin-bottom: 1rem; letter-spacing: 2px; }}
.hero p {{ font-size: 1.25rem; color: var(--text-med); margin-bottom: 2rem; }}
.button {{ display: inline-block; background: var(--accent); color: #000; padding: 0.8rem 1.5rem; text-decoration: none; font-weight: 600; border-radius: var(--radius); }}
.about, .contact {{ padding: 4rem 2rem; max-width: 800px; margin: 0 auto; }}
.about h2, .contact h2 {{ font-size: 1.75rem; margin-bottom: 1rem; }}
form {{ display: flex; flex-direction: column; gap: 1rem; max-width: 400px; }}
label {{ font-size: 0.9rem; color: var(--text-med); }}
input[type="email"] {{ padding: 0.75rem; border: 1px solid var(--border); border-radius: var(--radius); background: var(--panel2); color: var(--text); }}
button[type="submit"] {{ padding: 0.75rem; background: var(--accent); color: #000; border: none; border-radius: var(--radius); font-weight: 600; cursor: pointer; }}
.site-footer {{ padding: 2rem; text-align: center; color: var(--text-muted); font-size: 0.9rem; border-top: 1px solid var(--border); }}
@media (max-width: 640px) {{
.nav-menu {{ position: absolute; top: 100%; left: 0; right: 0; background: var(--panel); flex-direction: column; padding: 1rem; display: none; }}
.nav-toggle {{ display: block; }}
.nav-menu.open {{ display: flex; }}
.hero h1 {{ font-size: 2rem; }}
}}
''',
            "assets/js/main.js": '''// {name} — interactive behaviour
document.addEventListener("DOMContentLoaded", () => {{
const toggle = document.querySelector(".nav-toggle");
const menu = document.querySelector(".nav-menu");
if (toggle && menu) {{
toggle.addEventListener("click", () => {{
const expanded = toggle.getAttribute("aria-expanded") === "true";
toggle.setAttribute("aria-expanded", String(!expanded));
menu.classList.toggle("open", !expanded);
}});
}}
const form = document.querySelector("form");
if (form) {{
form.addEventListener("submit", (e) => {{
e.preventDefault();
const email = form.querySelector('input[type="email"]').value;
if (email) {{
alert("Thanks! We will contact " + email + " shortly.");
form.reset();
}}
}});
}}
}});
''',
        },
        "install": "",
        "run": "{py} -m http.server 8000",
        "test": "",
    },
}


def list_templates() -> str:
    lines = ["Available templates:"]
    for key, t in TEMPLATES.items():
        lines.append(f"- {key}: {t['summary']} ({t['language']})")
    return "\n".join(lines)


def project_template(parameters: dict, player=None, session_memory=None) -> str:
    """Instantiate a template into a new project folder."""
    kind = str(parameters.get("kind") or "").strip().lower()
    name = str(parameters.get("name") or "").strip()
    overwrite = bool(parameters.get("overwrite"))

    if kind == "list":
        return list_templates()

    template = TEMPLATES.get(kind)
    if not template:
        known = ", ".join(TEMPLATES)
        return f"Unknown template '{kind}'. Available: {known}"

    project_name = name or template["name"]
    project = pc.resolve_project(project_name)
    if project.exists() and not overwrite:
        return (
            f"{project} already exists. Pass overwrite=true to replace it, "
            "or choose a different name."
        )

    project.mkdir(parents=True, exist_ok=True)
    py = pc.python_exe()
    written = []
    for relative, content in template["files"].items():
        filled = content.format(name=project_name, py=py)
        ok, message = pc.safe_write(project, relative, filled, overwrite=overwrite)
        if ok:
            written.append(message)

    install = template.get("install", "").format(py=py)
    run = template.get("run", "").format(py=py)
    test = template.get("test", "").format(py=py)

    notes = []
    if install:
        result = pc.run_command(install, project, timeout=240)
        notes.append(f"install: {'ok' if result['ok'] else 'failed'}")
    if run:
        result = pc.run_command(run, project, timeout=30)
        notes.append(f"run: exit {result.get('returncode')}")
    if test:
        result = pc.run_command(test, project, timeout=120)
        notes.append(f"test: {'passed' if result.get('ok') else 'failed'}")

    summary = (
        f"Template '{kind}' instantiated as '{project_name}' in {project} "
        f"({len(written)} files).\n"
        + "\n".join(f"- {w}" for w in written)
    )
    if notes:
        summary += "\n\n" + "; ".join(notes)
    summary += "\n\nRun project_build to extend it, or project_plan to add stages."
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("PROJECT TEMPLATE", summary)
    return summary


TOOL = {
    "name": "project_template",
    "description": (
        "Instantiate a canned project template: cli (Python CLI tool), api "
        "(FastAPI REST API), website (responsive landing page). Pass kind=list "
        "to see options, or kind=<name> with name=<folder> to create one."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "kind": {"type": "STRING", "description": "cli | api | website | list"},
            "name": {"type": "STRING", "description": "Project folder name."},
            "overwrite": {"type": "BOOLEAN", "description": "Replace an existing folder."},
        },
        "required": ["kind"],
    },
    "handler": project_template,
}
