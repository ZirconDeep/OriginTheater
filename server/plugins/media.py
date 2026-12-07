"""Temporary media staging and the ``ctx.media`` socket."""

from __future__ import annotations

import json
import shutil
import uuid
from asyncio import Event
from pathlib import Path
from typing import Any

from server.plugins.errors import ActionError
from server.runtime import media as media_store
from server.runtime.dirs import DataLayout


class MediaStaging:
    """What one top-level call has produced, held back until the call succeeds.

    Files are written under the data root's tmp directory and moved into the
    media library only when the action that made them returns; a failed or
    abandoned call leaves nothing a reader could see. A plugin that was called
    by another shares the caller's staging, so its media lands with the rest.
    """

    def __init__(self, layout: DataLayout, cancel_event: Event | None = None) -> None:
        self._layout = layout
        self._cancel_event = cancel_event
        self._dir = layout.tmp / f"media-{uuid.uuid4().hex}"
        self._staged: list[tuple[media_store.MediaRef, Path]] = []
        self._metas: dict[tuple[str, str], Path] = {}
        self.referenced: list[media_store.MediaRef] = []
        self._discarded = False

    def stage(self, ref: media_store.MediaRef, data: bytes) -> None:
        if self._discarded or (self._cancel_event is not None and self._cancel_event.is_set()):
            # An abandoned handler got here late: the call is already over.
            raise ActionError("this action has already ended; its media cannot be staged")
        self._dir.mkdir(parents=True, exist_ok=True)
        target = self._dir / f"{uuid.uuid4().hex}-{ref.filename}"
        target.write_bytes(data)
        self._staged.append((ref, target))
        self.remember(ref)

    def stage_copy(self, ref: media_store.MediaRef, source: Path) -> None:
        self.stage(ref, source.read_bytes())

    def remember(self, ref: media_store.MediaRef) -> None:
        """Count a file the call found or made as part of what it reports."""
        if ref not in self.referenced:
            self.referenced.append(ref)

    def stage_meta(self, plugin_id: str, interaction_id: str, data: dict[str, Any]) -> None:
        """Stage a plugin's JSON metadata; a later call replaces the earlier one."""
        if self._discarded or (self._cancel_event is not None and self._cancel_event.is_set()):
            raise ActionError("this action has already ended; its media cannot be staged")
        if not media_store._PLAIN_ID.fullmatch(interaction_id):
            raise ActionError("invalid interaction id for plugin metadata")
        try:
            encoded = media_store.encode_meta(data)
        except (TypeError, ValueError) as exc:
            raise ActionError(f"plugin metadata must be a valid JSON object: {exc}") from None
        self._dir.mkdir(parents=True, exist_ok=True)
        # Unique staged file per call so nested call checkpoints can roll back cleanly.
        filename = f"{uuid.uuid4().hex}-{interaction_id}-{media_store.meta_filename(plugin_id)}"
        target = self._dir / filename
        target.write_bytes(encoded)
        self._metas[(plugin_id, interaction_id)] = target

    def checkpoint(self) -> tuple[int, int, dict[tuple[str, str], Path]]:
        """Capture staging state before a nested plugin call."""
        return (len(self._staged), len(self.referenced), dict(self._metas))

    def rollback(self, mark: tuple[int, int, dict[tuple[str, str], Path]]) -> None:
        """Discard everything staged since ``mark`` (used when a nested call fails)."""
        staged_count, referenced_count, prev_metas = mark
        for _ref, path in self._staged[staged_count:]:
            path.unlink(missing_ok=True)
        for key, path in self._metas.items():
            if prev_metas.get(key) != path:
                path.unlink(missing_ok=True)
        del self._staged[staged_count:]
        del self.referenced[referenced_count:]
        self._metas = dict(prev_metas)

    def read_staged(self, ref: media_store.MediaRef) -> bytes | None:
        """Return bytes of the most recently staged file matching ``ref``."""
        for staged_ref, path in reversed(self._staged):
            if staged_ref == ref and path.is_file():
                return path.read_bytes()
        return None

    def read_staged_meta(self, plugin_id: str, interaction_id: str) -> dict[str, Any] | None:
        """Return a fresh copy of staged metadata for this plugin and interaction."""
        target = self._metas.get((plugin_id, interaction_id))
        if target is None or not target.is_file():
            return None
        return json.loads(target.read_text(encoding="utf-8"))

    def commit(self, world_id: str) -> None:
        """Store every staged file and metadata JSON into the media library."""
        for ref, source in self._staged:
            media_store.store(self._layout, world_id, ref, source.read_bytes())
        for (plugin_id, interaction_id), source in self._metas.items():
            media_store.store_meta_bytes(
                self._layout, world_id, interaction_id, plugin_id, source.read_bytes()
            )

    def discard(self) -> None:
        self._discarded = True
        shutil.rmtree(self._dir, ignore_errors=True)


