"""World errors mapped to the unified API error structure."""

from __future__ import annotations

from server.errors import AppError


class WorldError(AppError):
    """Base class for world-layer errors."""


class WorldNotFound(WorldError):
    status_code = 404
    code = "world_not_found"


class WorldCorrupt(WorldError):
    status_code = 409
    code = "world_corrupt"


class WorldNameConflict(WorldError):
    status_code = 409
    code = "world_name_conflict"


class InvalidWorldName(WorldError):
    status_code = 422
    code = "invalid_world_name"


class WorkspaceInconsistent(WorldError):
    """The world working tree differs from its current Git node."""

    status_code = 500
    code = "workspace_inconsistent"


class EffectFailed(WorldError):
    """An effect transaction failed and the world was restored."""

    status_code = 500
    code = "effect_failed"
