"""Per-world external read grants.

The author may let a world read files outside its bundle. A grant is one
resolved absolute directory; it is a local permission, never world state, so
it lives under ``data/state`` and never enters the world Git repository. The
default is empty: without a grant the model cannot address anything outside
the world. Grants are read-only by construction -- write, edit and delete
still reject every external path.

A grant is created on first need: the model tries an absolute path, the read
is refused with a message naming the directory, the author grants that
directory, and the next interaction can read it.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from server.runtime import per_world
from server.runtime.dirs import DataLayout

logger = logging.getLogger(__name__)

GRANTS_SCHEMA_VERSION = 1

# The grants file holds every world, so its read-modify-write must be
# serialized process-wide, not just by the per-world lock.
_write_lock = threading.Lock()


class GrantsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int = GRANTS_SCHEMA_VERSION
    grants: dict[str, list[str]] = Field(default_factory=dict)

    def roots_for(self, world_id: str) -> tuple[Path, ...]:
        return tuple(Path(path) for path in self.grants.get(world_id, ()))


class GrantsStateError(per_world.StateFileError):
    """The grants file exists but cannot be used, so it must not be overwritten."""


class InvalidGrant(ValueError):
    """The author named a path that cannot be a read grant."""


def load_grants(layout: DataLayout) -> GrantsFile:
    return per_world.load_state(
        layout.grants_state_file, GrantsFile, GRANTS_SCHEMA_VERSION, label="grants"
    )


def roots_for(layout: DataLayout, world_id: str) -> tuple[Path, ...]:
    """The granted read roots of one world; empty when nothing is granted."""
    return load_grants(layout).roots_for(world_id)


def resolve_grant(layout: DataLayout, raw: str) -> Path:
    """Validate an author-supplied directory and return its resolved path.

    Only an existing directory outside the runtime data root may be granted:
    the data root holds every world, the prompts and the model credentials, so
    both granting it and granting a parent of it are refused.
    """
    text = raw.strip()
    if not text:
        raise InvalidGrant("the path must not be empty")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        raise InvalidGrant("the path must be absolute")
    try:
        resolved = candidate.resolve()
    except (OSError, ValueError) as exc:
        raise InvalidGrant(f"the path cannot be resolved: {exc}") from exc
    if not resolved.is_dir():
        raise InvalidGrant("the path must be an existing directory")
    data_root = layout.root.resolve()
    if resolved == data_root or resolved.is_relative_to(data_root):
        raise InvalidGrant("the runtime data directory cannot be granted")
    if data_root.is_relative_to(resolved):
        raise InvalidGrant("a directory containing the runtime data directory cannot be granted")
    return resolved


def add_grant(layout: DataLayout, world_id: str, raw: str) -> tuple[str, ...]:
    """Grant one directory to a world; adding an existing grant is a no-op."""
    resolved = resolve_grant(layout, raw)
    stored = resolved.as_posix()

    def same(entry: str) -> bool:
        # Windows paths are case-insensitive; the stored form is a POSIX path.
        return Path(entry) == resolved

    def mutate(state: GrantsFile) -> None:
        current = state.grants.setdefault(world_id, [])
        if not any(same(entry) for entry in current):
            current.append(stored)

    state = per_world.update_state(
        _write_lock,
        layout.grants_state_file,
        GrantsFile,
        GRANTS_SCHEMA_VERSION,
        label="grants",
        state_dir=layout.state,
        mutate=mutate,
        error_type=GrantsStateError,
    )
    logger.info("Granted external read %s to world %s", stored, world_id)
    return tuple(state.grants.get(world_id, ()))


def remove_grant(layout: DataLayout, world_id: str, raw: str) -> tuple[str, ...]:
    """Revoke one grant; the path must still be absolute but may be gone."""
    text = raw.strip()
    if not text:
        raise InvalidGrant("the path must not be empty")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        raise InvalidGrant("the path must be absolute")
    try:
        resolved = candidate.resolve()
    except (OSError, ValueError) as exc:
        raise InvalidGrant(f"the path cannot be resolved: {exc}") from exc

    def mutate(state: GrantsFile) -> None:
        current = state.grants.get(world_id, [])
        kept = [entry for entry in current if Path(entry) != resolved]
        if kept:
            state.grants[world_id] = kept
        else:
            state.grants.pop(world_id, None)

    state = per_world.update_state(
        _write_lock,
        layout.grants_state_file,
        GrantsFile,
        GRANTS_SCHEMA_VERSION,
        label="grants",
        state_dir=layout.state,
        mutate=mutate,
        error_type=GrantsStateError,
    )
    logger.info("Revoked external read %s from world %s", resolved.as_posix(), world_id)
    return tuple(state.grants.get(world_id, ()))
