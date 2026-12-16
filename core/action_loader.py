"""
Action discovery, validation, and dispatch — the built-in twin of plugin_loader.

Every actions/*.py that exposes a module-level ``TOOL`` dict is auto-discovered
here, exactly like a drop-in plugin, so main.py never has to hardcode a tool
declaration or a dispatch branch for it.

    TOOL = {
        "name":        "open_app",
        "description":  "...",
        "parameters":  {"type": "OBJECT", ...},
        "handler":      open_app,
    }

The handler is invoked through signature introspection: it receives
``parameters`` plus whichever of ``player`` / ``speak`` / ``response`` /
``session_memory`` / ``session`` / ``loop`` it actually declares.
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import re
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
_DEFAULT_PARAMS = {"type": "OBJECT", "properties": {}}
_CTX_KEYS = ("player", "speak", "response", "session_memory", "session", "loop")

_BEHAVIORS = ("BLOCKING", "NON_BLOCKING")
_SCHEDULING = ("WHEN_IDLE", "SILENT", "INTERRUPT")


def _opt_upper(value: object, allowed: tuple[str, ...]) -> str | None:
    normalized = str(value or "").strip().upper()
    return normalized if normalized in allowed else None


@dataclass
class ActionRecord:
    name: str
    description: str = ""
    parameters: dict = field(default_factory=lambda: dict(_DEFAULT_PARAMS))
    handler: Callable | None = None
    file: str = ""
    valid: bool = False
    error: str = ""
    behavior: str | None = None
    scheduling: str | None = None


class ActionRegistry:
    def __init__(self, actions: dict[str, ActionRecord], logger: Callable[[str], None]):
        self._actions = actions
        self._all_records: list[ActionRecord] = []
        self._logger = logger

    def get_tool_declarations(self) -> list[dict]:
        declarations = []
        for record in self._actions.values():
            declaration = {
                "name": record.name,
                "description": record.description,
                "parameters": record.parameters,
            }
            if record.behavior:
                declaration["behavior"] = record.behavior
            declarations.append(declaration)
        return declarations

    def has(self, name: str) -> bool:
        return name in self._actions

    def scheduling(self, name: str) -> str | None:
        record = self._actions.get(name)
        return record.scheduling if record else None

    def names(self) -> set[str]:
        return set(self._actions.keys())

    def run(self, name: str, parameters: dict, ctx: dict | None = None) -> str:
        record = self._actions.get(name)
        if record is None or not record.valid:
            return f"Action '{name}' is not available."
        try:
            return _call_handler(record.handler, parameters, ctx or {}) or "Done."
        except Exception as exc:
            self._logger(f"Action '{name}' crashed during run(): {exc}")
            traceback.print_exc()
            return f"Tool '{name}' failed: {exc}"

    async def run_async(self, name: str, parameters: dict, ctx: dict | None = None) -> str:
        """Run an action, awaiting async handlers on the caller's event loop.

        Async handlers (a tool that talks to an async client of its own) must
        run on the same loop as the live session: their clients and locks bind
        to the loop that first uses them. Sync handlers still go to a worker
        thread so a slow blocking action cannot stall the audio.
        """
        record = self._actions.get(name)
        if record is None or not record.valid:
            return f"Action '{name}' is not available."
        if inspect.iscoroutinefunction(record.handler):
            try:
                result = await _call_handler_async(record.handler, parameters, ctx or {})
                return result or "Done."
            except Exception as exc:
                self._logger(f"Action '{name}' crashed during run_async(): {exc}")
                traceback.print_exc()
                return f"Tool '{name}' failed: {exc}"
        return await asyncio.to_thread(self.run, name, parameters, ctx)


def _call_handler(fn: Callable, parameters: dict, ctx: dict) -> str:
    sig = inspect.signature(fn)
    has_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    kwargs = {}
    for key in _CTX_KEYS:
        if has_var_kw or key in sig.parameters:
            kwargs[key] = ctx.get(key)
    return fn(parameters=parameters, **kwargs)


async def _call_handler_async(fn: Callable, parameters: dict, ctx: dict) -> str:
    sig = inspect.signature(fn)
    has_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    kwargs = {}
    for key in _CTX_KEYS:
        if has_var_kw or key in sig.parameters:
            kwargs[key] = ctx.get(key)
    return await fn(parameters=parameters, **kwargs)


def _validate(module: Any, filename: str) -> ActionRecord:
    tool = getattr(module, "TOOL", None)
    if not isinstance(tool, dict):
        return ActionRecord(
            name=Path(filename).stem,
            file=filename,
            error="No module-level TOOL dict (not a discoverable action).",
        )

    name = tool.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        return ActionRecord(
            name=str(name or Path(filename).stem),
            file=filename,
            error="TOOL['name'] missing or not a valid identifier.",
        )

    description = tool.get("description")
    if not isinstance(description, str) or not description.strip():
        return ActionRecord(
            name=name, file=filename, error="TOOL['description'] missing or empty."
        )

    parameters = tool.get("parameters", _DEFAULT_PARAMS)
    if not isinstance(parameters, dict) or parameters.get("type") != "OBJECT":
        return ActionRecord(
            name=name,
            file=filename,
            error='TOOL[\'parameters\'] must be a dict with "type": "OBJECT".',
        )

    handler = tool.get("handler")
    if not callable(handler):
        return ActionRecord(
            name=name, file=filename, error="TOOL['handler'] missing or not callable."
        )

    return ActionRecord(
        name=name,
        description=description.strip(),
        parameters=parameters,
        handler=handler,
        file=filename,
        valid=True,
        behavior=_opt_upper(tool.get("behavior"), _BEHAVIORS),
        scheduling=_opt_upper(tool.get("scheduling"), _SCHEDULING),
    )


def discover_actions(
    actions_dir: Path,
    reserved_names: set[str] | None = None,
    logger: Callable[[str], None] = print,
) -> ActionRegistry:
    """Scan actions_dir for *.py files with a module-level TOOL dict."""
    reserved = reserved_names or set()
    actions_dir.mkdir(parents=True, exist_ok=True)
    valid: dict[str, ActionRecord] = {}
    all_records: list[ActionRecord] = []

    for path in sorted(actions_dir.glob("*.py"), key=lambda p: p.name):
        if path.name.startswith("_"):
            continue
        try:
            module_name = f"actions.{path.stem}"
            module = sys.modules.get(module_name)
            if module is None:
                spec = importlib.util.spec_from_file_location(module_name, path)
                if spec is None or spec.loader is None:
                    raise ImportError("could not build import spec")
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                try:
                    spec.loader.exec_module(module)
                except Exception:
                    sys.modules.pop(module_name, None)
                    raise

            if getattr(module, "TOOL", None) is None:
                continue

            record = _validate(module, path.name)

            if record.valid and record.name in reserved:
                record = ActionRecord(
                    name=record.name,
                    file=path.name,
                    error=f"Name '{record.name}' collides with a reserved core tool.",
                )
            elif record.valid and record.name in valid:
                other = valid[record.name].file
                record = ActionRecord(
                    name=record.name,
                    file=path.name,
                    error=f"Name '{record.name}' already used by '{other}'.",
                )
        except Exception as exc:
            record = ActionRecord(
                name=path.stem, file=path.name, error=f"Failed to load: {exc}"
            )
            traceback.print_exc()

        all_records.append(record)
        if record.valid:
            valid[record.name] = record
            logger(f"Action loaded: {record.name} ({path.name})")
        else:
            logger(f"Action rejected: {path.name} — {record.error}")

    registry = ActionRegistry(valid, logger)
    registry._all_records = all_records
    logger(f"Action discovery complete: {len(valid)} active.")
    return registry
