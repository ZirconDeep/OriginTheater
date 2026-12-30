"""Constructors for v3 interaction events.

Every event is built here, so the schema lives in one place: base fields
(``schema_version``/``at``/ids/``seq``/``round``) plus the fields each type
requires. Nothing else in the codebase assembles an event dict by hand.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

from server.world.events.reader import FileOp, text_sha256  # noqa: F401 (re-export)
from server.world.world_file import utc_now_iso

EVENT_SCHEMA_VERSION = 3
EVENT_KEY = "event"
USER = "user"
MODEL_REPLY = "model_reply"
TOOL_CALL = "tool_call"
TOOL_RESULT = "tool_result"
CHANGE_SET = "change_set"
APPROVED = "approved"
REJECTED = "rejected"
FAILED = "failed"
ASSISTANT = "assistant"
MANUAL_EDIT = "manual_edit"

EVENT_TYPES = frozenset(
    {
        USER,
        MODEL_REPLY,
        TOOL_CALL,
        TOOL_RESULT,
        CHANGE_SET,
        APPROVED,
        REJECTED,
        FAILED,
        ASSISTANT,
        MANUAL_EDIT,
    }
)
DECISIONS = frozenset({APPROVED, REJECTED})
TERMINALS = frozenset({ASSISTANT, REJECTED, FAILED, MANUAL_EDIT})

CHANNEL_STORY = "story"
CHANNEL_DIRECTOR = "director"
CHANNELS = frozenset({CHANNEL_STORY, CHANNEL_DIRECTOR})
KIND_PLAYER_ACTION = "player_action"
KIND_CONTINUE = "continue"
KIND_MESSAGE = "message"
STORY_KINDS = frozenset({KIND_PLAYER_ACTION, KIND_CONTINUE})

_BASE_FIELDS = ("at", "event_id", "interaction_id", "seq", "round")
REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    USER: _BASE_FIELDS
    + (
        "channel",
        "kind",
        "text",
        "interaction_no",
        "player",
        "player_action",
        "system_snapshot",
        "context_snapshot",
        "history_enabled",
        "history_budget",
        "preset_id",
        "preset_hash",
    ),
    MODEL_REPLY: _BASE_FIELDS + ("step", "in_reply_to", "raw", "text", "generator", "prompt"),
    TOOL_CALL: _BASE_FIELDS + ("step", "in_reply_to", "call_id", "name", "args"),
    TOOL_RESULT: _BASE_FIELDS + ("step", "in_reply_to", "call_id", "ok", "summary"),
    CHANGE_SET: _BASE_FIELDS + ("step", "in_reply_to", "files", "before_sha256"),
    APPROVED: _BASE_FIELDS + ("step", "in_reply_to", "auto", "files"),
    REJECTED: _BASE_FIELDS + ("in_reply_to",),
    FAILED: _BASE_FIELDS + ("in_reply_to", "phase", "error"),
    ASSISTANT: _BASE_FIELDS + ("in_reply_to", "text", "raw"),
    MANUAL_EDIT: _BASE_FIELDS + ("files",),
}


def new_interaction_id() -> str:
    return uuid4().hex


def new_event_id() -> str:
    return uuid4().hex


def event_type(event: dict) -> str | None:
    """The event type, or None for an unsupported (here: legacy) line."""
    version = event.get("schema_version")
    if version != EVENT_SCHEMA_VERSION or isinstance(version, bool) or not isinstance(version, int):
        return None
    ev_type = event.get(EVENT_KEY)
    return ev_type if isinstance(ev_type, str) and ev_type in EVENT_TYPES else None


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_event(event: dict) -> bool:
    """Whether a v3 event carries every field its type requires with valid types."""
    ev_type = event_type(event)
    if ev_type is None:
        return False
    if not all(key in event for key in REQUIRED_FIELDS[ev_type]):
        return False
    if not isinstance(event.get("at"), str) or not _is_int(event.get("round")):
        return False
    for key in ("event_id", "interaction_id"):
        if not isinstance(event.get(key), str) or not event[key]:
            return False
    seq = event.get("seq")
    if not _is_int(seq) or seq < 0:
        return False
    if ev_type == USER:
        interaction_no = event.get("interaction_no")
        if not (
            isinstance(event.get("channel"), str)
            and isinstance(event.get("kind"), str)
            and (event.get("text") is None or isinstance(event.get("text"), str))
            and _is_int(interaction_no)
            and interaction_no >= 1
        ):
            return False
        for key in ("player", "player_action"):
            if event[key] is not None and not isinstance(event[key], str):
                return False
        for key in ("system_snapshot", "context_snapshot", "preset_id", "preset_hash"):
            if not isinstance(event[key], str):
                return False
        if not isinstance(event["history_enabled"], bool):
            return False
        budget = event["history_budget"]
        if budget is not None and not (_is_int(budget) and budget > 0):
            return False
        return "history_allow_director_log" not in event or isinstance(
            event["history_allow_director_log"], bool
        )
    if ev_type == MANUAL_EDIT:
        note = event.get("note")
        if note is not None and not isinstance(note, str):
            return False
        raw_files = event.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            return False
        return all(
            isinstance(item, dict)
            and isinstance(item.get("path"), str)
            and item.get("op") in ("create", "update", "delete")
            and isinstance(item.get("diff"), str)
            for item in raw_files
        )
    parent = event.get("in_reply_to")
    if not isinstance(parent, str) or not parent:
        return False
    if ev_type == MODEL_REPLY:
        return (
            _is_int(event.get("step"))
            and isinstance(event.get("raw"), str)
            and isinstance(event.get("text"), str)
            and isinstance(event.get("generator"), dict)
            and isinstance(event.get("prompt"), dict)
        )
    if ev_type == TOOL_CALL:
        return (
            _is_int(event.get("step"))
            and isinstance(event.get("call_id"), str)
            and isinstance(event.get("name"), str)
            and isinstance(event.get("args"), dict)
        )
    if ev_type == TOOL_RESULT:
        return (
            _is_int(event.get("step"))
            and isinstance(event.get("call_id"), str)
            and isinstance(event.get("ok"), bool)
            and isinstance(event.get("summary"), str)
        )
    if ev_type == CHANGE_SET:
        if not _is_int(event.get("step")) or not isinstance(event.get("before_sha256"), dict):
            return False
        raw_files = event.get("files")
        if not isinstance(raw_files, list):
            return False
        for item in raw_files:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                return False
            op = item.get("op")
            if op not in ("create", "update", "edit", "write", "delete"):
                return False
            content = item.get("content")
            if op != "delete" and not isinstance(content, str):
                return False
            if op == "delete" and content is not None and not isinstance(content, str):
                return False
        return True
    if ev_type == APPROVED:
        raw_files = event.get("files")
        if (
            not _is_int(event.get("step"))
            or not isinstance(event.get("auto"), bool)
            or not isinstance(raw_files, list)
        ):
            return False
        return all(
            isinstance(item, dict) and isinstance(item.get("path"), str) for item in raw_files
        )
    if ev_type == FAILED:
        return isinstance(event.get("phase"), str) and isinstance(event.get("error"), dict)
    if ev_type == ASSISTANT:
        return isinstance(event.get("text"), str) and isinstance(event.get("raw"), str)
    return True


def change_set_files(record: dict) -> list[dict]:
    """The net file operations of a change set."""
    return list(record["files"])


def change_set_ops(record: dict) -> tuple[FileOp, ...]:
    """A change set's net effect as typed file operations."""
    return tuple(
        FileOp(
            path=entry["path"],
            op=entry["op"],
            content="" if entry["op"] == "delete" else entry["content"],
        )
        for entry in change_set_files(record)
    )


