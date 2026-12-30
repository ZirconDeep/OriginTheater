"""Endpoints for manual creative edits and external working-tree changes."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from server.api.runs import locks_of, runner_of
from server.api.schemas import (
    CommitManualChangesRequest,
    CommitManualChangesResponse,
    DeleteWorldFileRequest,
    DeleteWorldFileResponse,
    DiscardManualChangesRequest,
    DiscardManualChangesResponse,
    ManualChangesResponse,
    WorldFileResponse,
    WriteWorldFileRequest,
    WriteWorldFileResponse,
    error_responses,
)
from server.api.worlds import layout_of
from server.interface import manual as manual_flow

router = APIRouter()


@router.get(
    "/worlds/{world_id}/changes",
    response_model=ManualChangesResponse,
    responses=error_responses(404, 409, 422),
)
async def list_changes_endpoint(request: Request, world_id: str) -> ManualChangesResponse:
    result = await manual_flow.list_changes(
        layout_of(request), runner_of(request), locks_of(request), world_id
    )
    return ManualChangesResponse(**result)


@router.post(
    "/worlds/{world_id}/changes/commit",
    response_model=CommitManualChangesResponse,
    responses=error_responses(404, 409, 422),
)
async def commit_changes_endpoint(
    request: Request, world_id: str, payload: CommitManualChangesRequest
) -> CommitManualChangesResponse:
    result = await manual_flow.commit_changes(
        layout_of(request), runner_of(request), locks_of(request), world_id, note=payload.note
    )
    return CommitManualChangesResponse(**result)


@router.post(
    "/worlds/{world_id}/changes/discard",
    response_model=DiscardManualChangesResponse,
    responses=error_responses(404, 409, 422),
)
async def discard_changes_endpoint(
    request: Request, world_id: str, payload: DiscardManualChangesRequest
) -> DiscardManualChangesResponse:
    result = await manual_flow.discard_changes(
        layout_of(request), runner_of(request), locks_of(request), world_id, paths=payload.paths
    )
    return DiscardManualChangesResponse(**result)


@router.get(
    "/worlds/{world_id}/files",
    response_model=WorldFileResponse,
    responses=error_responses(404, 409, 422),
)
async def read_world_file_endpoint(
    request: Request, world_id: str, path: str = Query(min_length=1)
) -> WorldFileResponse:
    result = await manual_flow.read_file(
        layout_of(request), locks_of(request), world_id, path=path
    )
    return WorldFileResponse(**result)


@router.put(
    "/worlds/{world_id}/files",
    response_model=WriteWorldFileResponse,
    responses=error_responses(404, 409, 422),
)
async def write_world_file_endpoint(
    request: Request, world_id: str, payload: WriteWorldFileRequest
) -> WriteWorldFileResponse:
    result = await manual_flow.write_file(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        path=payload.path,
        content=payload.content,
        before_sha256=payload.before_sha256,
    )
    return WriteWorldFileResponse(**result)


@router.delete(
    "/worlds/{world_id}/files",
    response_model=DeleteWorldFileResponse,
    responses=error_responses(404, 409, 422),
)
async def delete_world_file_endpoint(
    request: Request, world_id: str, payload: DeleteWorldFileRequest
) -> DeleteWorldFileResponse:
    result = await manual_flow.delete_file(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        path=payload.path,
    )
    return DeleteWorldFileResponse(**result)
