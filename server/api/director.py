"""Interaction thread endpoints.

``POST .../director/messages`` starts one interaction (202 + polling, like the
run endpoints); ``GET`` returns the thread derived from the round event
stream. Both run through the interface layer, which takes the per-world lock
and never writes on a read.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from server.api.runs import locks_of, runner_of
from server.api.schemas import (
    DirectorEventPayload,
    DirectorEventsResponse,
    DirectorFilePayload,
    DirectorMessageRequest,
    GenerationResponse,
    MessageErrorPayload,
    ToolPayload,
    error_responses,
)
from server.api.worlds import layout_of
from server.engine.tool_calls import args_label
from server.interface import flow
from server.world import events as ev
from server.world import files, rounds
from server.world.paths import NARRATIVE_FILE

router = APIRouter()


def _change_kind(round_no: int, files: list[DirectorFilePayload]) -> str:
    """The display label: does this change set write the round narrative?"""
    narrative = rounds.round_relative_path(round_no, NARRATIVE_FILE)
    return "narrative" if any(entry.path == narrative for entry in files) else "world"


def _message_error(error: dict) -> MessageErrorPayload:
    cause = error.get("cause")
    message = error.get("message")
    return MessageErrorPayload(
        cause=cause if isinstance(cause, str) else None,
        message=message if isinstance(message, str) else None,
    )


def _files(entries: list[dict]) -> list[DirectorFilePayload]:
    return [DirectorFilePayload(path=entry["path"], op=entry.get("op")) for entry in entries]


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _clip_for_display(value: Any) -> str | None:
    return files.tail_clip(value) if isinstance(value, str) and value else None


def _clip_diff_for_display(value: Any) -> str | None:
    return files.head_clip(value) if isinstance(value, str) and value else None


def _model_call_args(
    events: list[tuple[int, int, dict, str | None]],
) -> dict[tuple[str, int | None, str], dict[str, Any]]:
    lookup: dict[tuple[str, int | None, str], dict[str, Any]] = {}
    for _round_no, _index, event, _node in events:
        if ev.event_type(event) != ev.MODEL_REPLY:
            continue
        for call in event.get("calls") or ():
            call_id = _text(call.get("id"))
            args = call.get("arguments")
            if call_id is not None and isinstance(args, dict):
                lookup[(event["interaction_id"], event.get("step"), call_id)] = args
    return lookup


def _call_content(name: str | None, args: dict[str, Any] | None) -> str | None:
    if not args:
        return None
    if name == "write":
        return _clip_for_display(args.get("content"))
    if name == "edit":
        old = args.get("old")
        new = args.get("new")
        if isinstance(old, str) and isinstance(new, str):
            return _clip_for_display(f"修改前\n{old}\n\n修改后\n{new}")
    return None


def _event(
    round_no: int,
    event: dict,
    node: str | None,
    call_args: dict[tuple[str, int | None, str], dict[str, Any]],
) -> DirectorEventPayload | None:
    ev_type = ev.event_type(event)
    if ev_type == ev.MODEL_REPLY:
        # A plain closing reply is already the terminal ``assistant`` event, and
        # the prose above a write change set is shown on its card: only an
        # intermediate reply with prose of its own needs a line here.
        calls = event.get("calls")
        if not calls:
            return None
        if not (event.get("text") or event.get("reasoning")):
            return None
        if any(call.get("name") in ("write", "edit", "delete") for call in calls):
            return None
    payload = DirectorEventPayload(
        event=ev_type,
        event_id=event["event_id"],
        interaction_id=event["interaction_id"],
        at=event["at"],
        round=event["round"],
        interaction_no=event["interaction_no"] if ev_type == ev.USER else None,
        step=event.get("step"),
        node=node,
        channel=event.get("channel"),
        kind=event.get("kind"),
        text=_text(event.get("text")),
        reasoning=_text(event.get("reasoning")),
        in_reply_to=event.get("in_reply_to"),
    )
    if ev_type in (ev.USER, ev.ASSISTANT, ev.MODEL_REPLY):
        return payload
    if ev_type == ev.CHANGE_SET:
        payload.change_set_id = event["event_id"]
        payload.files = _files(event["files"])
        payload.change_kind = _change_kind(round_no, payload.files)
        payload.warnings = list(event.get("warnings") or ())
        return payload
    if ev_type == ev.TOOL_CALL:
        args = event["args"]
        path = args.get("path")
        name = _text(event["name"])
        full_args = call_args.get((event["interaction_id"], event.get("step"), event["call_id"]))
        payload.tool = ToolPayload(
            call_id=_text(event["call_id"]),
            name=name,
            path=path if isinstance(path, str) else None,
            ok=None,
            # A tool with no path (a plugin's) is labelled by what was asked.
            summary=args_label(args) if not isinstance(path, str) and args else None,
            content=_call_content(name, full_args),
        )
        return payload
    if ev_type == ev.TOOL_RESULT:
        payload.tool = ToolPayload(
            call_id=_text(event["call_id"]),
            name=_text(event.get("name")),
            path=_text(event.get("path")),
            ok=event["ok"],
            summary=_text(event["summary"]),
            # The whole text is in the log; the browser gets what the model got.
            content=_clip_for_display(event.get("content")),
        )
        return payload
    if ev_type == ev.APPROVED:
        payload.change_set_id = event["in_reply_to"]
        payload.decision = "approved"
        payload.files = _files(event["files"])
        payload.change_kind = _change_kind(round_no, payload.files)
        payload.auto = event["auto"]
        return payload
    if ev_type == ev.REJECTED:
        payload.change_set_id = event["in_reply_to"]
        payload.decision = "rejected"
        return payload
    if ev_type == ev.FAILED:
        payload.error = _message_error(event["error"])
        return payload
    if ev_type == ev.MANUAL_EDIT:
        payload.text = _text(event.get("note"))
        payload.files = [
            DirectorFilePayload(
                path=entry["path"],
                op=entry.get("op"),
                diff=_clip_diff_for_display(entry.get("diff")),
            )
            for entry in event["files"]
        ]
        return payload
    return payload


@router.post(
    "/worlds/{world_id}/director/messages",
    status_code=202,
    response_model=GenerationResponse,
    responses=error_responses(404, 409, 422, 503),
)
async def send_message_endpoint(
    request: Request, world_id: str, payload: DirectorMessageRequest
) -> GenerationResponse:
    result = await flow.send_director_message(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        text=payload.text,
    )
    return GenerationResponse(**result)


@router.get(
    "/worlds/{world_id}/director/messages",
    response_model=DirectorEventsResponse,
    responses=error_responses(404, 409, 422),
)
async def messages_endpoint(request: Request, world_id: str) -> DirectorEventsResponse:
    result = await flow.director_thread(layout_of(request), locks_of(request), world_id)
    call_args = _model_call_args(result["events"])
    payloads = [
        _event(round_no, event, node, call_args)
        for round_no, _index, event, node in result["events"]
    ]
    return DirectorEventsResponse(events=[item for item in payloads if item is not None])
