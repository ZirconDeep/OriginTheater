"""Run state and applied effects derived from the v3 director logs.

Pure log projections over the current workspace: which interaction is open,
which change set is undecided, and what the open interaction has applied.
No Git history or UI projections live here.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from server.world import rounds
from server.world.events import (
    APPROVED,
    CHANGE_SET,
    DECISIONS,
    FAILED,
    USER,
    AppOwned,
    FileOp,
    applied_hashes,
    change_set_ops,
    event_type,
    first_user_of,
    group_interactions,
    iter_round_events,
    ordered_events,
    round_events_cached,
    terminal_event,
    undecided_change_set,
)
from server.world.paths import DIRECTOR_LOG_FILE, PLAYER_ACTION_FILE, director_log_path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OpenInteraction:
    """An interaction without a terminal event."""

    round_no: int
    interaction_id: str
    channel: str | None
    user: dict
    events: tuple[dict, ...] = ()


@dataclass(frozen=True)
class PendingChangeSet:
    """The undecided change set, its interaction and its round."""

    round_no: int
    change_set: dict
    user: dict

    @property
    def change_set_id(self) -> str:
        return str(self.change_set.get("event_id"))


@dataclass(frozen=True)
class RunStatus:
    """Everything the run endpoint derives from the log."""

    open: OpenInteraction | None = None
    pending_change_set: PendingChangeSet | None = None
    last_decision: dict | None = None
    last_failure: dict | None = None


# One cached status snapshot per world, keyed by the identity of every round log
# it was built from. The app's own writes drop the entry explicitly, so a
# same-size, same-timestamp rewrite cannot hide behind the stat signature.
_STATUS_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], RunStatus]] = {}
_STATUS_CACHE_LOCK = threading.Lock()


def find_interaction(world_dir: Path, interaction_id: str) -> list[dict]:
    """Every valid event of one interaction, in log order."""
    return [
        event
        for _round_no, event in iter_round_events(world_dir)
        if event.get("interaction_id") == interaction_id
    ]


def _open_from(
    grouped: dict[str, list[tuple[int, dict]]],
) -> OpenInteraction | None:
    found: list[OpenInteraction] = []
    for interaction_id, items in grouped.items():
        events = [event for _round_no, event in items]
        terminal = terminal_event(events)
        if terminal is not None:
            continue
        user = first_user_of(events)
        if user is None:
            logger.warning("Ignoring interaction %s without a user event", interaction_id[:8])
            continue
        found.append(
            OpenInteraction(
                round_no=items[0][0],
                interaction_id=interaction_id,
                channel=str(user.get("channel")),
                user=user,
                events=tuple(events),
            )
        )
    if not found:
        return None
    if len(found) > 1:
        # Two open interactions can only come from a hand-edited log or from a
        # second writer (the single-writer gate is in-process only). Refusing
        # everything makes the world impossible to recover through the API, so
        # the newest one wins and the rest are reported as abandoned work that
        # the cancel endpoint closes.
        found.sort(key=lambda item: (item.round_no, str(item.user.get("at") or "")))
        logger.warning(
            "More than one interaction is open; settling the newest and "
            "abandoning %d older one(s): %s",
            len(found) - 1,
            ", ".join(item.interaction_id[:8] for item in found[:-1]),
        )
    return found[-1]


def abandoned_interactions(world_dir: Path) -> tuple[OpenInteraction, ...]:
    """Open interactions older than the one the world is currently driving.

    These are damage, not normal state: the newest open interaction is the real
    one, and the older ones are closed by the cancel endpoint.
    """
    grouped = group_interactions(ordered_events(world_dir))
    candidates: list[OpenInteraction] = []
    for interaction_id, items in grouped.items():
        events = [event for _round_no, event in items]
        if terminal_event(events) is not None:
            continue
        user = first_user_of(events)
        if user is None:
            continue
        candidates.append(
            OpenInteraction(
                round_no=items[0][0],
                interaction_id=interaction_id,
                channel=str(user.get("channel")),
                user=user,
                events=tuple(events),
            )
        )
    candidates.sort(key=lambda item: (item.round_no, str(item.user.get("at") or "")))
    return tuple(candidates[:-1])


def open_interaction(world_dir: Path) -> OpenInteraction | None:
    """The single interaction without a terminal event, or None."""
    return _open_from(group_interactions(ordered_events(world_dir)))


def _log_signature(world_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """The ``(path, size, mtime_ns)`` of every round log, in round order."""
    signature: list[tuple[str, int, int]] = []
    for round_no in rounds.round_numbers(world_dir):
        path = director_log_path(world_dir, round_no)
        try:
            stat = path.stat()
        except OSError:
            continue
        signature.append((str(path), stat.st_size, stat.st_mtime_ns))
    return tuple(signature)


def _scan_status(world_dir: Path) -> RunStatus:
    """Build one status snapshot from the logs."""
    entries = ordered_events(world_dir)
    grouped = group_interactions(entries)
    open_item = _open_from(grouped)

    pending: PendingChangeSet | None = None
    if open_item is not None:
        events = list(open_item.events)
        change_set = undecided_change_set(events)
        if change_set is not None:
            pending = PendingChangeSet(
                round_no=open_item.round_no,
                change_set=change_set,
                user=open_item.user,
            )

    decisions = [
        (key, event) for key, _round_no, event in entries if event_type(event) in DECISIONS
    ]
    failures = [(key, event) for key, _round_no, event in entries if event_type(event) == FAILED]
    decision = max(decisions, key=lambda item: item[0])[1] if decisions else None
    failure = max(failures, key=lambda item: item[0])[1] if failures else None
    return RunStatus(
        open=open_item,
        pending_change_set=pending,
        last_decision=decision,
        last_failure=failure,
    )


def status_snapshot(world_dir: Path) -> RunStatus:
    """Open work, the latest decision and the latest failure in one scan.

    The result is shared, not copied: callers only read it. A second call is
    a dictionary lookup while the round logs on disk are unchanged.
    """
    key = str(world_dir.resolve())
    signature = _log_signature(world_dir)
    with _STATUS_CACHE_LOCK:
        cached = _STATUS_CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    value = _scan_status(world_dir)
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE[key] = (signature, value)
    return value


def invalidate_status_cache(world_dir: Path) -> None:
    """Drop the cached status of one world after the app wrote its log."""
    key = str(world_dir.resolve())
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE.pop(key, None)


def pending_change_set(world_dir: Path) -> PendingChangeSet | None:
    """The single undecided change set whose interaction is still open."""
    return status_snapshot(world_dir).pending_change_set


def next_seq(events: Sequence[dict]) -> int:
    """One past the highest ``seq`` in ``events``.

    Events are read in file order, but ``seq`` is meant to order an interaction
    on its own; a decision appended later must not reuse a default value and
    sort before the change set it decides.
    """
    seqs = [int(event.get("seq") or 0) for event in events if isinstance(event.get("seq"), int)]
    return (max(seqs) if seqs else 0) + 1


def next_interaction_no(world_dir: Path, round_no: int) -> int:
    """One past the highest stored interaction number in one round."""
    numbers = [
        cast_number
        for _index, event in round_events_cached(world_dir, round_no)
        if event_type(event) == USER
        and isinstance((cast_number := event.get("interaction_no")), int)
        and not isinstance(cast_number, bool)
        and cast_number > 0
    ]
    return max(numbers, default=0) + 1


def approved_change_sets(events: Sequence[dict]) -> list[dict]:
    """The change sets of an interaction that already have an approval.

    An approval names the change set through ``in_reply_to``; the approval's
    own ``event_id`` is unrelated. This is the single place that correlation is
    done, so every caller agrees on the interaction's applied content.
    """
    approved_ids = {
        str(event.get("in_reply_to")) for event in events if event_type(event) == APPROVED
    }
    return [
        event
        for event in events
        if event_type(event) == CHANGE_SET and str(event.get("event_id")) in approved_ids
    ]


def applied_net_effect(events: Sequence[dict]) -> tuple[FileOp, ...]:
    """The interaction's net effect from already-approved change sets.

    Later change sets override earlier ones per path, mirroring how they were
    applied to the working tree.
    """
    applied: dict[str, FileOp] = {}
    for event in approved_change_sets(events):
        for file in change_set_ops(event):
            applied[file.path] = file
    return tuple(applied.values())


def app_owned_paths(world_dir: Path) -> AppOwned:
    """The app's own dirty paths for the open interaction (AL-D12).

    The log is exempt by identity; every applied change set contributes its net
    content hash, later sets overriding earlier ones. The current target
    round's player-action file is an app-owned editable draft and is exempt by
    path (not by hash) while it stays uncommitted.
    """
    opened = status_snapshot(world_dir).open
    round_no = opened.round_no if opened is not None else rounds.target_round_number(world_dir)
    draft = rounds.round_relative_path(round_no, PLAYER_ACTION_FILE)
    if opened is None:
        return AppOwned(draft=draft)
    return AppOwned(
        log=rounds.round_relative_path(opened.round_no, DIRECTOR_LOG_FILE),
        expected_hashes=applied_hashes(applied_net_effect(opened.events)),
        draft=draft,
    )
