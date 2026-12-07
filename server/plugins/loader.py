"""Plugin package discovery, registration, and declaration checks."""

from __future__ import annotations

import importlib
import inspect
import logging
import pkgutil
import types
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from server.plugins.declarations import (
    ACTION_NAME,
    FIELD_TYPES,
    PLUGIN_ID,
    SETTING_KEY,
    TOOL_NAME_LIMIT,
    DeclarationHost,
)
from server.plugins.errors import DeclarationError, PluginError
from server.runtime import plugins as store
from server.runtime.dirs import DataLayout

logger = logging.getLogger(__name__)


def _id_of(module: Any) -> str:
    name = module.__name__.rsplit(".", 1)[-1]
    return name[len("fake_") :] if name.startswith("fake_") else name


@dataclass
class LoadedPlugin:
    id: str
    module: types.ModuleType | None  # None when the import itself failed
    host: DeclarationHost
    error: str | None
    # ``startup_enabled`` is the switch as it was at startup: it only changes on restart.
    startup_enabled: bool
    # ``enabled`` is the author's switch as saved now; the two differ until restart.
    enabled: bool

    @property
    def running(self) -> bool:
        return self.error is None and self.startup_enabled

    @property
    def name(self) -> str:
        return str(getattr(self.module, "PLUGIN_NAME", self.id)) if self.module else self.id

    @property
    def description(self) -> str:
        if self.module is None:
            return ""
        declared = getattr(self.module, "PLUGIN_DESCRIPTION", None)
        if declared:
            return str(declared)
        doc = inspect.getdoc(self.module)
        return doc.split("\n", 1)[0] if doc else ""


def _builtin_names() -> list[str]:
    """The plugin packages under ``server/plugins``, by name (not imported yet)."""
    import server.plugins as package

    return [item.name for item in pkgutil.iter_modules(package.__path__) if item.ispkg]


def _check_declarations(decl: DeclarationHost) -> None:
    for item in decl.fields:
        if item.type not in FIELD_TYPES:
            raise DeclarationError(f"setting {item.key!r} has an unknown type {item.type!r}")
        if not SETTING_KEY.fullmatch(item.key):
            raise DeclarationError(
                f"setting key {item.key!r} must be plain (letters, digits, '_' or '-'; no dot)"
            )
    for key in decl.secret_keys + decl.required_settings:
        if not isinstance(key, str) or not key:
            raise DeclarationError("setting keys must be non-empty strings")
    for action in decl.actions.values():
        if not ACTION_NAME.fullmatch(action.name):
            raise DeclarationError(f"action name {action.name!r} must match {ACTION_NAME.pattern}")
        if len(f"{decl.id}__{action.name}") > TOOL_NAME_LIMIT:
            raise DeclarationError(
                f"tool name {decl.id}__{action.name} is longer than {TOOL_NAME_LIMIT}"
            )
        if not inspect.iscoroutinefunction(action.handler):
            raise DeclarationError(f"action {action.name!r}: handler must be a coroutine function")
        if action.button is not None:
            if not action.button.label.strip():
                raise DeclarationError(f"action {action.name!r}: button label must not be empty")
            if action.button.placement not in ("round", "settings"):
                raise DeclarationError(
                    f"action {action.name!r}: unknown button placement {action.button.placement!r}"
                )
            if action.button.parameters is not None and not isinstance(
                action.button.parameters, dict
            ):
                raise DeclarationError(
                    f"action {action.name!r}: button parameters must be a dict or None"
                )


def _load_error(exc: BaseException) -> str:
    """Why a plugin did not load, in words the author can act on.

    The class name always; the message only when the plugin raised one of the
    host's own error types, whose text it chose to be safe to show.
    """
    if isinstance(exc, (PluginError, DeclarationError)):
        return f"{type(exc).__name__}: {exc}"
    if isinstance(exc, ImportError):
        return f"ImportError: {exc.name}" if exc.name else "ImportError"
    where = getattr(exc, "__traceback__", None)
    frames = inspect.getframeinfo(where.tb_next) if where is not None and where.tb_next else None
    place = f" ({Path(frames.filename).name}:{frames.lineno})" if frames is not None else ""
    return f"{type(exc).__name__}{place}"


def load(
    sources: Iterable[Any] | None, layout: DataLayout | None = None
) -> dict[str, LoadedPlugin]:
    """Import and register every plugin; a failure is recorded, never raised.

    ``sources`` are packages (or stand-in modules) with a ``register``; when
    ``None`` the built-in packages under ``server/plugins`` are used.
    """
    state = store.load_plugins(layout) if layout is not None else store.PluginsFile()
    candidates = _builtin_names() if sources is None else [_id_of(module) for module in sources]
    loaded: dict[str, LoadedPlugin] = {}
    for plugin_id in candidates:
        if not PLUGIN_ID.fullmatch(plugin_id):
            logger.warning("Plugin id %r is not valid; skipped", plugin_id)
            continue
        decl = DeclarationHost(plugin_id)
        module = None
        error = None
        try:
            # The import is inside the guard too: a built-in plugin that cannot be
            # imported (a missing dependency, broken syntax) must not keep the app
            # from starting.
            module = (
                importlib.import_module(f"server.plugins.{plugin_id}")
                if sources is None
                else next(m for m in sources if _id_of(m) == plugin_id)
            )
            module.register(decl)
            _check_declarations(decl)
        except Exception as exc:  # noqa: BLE001 - one plugin must not take the others down
            error = _load_error(exc)
            logger.warning("Plugin %s failed to load: %s", plugin_id, error)
        saved = state.plugins.get(plugin_id)
        loaded[plugin_id] = LoadedPlugin(
            id=plugin_id,
            module=module,
            host=decl,
            error=error,
            startup_enabled=saved.enabled if saved is not None else decl.default_enabled,
            enabled=saved.enabled if saved is not None else decl.default_enabled,
        )
    return loaded