def _base(
    ev_type: str,
    *,
    interaction_id: str,
    event_id: str,
    seq: int,
    round_no: int,
    mode: str | None,
    at: str | None,
) -> dict:
    event: dict = {
        "schema_version": EVENT_SCHEMA_VERSION,
        EVENT_KEY: ev_type,
        "at": at or utc_now_iso(),
        "event_id": event_id,
        "interaction_id": interaction_id,
        "seq": seq,
        "round": round_no,
    }
    if mode is not None:
        event["mode"] = mode
    return event


def user_event(
    *,
    interaction_id: str,
    event_id: str,
    round_no: int,
    interaction_no: int,
    mode: str,
    channel: str,
    kind: str,
    text: str | None,
    at: str | None = None,
    seq: int = 0,
    player: str | None = None,
    player_action: str | None = None,
    system_snapshot: str = "",
    context_snapshot: str = "",
    history_enabled: bool = True,
    history_budget: int | None = 16000,
    history_allow_director_log: bool = False,
    preset_id: str = "",
    preset_hash: str = "",
) -> dict:
    event = _base(
        USER,
        interaction_id=interaction_id,
        event_id=event_id,
        seq=seq,
        round_no=round_no,
        mode=mode,
        at=at,
    )
    event.update(
        {
            "channel": channel,
            "kind": kind,
            "text": text,
            "interaction_no": interaction_no,
            "player": player,
            "player_action": player_action,
            "system_snapshot": system_snapshot,
            "context_snapshot": context_snapshot,
            "history_enabled": history_enabled,
            "history_budget": history_budget,
            "history_allow_director_log": history_allow_director_log,
            "preset_id": preset_id,
            "preset_hash": preset_hash,
        }
    )
    return event


