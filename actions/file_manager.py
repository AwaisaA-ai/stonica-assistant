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
    # If the whole value is just glob chars, treat as empty.
    if cleaned and all(ch in "*? " for ch in cleaned):
        return ""
    # Keep drive roots ("C:\") and "\" intact. Stripping their slash turned
    # "C:\" into the drive-relative "C:" and "/" into an empty value (which
    # then resolved to the home folder).
    if re.fullmatch(r"[A-Za-z]:[\\/]+", cleaned):
        return cleaned[:2] + "\\"
    if cleaned in ("/", "\\", "//", "\\\\"):
        return cleaned
    return cleaned.rstrip("/\\")


def _base_root(base: str) -> Path | None:
    """Resolve a base/place string; None when empty."""
    if not base:
        return None
    known = _known(base)
    if known is not None:
        return known
    path = Path(os.path.expandvars(os.path.expanduser(base)))
    return path if path.is_absolute() else (_HOME / path)


def _resolve(value: str, base: str = "") -> Path:
    value = _clean_place(value)
    base = _clean_place(base)
    if not value:
        return _base_root(base) or _HOME
    # Accept "Desktop/something" style: a known root prefix with a sub-path.
    parts = re.split(r"[\\/]+", value, maxsplit=1)
    if len(parts) > 1 and parts[1] and _known(parts[0].lower()):
        root = _known(parts[0].lower())
        return root / parts[1]
    # A bare known place name stands for itself only when no base was given.
    # Otherwise resolve it relative to base, so a folder named "Desktop" etc.
    # inside another folder opens the right one instead of the system folder.
    direct = _known(value.lower())
    if direct is not None and not base:
        return direct
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if path.is_absolute():
        return path
    root = _base_root(base) or (_HOME / "Desktop")
    # If value is just the base name repeated, don't duplicate it.
    if base and value.lower() == base.lower():
        return root
    return (root / path)


