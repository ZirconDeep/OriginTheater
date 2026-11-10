"""History endpoints: nodes, lines, rollback, branch, switch and cleanup.

Read endpoints never write a node; the write endpoints run behind the
per-world lock in the interface layer and return the refreshed world payload.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request

from server.api.runs import locks_of, runner_of
from server.api.schemas import (
    BranchesResponse,
    BranchPayload,
    BranchRequest,
    BranchResponse,
    CleanupObjectsPayload,
    CleanupPreviewResponse,
    CleanupResultResponse,
    CommitPayload,
    EditInputRequest,
    EditInputResponse,
    HistoryActionResponse,
    HistoryNodePayload,
    HistoryResponse,
    RollbackRequest,
    SwitchRequest,
    WorldPayload,
    error_responses,
)
from server.api.worlds import layout_of, world_payload
from server.engine.session import OpenedWorld
from server.interface import flow
from server.world import git
from server.world import views as vw

router = APIRouter()


def _iso(at: int) -> str:
    """Render a commit time."""
    return datetime.fromtimestamp(at, tz=UTC).isoformat()


def _commit(commit: git.CommitInfo | vw.GraphNode) -> CommitPayload:
    return CommitPayload(
        sha=commit.sha, short=commit.sha[:8], subject=commit.subject, at=_iso(commit.at)
    )


def _node(node: vw.GraphNode) -> HistoryNodePayload:
    return HistoryNodePayload(
        **_commit(node).model_dump(),
        parents=list(node.parents),
        tips=list(node.tips),
        branch_point=node.branch_point,
    )


def _lines(branches, current: str) -> list[BranchPayload]:
    return [BranchPayload(name=name, tip=tip, current=name == current) for name, tip in branches]


def _world_payload(
    opened: OpenedWorld, line: str, tip: str, *, rounds_count: int | None = None
) -> WorldPayload:
    return world_payload(
        opened.identity, opened.dir_name, opened.path, line=line, tip=tip, rounds_count=rounds_count
    )


def _action(result: dict) -> HistoryActionResponse:
    return HistoryActionResponse(
        world=_world_payload(
            result["opened"], result["line"], result["tip"], rounds_count=result.get("rounds")
        ),
        line=result["line"],
        tip=result["tip"],
    )


@router.get(
    "/worlds/{world_id}/history",
    response_model=HistoryResponse,
    responses=error_responses(404, 409, 422),
)
async def history_endpoint(request: Request, world_id: str) -> HistoryResponse:
    result = await flow.history_view(layout_of(request), locks_of(request), world_id)
    opened = result["opened"]
    graph = result["graph"]
    return HistoryResponse(
        world=_world_payload(opened, opened.line, opened.tip, rounds_count=result.get("rounds")),
        current_line=opened.line,
        lines=_lines(graph.lines, opened.line),
        nodes=[_node(node) for node in graph.nodes],
    )


@router.get(
    "/worlds/{world_id}/branches",
    response_model=BranchesResponse,
    responses=error_responses(404, 409, 422),
)
async def branches_endpoint(request: Request, world_id: str) -> BranchesResponse:
    result = await flow.lines(layout_of(request), locks_of(request), world_id)
    opened = result["opened"]
    return BranchesResponse(
        world=_world_payload(opened, opened.line, opened.tip, rounds_count=result.get("rounds")),
        current_line=opened.line,
        lines=_lines(result["lines"], opened.line),
    )


@router.post(
    "/worlds/{world_id}/history/rollback",
    response_model=HistoryActionResponse,
    responses=error_responses(404, 409, 422),
)
async def rollback_endpoint(
    request: Request, world_id: str, payload: RollbackRequest
) -> HistoryActionResponse:
    result = await flow.rollback(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        node_sha=payload.node_sha,
    )
    return _action(result)


@router.post(
    "/worlds/{world_id}/history/edit-input",
    status_code=202,
    response_model=EditInputResponse,
    responses=error_responses(404, 409, 422),
)
async def edit_input_endpoint(
    request: Request, world_id: str, payload: EditInputRequest
) -> EditInputResponse:
    result = await flow.edit_input(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        node_sha=payload.node_sha,
        text=payload.text,
    )
    return EditInputResponse(
        world=_world_payload(
            result["opened"],
            result["line"],
            result["tip"],
            rounds_count=result.get("rounds"),
        ),
        line=result["line"],
        tip=result["tip"],
        round=result["round"],
    )


@router.post(
    "/worlds/{world_id}/history/branch",
    response_model=BranchResponse,
    responses=error_responses(404, 409, 422),
)
async def branch_endpoint(
    request: Request, world_id: str, payload: BranchRequest
) -> BranchResponse:
    result = await flow.branch_line(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        node_sha=payload.node_sha,
        name=payload.name,
    )
    action = _action(result)
    return BranchResponse(**action.model_dump())


@router.post(
    "/worlds/{world_id}/history/switch",
    response_model=HistoryActionResponse,
    responses=error_responses(404, 409, 422),
)
async def switch_endpoint(
    request: Request, world_id: str, payload: SwitchRequest
) -> HistoryActionResponse:
    result = await flow.switch_line(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        line=payload.line,
    )
    return _action(result)


@router.get(
    "/worlds/{world_id}/history/gc",
    response_model=CleanupPreviewResponse,
    responses=error_responses(404, 409, 422),
)
async def cleanup_preview_endpoint(request: Request, world_id: str) -> CleanupPreviewResponse:
    result = await flow.cleanup_preview(layout_of(request), locks_of(request), world_id)
    summary = result["summary"]
    return CleanupPreviewResponse(
        objects=CleanupObjectsPayload(
            count=summary.count, bytes=summary.bytes, types=summary.type_counts
        ),
        commits=[_commit(commit) for commit in summary.commits],
    )


@router.post(
    "/worlds/{world_id}/history/gc",
    response_model=CleanupResultResponse,
    responses=error_responses(404, 409, 422),
)
async def cleanup_run_endpoint(request: Request, world_id: str) -> CleanupResultResponse:
    result = await flow.cleanup_run(
        layout_of(request), runner_of(request), locks_of(request), world_id
    )
    stats = result["stats"]
    return CleanupResultResponse(
        pruned_objects=len(stats.pruned_objects),
        bytes_freed=stats.bytes_freed,
        packs_before=stats.packs_before,
        packs_after=stats.packs_after,
        loose_objects_before=stats.loose_objects_before,
        loose_objects_after=stats.loose_objects_after,
    )
