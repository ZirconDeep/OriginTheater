"""The single owner of the commit policy: what a node is and when it lands.

Mechanism lives in :mod:`server.world.effects` (append records, apply an
overlay, commit). This module owns the *policy*: it decides which dirty paths
are the app's own for an open interaction and turns an :class:`Operation` into
exactly one commit. Engine and interface describe the operation and call
:func:`commit_interaction`; staging an applied change set and writing the
terminal event stay explicit at the call site.

A node is one finished interaction. While it is open, its events and applied
change sets are only staged (working tree, uncommitted);
:func:`commit_interaction` commits them together with the terminal event.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from server.world import effects, git
from server.world import log_state as ls
from server.world.events import AppOwned, FileOp


@dataclass(frozen=True)
class Operation:
    """One interaction's terminal commit, as data.

    ``applied`` is the interaction's whole net effect (content already written
    by approved change sets); ``require`` is the acceptance rule. ``claim`` is
    false when a hand edit made that content untrustworthy: the node still
    closes the interaction but leaves the paths dirty instead of committing
    them.
    """

    round_no: int
    line: str
    records: tuple[Mapping[str, Any], ...]
    applied: tuple[FileOp, ...] = ()
    require: str | None = None
    claim: bool = True


def app_owned_state(world_dir: Path) -> AppOwned:
    """The dirty paths the open interaction is allowed to have.

    The round log by identity plus every applied change-set path by expected
    hash. When no interaction is open, only the current round's player-action
    draft is allowed.
    """
    return ls.app_owned_paths(world_dir)


def worktree_has_foreign_changes(world_dir: Path) -> bool:
    """Whether the worktree has changes beyond the open interaction's own.

    The round log and the applied change-set paths are deliberately dirty
    while an interaction is open, as long as their bytes still match the
    applied state; a hand edit to them counts as dirty.
    """
    changes = git.worktree_changes(world_dir)
    if changes.staged:
        return True
    owned = app_owned_state(world_dir)
    foreign = [path for path in changes.dirty if not effects.owns_path(world_dir, path, owned)]
    if foreign:
        return True
    return bool(effects.stale_paths(world_dir, owned.expected_hashes))


def commit_interaction(world_dir: Path, operation: Operation) -> str:
    """Commit the finished interaction as one node and return its sha."""
    return effects.finalize_interaction(
        world_dir,
        line=operation.line,
        round_no=operation.round_no,
        records=operation.records,
        applied=operation.applied if operation.claim else (),
        require=operation.require,
        verify_applied=operation.claim,
    )


__all__ = [
    "AppOwned",
    "Operation",
    "app_owned_state",
    "commit_interaction",
    "worktree_has_foreign_changes",
]
