"""
Files and folders: the one tool for every local file operation.

Paths may be full, relative, or one of the well-known names (desktop, downloads,
documents, music, pictures, videos, home, this_pc). Anything destructive goes to
the Recycle Bin unless the user explicitly asked for permanent deletion, and a
file that is overwritten is first copied to a timestamped backup.
"""

from __future__ import annotations

import contextlib
import os
import platform
import re
import shutil
import time
from pathlib import Path

from core import confirm as _confirm
from core import safety as _safety

_SYSTEM = platform.system()
_HOME = Path.home()


def _known(name: str) -> Path | None:
    key = (name or "").strip().lower()
    mapping = {
        "desktop": _HOME / "Desktop",
        "downloads": _HOME / "Downloads",
        "download": _HOME / "Downloads",
        "documents": _HOME / "Documents",
        "document": _HOME / "Documents",
        "music": _HOME / "Music",
        "pictures": _HOME / "Pictures",
        "photos": _HOME / "Pictures",
        "videos": _HOME / "Videos",
        "home": _HOME,
        "this_pc": Path("C:\\") if _SYSTEM == "Windows" else Path("/"),
        "this pc": Path("C:\\") if _SYSTEM == "Windows" else Path("/"),
        "c drive": Path("C:\\") if _SYSTEM == "Windows" else Path("/"),
    }
    return mapping.get(key)


def _clean_place(value: str) -> str:
    cleaned = (value or "").strip().strip('"').strip("'")
    # Models sometimes send globs or trailing slashes: "Desktop/", "*awais*".
    cleaned = cleaned.strip().rstrip("/\\")
    # If the whole value is just glob chars, treat as empty.
    if cleaned and all(ch in "*? " for ch in cleaned):
        return ""
    return cleaned


def _resolve(value: str, base: str = "") -> Path:
    value = _clean_place(value)
    base = _clean_place(base)
    if not value:
        root = _known(base) or (_HOME / base if base else _HOME)
        return root
    direct = _known(value.lower())
    if direct is not None:
        return direct
    # Accept "Desktop/something" style.
    parts = re.split(r"[\\/]+", value, maxsplit=1)
    if parts and _known(parts[0].lower()):
        root = _known(parts[0].lower())
        return root / parts[1] if len(parts) > 1 and parts[1] else root
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if path.is_absolute():
        return path
    root = _known(base.lower()) or (_HOME / base if base else (_HOME / "Desktop"))
    # If value is just the base name repeated, don't duplicate it.
    if base and value.lower() == base.lower():
        return root
    return (root / path)


def _human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def _entry(path: Path) -> str:
    try:
        stat = path.stat()
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime))
        if path.is_dir():
            return f"[DIR]  {path.name}/  ({when})"
        return f"[FILE] {path.name}  ({_human(stat.st_size)}, {when})"
    except Exception:
        return f"[?]    {path.name}"


def _list(path: Path, max_results: int = 60) -> str:
    if not path.exists():
        return f"That folder does not exist: {path}"
    if not path.is_dir():
        return _entry(path)
    try:
        entries = sorted(
            path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
        )
    except Exception as exc:
        return f"I could not read {path}: {exc}"
    shown = entries[:max_results]
    lines = [f"{path} — {len(entries)} item(s)"]
    lines.extend(_entry(p) for p in shown)
    if len(entries) > len(shown):
        lines.append(f"… and {len(entries) - len(shown)} more.")
    return "\n".join(lines)


