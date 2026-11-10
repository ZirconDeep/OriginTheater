"""Per-world interaction mode: immersive or creative.

The mode is an interaction preference, not world state: switching it never
creates a narrative node, so it lives in the runtime data root rather than in
the world Git repository.
"""

from __future__ import annotations

import logging
import threading

from pydantic import BaseModel, ConfigDict, Field, field_validator

from server.runtime import per_world
from server.runtime.dirs import DataLayout

logger = logging.getLogger(__name__)

MODES_SCHEMA_VERSION = 1
DEFAULT_MODE = "immersive"
MODES = ("immersive", "creative")

# The modes file holds every world, so its read-modify-write must be
# serialized process-wide, not just by the per-world lock.
_write_lock = threading.Lock()


class ModesFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int = MODES_SCHEMA_VERSION
    modes: dict[str, str] = Field(default_factory=dict)

    @field_validator("modes")
    @classmethod
    def _validate_modes(cls, value: dict[str, str]) -> dict[str, str]:
        for world_id, mode in value.items():
            if not world_id or mode not in MODES:
                raise ValueError(f"unsupported mode entry for {world_id!r}")
        return value

    def mode_for(self, world_id: str) -> str:
        return self.modes.get(world_id, DEFAULT_MODE)


class ModesStateError(per_world.StateFileError):
    """The modes file exists but cannot be used, so it must not be overwritten."""


def load_modes(layout: DataLayout) -> ModesFile:
    return per_world.load_state(
        layout.modes_state_file, ModesFile, MODES_SCHEMA_VERSION, label="modes"
    )


def get_mode(layout: DataLayout, world_id: str) -> str:
    return load_modes(layout).mode_for(world_id)


def set_mode(layout: DataLayout, world_id: str, mode: str) -> ModesFile:
    if mode not in MODES:
        raise ValueError(f"unsupported mode {mode!r}")

    def mutate(state: ModesFile) -> None:
        state.modes[world_id] = mode

    state = per_world.update_state(
        _write_lock,
        layout.modes_state_file,
        ModesFile,
        MODES_SCHEMA_VERSION,
        label="modes",
        state_dir=layout.state,
        mutate=mutate,
        error_type=ModesStateError,
    )
    logger.debug("Mode for world %s stored as %s", world_id, mode)
    return state
