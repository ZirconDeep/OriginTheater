"""Plugin switches and settings.

One JSON file under ``data/state`` holds an entry per plugin: whether the
author switched it on, and an untyped settings dictionary. It is local runtime
state, never world state, so it never enters a world Git repository. Secrets a
plugin declares are stored here in plain text, the same way model credentials
are: this file is the author's own machine.

The file holds every plugin, so its read-modify-write is serialized
process-wide, and a file that exists but cannot be used is never overwritten.
"""

from __future__ import annotations

import threading
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from server.runtime import per_world
from server.runtime.dirs import DataLayout

PLUGINS_SCHEMA_VERSION = 1

_write_lock = threading.Lock()


class PluginState(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    enabled: bool
    # Untyped on purpose: a plugin's own component may keep any JSON shape
    # here, and that must not make the whole file invalid.
    settings: dict[str, Any] = Field(default_factory=dict)


class PluginsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int = PLUGINS_SCHEMA_VERSION
    plugins: dict[str, PluginState] = Field(default_factory=dict)


class PluginsStateError(per_world.StateFileError):
    """The plugins file exists but cannot be used, so it must not be overwritten."""


def load_plugins(layout: DataLayout) -> PluginsFile:
    return per_world.load_state(
        layout.plugins_state_file, PluginsFile, PLUGINS_SCHEMA_VERSION, label="plugins"
    )


def update_plugins(layout: DataLayout, mutate) -> PluginsFile:
    """Read-modify-write the plugins file; refuses to overwrite a damaged file.

    ``mutate`` receives the loaded file and changes it in place. When it
    raises, nothing is written.
    """
    return per_world.update_state(
        _write_lock,
        layout.plugins_state_file,
        PluginsFile,
        PLUGINS_SCHEMA_VERSION,
        label="plugins",
        state_dir=layout.state,
        mutate=mutate,
        error_type=PluginsStateError,
    )
