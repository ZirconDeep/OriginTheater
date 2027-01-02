"""Update check, staging and restart handoff endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request

from server.api.schemas import (
    UpdateApplyResponse,
    UpdateStatusResponse,
    error_responses,
)
from server.runtime.updater import UpdateManager

router = APIRouter(prefix="/updates")


def updater_of(request: Request) -> UpdateManager:
    return request.app.state.updater


@router.get("", response_model=UpdateStatusResponse)
async def get_update_status(request: Request) -> UpdateStatusResponse:
    return UpdateStatusResponse.model_validate(updater_of(request).snapshot())


@router.post(
    "/check",
    response_model=UpdateStatusResponse,
    responses=error_responses(409, 502),
)
async def check_updates(request: Request) -> UpdateStatusResponse:
    snapshot = await updater_of(request).check()
    return UpdateStatusResponse.model_validate(snapshot)


@router.post(
    "/stage",
    status_code=202,
    response_model=UpdateStatusResponse,
    responses=error_responses(409),
)
async def stage_update(request: Request) -> UpdateStatusResponse:
    snapshot = updater_of(request).start_stage()
    return UpdateStatusResponse.model_validate(snapshot)


@router.delete(
    "/stage",
    response_model=UpdateStatusResponse,
    responses=error_responses(409),
)
async def cancel_or_discard_stage(request: Request) -> UpdateStatusResponse:
    snapshot = await updater_of(request).cancel_or_discard()
    return UpdateStatusResponse.model_validate(snapshot)


@router.post(
    "/apply",
    status_code=202,
    response_model=UpdateApplyResponse,
    responses=error_responses(409),
)
async def apply_update(request: Request) -> UpdateApplyResponse:
    result = updater_of(request).request_apply()
    return UpdateApplyResponse.model_validate(result)


@router.delete("/result", response_model=UpdateStatusResponse)
async def dismiss_update_result(request: Request) -> UpdateStatusResponse:
    snapshot = updater_of(request).dismiss_result()
    return UpdateStatusResponse.model_validate(snapshot)