def model_reply_event(
    *,
    interaction_id: str,
    in_reply_to: str,
    round_no: int,
    mode: str,
    step: int,
    raw: str,
    text: str,
    generator: dict,
    prompt: dict,
    calls: Sequence[dict] | None = None,
    reasoning: str | None = None,
    seq: int = 1,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        MODEL_REPLY,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=mode,
        at=at,
    )
    event.update(
        {
            "step": step,
            "in_reply_to": in_reply_to,
            "raw": raw,
            "text": text,
            "generator": generator,
            "prompt": prompt,
        }
    )
    if calls is not None:
        event["calls"] = list(calls)
    if reasoning is not None:
        event["reasoning"] = reasoning
    return event


def tool_call_event(
    *,
    interaction_id: str,
    in_reply_to: str,
    round_no: int,
    step: int,
    call_id: str,
    name: str,
    args: dict,
    seq: int = 1,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        TOOL_CALL,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=None,
        at=at,
    )
    event.update(
        {
            "step": step,
            "in_reply_to": in_reply_to,
            "call_id": call_id,
            "name": name,
            "args": dict(args),
        }
    )
    return event


def tool_result_event(
    *,
    interaction_id: str,
    in_reply_to: str,
    round_no: int,
    step: int,
    call_id: str,
    name: str,
    ok: bool,
    summary: str,
    path: str | None = None,
    content: str | None = None,
    error: str | None = None,
    seq: int = 1,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        TOOL_RESULT,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=None,
        at=at,
    )
    event.update(
        {
            "step": step,
            "in_reply_to": in_reply_to,
            "call_id": call_id,
            "name": name,
            "ok": ok,
            "summary": summary,
        }
    )
    if path is not None:
        event["path"] = path
    if content is not None:
        event["content"] = content
    if error is not None:
        event["error"] = error
    return event


def change_set_event(
    *,
    interaction_id: str,
    in_reply_to: str,
    round_no: int,
    mode: str,
    step: int,
    files: Sequence[dict],
    before_sha256: dict,
    text: str | None = None,
    warnings: Sequence[str] = (),
    seq: int = 1,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        CHANGE_SET,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=mode,
        at=at,
    )
    event.update(
        {
            "step": step,
            "in_reply_to": in_reply_to,
            "files": list(files),
            "before_sha256": dict(before_sha256),
            "text": text,
            "warnings": list(warnings),
        }
    )
    return event


def approved_event(
    *,
    interaction_id: str,
    change_set_id: str,
    round_no: int,
    step: int,
    files: Sequence[dict],
    auto: bool = False,
    seq: int = 2,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        APPROVED,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=None,
        at=at,
    )
    event.update(
        {
            "step": step,
            "in_reply_to": change_set_id,
            "auto": auto,
            "files": list(files),
        }
    )
    return event


def rejected_event(
    *,
    interaction_id: str,
    change_set_id: str,
    round_no: int,
    seq: int = 2,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        REJECTED,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=None,
        at=at,
    )
    event.update(
        {
            "in_reply_to": change_set_id,
        }
    )
    return event


def failed_event(
    *,
    interaction_id: str,
    in_reply_to: str,
    round_no: int,
    mode: str,
    phase: str,
    error: dict,
    text: str | None = None,
    reasoning: str | None = None,
    seq: int = 1,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        FAILED,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=mode,
        at=at,
    )
    event.update(
        {
            "in_reply_to": in_reply_to,
            "phase": phase,
            "error": error,
        }
    )
    if text is not None:
        event["text"] = text
    if reasoning is not None:
        event["reasoning"] = reasoning
    return event


def assistant_event(
    *,
    interaction_id: str,
    in_reply_to: str,
    round_no: int,
    mode: str,
    text: str,
    raw: str,
    seq: int = 1,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        ASSISTANT,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=mode,
        at=at,
    )
    event.update(
        {
            "in_reply_to": in_reply_to,
            "text": text,
            "raw": raw,
        }
    )
    return event


def manual_edit_event(
    *,
    interaction_id: str,
    round_no: int,
    files: Sequence[dict],
    note: str | None = None,
    seq: int = 0,
    event_id: str | None = None,
    at: str | None = None,
) -> dict:
    event = _base(
        MANUAL_EDIT,
        interaction_id=interaction_id,
        event_id=event_id or new_event_id(),
        seq=seq,
        round_no=round_no,
        mode=None,
        at=at,
    )
    event["files"] = list(files)
    if note is not None:
        event["note"] = note
    return event
