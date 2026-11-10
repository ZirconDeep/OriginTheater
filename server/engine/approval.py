"""Change-set approval rules derived from interaction events.

There is no separate store: a change set is pending until an ``approved`` or
``rejected`` event references its event id, and only while its interaction has
no terminal event. These helpers resolve the pending item a decision names,
verify the workspace baseline it was built against, and render it for the UI.
"""

from __future__ import annotations

from pathlib import Path

from server.errors import NotFound
from server.world import effects, files, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world.paths import NARRATIVE_FILE


def require_pending(world_dir: Path, change_set_id: str) -> ls.PendingChangeSet:
    """Resolve the pending change set a decision names, or report it as gone."""
    pending = ls.pending_change_set(world_dir)
    if pending is None or pending.change_set_id != change_set_id:
        raise NotFound("change set", reason="change_set")
    return pending


def before_hashes(change_set: dict) -> dict[str, str | None] | None:
    """The captured base-state hashes, or None when the event has none."""
    raw_hashes = change_set.get("before_sha256")
    if not isinstance(raw_hashes, dict):
        return None
    state: dict[str, str | None] = {}
    for key, value in raw_hashes.items():
        if not isinstance(key, str) or (value is not None and not isinstance(value, str)):
            return None
        state[key] = value
    return state


def stale_paths(world_dir: Path, change_set: dict) -> list[str]:
    """Paths whose workspace bytes changed since the change set was created."""
    base = before_hashes(change_set)
    touched = [file_entry["path"] for file_entry in ev.change_set_files(change_set)]
    if base is None:
        return sorted(set(touched))
    missing = [path for path in touched if path not in base]
    covered = {path: base[path] for path in touched if path in base}
    return sorted(set(missing) | set(effects.stale_paths(world_dir, covered)))


def applied_so_far(world_dir: Path) -> tuple[ev.FileOp, ...]:
    """The interaction's net effect from already-approved change sets."""
    opened = ls.open_interaction(world_dir)
    if opened is None:
        return ()
    return ls.applied_net_effect(opened.events)


def render(world_dir: Path, pending: ls.PendingChangeSet) -> dict:
    """The pending change set with per-file before/after content for the UI."""
    change_set = pending.change_set
    text = change_set.get("text")
    captured = change_set.get("before_sha256")
    files_payload = []
    for file_entry in ev.change_set_files(change_set):
        path = file_entry["path"]
        before = files.read_world_text(world_dir, path)
        after = str(file_entry.get("content") or "")
        files_payload.append(
            {
                "path": path,
                "op": file_entry.get("op"),
                "before": before,
                "after": after,
            }
        )
    warnings = change_set.get("warnings")
    narrative = rounds.round_relative_path(pending.round_no, NARRATIVE_FILE)
    writes_narrative = any(
        file_entry["path"] == narrative for file_entry in ev.change_set_files(change_set)
    )
    interaction_no = pending.user.get("interaction_no")
    return {
        "change_set_id": pending.change_set_id,
        "interaction_id": str(change_set.get("interaction_id") or ""),
        "round": pending.round_no,
        "interaction_no": (
            interaction_no
            if isinstance(interaction_no, int)
            and not isinstance(interaction_no, bool)
            and interaction_no > 0
            else None
        ),
        "change_kind": "narrative" if writes_narrative else "world",
        "text": text if isinstance(text, str) and text else None,
        "warnings": [item for item in warnings or [] if isinstance(item, str)],
        "files": files_payload,
        "before_sha256": captured if isinstance(captured, dict) else None,
        "step": change_set.get("step"),
    }
