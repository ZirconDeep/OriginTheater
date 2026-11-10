"""Mode endpoint: read and switch a world's interaction mode."""

from __future__ import annotations

from fastapi import APIRouter, Request

from server.api.runs import locks_of, runner_of
from server.api.schemas import ModeRequest, ModeResponse, error_responses
from server.api.worlds import layout_of
from server.interface import flow

router = APIRouter()


@router.post(
    "/worlds/{world_id}/mode",
    response_model=ModeResponse,
    responses=error_responses(404, 409, 422),
)
async def switch_mode_endpoint(
    request: Request, world_id: str, payload: ModeRequest
) -> ModeResponse:
    result = await flow.switch_mode(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        mode=payload.mode,
    )
    return ModeResponse(**result)
