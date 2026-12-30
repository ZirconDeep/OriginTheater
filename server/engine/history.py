"""Same-round history: project completed interactions into raw model messages.

History is derived from the current round's ``director.jsonl`` only. Each
completed interaction is projected to exactly what the model saw: its current
input tail ``T`` rebuilt from the user event's frozen fields, every
``model_reply`` / ``tool_result`` / approved change-set feedback, and — for a
non-assistant terminal — one ephemeral engine outcome message.

Budget metric: the length of each message's compact JSON serialisation
(``json.dumps(message, ensure_ascii=False, separators=(",", ":"))``). The
newest-to-oldest whole interactions that fit are kept (contiguous newest
suffix); once an older interaction does not fit the selection stops. The
eviction note is ephemeral, is not counted against the budget and is never
written to the log or replayed as stored history.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from server.engine import messages
from server.engine.interaction import LoopState
from server.llm import prompt_tree
from server.llm.preset import HistoryNode
from server.world import events as ev
from server.world import files, rounds
from server.world.paths import DIRECTOR_LOG_FILE


def message_chars(message: dict) -> int:
    """The deterministic budget cost of one projected message."""
    return len(json.dumps(message, ensure_ascii=False, separators=(",", ":")))


@dataclass
class HistorySelection:
    messages: list[dict] = field(default_factory=list)
    # Interactions kept in the direct context.
    included: int = 0
    # Completed interactions evicted by the budget.
    evicted: int = 0
    # Completed interactions of the round (excluding the current one).
    completed: int = 0
    # Budget cost of the retained messages (the note is not counted).
    chars: int = 0
    enabled: bool = True
    budget: int | None = None


def outcome_message(terminal: dict) -> dict:
    """The synthetic closing outcome for a rejected or failed interaction."""
    event_type = ev.event_type(terminal)
    if event_type == ev.REJECTED:
        status = "rejected"
        detail = "本次交互被作者拒绝，待批准的变更集没有应用"
    else:
        phase = terminal["phase"]
        cause = terminal["error"]["cause"]
        if phase == "cancelled":
            status = "cancelled"
            detail = "本次交互已取消"
        else:
            status = "failed"
            detail = f"本次交互失败（{cause}，阶段 {phase}）"
    return {
        "role": "user",
        "content": (
            f'<engine_outcome status="{status}">\n'
            f"{detail}，未以普通助手回复结束；未应用的变更集没有生效。\n"
            "</engine_outcome>"
        ),
    }


def _close_unanswered_calls(projected: list[dict], *, status: str) -> list[dict]:
    """Answer tool calls skipped by cancellation/failure so the transcript stays valid."""
    closed: list[dict] = []
    index = 0
    while index < len(projected):
        message = projected[index]
        closed.append(message)
        index += 1
        tool_calls = message.get("tool_calls") if message.get("role") == "assistant" else None
        if not tool_calls:
            continue
        answered: set[str] = set()
        while index < len(projected) and projected[index].get("role") == "tool":
            tool_msg = projected[index]
            closed.append(tool_msg)
            answered.add(tool_msg["tool_call_id"])
            index += 1
        for call in tool_calls:
            call_id = call["id"]
            if call_id not in answered:
                closed.append({"role": "tool", "tool_call_id": call_id, "content": status})
    return closed


def _neutralize_tag(text: str, tag: str) -> str:
    return re.sub(
        rf"<\s*(/?)\s*{tag}\b",
        lambda match: f"&lt;{match.group(1)}{tag}",
        text,
        flags=re.IGNORECASE,
    )


def manual_edit_message(event: dict) -> dict:
    """Project an in-round ``manual_edit`` event as a user-role history block."""
    lines = [
        "作者在本轮对话期间手动修改了以下世界文件"
        "（已提交生效；轮初快照未重写，请以以下改动和最新世界文件为准）："
    ]
    note = event.get("note")
    if isinstance(note, str) and note.strip():
        lines.append(f"备注：{_neutralize_tag(note.strip(), 'manual_edit')}")
    for item in event.get("files") or ():
        path = str(item.get("path") or "")
        op = str(item.get("op") or "update")
        # The log keeps the whole diff; history carries its head so one long
        # body cannot evict every other interaction from the budget.
        diff = _neutralize_tag(files.head_clip(str(item.get("diff") or "")), "manual_edit")
        lines.append("")
        lines.append(f"[{op}] {_neutralize_tag(path, 'manual_edit')}")
        if diff:
            lines.append(diff)
    body = "\n".join(lines)
    return {"role": "user", "content": f"<manual_edit>\n{body}\n</manual_edit>"}


def project_interaction(events: Sequence[dict]) -> list[dict]:
    """One completed interaction as the raw messages the model saw.

    The current input tail is rebuilt from the user event's stored dynamic
    values (mode, player, player_action, text) through the one renderer; the
    interaction's own messages are replayed with a fresh change-set counter,
    never mutating the live loop state. Non-assistant terminals close any
    unanswered tool calls and append the synthetic outcome message; normal
    assistant terminals get none. An in-round manual edit projects as one
    ``<manual_edit>`` user block carrying its unified diffs.
    """
    if len(events) == 1 and ev.event_type(events[0]) == ev.MANUAL_EDIT:
        return [manual_edit_message(events[0])]
    projected: list[dict] = []
    user = ev.first_user_of(events)
    if user is not None:
        projected.append(
            prompt_tree.input_message(
                mode=user["mode"],
                player_id=user["player"],
                player_action=user["player_action"],
                text=user["text"],
            )
        )
    state = LoopState(messages=[])
    messages.replay(events, state)
    projected.extend(state.messages)
    terminal = ev.terminal_event(events)
    if terminal is not None and ev.event_type(terminal) in (ev.REJECTED, ev.FAILED):
        close_status = (
            "cancelled"
            if ev.event_type(terminal) == ev.FAILED and terminal["phase"] == "cancelled"
            else "failed"
        )
        projected = _close_unanswered_calls(projected, status=close_status)
        projected.append(outcome_message(terminal))
    return projected


def completed_interactions(
    world_dir: Path, round_no: int, *, exclude_interaction_id: str | None = None
) -> list[list[dict]]:
    """Completed interactions of one round in log order, excluding the current one."""
    grouped: dict[str, list[dict]] = {}
    order: list[str] = []
    for _index, event in ev.round_events_cached(world_dir, round_no):
        interaction_id = str(event.get("interaction_id"))
        if interaction_id not in grouped:
            grouped[interaction_id] = []
            order.append(interaction_id)
        grouped[interaction_id].append(event)
    result: list[list[dict]] = []
    for interaction_id in order:
        if interaction_id == exclude_interaction_id:
            continue
        events = grouped[interaction_id]
        if ev.terminal_event(events) is None:
            continue
        result.append(events)
    return result


def boundary_note(evicted: int, log_path: str | None = None) -> dict:
    """The ephemeral note placed before retained history after an eviction."""
    log_line = f"完整原始日志：{log_path}\n" if log_path else ""
    return {
        "role": "user",
        "content": (
            "<engine_history_note>\n"
            f"本轮较早的 {evicted} 条已完成交互已移出直接上下文（超出本轮历史预算）。\n"
            f"{log_line}"
            "直接上下文中的历史只是当时的记录；当前世界状态以最新正文与世界文件"
            "（实时 read / 工具结果）为准。\n"
            "</engine_history_note>"
        ),
    }


def select_history(
    history: HistoryNode,
    world_dir: Path | None,
    *,
    round_no: int | None,
    exclude_interaction_id: str | None = None,
) -> HistorySelection:
    """Select the newest whole completed interactions that fit ``history.budget``."""
    selection = HistorySelection(enabled=history.enabled, budget=history.budget)
    if not history.enabled:
        return selection
    if world_dir is None or round_no is None:
        return selection
    completed = completed_interactions(
        world_dir, round_no, exclude_interaction_id=exclude_interaction_id
    )
    selection.completed = len(completed)
    if not completed:
        return selection

    projections = [project_interaction(events) for events in completed]
    costs = [sum(message_chars(message) for message in messages) for messages in projections]

    retained: list[list[dict]] = []
    used = 0
    for projection, cost in zip(reversed(projections), reversed(costs), strict=True):
        if history.budget is not None and used + cost > history.budget:
            break
        retained.append(projection)
        used += cost
    retained.reverse()
    selection.included = len(retained)
    selection.evicted = len(completed) - len(retained)
    selection.chars = used
    if selection.evicted:
        log_path = (
            rounds.round_relative_path(round_no, DIRECTOR_LOG_FILE)
            if history.allow_director_log
            else None
        )
        selection.messages.append(boundary_note(selection.evicted, log_path))
    for projection in retained:
        selection.messages.extend(projection)
    return selection
