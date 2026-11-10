"""Workspace state: the current world and current line pointers."""

from __future__ import annotations

import json
import logging

from pydantic import BaseModel, ConfigDict, ValidationError

from server.runtime.dirs import DataLayout
from server.runtime.fs import read_json, write_text_atomic

logger = logging.getLogger(__name__)

WORKSPACE_SCHEMA_VERSION = 1


class WorkspaceState(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int = WORKSPACE_SCHEMA_VERSION
    current_world_id: str | None = None
    current_line: str | None = None

    @classmethod
    def empty(cls) -> WorkspaceState:
        return cls()


def load_workspace(layout: DataLayout) -> WorkspaceState:
    path = layout.workspace_state_file
    payload, reason = read_json(path)
    if reason is not None:
        if reason != "missing":
            logger.warning("Ignoring unreadable workspace state %s: %s", path, reason)
        return WorkspaceState.empty()
    try:
        state = WorkspaceState.model_validate(payload)
    except ValidationError as exc:
        logger.warning("Ignoring unreadable workspace state %s: %s", path, exc)
        return WorkspaceState.empty()
    if state.schema_version != WORKSPACE_SCHEMA_VERSION:
        logger.warning(
            "Ignoring workspace state with unsupported schema_version %s",
            state.schema_version,
        )
        return WorkspaceState.empty()
    return state


def save_workspace(layout: DataLayout, state: WorkspaceState) -> None:
    layout.state.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state.model_dump(), ensure_ascii=False, indent=2) + "\n"
    write_text_atomic(layout.workspace_state_file, payload)
