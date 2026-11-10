"""World tree and player character endpoints.

All world and Git work runs in worker threads behind the per-world lock. Both
endpoints are read-only for the world: the player pointer lives in runtime
state, and world-state changes go through the director conversation.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from server.api.runs import locks_of, runner_of
from server.api.schemas import (
    PlayerRequest,
    PlayerResponse,
    TreeConceptPayload,
    WorldTreeResponse,
    error_responses,
)
from server.api.worlds import layout_of
from server.interface import flow

router = APIRouter()


@router.get(
    "/worlds/{world_id}/tree",
    response_model=WorldTreeResponse,
    responses=error_responses(404, 409, 422),
)
async def tree_endpoint(request: Request, world_id: str) -> WorldTreeResponse:
    result = await flow.world_tree(layout_of(request), locks_of(request), world_id)
    return WorldTreeResponse(
        index=result["index"],
        concepts=[
            TreeConceptPayload(
                path=concept.path,
                type=concept.type,
                title=concept.title,
                description=concept.description,
                raw=concept.raw,
                entity=concept.entity,
                invalid=concept.invalid,
            )
            for concept in result["concepts"]
        ],
        player_entity=result["player_entity"],
    )


@router.post(
    "/worlds/{world_id}/player",
    response_model=PlayerResponse,
    responses=error_responses(404, 409, 422),
)
async def player_endpoint(
    request: Request, world_id: str, payload: PlayerRequest
) -> PlayerResponse:
    result = await flow.choose_player(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        player_entity=payload.player_entity,
    )
    return PlayerResponse(**result)
