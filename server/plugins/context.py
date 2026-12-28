"""The per-call ``Context`` and round-fact lookup for plugin actions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from server.llm.client import ModelClient
from server.plugins.declarations import ActionResult
from server.plugins.errors import ActionError, CallError, NotConfigured
from server.plugins.media import MediaSocket, MediaStaging
from server.runtime import media as media_store
from server.world import attribution as att
from server.world import files as world_files
from server.world import rounds
from server.world import views as vw
from server.world.paths import NARRATIVE_FILE

# The setting key a plugin's "model" field is read from.
MODEL_SETTING = "model"


@dataclass(frozen=True)
class Context:
    """Everything one call of an action may touch; a new one per call.

    It names the world, the round and the interaction the call belongs to,
    carries the call's arguments and the plugin's own settings, and gives
    read-only access to the world and the author's granted directories.
    """

    plugin_id: str
    world_id: str
    world_dir: Path
    round_number: int
    arguments: dict
    settings: dict
    cancel_event: asyncio.Event
    interaction_id: str | None = None
    commit_hash: str | None = None
    narrative: str | None = None
    roots: tuple[Path, ...] = ()
    allow_director_log: bool = False
    # Who may this call ask for help, and how deep in a chain of calls it is.
    _host: Any = field(default=None, repr=False, compare=False)
    _depth: int = field(default=0, repr=False, compare=False)
    _staging: MediaStaging | None = field(default=None, repr=False, compare=False)

    @property
    def media(self) -> MediaSocket:
        """The media library as this call may use it (see ``MediaSocket``)."""
        if self._staging is None:
            raise ActionError("this call has no media library")
        if self.interaction_id is not None and not media_store._PLAIN_ID.fullmatch(
            self.interaction_id
        ):
            raise ActionError("invalid interaction id for media library")
        return MediaSocket(self._staging, self.plugin_id, self.world_id, self.interaction_id)

    def model(self) -> ModelClient:
        """A client for the model profile the author picked in this plugin's
        ``model`` setting, or for the active one when that was left empty (no
        fallback when the setting is declared required): not retried, on the
        app's pool."""
        if self._host is None:
            raise NotConfigured((MODEL_SETTING,))
        return self._host.model_client(self.settings)

    def read(
        self,
        path: str,
        *,
        offset: int = 1,
        limit: int | None = None,
        char_offset: int = 0,
        max_chars: int | None = None,
    ) -> tuple[str | None, str | None]:
        """A page of a world file (or of a file in a granted directory), or a reason."""
        return world_files.tool_read(
            self.world_dir,
            path,
            self.roots,
            offset=offset,
            limit=limit,
            char_offset=char_offset,
            max_chars=max_chars,
            allow_director_log=self.allow_director_log,
        )

    def list(
        self, path: str = ".", *, depth: int | None = None
    ) -> tuple[tuple[str, ...], str | None]:
        """A directory tree (unlimited depth by default), or a reason it could not be listed."""
        return world_files.tool_list(
            self.world_dir,
            path,
            self.roots,
            depth=depth,
            allow_director_log=self.allow_director_log,
        )

    async def call(
        self, plugin_id: str, action: str, *, arguments: dict | None = None
    ) -> ActionResult:
        """Ask another plugin to run an action it offers, and get its result.

        The other plugin runs with its own settings on this same round, and
        stops when this call is told to. Only a plugin that the author or the
        director called directly may ask: one that was itself called cannot,
        so calls never loop.
        """
        if self._host is None or self._depth >= 1:
            raise CallError(
                "depth",
                "a plugin that was called by another plugin cannot call one in turn",
            )
        return await self._host.call(self, plugin_id, action, arguments=arguments or {})


def round_facts(world_dir: Path, round_no: int) -> dict[str, Any]:
    """The interaction and commit that produced a round's narrative, and its text.

    A round written by hand or imported has no interaction: its facts are
    ``None`` and no button is shown for it.
    """
    nodes = att.interaction_nodes(world_dir)
    interaction_id: str | None = None
    commit_hash: str | None = None
    for entry in vw.round_story_flow(world_dir, round_no, nodes=nodes):
        if entry["part"] == "narrative":
            interaction_id = entry.get("interaction_id")
            commit_hash = entry.get("node")
    text = world_files.read_world_text(
        world_dir, rounds.round_relative_path(round_no, NARRATIVE_FILE)
    )
    return {
        "interaction_id": interaction_id,
        "commit_hash": commit_hash,
        "narrative": rounds.narrative_body(text) if text is not None else None,
    }
