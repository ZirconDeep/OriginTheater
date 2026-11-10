"""The world.json identity file."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from server.runtime.fs import write_text_atomic
from server.world.errors import WorldCorrupt
from server.world.paths import WORLD_FILE, WORLD_SCHEMA_VERSION


class WorldIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int = WORLD_SCHEMA_VERSION
    id: str
    name: str
    created_at: str

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        try:
            parsed = UUID(value)
        except ValueError as exc:
            raise ValueError("id must be a UUID") from exc
        if parsed.version != 4:
            raise ValueError("id must be a UUID4")
        return value

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("name must not be empty")
        return value

    @field_validator("created_at")
    @classmethod
    def _validate_created_at(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("created_at must be ISO 8601") from exc
        if parsed.tzinfo is None:
            raise ValueError("created_at must include a timezone")
        return value


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_identity(name: str) -> WorldIdentity:
    return WorldIdentity(id=str(uuid4()), name=name, created_at=utc_now_iso())


def read_world_identity(world_dir: Path) -> WorldIdentity:
    path = world_dir / WORLD_FILE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise WorldCorrupt(
            f"World file is missing or unreadable: {path}", details=str(exc)
        ) from exc
    except ValueError as exc:
        raise WorldCorrupt(f"World file is not valid JSON: {path}", details=str(exc)) from exc
    try:
        identity = WorldIdentity.model_validate(payload)
    except ValidationError as exc:
        raise WorldCorrupt(
            f"World file has an invalid schema: {path}", details=exc.errors()
        ) from exc
    if identity.schema_version != WORLD_SCHEMA_VERSION:
        raise WorldCorrupt(
            f"Unsupported world schema_version {identity.schema_version}",
            details={"supported": WORLD_SCHEMA_VERSION},
        )
    return identity


def write_world_identity(world_dir: Path, identity: WorldIdentity) -> None:
    payload = json.dumps(identity.model_dump(), ensure_ascii=False, indent=2) + "\n"
    write_text_atomic(world_dir / WORLD_FILE, payload)
