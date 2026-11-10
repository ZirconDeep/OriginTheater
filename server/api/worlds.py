"""World endpoints: list, create, open and the workspace pointer.

Each endpoint runs its blocking world and Git work inside a worker thread and
only serializes the response there; creation never changes the pointer.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, Request

from server.api.schemas import (
    CreateWorldRequest,
    WorkspaceResponse,
    WorldListItem,
    WorldListResponse,
    WorldPayload,
    error_responses,
)
from server.engine import session
from server.runtime.dirs import DataLayout
from server.world import rounds, skeleton
from server.world.loader import WorldInfo, list_worlds, load_world
from server.world.world_file import WorldIdentity

logger = logging.getLogger(__name__)

router = APIRouter()


def layout_of(request: Request) -> DataLayout:
    return request.app.state.layout


def world_payload(
    identity: WorldIdentity,
    dir_name: str,
    path: Path,
    *,
    line: str,
    tip: str,
    rounds_count: int | None = None,
) -> WorldPayload:
    """The world payload every endpoint returns, with its effective rounds."""
    return WorldPayload(
        id=identity.id,
        name=identity.name,
        dir_name=dir_name,
        created_at=identity.created_at,
        line=line,
        tip=tip,
        round_count=len(rounds.narrative_rounds(path)) if rounds_count is None else rounds_count,
    )


def _list_item(info: WorldInfo, current_id: str | None) -> WorldListItem:
    identity = info.identity
    return WorldListItem(
        id=identity.id if identity else None,
        name=identity.name if identity else None,
        dir_name=info.dir_name,
        created_at=identity.created_at if identity else None,
        corrupt=info.corrupt,
        corrupt_reason=info.corrupt_reason,
        is_current=bool(identity and identity.id == current_id),
        round_count=len(rounds.narrative_rounds(info.path)),
    )


def _list(layout: DataLayout) -> WorldListResponse:
    current = session.current_world(layout)
    current_id = current.identity.id if current else None
    return WorldListResponse(
        worlds=[_list_item(info, current_id) for info in list_worlds(layout)],
        current_world_id=current_id,
    )


def _create(layout: DataLayout, name: str) -> WorldPayload:
    identity = skeleton.create_world(layout, name)
    logger.info("Created world %s (%s)", identity.name, identity.id)
    info = load_world(layout, identity.id)
    return world_payload(
        info.require_identity(),
        info.dir_name,
        info.path,
        line=info.line or "",
        tip=info.tip or "",
    )


def _open(layout: DataLayout, world_id: str) -> WorldPayload:
    opened = session.open_world(layout, world_id)
    logger.info("Opened world %s on line %s", opened.identity.id, opened.line)
    return world_payload(
        opened.identity, opened.dir_name, opened.path, line=opened.line, tip=opened.tip
    )


def _workspace(layout: DataLayout) -> WorkspaceResponse:
    opened = session.current_world(layout)
    return WorkspaceResponse(
        world=(
            world_payload(
                opened.identity, opened.dir_name, opened.path, line=opened.line, tip=opened.tip
            )
            if opened
            else None
        )
    )


@router.get("/worlds", response_model=WorldListResponse)
async def list_worlds_endpoint(request: Request) -> WorldListResponse:
    return await asyncio.to_thread(_list, layout_of(request))


@router.post(
    "/worlds",
    response_model=WorldPayload,
    status_code=201,
    responses=error_responses(409, 422),
)
async def create_world_endpoint(request: Request, payload: CreateWorldRequest) -> WorldPayload:
    return await asyncio.to_thread(_create, layout_of(request), payload.name)


@router.post(
    "/worlds/{world_id}/open",
    response_model=WorldPayload,
    responses=error_responses(404, 409, 422),
)
async def open_world_endpoint(request: Request, world_id: str) -> WorldPayload:
    return await asyncio.to_thread(_open, layout_of(request), world_id)


@router.get("/workspace", response_model=WorkspaceResponse)
async def workspace_endpoint(request: Request) -> WorkspaceResponse:
    return await asyncio.to_thread(_workspace, layout_of(request))
