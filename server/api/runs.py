"""Run endpoints: start, decide, cancel and read the current interaction.

All world and Git work runs in worker threads; the interface layer takes the
per-world lock for each state transition. Starting an interaction or approving
a change set returns 202 and the frontend polls ``GET .../run``; rejecting
returns 200 because it also commits the interaction.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from server.api.schemas import (
    ApproveResponse,
    CancelResponse,
    ChangeSetPayload,
    DecisionPayload,
    FailurePayload,
    GenerateRequest,
    GenerationResponse,
    LivePayload,
    RejectResponse,
    RunStateResponse,
    error_responses,
)
from server.api.worlds import layout_of
from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.interface import flow
from server.world import events as ev

router = APIRouter()

_PHASES = {"thinking", "tools", "waiting", "finalizing"}


def runner_of(request: Request) -> GenerationRunner:
    return request.app.state.generation


def locks_of(request: Request) -> WorldLocks:
    return request.app.state.world_locks


def _failure(record: dict | None) -> FailurePayload | None:
    if record is None:
        return None
    error = record.get("error") if isinstance(record.get("error"), dict) else {}
    return FailurePayload(
        interaction_id=record.get("interaction_id"),
        cause=error.get("cause"),
        message=error.get("message"),
        failure_phase=record.get("phase"),
        at=record.get("at"),
        round=record.get("round"),
    )


def _decision(record: dict | None) -> DecisionPayload | None:
    if record is None:
        return None
    decision_type = ev.event_type(record)
    if decision_type not in (ev.APPROVED, ev.REJECTED):
        return None
    return DecisionPayload(
        change_set_id=str(record.get("in_reply_to")),
        interaction_id=record.get("interaction_id"),
        decision=decision_type,
        at=record.get("at"),
        auto=record.get("auto") if decision_type == ev.APPROVED else None,
    )


@router.post(
    "/worlds/{world_id}/generations",
    status_code=202,
    response_model=GenerationResponse,
    responses=error_responses(404, 409, 422, 503),
)
async def generate_endpoint(
    request: Request, world_id: str, payload: GenerateRequest
) -> GenerationResponse:
    result = await flow.generate(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        trigger=payload.trigger.model_dump(),
    )
    return GenerationResponse(**result)


@router.post(
    "/worlds/{world_id}/change-sets/{change_set_id}/approve",
    status_code=202,
    response_model=ApproveResponse,
    responses=error_responses(404, 409, 422, 500),
)
async def approve_endpoint(request: Request, world_id: str, change_set_id: str) -> ApproveResponse:
    result = await flow.approve(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        change_set_id=change_set_id,
    )
    return ApproveResponse(**result)


@router.post(
    "/worlds/{world_id}/change-sets/{change_set_id}/reject",
    response_model=RejectResponse,
    responses=error_responses(404, 409, 422, 500),
)
async def reject_endpoint(request: Request, world_id: str, change_set_id: str) -> RejectResponse:
    result = await flow.reject(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        change_set_id=change_set_id,
    )
    return RejectResponse(**result)


@router.post(
    "/worlds/{world_id}/interactions/current/cancel",
    response_model=CancelResponse,
    responses=error_responses(404, 409, 422),
)
async def cancel_endpoint(request: Request, world_id: str, response: Response) -> CancelResponse:
    """Cancel the interaction.

    202 means "cancellation requested, the task is still finishing"; 200 means
    the interaction was already waiting and is settled synchronously.
    """
    result = await flow.cancel(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
    )
    if result.get("cancelling"):
        response.status_code = 202
    return CancelResponse(**result)


@router.get(
    "/worlds/{world_id}/run",
    response_model=RunStateResponse,
    responses=error_responses(404, 409, 422),
)
async def run_endpoint(request: Request, world_id: str) -> RunStateResponse:
    result = await flow.current(layout_of(request), runner_of(request), locks_of(request), world_id)
    phase = result["phase"] if result["phase"] in _PHASES else None
    return RunStateResponse(
        mode=result["mode"],
        rev=result["rev"],
        busy=result["busy"],
        cancelling=result["cancelling"],
        interaction_id=result["interaction_id"],
        channel=result["channel"],
        round=result["round"],
        phase=phase,
        step=result["step"],
        live=LivePayload(**result["live"]) if result["live"] is not None else None,
        pending_change_set=(
            ChangeSetPayload(**result["pending_change_set"])
            if result["pending_change_set"] is not None
            else None
        ),
        last_decision=_decision(result["last_decision"]),
        last_failure=_failure(result["last_failure"]),
        manual_changes_count=result["manual_changes_count"],
        manual_changes_sig=result["manual_changes_sig"],
    )
