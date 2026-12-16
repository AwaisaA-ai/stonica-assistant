"""
Shared plumbing for the staged project workflow.

A project is a folder under ~/Desktop/StonicaProjects containing plan.json (the
machine-readable plan), PLAN.md (the human copy) and last_result.json (the most
recent test run). Every project tool reads and writes those three files, so the
stages never disagree about what was planned or what failed.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from core import gemini

ROOT = Path.home() / "Desktop" / "StonicaProjects"
_LEGACY_ROOT = Path.home() / "Desktop" / "JarvisProjects"
if not ROOT.exists() and _LEGACY_ROOT.exists():
    # Installs from before the rename keep their projects under the old folder.
    ROOT = _LEGACY_ROOT
SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "env",
    "dist", "build", ".next", ".pytest_cache", ".mypy_cache", "preview",
}

WEB_LANGUAGES = {
    "html", "htm", "css", "javascript", "js", "typescript", "ts",
    "web", "website", "react", "vue", "svelte", "next", "nextjs",
}
_WEB_HINTS = (
    "website", "web site", "webpage", "web page", "landing page",
    "portfolio site", "html", "css", "frontend", "front-end", "web app",
    "webapp", "homepage", "one-page", "one page",
)


def looks_like_website(description: str, language: str = "") -> bool:
    """True when the request is about a website rather than a script/app."""
    if (language or "").strip().lower() in WEB_LANGUAGES:
        return True
    text = f"{description or ''} {language or ''}".lower()
    return any(hint in text for hint in _WEB_HINTS)


def web_files(project: Path, pattern: str) -> list[Path]:
    out = []
    for path in project.rglob(pattern):
        parts = path.relative_to(project).parts
        if any(part in SKIP_DIRS for part in parts):
            continue
        out.append(path)
    return sorted(out)


def is_website(project: Path) -> bool:
    plan = load_plan(project) or {}
    language = str(plan.get("language") or "").lower()
    if language in WEB_LANGUAGES:
        return True
    if (project / "index.html").exists():
        return True
    return bool(web_files(project, "*.html"))


def package_scripts(project: Path) -> dict:
    data = read_json(project / "package.json", {}) or {}
    scripts = data.get("scripts") if isinstance(data, dict) else {}
    return scripts if isinstance(scripts, dict) else {}


def web_design_skill(include_tokens: bool = True, max_chars: int = 9000) -> str:
    """The web_design skill text, for embedding in a planning/building prompt."""
    folder = Path(__file__).resolve().parent.parent / "skills" / "web_design"
    parts = []
    skill = folder / "SKILL.md"
    if skill.exists():
        parts.append(skill.read_text(encoding="utf-8", errors="replace").strip())
    tokens = folder / "tokens.json"
    if include_tokens and tokens.exists():
        parts.append(
            "DESIGN TOKENS (pick ONE direction and keep it):\n"
            + tokens.read_text(encoding="utf-8", errors="replace").strip()
        )
    return "\n\n".join(parts)[:max_chars]


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return slug or "project"


def resolve_project(value: str) -> Path:
    raw = (value or "").strip().strip('"')
    path = Path(os.path.expandvars(os.path.expanduser(raw)))
    if path.is_absolute():
        return path
    return ROOT / raw


def ensure_project(name: str) -> Path:
    path = resolve_project(name)
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_plan(project: Path) -> dict | None:
    return read_json(project / "plan.json")


def save_plan(project: Path, plan: dict) -> None:
    write_json(project / "plan.json", plan)
    lines = [
        f"# {plan.get('name', project.name)}",
        "",
        plan.get("summary", ""),
        "",
        f"**Language:** {plan.get('language', 'python')}",
        "",
        "## Files",
    ]
    for item in plan.get("files", []):
        lines.append(f"- `{item.get('path')}` - {item.get('purpose', '')}")
    design = plan.get("design") or {}
    if isinstance(design, dict) and design:
        lines.extend(["", "## Design"])
        if design.get("style"):
            lines.append(f"- Style: {design['style']}")
        palette = design.get("palette") or {}
        if isinstance(palette, dict) and palette:
            lines.append(
                "- Palette: " + ", ".join(f"{k} {v}" for k, v in palette.items())
            )
        typography = design.get("typography") or {}
        if isinstance(typography, dict) and typography:
            lines.append(
                "- Type: " + ", ".join(f"{k} {v}" for k, v in typography.items())
            )
        for key in ("layout", "motion"):
            if design.get(key):
                lines.append(f"- {key.title()}: {design[key]}")
    pages = plan.get("pages") or []
    if pages:
        lines.extend(["", "## Pages"])
        for page in pages:
            if isinstance(page, dict):
                lines.append(f"- `{page.get('path')}` - {page.get('title', '')}")
                for section in page.get("sections") or []:
                    lines.append(f"  - {section}")
            else:
                lines.append(f"- {page}")
    lines.extend(["", "## Tasks"])
    for task in plan.get("tasks", []):
        lines.append(f"{task.get('id')}. **{task.get('title')}** — {task.get('details', '')}")
    lines.extend(["", "## Run"])
    run = plan.get("run", {})
    for key in ("install", "start", "test"):
        if run.get(key):
            lines.append(f"- {key}: `{run[key]}`")
    (project / "PLAN.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def normalize_plan(plan: dict) -> dict:
    """Make a planner reply internally consistent before saving it.

    The whole pipeline trusts plan.json, so fix the usual planner slips here:
    duplicate paths, task files nobody listed, files no task ever writes and
    task ids like 0, 2, 7. Every planned file ends up owned by exactly one task.
    """
    if not isinstance(plan, dict):
        return plan

    def clean(rel) -> str:
        text = str(rel or "").replace("\\", "/").lstrip("/")
        if re.match(r"^[A-Za-z]:", text) or ".." in Path(text).parts:
            return ""
        return text

    files: list[dict] = []
    seen: set[str] = set()

    def add_file(rel: str, purpose: str = "") -> str:
        rel = clean(rel)
        if not rel or rel.lower() in seen:
            return ""
        seen.add(rel.lower())
        files.append({"path": rel, "purpose": purpose})
        return rel

    for item in plan.get("files") or []:
        if isinstance(item, str):
            add_file(item)
        elif isinstance(item, dict):
            add_file(item.get("path"), str(item.get("purpose") or ""))
    for page in plan.get("pages") or []:
        if isinstance(page, dict):
            add_file(page.get("path"), "page")

    canonical = {item["path"].lower(): item["path"] for item in files}
    tasks: list[dict] = []
    covered: set[str] = set()
    for task in plan.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        task_files: list[str] = []
        for rel in task.get("files") or []:
            text = clean(rel)
            match = canonical.get(text.lower())
            if not match:
                match = add_file(text, "required by a task")
                canonical[text.lower()] = match
            if match and match not in task_files:
                task_files.append(match)
                covered.add(match.lower())
        tasks.append({**task, "id": len(tasks) + 1, "files": task_files})
    missing = [item["path"] for item in files if item["path"].lower() not in covered]
    if missing:
        tasks.append(
            {
                "id": len(tasks) + 1,
                "title": "Wiring and final polish",
                "details": "Create the remaining planned files and wire them into the project.",
                "files": missing,
            }
        )
    plan["files"] = files
    plan["tasks"] = tasks
    return plan


def last_result(project: Path) -> dict:
    return read_json(project / "last_result.json", {}) or {}


def save_result(project: Path, data: dict) -> None:
    data.setdefault("at", datetime.now().isoformat(timespec="seconds"))
    write_json(project / "last_result.json", data)


def tree_text(project: Path, limit: int = 80) -> str:
    lines = []
    for path in sorted(project.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file():
            rel = path.relative_to(project)
            lines.append(f"{rel} ({path.stat().st_size} B)")
            if len(lines) >= limit:
                lines.append("…")
                break
    return "\n".join(lines) or "(empty)"


def read_files(project: Path, paths: list[str], max_chars: int = 5000) -> str:
    chunks = []
    for rel in paths:
        path = project / rel
        if not path.exists() or not path.is_file():
            continue
        with contextlib.suppress(Exception):
            text = path.read_text(encoding="utf-8", errors="replace")
            if len(text) > max_chars:
                text = text[:max_chars] + "\n... [truncated - rest of file omitted]"
            chunks.append(f"--- {rel} ---\n{text}")
    return "\n\n".join(chunks)


def extract_json(raw: str, default=None):
    if not raw:
        return default
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    if "{" in text and "}" in text:
        text = text[text.find("{"): text.rfind("}") + 1]
    try:
        return json.loads(text)
    except Exception:
        return default


def generate_json(
    prompt: str,
    tier: str = gemini.SMART,
    timeout_ms: int = 90_000,
    default=None,
    attempts: int = 2,
):
    """Ask for JSON and retry once when the reply was not parseable.

    A truncated or chatty reply used to silently kill a pipeline stage; showing
    the model its own broken reply and asking for only the JSON recovers most of
    those turns without any user involvement.
    """
    last_raw = ""
    for attempt in range(max(1, attempts)):
        ask = prompt
        if attempt and last_raw:
            ask = (
                f"{prompt}\n\nYour previous reply was not valid JSON:\n"
                f"{last_raw[:1500]}\n"
                "Return ONLY the corrected JSON object - no prose, no markdown fences."
            )
        raw = gemini.text(ask, tier=tier, timeout_ms=timeout_ms, default="")
        if not raw:
            continue
        parsed = extract_json(raw, None)
        if parsed is not None:
            return parsed
        last_raw = raw
    return default


def generate_code_json(
    prompt: str,
    timeout_ms: int = 120_000,
    attempts: int = 2,
):
    """JSON for a coding stage: Groq first, Gemini as the safety net.

    Coding turns are long and deterministic, so they go to Groq when a key is
    configured. Any failure (no key, quota, bad JSON) falls straight through to
    the Gemini ladder so a project build never depends on one provider.
    """
    from core import groq

    if groq.available():
        raw = groq.text(prompt, timeout_ms=timeout_ms)
        if raw:
            parsed = extract_json(raw, None)
            if parsed is not None:
                return parsed
            corrected = groq.text(
                f"{prompt}\n\nYour previous reply was not valid JSON:\n{raw[:1500]}\n"
                "Return ONLY the corrected JSON object - no prose, no fences.",
                timeout_ms=timeout_ms,
            )
            parsed = extract_json(corrected, None)
            if parsed is not None:
                return parsed
        print(f"[Groq] falling back to Gemini ({groq.last_error() or 'invalid reply'})")
    return generate_json(prompt, timeout_ms=timeout_ms, attempts=attempts)


def safe_write(project: Path, relative: str, content: str, overwrite: bool = True) -> tuple[bool, str]:
    raw = (relative or "").replace("\\", "/")
    if re.match(r"^[A-Za-z]:", raw) or raw.startswith("/"):
        return False, f"refused absolute path '{relative}'"
    rel = raw.lstrip("/")
    if not rel or ".." in Path(rel).parts:
        return False, f"refused unsafe path '{relative}'"
    target = project / rel
    if target.exists() and not overwrite:
        return False, f"kept existing {rel}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return True, rel


def run_command(
    command: str,
    cwd: Path,
    timeout: int = 180,
    env: dict | None = None,
) -> dict:
    merged = os.environ.copy()
    merged.update(env or {})
    try:
        process = subprocess.run(
            command,
            cwd=str(cwd),
            shell=True,
            capture_output=True,
            text=True,
            timeout=max(5, timeout),
            env=merged,
        )
        return {
            "ok": process.returncode == 0,
            "returncode": process.returncode,
            "command": command,
            "stdout": (process.stdout or "")[-8000:],
            "stderr": (process.stderr or "")[-8000:],
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "returncode": -1,
            "command": command,
            "stdout": (exc.stdout or "") if isinstance(exc.stdout, str) else "",
            "stderr": f"timed out after {timeout}s",
        }
    except Exception as exc:
        return {"ok": False, "returncode": -1, "command": command, "stdout": "", "stderr": str(exc)}


def python_exe() -> str:
    return sys.executable


def detect_stack(project: Path) -> dict:
    info = {"language": "python", "test": "", "install": "", "start": ""}
    plan = load_plan(project) or {}
    info["language"] = plan.get("language", "python")
    run = plan.get("run", {})
    info.update({k: run.get(k, "") for k in ("test", "install", "start") if run.get(k)})

    if (project / "package.json").exists():
        info["language"] = "javascript"
        info.setdefault("install", "npm install")
        info["test"] = info.get("test") or "npm test -- --runInBand"
        info["start"] = info.get("start") or "npm start"
    if (project / "requirements.txt").exists():
        info.setdefault("install", f'"{python_exe()}" -m pip install -r requirements.txt')
    if (project / "tests").exists() or list(project.glob("test_*.py")):
        info["test"] = info.get("test") or f'"{python_exe()}" -m pytest -q'
    if (project / "main.py").exists() and not info.get("start"):
        info["start"] = f'"{python_exe()}" main.py'
    if is_website(project):
        info["language"] = info["language"] if info["language"] != "python" else "html"
        info["start"] = info.get("start") or f'"{python_exe()}" -m http.server 8000'
    return info


def run_tests_for(project: Path, suite: str = "auto", timeout: int = 180) -> dict:
    stack = detect_stack(project)
    suite = (suite or "auto").lower()
    if suite in ("auto", "website", "web", "html") and is_website(project):
        scripts = package_scripts(project)
        if suite == "auto" and scripts.get("test"):
            return run_command("npm test", project, timeout=timeout)
        if suite == "auto" and scripts.get("build"):
            return run_command("npm run build", project, timeout=timeout)
        checks = website_checks(project)
        return {
            "ok": checks["ok"],
            "returncode": 0 if checks["ok"] else 1,
            "command": "website checks",
            "stdout": format_website_checks(checks),
            "stderr": "",
            "checks": checks,
        }
    if suite == "compile":
        command = f'"{python_exe()}" -m compileall -q .'
    elif suite == "static":
        command = f'"{python_exe()}" -m compileall -q .'
    elif suite == "npm":
        command = "npm test"
    elif suite == "pytest":
        command = f'"{python_exe()}" -m pytest -q'
    elif suite == "api":
        command = stack.get("test") or f'"{python_exe()}" -m pytest -q'
    else:
        command = stack.get("test") or f'"{python_exe()}" -m compileall -q .'
    return run_command(command, project, timeout=timeout)


# ── Website checks ──────────────────────────────────────────────────────────

_PLACEHOLDERS = (
    "lorem ipsum", "dummy text", "your name here", "your text here",
    "placeholder.com", "via.placeholder.com", "placehold.co", "example.com",
    "insert text", "todo:",
)


def _js_syntax(path: Path) -> tuple[bool, str]:
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        return True, "node not installed (skipped)"
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        result = subprocess.run(
            [node, "--check", str(path)], capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0 and re.search(r"(?m)^\s*(import|export)\s", text):
            result = subprocess.run(
                [node, "--check", "--input-type=module"],
                input=text, capture_output=True, text=True, timeout=30,
            )
    except Exception as exc:
        return False, f"could not run node: {exc}"
    if result.returncode == 0:
        return True, ""
    lines = [
        line.strip()
        for line in ((result.stderr or "") + "\n" + (result.stdout or "")).splitlines()
        if line.strip()
    ]
    detail = next((line for line in lines if "Error" in line), lines[0] if lines else "syntax error")
    where = next((line for line in lines if re.search(r":\d+$", line)), "")
    message = f"{where}: {detail}" if where and where != detail else detail
    return False, message[:200]


def website_checks(project: Path) -> dict:
    """Static checks that make a generated website actually trustworthy."""
    errors: list[str] = []
    warnings: list[str] = []
    pages = web_files(project, "*.html")
    if not pages:
        return {
            "ok": False,
            "errors": ["no HTML pages found"],
            "warnings": [],
            "stats": {"pages": 0},
        }

    try:
        from bs4 import BeautifulSoup
    except Exception:
        BeautifulSoup = None  # type: ignore[assignment]

    words = 0
    media_queries = 0
    stylesheets: set[str] = set()
    scripts: set[str] = set()
    css_text = "\n".join(
        css.read_text(encoding="utf-8", errors="replace") for css in web_files(project, "*.css")
    )
    html_classes: set[str] = set()
    html_ids: set[str] = set()
    html_attrs: set[str] = set()

    for page in pages:
        rel = page.relative_to(project).as_posix()
        text = page.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            errors.append(f"{rel}: empty file")
            continue
        lowered = text.lower()
        if "<!doctype" not in lowered:
            warnings.append(f"{rel}: missing <!DOCTYPE html>")
        if BeautifulSoup is None:
            continue
        soup = BeautifulSoup(text, "html.parser")

        for element in soup.find_all(class_=True):
            html_classes.update(str(cls) for cls in (element.get("class") or []))
        for element in soup.find_all(attrs={"id": True}):
            html_ids.add(str(element.get("id")))
        for element in soup.find_all(True):
            html_attrs.update(str(attr) for attr in element.attrs)

        title = soup.title.get_text(strip=True) if soup.title else ""
        if not title:
            errors.append(f"{rel}: missing <title>")
        if soup.find("meta", attrs={"name": "viewport"}) is None:
            errors.append(f"{rel}: missing viewport meta (page will not be responsive)")
        if soup.find("meta", attrs={"name": "description"}) is None:
            warnings.append(f"{rel}: missing meta description")
        if soup.html is not None and not soup.html.get("lang"):
            warnings.append(f"{rel}: <html> has no lang attribute")
        h1s = soup.find_all("h1")
        if not h1s:
            warnings.append(f"{rel}: no <h1>")
        elif len(h1s) > 1:
            warnings.append(f"{rel}: {len(h1s)} <h1> elements (use one per page)")

        body_text = soup.get_text(" ", strip=True)
        words += len(body_text.split())
        lower_text = body_text.lower()
        for bad in _PLACEHOLDERS:
            if bad in lower_text:
                warnings.append(f"{rel}: placeholder text found ({bad})")

        for img in soup.find_all("img"):
            if img.get("alt") is None:
                errors.append(f"{rel}: <img src='{img.get('src', '?')}'> has no alt attribute")

        for button in soup.find_all("button"):
            if not button.get_text(strip=True) and not (
                button.get("aria-label") or button.get("title")
            ):
                warnings.append(f"{rel}: <button> without text or aria-label")

        ids = [el.get("id") for el in soup.find_all(attrs={"id": True})]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            errors.append(f"{rel}: duplicate id(s): {', '.join(duplicates[:5])}")

        for tag, attr in (
            ("a", "href"), ("link", "href"), ("script", "src"),
            ("img", "src"), ("source", "src"), ("video", "src"),
        ):
            for element in soup.find_all(tag):
                value = str(element.get(attr) or "").strip()
                if not value or value.startswith(
                    ("http://", "https://", "//", "mailto:", "tel:", "#", "data:", "javascript:")
                ):
                    continue
                target = value.split("#")[0].split("?")[0]
                if not target:
                    continue
                # Root-relative URLs (/assets/app.js) resolve from the project
                # root, not the filesystem root. Plain relatives resolve from the
                # page folder.
                if target.startswith("/"):
                    resolved = (project / target.lstrip("/")).resolve()
                else:
                    resolved = (page.parent / target).resolve()
                if tag == "link" and target.endswith(".css"):
                    stylesheets.add(target)
                if tag == "script":
                    scripts.add(target)
                try:
                    inside = project.resolve() in resolved.parents or resolved == project.resolve()
                    exists = resolved.exists() and inside
                except OSError:
                    exists = False
                if not exists:
                    errors.append(f"{rel}: missing local resource {target}")

    for css in web_files(project, "*.css"):
        rel = css.relative_to(project).as_posix()
        text = css.read_text(encoding="utf-8", errors="replace")
        if text.count("{") != text.count("}"):
            errors.append(f"{rel}: unbalanced braces")
        media_queries += text.lower().count("@media")

    for js in web_files(project, "*.js"):
        ok, message = _js_syntax(js)
        if not ok:
            errors.append(f"{js.relative_to(project).as_posix()}: {message}")

    # The HTML, CSS and JS must agree with each other. A stylesheet that only
    # styles class names nobody uses (and misses the ones the pages use) is
    # exactly how a "finished" website ends up as unstyled piles on the left.
    state_classes = re.compile(
        r"(^is-|^has-|^js-|(?:active|open|hidden|show|visible|selected|disabled|"
        r"loading|added|removed|error|success|ready|filled)$)"
    )
    missing_classes = [
        cls
        for cls in sorted(html_classes)
        if not state_classes.search(cls)
        and not re.search(r"\." + re.escape(cls) + r"(?![\w-])", css_text)
    ]
    if missing_classes:
        ratio = len(missing_classes) / max(1, len(html_classes))
        message = (
            f"CSS has no rules for {len(missing_classes)} of {len(html_classes)} "
            f"HTML classes: {', '.join(missing_classes[:12])}"
        )
        if len(missing_classes) >= 3 and ratio >= 0.2:
            errors.append(message)
        else:
            warnings.append(message)

    js_text = "\n".join(
        js.read_text(encoding="utf-8", errors="replace") for js in web_files(project, "*.js")
    )
    if js_text:
        for match in re.finditer(r"getElementById\(\s*['\"]([^'\"]+)['\"]\s*\)", js_text):
            ident = match.group(1)
            if ident not in html_ids:
                errors.append(f"JS uses #{ident} but no page has that id")
        for match in re.finditer(r"querySelector(?:All)?\(\s*['\"]([^'\"]+)['\"]\s*\)", js_text):
            selector = match.group(1)
            for ident in re.findall(r"#([A-Za-z_][\w-]*)", selector):
                if ident not in html_ids:
                    errors.append(f"JS selects #{ident} but no page has that id")
            for cls in re.findall(r"\.([A-Za-z_][\w-]*)", selector):
                if cls not in html_classes:
                    warnings.append(f"JS selects .{cls} but no page uses it")
            for attr in re.findall(r"\[data-([\w-]+)\]", selector):
                if f"data-{attr}" not in html_attrs:
                    warnings.append(f"JS selects [data-{attr}] but no page uses it")

    if pages and media_queries == 0:
        warnings.append("no @media rules anywhere - the layout is probably not responsive")
    if pages and words < 80:
        warnings.append(f"only {words} words of visible content - the pages look empty")
    if not stylesheets:
        warnings.append("no stylesheet is linked from any page")

    stats = {
        "pages": len(pages),
        "words": words,
        "media_queries": media_queries,
        "stylesheets": len(stylesheets),
        "scripts": len(scripts),
    }
    return {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}


def format_website_checks(result: dict) -> str:
    stats = result.get("stats") or {}
    lines = [
        f"Website checks: {'PASSED' if result.get('ok') else 'FAILED'}",
        "Pages: {pages}  Words: {words}  Media queries: {media}  CSS: {css}  JS: {js}".format(
            pages=stats.get("pages", 0),
            words=stats.get("words", 0),
            media=stats.get("media_queries", 0),
            css=stats.get("stylesheets", 0),
            js=stats.get("scripts", 0),
        ),
    ]
    errors = result.get("errors") or []
    warnings = result.get("warnings") or []
    if errors:
        lines += ["", "Errors:"] + [f"- {item}" for item in errors[:30]]
    if warnings:
        lines += ["", "Warnings:"] + [f"- {item}" for item in warnings[:20]]
    if not errors and not warnings:
        lines.append("No problems found.")
    return "\n".join(lines)


def package_project(project: Path, name: str) -> str:
    archive = shutil.make_archive(str(project.parent / name), "zip", str(project))
    return archive
