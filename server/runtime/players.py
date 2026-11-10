"""Per-world current player character pointer.

The player character is an interaction choice, not world state: the pointer
lives in the runtime data root, never enters the world Git repository and does
not travel with a copied world directory. A missing, damaged or unsupported
file reads as "no player" with a warning; a damaged file is never overwritten.
"""

from __future__ import annotations

import logging
import threading

from pydantic import BaseModel, ConfigDict, Field

from server.runtime import per_world
from server.runtime.dirs import DataLayout

logger = logging.getLogger(__name__)

PLAYERS_SCHEMA_VERSION = 1

# The players file holds every world, so its read-modify-write must be
# serialized process-wide, not just by the per-world lock.
_write_lock = threading.Lock()


class PlayersFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int = PLAYERS_SCHEMA_VERSION
    players: dict[str, str] = Field(default_factory=dict)

    def player_for(self, world_id: str) -> str | None:
        return self.players.get(world_id)


class PlayersStateError(per_world.StateFileError):
    """The players file exists but cannot be used, so it must not be overwritten."""


def load_players(layout: DataLayout) -> PlayersFile:
    return per_world.load_state(
        layout.players_state_file, PlayersFile, PLAYERS_SCHEMA_VERSION, label="players"
    )


def get_player(layout: DataLayout, world_id: str) -> str | None:
    """The designated player character entity id, or None when unset or unreadable."""
    return load_players(layout).player_for(world_id)


def set_player(layout: DataLayout, world_id: str, entity_id: str | None) -> PlayersFile:
    """Set (or clear) the pointer for one world; refuses a damaged file."""

    def mutate(state: PlayersFile) -> None:
        if entity_id is None:
            state.players.pop(world_id, None)
        else:
            state.players[world_id] = entity_id

    state = per_world.update_state(
        _write_lock,
        layout.players_state_file,
        PlayersFile,
        PLAYERS_SCHEMA_VERSION,
        label="players",
        state_dir=layout.state,
        mutate=mutate,
        error_type=PlayersStateError,
    )
    logger.debug("Player character for world %s set to %s", world_id, entity_id)
    return state