class MediaSocket:
    """A call's hold on the media library: ``ctx.media``.

    ``reuse`` asks whether output with this content already exists (so a plugin
    may skip its backend); ``put`` hands the library a new file. Both make the
    file part of what the action reports.
    """

    def __init__(
        self, staging: MediaStaging, plugin_id: str, world_id: str, interaction_id: str | None
    ):
        self._staging = staging
        self._plugin_id = plugin_id
        self._world_id = world_id
        self._interaction_id = interaction_id

    def reuse(self, fingerprint: str, extension: str) -> media_store.MediaRef | None:
        """The stored file with this content fingerprint, if one exists.

        The same output made for another interaction of this world counts
        too: a tool-exposed action runs for a fresh interaction every time
        and would otherwise never hit its cache. That file is copied into
        this interaction, so it shows with this round.
        """
        if self._interaction_id is None:
            return None
        layout = self._staging._layout
        ref = media_store.find_existing(
            layout, self._world_id, self._interaction_id, self._plugin_id, fingerprint, extension
        )
        if ref is None:
            elsewhere = media_store.find_in_world(
                layout, self._world_id, self._plugin_id, fingerprint, extension
            )
            if elsewhere is not None:
                ref = media_store.reference(
                    self._plugin_id, self._interaction_id, fingerprint, extension
                )
                self._staging.stage_copy(ref, elsewhere)
                return ref
        if ref is not None:
            self._staging.remember(ref)
        return ref

    def put(
        self, data: bytes, extension: str, *, fingerprint: str | None = None
    ) -> media_store.MediaRef:
        """Stage a file for this round; it is stored when the action succeeds."""
        if self._interaction_id is None:
            raise ActionError("media can only be made for a round the director is writing")
        ref = media_store.reference(
            self._plugin_id,
            self._interaction_id,
            fingerprint or media_store.fingerprint(data),
            extension,
        )
        self._staging.stage(ref, data)
        return ref

    def put_meta(self, data: dict[str, Any]) -> None:
        """Stage this plugin's own JSON metadata for this round; stored on success.

        The host stores and forwards the object without interpreting its fields.
        """
        if self._interaction_id is None:
            raise ActionError("media can only be made for a round the director is writing")
        self._staging.stage_meta(self._plugin_id, self._interaction_id, data)

    def read(self, ref: media_store.MediaRef) -> bytes | None:
        """Read bytes for this plugin's media in this interaction (staged first, then stored)."""
        if self._interaction_id is None or ref.plugin != self._plugin_id:
            return None
        if ref.interaction_id != self._interaction_id:
            return None
        if media_store._plugin_from_filename(ref.filename) != self._plugin_id:
            return None
        staged = self._staging.read_staged(ref)
        if staged is not None:
            return staged
        path = media_store.resolve(
            self._staging._layout, self._world_id, ref.interaction_id, ref.filename
        )
        if path is not None:
            return path.read_bytes()
        return None

    def get_meta(self) -> dict[str, Any] | None:
        """Read this plugin's JSON metadata for this round (staged first, then stored)."""
        if self._interaction_id is None:
            return None
        staged = self._staging.read_staged_meta(self._plugin_id, self._interaction_id)
        if staged is not None:
            return staged
        return media_store.read_meta(
            self._staging._layout, self._world_id, self._interaction_id, self._plugin_id
        )
