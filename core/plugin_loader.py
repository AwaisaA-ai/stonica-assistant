"""
Plugin discovery, validation, collision detection, and dispatch.

A plugin is one .py file in plugins/ with:

    PLUGIN = {"name": "...", "description": "...", "parameters": {...}}
    def run(parameters, player=None, session_memory=None): ...

Optionally PLUGIN_SETTINGS describes config fields the settings UI renders.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from memory.config_manager import get_plugin_config, get_plugin_enabled

_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
_DEFAULT_PARAMS = {"type": "OBJECT", "properties": {}}
_BEHAVIORS = ("BLOCKING", "NON_BLOCKING")
_SCHEDULING = ("WHEN_IDLE", "SILENT", "INTERRUPT")


def _opt_upper(value: object, allowed: tuple[str, ...]) -> str | None:
    normalized = str(value or "").strip().upper()
    return normalized if normalized in allowed else None


@dataclass
class PluginRecord:
    name: str
    description: str = ""
    parameters: dict = field(default_factory=lambda: dict(_DEFAULT_PARAMS))
    run: Callable | None = None
    file: str = ""
    valid: bool = False
    error: str = ""
    settings: dict | None = None
    behavior: str | None = None
    scheduling: str | None = None


class PluginRegistry:
    def __init__(
        self,
        plugins: dict[str, PluginRecord],
        logger: Callable[[str], None],
        notify: Callable[[str], None] | None = None,
    ):
        self._plugins = plugins
        self._all_records: list[PluginRecord] = []
        self._logger = logger
        self._notify = notify or (lambda _msg: None)

    def get_tool_declarations(self) -> list[dict]:
        declarations = []
        for name, record in self._plugins.items():
            if get_plugin_enabled(name):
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
        return name in self._plugins

    def scheduling(self, name: str) -> str | None:
        record = self._plugins.get(name)
        return record.scheduling if record else None

    def run(self, name: str, parameters: dict, player=None, session_memory=None) -> str:
        record = self._plugins.get(name)
        if record is None or not record.valid:
            return f"Plugin '{name}' is not available."
        if not get_plugin_enabled(name):
            return f"The '{name}' plugin is currently disabled."
        try:
            return _call_run(record.run, parameters, player, session_memory) or "Done."
        except Exception as exc:
            self._logger(f"Plugin '{name}' crashed during run(): {exc}")
            self._notify(f"Plugin '{name}' failed — see the console.")
            traceback.print_exc()
            return f"The '{name}' plugin failed: {exc}"

    def settings_schemas(self) -> list[dict]:
        seen: set[str] = set()
        schemas: list[dict] = []
        for name, record in self._plugins.items():
            if not record.settings or not get_plugin_enabled(name):
                continue
            namespace = record.settings.get("namespace") or record.name
            if namespace in seen:
                continue
            seen.add(namespace)
            schemas.append(
                {
                    "plugin": record.name,
                    "namespace": namespace,
                    "title": record.settings.get("title") or record.name,
                    "fields": record.settings.get("fields", []),
                    "values": get_plugin_config(namespace),
                    "action": record.settings.get("action"),
                }
            )
        return schemas

    def list_for_ui(self) -> list[dict]:
        return [
            {
                "name": r.name,
                "description": r.description,
                "file": r.file,
                "valid": r.valid,
                "error": r.error,
                "enabled": get_plugin_enabled(r.name) if r.valid else False,
            }
            for r in self._all_records
        ]


def _call_run(run_fn: Callable, parameters: dict, player: Any, session_memory: Any) -> str:
    sig = inspect.signature(run_fn)
    has_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    kwargs = {}
    if has_var_kw or "player" in sig.parameters:
        kwargs["player"] = player
    if has_var_kw or "session_memory" in sig.parameters:
        kwargs["session_memory"] = session_memory
    return run_fn(parameters, **kwargs)


def _validate(module: Any, filename: str) -> PluginRecord:
    plugin_meta = getattr(module, "PLUGIN", None)
    if not isinstance(plugin_meta, dict):
        return PluginRecord(
            name=Path(filename).stem, file=filename, error="Missing PLUGIN dict."
        )

    name = plugin_meta.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        return PluginRecord(
            name=str(name or Path(filename).stem),
            file=filename,
            error="PLUGIN['name'] missing or not a valid identifier.",
        )

    description = plugin_meta.get("description")
    if not isinstance(description, str) or not description.strip():
        return PluginRecord(
            name=name, file=filename, error="PLUGIN['description'] missing or empty."
        )

    parameters = plugin_meta.get("parameters", _DEFAULT_PARAMS)
    if not isinstance(parameters, dict) or parameters.get("type") != "OBJECT":
        return PluginRecord(
            name=name,
            file=filename,
            error='PLUGIN[\'parameters\'] must be a dict with "type": "OBJECT".',
        )

    run_fn = getattr(module, "run", None)
    if not callable(run_fn):
        return PluginRecord(
            name=name, file=filename, error="Missing callable run(parameters, ...)."
        )

    settings = getattr(module, "PLUGIN_SETTINGS", None)
    if not (isinstance(settings, dict) and isinstance(settings.get("fields"), list)):
        settings = None

    return PluginRecord(
        name=name,
        description=description.strip(),
        parameters=parameters,
        run=run_fn,
        file=filename,
        valid=True,
        settings=settings,
        behavior=_opt_upper(plugin_meta.get("behavior"), _BEHAVIORS),
        scheduling=_opt_upper(plugin_meta.get("scheduling"), _SCHEDULING),
    )


def _load_error(path: Path, plugins_dir: Path, exc: Exception) -> str:
    if isinstance(exc, ModuleNotFoundError):
        missing = (getattr(exc, "name", "") or "").split(".")
        if len(missing) == 2 and missing[0] == "plugins" and missing[1].startswith("_"):
            return (
                f"Needs the shared file '{missing[1]}.py' in {plugins_dir.name}/. "
                "Download it next to this plugin and restart."
            )
        if missing and missing[0] not in ("plugins",):
            return f"Needs a package that is not installed: pip install {missing[0]}"
    return f"Failed to load: {exc}"


def discover_plugins(
    plugins_dir: Path,
    core_tool_names: set[str],
    logger: Callable[[str], None] = print,
    notify: Callable[[str], None] | None = None,
) -> PluginRegistry:
    plugins_dir.mkdir(parents=True, exist_ok=True)
    valid: dict[str, PluginRecord] = {}
    all_records: list[PluginRecord] = []

    for path in sorted(plugins_dir.glob("*.py"), key=lambda p: p.name):
        if path.name.startswith("_"):
            continue
        try:
            module_name = f"plugins.{path.stem}"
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

            record = _validate(module, path.name)

            if record.valid and record.name in core_tool_names:
                record = PluginRecord(
                    name=record.name,
                    file=path.name,
                    error=f"Name '{record.name}' collides with a core tool.",
                )
            elif record.valid and record.name in valid:
                record = PluginRecord(
                    name=record.name,
                    file=path.name,
                    error=f"Name '{record.name}' already used by '{valid[record.name].file}'.",
                )
        except Exception as exc:
            record = PluginRecord(
                name=path.stem, file=path.name, error=_load_error(path, plugins_dir, exc)
            )
            traceback.print_exc()

        all_records.append(record)
        if record.valid:
            valid[record.name] = record
            logger(f"Plugin loaded: {record.name} ({path.name})")
        else:
            logger(f"Plugin rejected: {path.name} — {record.error}")

    notify = notify or (lambda _msg: None)
    registry = PluginRegistry(valid, logger, notify)
    registry._all_records = all_records
    rejected = len(all_records) - len(valid)
    logger(
        f"Plugin discovery complete: {len(valid)} active, "
        f"{rejected} rejected, {len(all_records)} total."
    )
    if rejected:
        notify(f"{rejected} plugin(s) could not be loaded — see the console.")
    return registry