def _walk_files(root: Path):
    """Yield files under root, skipping inaccessible directories."""
    try:
        with os.scandir(root) as it:
            entries = list(it)
    except Exception:
        return
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                # Skip noisy/system-heavy folders.
                name = entry.name.lower()
                if name in {"$recycle.bin", "system volume information", "windows", "node_modules", ".git"}:
                    continue
                yield from _walk_files(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                yield Path(entry.path)
        except Exception:
            continue


def _clean_term(term: str) -> str:
    term = (term or "").strip().lower()
    # Models sometimes pass globs like "*awais*" or "awais*".
    term = term.strip("*? ")
    term = term.replace("*", " ").replace("?", " ").strip()
    return term


def _search(root: Path, term: str, extension: str, max_results: int) -> str:
    if not root.exists():
        return f"That folder does not exist: {root}"
    term = _clean_term(term)
    tokens = [t for t in re.split(r"[\s_\-]+", term) if t]
    extension = (extension or "").lower().strip().lstrip("*")
    if extension and not extension.startswith("."):
        extension = "." + extension
    hits: list[tuple[int, Path]] = []
    seen: set[str] = set()
    for path in _walk_files(root):
        try:
            name = path.name.lower()
            if extension and not name.endswith(extension):
                continue
            if term:
                # Score: exact stem > contains whole term > all tokens present.
                stem = path.stem.lower()
                if stem == term:
                    score = 0
                elif term in name:
                    score = 1
                elif tokens and all(t in name for t in tokens):
                    score = 2
                elif tokens and any(t in name for t in tokens):
                    score = 3
                else:
                    continue
            else:
                score = 0
            key = str(path).lower()
            if key in seen:
                continue
            seen.add(key)
            hits.append((score, path))
        except Exception:
            continue
    hits.sort(key=lambda item: (item[0], len(str(item[1])), str(item[1]).lower()))
    if not hits:
        return f"No files matching '{term}'{(' ' + extension) if extension else ''} under {root}."
    shown = [p for _, p in hits[:max_results]]
    lines = [str(p) for p in shown]
    if len(hits) > len(shown):
        lines.append(f"... and {len(hits) - len(shown)} more.")
    return "\n".join(lines)


def _backup(path: Path) -> None:
    if path.exists() and path.is_file():
        with contextlib.suppress(Exception):
            shutil.copy2(path, path.with_suffix(path.suffix + f".bak-{int(time.time())}"))


def _delete(path: Path, permanent: bool) -> str:
    if not path.exists():
        return f"That does not exist: {path}"
    if permanent:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return f"Permanently deleted {path.name}."
    try:
        from send2trash import send2trash

        send2trash(str(path))
        return f"Moved {path.name} to the Recycle Bin."
    except Exception:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return f"Deleted {path.name} (the Recycle Bin was unavailable)."


def _suggest_matches(name: str, base: str, max_results: int = 8) -> str:
    """Search common locations when an exact path was not found."""
    name = (name or "").strip()
    if not name:
        return ""
    roots: list[Path] = []
    if base:
        roots.append(_resolve("", base))
    for candidate in (_HOME / "Desktop", _HOME / "Documents", _HOME / "Downloads", _HOME):
        if candidate not in roots:
            roots.append(candidate)
    seen: set[str] = set()
    lines: list[str] = []
    for root in roots:
        if not root.exists():
            continue
        result = _search(root, name, "", max_results=max_results)
        if result.startswith("No files matching"):
            continue
        for line in result.splitlines():
            if line.startswith("... and ") or not line.strip():
                continue
            key = line.lower()
            if key in seen:
                continue
            seen.add(key)
            lines.append(line)
            if len(lines) >= max_results:
                break
        if lines:
            break
    if not lines:
        return ""
    return "Closest matches:\n" + "\n".join(lines)


def file_manager(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "").strip().lower().replace(" ", "_")
    if not action:
        return "Which file action should I perform?"
    filename = str(parameters.get("filename") or parameters.get("name") or parameters.get("query") or "").strip()
    base = str(parameters.get("path") or parameters.get("directory") or parameters.get("folder") or "").strip()
    target = _resolve(filename, base) if filename else _resolve("", base)
    max_results = int(parameters.get("max_results") or 20)

    try:
        if action in ("open", "navigate"):
            if not target.exists():
                suggestion = _suggest_matches(filename, base)
                if suggestion:
                    return f"That exact path does not exist: {target}\n{suggestion}"
                return f"That does not exist: {target}"
            if _SYSTEM == "Windows":
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif _SYSTEM == "Darwin":
                import subprocess

                subprocess.Popen(["open", str(target)])
            else:
                import subprocess

                subprocess.Popen(["xdg-open", str(target)])
            return f"Opened {target}."

        if action == "list":
            return _list(target, max_results=60)

        if action == "desktop_info":
            return _list(_HOME / "Desktop", max_results=60)

        if action == "this_pc":
            roots = []
            if _SYSTEM == "Windows":
                import string

                for letter in string.ascii_uppercase:
                    drive = Path(f"{letter}:\\")
                    if drive.exists():
                        with contextlib.suppress(Exception):
                            usage = shutil.disk_usage(drive)
                            roots.append(
                                f"{drive}  {_human(usage.free)} free of {_human(usage.total)}"
                            )
            else:
                with contextlib.suppress(Exception):
                    usage = shutil.disk_usage("/")
                    roots.append(f"/  {_human(usage.free)} free of {_human(usage.total)}")
            return "This PC:\n" + "\n".join(roots) if roots else "No drives could be read."

        if action in ("create", "create_folder", "new_folder", "mkdir"):
            folder = target if action != "create" else target.parent
            folder.mkdir(parents=True, exist_ok=True)
            if action == "create" and filename:
                content = str(parameters.get("content") or "")
                if content:
                    # `create` used to touch an empty file even when the model
                    # passed the text, which left "saved" files blank.
                    _backup(target)
                    target.write_text(content, encoding="utf-8")
                    return f"Created {target} with {len(content)} characters."
                target.touch(exist_ok=True)
            return f"Created {folder if action != 'create' else target}."

        if action in ("delete", "remove", "trash"):
            permanent = bool(parameters.get("permanent"))
            if permanent or not _safety.is_inside_home(target):
                return _confirm.request(
                    "file_delete",
                    f"{'Permanently delete' if permanent else 'Delete'} {target.name}?",
                    f"Stonica is about to remove this:\n{target}\n\n"
                    "Permanent deletion cannot be undone.",
                    lambda: _delete(target, permanent),
                )
            return _delete(target, permanent)

        if action in ("move", "copy"):
            destination = _resolve(str(parameters.get("destination") or ""), base)
            if not target.exists():
                return f"That does not exist: {target}"
            if not destination.exists() or destination.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            final = destination / target.name if destination.is_dir() else destination
            if action == "move":
                shutil.move(str(target), str(final))
            else:
                if target.is_dir():
                    shutil.copytree(target, final, dirs_exist_ok=True)
                else:
                    shutil.copy2(target, final)
            return f"{'Moved' if action == 'move' else 'Copied'} {target.name} to {final}."

        if action == "rename":
            new_name = str(parameters.get("new_name") or "").strip()
            if not new_name:
                return "What should the new name be?"
            final = target.with_name(new_name)
            target.rename(final)
            return f"Renamed {target.name} to {new_name}."

        if action == "search":
            term = filename or str(parameters.get("name") or parameters.get("query") or "")
            ext = str(parameters.get("extension") or "")
            # "desktop" is a common spoken location; if no base was given but the
            # term itself is a known place, don't treat it as a filename.
            if not base and term.lower() in ("desktop", "downloads", "documents"):
                return _search(_resolve("", term), "", ext, max_results)

            if base:
                return _search(_resolve("", base), term, ext, max_results)

            # No base: search common user locations (fast, useful). Avoid walking
            # the whole HOME tree, which is huge and slow.
            roots = [
                _HOME / "Desktop",
                _HOME / "Documents",
                _HOME / "Downloads",
                _HOME / "OneDrive",
            ]
            seen: set[str] = set()
            merged: list[str] = []
            for root in roots:
                if not root.exists():
                    continue
                result = _search(root, term, ext, max_results=max_results)
                if result.startswith("No files matching") or result.startswith("That folder does not exist"):
                    continue
                for line in result.splitlines():
                    if line.startswith("... and ") or not line.strip():
                        continue
                    key = line.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    merged.append(line)
                    if len(merged) >= max_results:
                        break
                if len(merged) >= max_results:
                    break
            if not merged:
                return f"No files matching '{term}'{(' ' + ext) if ext else ''} in Desktop, Documents, Downloads, or OneDrive."
            return "\n".join(merged[:max_results])

        if action == "read":
            if not target.exists() or not target.is_file():
                return f"That file does not exist: {target}"
            limit = int(parameters.get("max_chars") or 4000)
            try:
                text = target.read_text(encoding="utf-8", errors="replace")
            except Exception as exc:
                return f"I could not read that file: {exc}"
            return text[:limit] + ("\n… (truncated)" if len(text) > limit else "")

        if action == "write":
            content = str(parameters.get("content") or "")
            if not content and not target.exists():
                return (
                    "Content khali tha, isliye koi file nahi banayi. "
                    "Content ke saath dobara bhejo."
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            if parameters.get("append"):
                with target.open("a", encoding="utf-8") as handle:
                    handle.write(content)
                return f"Appended {len(content)} characters to {target}."
            _backup(target)
            target.write_text(content, encoding="utf-8")
            return f"Wrote {len(content)} characters to {target}."

        if action == "info":
            if not target.exists():
                return f"That does not exist: {target}"
            stat = target.stat()
            kind = "folder" if target.is_dir() else "file"
            return (
                f"{target}\n{kind}, {_human(stat.st_size)}, "
                f"modified {time.strftime('%Y-%m-%d %H:%M', time.localtime(stat.st_mtime))}"
            )

        if action in ("organize", "tidy"):
            folder = target if target.is_dir() else target.parent
            groups = {
                "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg"},
                "Documents": {".pdf", ".docx", ".doc", ".txt", ".xlsx", ".pptx", ".csv"},
                "Audio": {".mp3", ".wav", ".flac", ".m4a"},
                "Video": {".mp4", ".mkv", ".mov", ".avi"},
                "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
            }
            moved = 0
            for path in list(folder.iterdir()):
                if not path.is_file():
                    continue
                for group, extensions in groups.items():
                    if path.suffix.lower() in extensions:
                        destination = folder / group
                        destination.mkdir(exist_ok=True)
                        shutil.move(str(path), str(destination / path.name))
                        moved += 1
                        break
            return f"Organised {moved} file(s) in {folder}."

        if action == "compress":
            archive = shutil.make_archive(str(target), "zip", str(target))
            return f"Created {archive}."

        if action == "extract":
            destination = target.with_suffix("")
            shutil.unpack_archive(str(target), str(destination))
            return f"Extracted to {destination}."

        return f"Unknown file action '{action}'."
    except Exception as exc:
        return f"File action '{action}' failed: {exc}"


TOOL = {
    "name": "file_manager",
    "description": (
        "Complete file and folder control. Actions: open, navigate, list, "
        "desktop_info, this_pc, create, create_folder, delete, move, copy, "
        "rename, search, read, write, info, organize, compress, extract. "
        "create + content writes a text file in one step; write overwrites and "
        "needs non-empty content for a new file. Use this for every local file "
        "request; never use look_at_screen to list files."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "The file action."},
            "filename": {"type": "STRING", "description": "File/folder name or full path."},
            "name": {"type": "STRING", "description": "Alias for filename."},
            "path": {"type": "STRING", "description": "Base folder or full path."},
            "destination": {"type": "STRING", "description": "Destination for move/copy."},
            "new_name": {"type": "STRING", "description": "New name for rename."},
            "content": {"type": "STRING", "description": "Content for write/create."},
            "append": {"type": "BOOLEAN", "description": "Append instead of overwrite."},
            "permanent": {"type": "BOOLEAN", "description": "Delete permanently."},
            "extension": {"type": "STRING", "description": "Extension filter for search."},
            "max_results": {"type": "INTEGER", "description": "Max search results."},
            "max_chars": {"type": "INTEGER", "description": "Max characters for read."},
        },
        "required": ["action"],
    },
    "handler": file_manager,
}
