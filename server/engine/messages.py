"""The messages the model sees, built from the interaction's log events.

The live loop and the replay both go through these functions, so the sequence
an interaction shows the model never depends on which path built it.
"""

from __future__ import annotations

from collections.abc import Sequence

from server.engine.interaction import LoopState
from server.llm import prompts
from server.llm.client import assistant_message
from server.world import events as ev
from server.world import files


def result_message(tool_result: dict) -> dict:
    """The tool message for one staged ``tool_result`` event.

    One function for the live loop and the replay, so the message the model
    sees never depends on which path built it. A successful read or list with
    nothing to show says what it did instead of returning an empty result.
    The log keeps a plugin's whole text; here it is cut to its end within the
    read limit. A built-in result is already a page the tool chose.
    """
    content = tool_result.get("content")
    error = tool_result.get("error")
    message_content = files.ReadToolResult(
        ok=bool(tool_result.get("ok")),
        summary=str(tool_result.get("summary") or ""),
        content=content if isinstance(content, str) else None,
        error=str(error) if error else None,
    ).model_text()
    if "__" in str(tool_result.get("name") or ""):
        message_content = files.tail_clip(message_content)
    return {
        "role": "tool",
        "tool_call_id": str(tool_result.get("call_id") or ""),
        "content": message_content,
    }


def reorder_step_tool_messages(messages: list[dict], start: int, call_ids: Sequence[str]) -> None:
    """Order the contiguous ``tool`` messages starting at ``start`` to match ``call_ids``."""
    if not call_ids or start >= len(messages):
        return
    end = start
    while end < len(messages) and messages[end].get("role") == "tool":
        end += 1
    if end - start <= 1:
        return
    order = {call_id: idx for idx, call_id in enumerate(call_ids)}
    messages[start:end] = sorted(
        messages[start:end],
        key=lambda msg: order.get(str(msg.get("tool_call_id") or ""), len(order)),
    )


def replay(events: Sequence[dict], state: LoopState) -> None:
    """Rebuild the loop's message history from the log (no file operations).

    Only what the live loop actually showed the model is replayed: the tool
    result of every call and each applied change set. Nothing is re-executed.
    """
    change_sets = {
        str(event.get("event_id")): event
        for event in events
        if ev.event_type(event) == ev.CHANGE_SET
    }
    applied_count = 0
    pending_tool_start: int | None = None
    pending_call_ids: list[str] = []

    for event in events:
        ev_type = ev.event_type(event)
        if ev_type == ev.MODEL_REPLY:
            if pending_tool_start is not None:
                reorder_step_tool_messages(state.messages, pending_tool_start, pending_call_ids)
            calls = event.get("calls")
            state.messages.append(assistant_message(str(event.get("raw") or ""), calls))
            pending_tool_start = len(state.messages)
            pending_call_ids = (
                [str(call.get("id") or "") for call in calls if isinstance(call, dict)]
                if isinstance(calls, list)
                else []
            )
        elif ev_type == ev.TOOL_RESULT:
            state.messages.append(result_message(event))
        elif ev_type == ev.APPROVED:
            if pending_tool_start is not None:
                reorder_step_tool_messages(state.messages, pending_tool_start, pending_call_ids)
                pending_tool_start = None
                pending_call_ids = []
            change_set_id = str(event.get("in_reply_to"))
            change_set = change_sets.get(change_set_id, {})
            applied = ev.change_set_ops(change_set)
            applied_count += 1
            state.messages.append(
                prompts.change_set_message(
                    index=applied_count,
                    status="applied",
                    paths=[file.path for file in applied],
                )
            )
            for file in applied:
                state.applied[file.path] = file
            state.approved_change_sets = applied_count
    if pending_tool_start is not None:
        reorder_step_tool_messages(state.messages, pending_tool_start, pending_call_ids)
    steps = [int(event.get("step") or 0) for event in events if isinstance(event.get("step"), int)]
    state.step = (max(steps) if steps else -1) + 1
    seqs = [int(event.get("seq") or 0) for event in events if isinstance(event.get("seq"), int)]
    state.seq = (max(seqs) if seqs else 0) + 1
    if events:
        state.last_event_id = str(events[-1].get("event_id") or "") or None
