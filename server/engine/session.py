"""The current world session: pointer handling and startup reconciliation."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from server.runtime.dirs import DataLayout
from server.runtime.state import WorkspaceState, load_workspace, save_workspace
from server.world import commit, effects
from server.world import events as ev
from server.world import log_state as ls
from server.world.errors import WorkspaceInconsistent, WorldCorrupt, WorldNotFound
from server.world.loader import WorldInfo, load_world
from server.world.world_file import WorldIdentity

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OpenedWorld:
    identity: WorldIdentity
    dir_name: str
    path: Path
    line: str
    tip: str


def _opened(info: WorldInfo, line: str, tip: str) -> OpenedWorld:
    return OpenedWorld(
        identity=info.require_identity(),
        dir_name=info.dir_name,
        path=info.path,
        line=line,
        tip=tip,
    )


def _reconcile(layout: DataLayout, info: WorldInfo) -> OpenedWorld:
    """Persist the workspace pointer pair when it changed."""
    identity = info.require_identity()
    line = info.line or ""
    tip = info.tip or ""
    state = load_workspace(layout)
    if state.current_world_id != identity.id or state.current_line != line:
        save_workspace(
            layout,
            WorkspaceState(current_world_id=identity.id, current_line=line),
        )
    return _opened(info, line, tip)


def open_world(layout: DataLayout, world_id: str) -> OpenedWorld:
    return _reconcile(layout, load_world(layout, world_id))


def inspect_world(layout: DataLayout, world_id: str) -> OpenedWorld:
    """Resolve a world for an operation without mutating git or the pointer."""
    info = load_world(layout, world_id)
    return _opened(info, info.line or "", info.tip or "")


def current_world(layout: DataLayout) -> OpenedWorld | None:
    """Read the pointer and reconcile it with disk and Git.

    A pointer to a missing or damaged world is cleared.
    """
    state = load_workspace(layout)
    if not state.current_world_id:
        return None
    try:
        info = load_world(layout, state.current_world_id)
    except WorldNotFound:
        logger.warning(
            "Current world %s no longer exists; clearing the pointer",
            state.current_world_id,
        )
        save_workspace(layout, WorkspaceState.empty())
        return None
    except WorldCorrupt as exc:
        logger.warning(
            "Current world %s is damaged; clearing the pointer: %s",
            state.current_world_id,
            exc,
        )
        save_workspace(layout, WorkspaceState.empty())
        return None

    if info.line == state.current_line:
        return _opened(info, info.line or "", info.tip or "")
    return _reconcile(layout, info)


def set_line(layout: DataLayout, world_id: str, line: str) -> None:
    """Record a switched line for the current world (the pointer only).

    The Git HEAD ref is the real source of truth; this keeps the workspace
    pointer consistent immediately. A non-current world is left untouched so an
    operation on another world never hijacks the global pointer.
    """
    state = load_workspace(layout)
    if state.current_world_id != world_id or state.current_line == line:
        return
    save_workspace(layout, WorkspaceState(current_world_id=world_id, current_line=line))


@dataclass(frozen=True)
class SettledInteraction:
    """One open interaction the recovery path closed, and the node it made."""

    interaction_id: str
    round_no: int
    commit: str
    phase: str


def settle_open_interactions(
    layout: DataLayout,
    world_id: str,
    *,
    phase: str = "cancelled",
    on_inconsistent: (Callable[[ls.OpenInteraction, WorkspaceInconsistent], None] | None) = None,
) -> list[SettledInteraction]:
    """Close every interaction the log still holds open, newest last.

    A crash, a kill or a second writer can leave an interaction without its
    terminal event: the world then reports itself as interrupted and no new
    input is admitted. This is the recovery path for both the cancel endpoint
    and the startup pass, so an interaction can never be left open forever.

    The applied content of each settled interaction is committed with its
    failed node when it is still intact; a hand-edited path stays in the
    working tree and only the log is committed (the same rule cancellation
    always followed). A staged index raises ``WorkspaceInconsistent``: the
    caller decides whether that is a request conflict or, at startup, a
    warning that skips this interaction and settles the rest.
    """
    opened = inspect_world(layout, world_id)
    status = ls.status_snapshot(opened.path)
    open_interactions = list(ls.abandoned_interactions(opened.path))
    if status.open is not None:
        open_interactions.append(status.open)
    settled: list[SettledInteraction] = []
    for open_item in open_interactions:
        try:
            commit_sha = _settle_open_interaction(opened, open_item, phase)
        except WorkspaceInconsistent as exc:
            if on_inconsistent is None:
                raise
            on_inconsistent(open_item, exc)
            continue
        settled.append(
            SettledInteraction(
                interaction_id=open_item.interaction_id,
                round_no=open_item.round_no,
                commit=commit_sha,
                phase=phase,
            )
        )
    return settled


def _settle_open_interaction(opened: OpenedWorld, open_item: ls.OpenInteraction, phase: str) -> str:
    """Record a terminal failure for one open interaction and commit it."""
    applied = ls.applied_net_effect(open_item.events)
    stale = effects.stale_applied(opened.path, applied)
    last_event_id = _last_open_event_id(open_item)
    error_message = (
        "the interaction was cancelled"
        if phase == "cancelled"
        else f"the interaction ended ({phase})"
    )
    terminal = ev.failed_event(
        interaction_id=open_item.interaction_id,
        in_reply_to=str(last_event_id or open_item.user.get("event_id") or ""),
        round_no=open_item.round_no,
        seq=ls.next_seq(open_item.events),
        mode=str(open_item.user.get("mode") or "creative"),
        phase=phase,
        error={"cause": phase, "message": error_message},
    )
    return _commit_settlement(opened, open_item, terminal, applied, stale)


def _commit_settlement(
    opened: OpenedWorld,
    open_item: ls.OpenInteraction,
    terminal: dict,
    applied: tuple[ev.FileOp, ...],
    stale: list[str],
) -> str:
    """Commit the settlement, claiming the applied content when it is intact.

    If the applied paths were hand-edited, the node is created without them: the
    files stay dirty for the author instead of being silently committed. A
    staged index is a user action they can undo, so it is reported as a
    conflict rather than leaving the interaction open forever.
    """
    return commit.commit_interaction(
        opened.path,
        commit.Operation(
            round_no=open_item.round_no,
            line=opened.line,
            records=(terminal,),
            applied=applied,
            require=None,
            claim=not stale,
        ),
    )


def _last_open_event_id(open_item: ls.OpenInteraction) -> str | None:
    if not open_item.events:
        return None
    return str(open_item.events[-1].get("event_id") or "") or None