def _as_bool(value) -> bool:
    """Models sometimes send booleans as strings; bool('false') is True."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on", "haan", "han")
    return False


def _as_int(value, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _is_protected(path: Path) -> bool:
    """True for the home folder, its top-level folders and drive roots.

    Deleting or renaming one of these from a voice command is never a small
    operation, so file_manager refuses instead of asking for confirmation.
    """
    try:
        resolved = path.expanduser().resolve()
    except Exception:
        return True
    protected: set[Path] = {Path.home().resolve()}
    for name in (
        "Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos",
        "OneDrive", "AppData",
    ):
        protected.add((Path.home() / name).resolve())
    if _SYSTEM == "Windows":
        for raw in (
            "C:\\", "C:\\Windows", "C:\\Program Files", "C:\\Program Files (x86)",
            "C:\\Users", "C:\\ProgramData",
        ):
            protected.add(Path(raw).resolve())
    else:
        protected.add(Path("/").resolve())
    for root in protected:
        if resolved == root:
            return True
        with contextlib.suppress(Exception):
            if root.is_relative_to(resolved):
                return True
    return resolved == resolved.parent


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


_WALK_SKIP = {
    "$recycle.bin", "system volume information", "windows", "node_modules",
    ".git", "appdata", "application data", "local settings", ".venv", "venv",
    "__pycache__", "site-packages", "bower_components", ".cache",
}


def _walk_files(root: Path, depth: int = 0):
    """Yield files under root, skipping inaccessible and noisy directories."""
    if depth > 8:
        return
    try:
        with os.scandir(root) as it:
            entries = list(it)
    except Exception:
        return
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                name = entry.name.lower()
                if name in _WALK_SKIP or name.startswith(".git"):
                    continue
                yield from _walk_files(Path(entry.path), depth + 1)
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
    except Exception as exc:
        # Never fall back to permanent deletion. If the Recycle Bin helper is
        # missing or fails, a normal delete must stay recoverable: report the
        # problem and let the user ask explicitly for a permanent delete.
        return (
            f"Could not move {path.name} to the Recycle Bin ({exc}). "
            "Nothing was deleted. Ask for a permanent delete explicitly if you "
            "really want it gone."
        )


def _suggest_matches(name: str, base: str, max_results: int = 8) -> str:
    """Search common locations when an exact path was not found."""
    name = (name or "").strip()
    if not name:
        return ""
    roots: list[Path] = []
    if base:
        roots.append(_resolve("", base))
    # Only quick, common locations: walking the whole HOME tree (AppData,
    # caches, OneDrive) could freeze the assistant for minutes.
    for candidate in (_HOME / "Desktop", _HOME / "Documents", _HOME / "Downloads"):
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


def _free_name(destination: Path) -> Path:
    """Return destination, or 'name (2).ext' etc. instead of overwriting."""
    if not destination.exists():
        return destination
    stem, suffix = destination.stem, destination.suffix
    for index in range(2, 1000):
        candidate = destination.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"No free name available for {destination.name}")


def file_manager(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "").strip().lower().replace(" ", "_")
    if not action:
        return "Which file action should I perform?"
    filename = str(parameters.get("filename") or parameters.get("name") or parameters.get("query") or "").strip()
    base = str(parameters.get("path") or parameters.get("directory") or parameters.get("folder") or "").strip()
    target = _resolve(filename, base) if filename else _resolve("", base)
    max_results = _as_int(parameters.get("max_results"), 20, 1, 200)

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
            if action == "create":
                if not filename:
                    return "Which file should I create?"
                content = str(parameters.get("content") or "")
                target.parent.mkdir(parents=True, exist_ok=True)
                if content:
                    _backup(target)
                    target.write_text(content, encoding="utf-8")
                    return f"Created {target} with {len(content)} characters."
                if target.exists() and target.is_dir():
                    return f"A folder named '{target.name}' already exists here."
                target.touch(exist_ok=True)
                return f"Created {target}."
            if not filename and not base:
                return "Which folder should I create?"
            target.mkdir(parents=True, exist_ok=True)
            return f"Created {target}."

        if action in ("delete", "remove", "trash"):
            permanent = _as_bool(parameters.get("permanent"))
            if not target.exists():
                return f"That does not exist: {target}"
            if not filename and not base:
                return "Which file or folder should I delete?"
            if _is_protected(target):
                return (
                    f"I will not delete {target} — that is a top-level system or user "
                    "folder. Open it and delete individual items inside instead."
                )
            # Every delete goes through the on-screen confirmation. The model
            # cannot forge this, and nothing is removed if the user cancels.
            return _confirm.request(
                "file_delete",
                f"{'Permanently delete' if permanent else 'Delete'} {target.name}?",
                f"Stonica is about to remove this:\n{target}\n\n"
                + (
                    "Permanent deletion cannot be undone."
                    if permanent
                    else "It will be moved to the Recycle Bin."
                ),
                lambda: _delete(target, permanent),
            )

        if action in ("move", "copy"):
            destination_raw = str(parameters.get("destination") or "").strip()
            if not destination_raw:
                return f"Where should I {action} {target.name}?"
            if not target.exists():
                return f"That does not exist: {target}"
            if action == "move" and _is_protected(target):
                return (
                    f"I will not move {target} — that is a top-level system or user "
                    "folder."
                )
            destination = _resolve(destination_raw, base)
            if destination.exists() and not destination.is_dir():
                final = destination
            else:
                destination.mkdir(parents=True, exist_ok=True)
                final = destination / target.name
            try:
                target_resolved = target.resolve()
                final_resolved = final.resolve()
            except Exception:
                target_resolved, final_resolved = target, final
            if final_resolved == target_resolved:
                return f"{target} is already there — nothing to {action}."
            if target.is_dir() and target_resolved in final_resolved.parents:
                return "I cannot move or copy a folder into itself."
            if final.exists():
                return (
                    f"A file or folder named '{final.name}' already exists at "
                    f"{final.parent}. Nothing was overwritten."
                )
            if action == "move":
                shutil.move(str(target), str(final))
            elif target.is_dir():
                shutil.copytree(target, final)
            else:
                shutil.copy2(target, final)
            return f"{'Moved' if action == 'move' else 'Copied'} {target.name} to {final}."

        if action == "rename":
            new_name = str(parameters.get("new_name") or "").strip()
            if not new_name:
                return "What should the new name be?"
            if any(sep in new_name for sep in ("/", "\\")) or new_name in (".", ".."):
                return "The new name must be a plain file or folder name, not a path."
            if not target.exists():
                return f"That does not exist: {target}"
            if _is_protected(target):
                return (
                    f"I will not rename {target} — that is a top-level system or user "
                    "folder."
                )
            final = target.with_name(new_name)
            if final.exists():
                return f"A file or folder named '{new_name}' already exists here."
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
            limit = _as_int(parameters.get("max_chars"), 4000, 100, 200000)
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
            if _as_bool(parameters.get("append")):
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
            if not folder.is_dir():
                return f"That folder does not exist: {folder}"
            try:
                folder_resolved = folder.resolve()
            except Exception:
                folder_resolved = folder
            if folder_resolved in {_HOME.resolve(), Path(folder.anchor)}:
                return (
                    "I will not reorganise the whole home or drive folder — "
                    "pick a specific folder."
                )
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
                        # Keep both files if a same-named file is already there.
                        shutil.move(str(path), str(_free_name(destination / path.name)))
                        moved += 1
                        break
            return f"Organised {moved} file(s) in {folder}."

        if action == "compress":
            if not target.exists():
                return f"That does not exist: {target}"
            if target.is_file():
                archive = shutil.make_archive(
                    str(target.with_suffix("")), "zip", str(target.parent), target.name
                )
            else:
                archive = shutil.make_archive(str(target), "zip", str(target))
            return f"Created {archive}."

        if action == "extract":
            if not target.is_file():
                return f"That archive does not exist: {target}"
            destination = target.with_suffix("")
            if destination == target:
                destination = target.with_name(target.name + " extracted")
            destination.mkdir(parents=True, exist_ok=True)
            try:
                shutil.unpack_archive(str(target), str(destination), filter="data")
            except TypeError:
                # Zip extraction in Python 3.12 does not accept filter=.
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
        "request; never use look_at_screen to list files. delete always asks for "
        "confirmation on the HUD and moves the item to the Recycle Bin unless "
        "the user explicitly asked for permanent deletion. Only delete when the "
        "user asked to delete something."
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
