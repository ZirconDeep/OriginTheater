"""Shared tool contract between the generation engine and plugin host.

Both ``server.engine`` and ``server.plugins`` depend on these types so the
plugin host never imports from the engine package.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ToolScope:
    """What the engine knows about one plugin-tool call.

    The host builds the plugin's ``ctx`` from it; the engine never looks
    inside a plugin.
    """

    world_id: str
    world_dir: Path
    interaction_id: str
    round: int
    cancel: asyncio.Event
    allow_director_log: bool = False


@dataclass(frozen=True)
class PluginTool:
    """One tool a plugin offers the model: its schema and how to run it.

    ``run`` gets a copy of the call's arguments and the engine-filled scope,
    and answers with the text the model gets back. Built-in tools stay out of
    this table: a write answers with a change set, not with a piece of text,
    so forcing them under one return type buys nothing.
    """

    name: str
    description: str
    parameters: dict
    run: Callable[[dict, ToolScope], Awaitable[str]]

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class PluginToolError(Exception):
    """A plugin's own reason for failing: text that is safe to show and to log.

    Any other exception a plugin raises is logged by class name only, because
    its message may carry a key or an address the author never wanted in the
    world's Git.
    """
