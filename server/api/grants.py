"""External read grants of one world.

A grant is the author's permission for the model to read one directory outside
the world bundle; it is created on first need and lives in the runtime data
root, never in the world Git repository. The endpoints only manage grants --
reads themselves happen inside the generation loop.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from server.api.schemas import (
    ExternalRootRequest,
    ExternalRootsResponse,
    error_responses,
)
from server.api.worlds import layout_of
from server.interface import flow

router = APIRouter()


@router.get(
    "/worlds/{world_id}/external-roots",
    response_model=ExternalRootsResponse,
    responses=error_responses(404, 422),
)
async def list_external_roots_endpoint(request: Request, world_id: str) -> ExternalRootsResponse:
    result = await flow.external_roots(layout_of(request), world_id)
    return ExternalRootsResponse(**result)


@router.post(
    "/worlds/{world_id}/external-roots",
    response_model=ExternalRootsResponse,
    responses=error_responses(404, 409, 422),
)
async def grant_external_root_endpoint(
    request: Request, world_id: str, payload: ExternalRootRequest
) -> ExternalRootsResponse:
    result = await flow.grant_external_root(layout_of(request), world_id, path=payload.path)
    return ExternalRootsResponse(**result)


@router.delete(
    "/worlds/{world_id}/external-roots",
    response_model=ExternalRootsResponse,
    responses=error_responses(404, 409, 422),
)
async def revoke_external_root_endpoint(
    request: Request, world_id: str, payload: ExternalRootRequest
) -> ExternalRootsResponse:
    result = await flow.revoke_external_root(layout_of(request), world_id, path=payload.path)
    return ExternalRootsResponse(**result)
