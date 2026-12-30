"""Interaction records and the change-set write path.

An interaction writes its events to the round log *without committing*
(:func:`stage_records`); an approved change set is applied to the working tree
(:func:`apply_change_set`) and stays uncommitted; only the terminal event
commits the whole interaction (:func:`finalize_interaction`), together with
every applied change set.

All three run inside the per-world lock and are transactional: a failure
restores the previous file contents; :func:`finalize_interaction` also restores
refs, HEAD and index.

The working tree is therefore *deliberately dirty* while an interaction is
open. The app's own paths come from :class:`server.world.events.AppOwned`:
the round log by identity, and every applied path by the sha256 the change set
left on disk. Anything else is a hand edit and is refused rather than swept
into a commit.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

from server.runtime.fs import write_text_atomic
from server.world import events as ev
from server.world import files, git, node_link, revision, rounds
from server.world import log_state as ls
from server.world.errors import EffectFailed, WorkspaceInconsistent
from server.world.events import round_events_cached, terminal_event
from server.world.files.paths import relative_path_parts
from server.world.paths import (
    DIRECTOR_LOG_FILE,
    NARRATIVE_FILE,
    PLAYER_ACTION_FILE,
    director_log_path,
    existing_path_case,
    path_key,
    round_dir,
    same_file_path,
)

logger = logging.getLogger(__name__)


def stale_paths(
    world_dir: Path,
    expected: Mapping[str, str | None],
) -> list[str]:
    """Paths whose workspace bytes differ from the expected applied state.

    Both sides hash raw bytes: the expected digest either came from a change
    set's content (``ev.text_sha256`` of its text) or from
    ``base_state_hashes``. A file that is not valid UTF-8 therefore reads as
    stale rather than silently comparing a replaced-decoding digest against a
    raw-bytes one.
    """
    stale: list[str] = []
    for path, digest in expected.items():
        if digest is None:
            parts = relative_path_parts(path)
            if parts is None:
                stale.append(path)
                continue
            target = world_dir.joinpath(*parts)
            if os.path.lexists(target):
                stale.append(path)
            continue
        if bytes_sha256(files.read_world_bytes(world_dir, path)) != digest:
            stale.append(path)
    return sorted(stale)


def stale_applied(world_dir: Path, applied: Sequence[ev.FileOp]) -> list[str]:
    """The applied paths a hand edit made no longer match."""
    return stale_paths(world_dir, ev.applied_hashes(applied))


def owns_path(world_dir: Path, path: str, owned: ev.AppOwned) -> bool:
    if files.path_uses_alias(world_dir, path):
        return False
    if owned.log is not None and same_file_path(world_dir, path, owned.log):
        return True
    if owned.draft is not None and same_file_path(world_dir, path, owned.draft):
        return True
    return any(same_file_path(world_dir, path, applied) for applied in owned.expected_hashes)


class _Transaction:
    """Snapshots the write set so a failed operation can be undone."""

    def __init__(
        self,
        world_dir: Path,
        line: str,
        *,
        owned: ev.AppOwned,
        track_git: bool = False,
    ) -> None:
        self.world_dir = world_dir
        self.root = world_dir.resolve()
        self.line = line
        self.owned = owned
        self.track_git = track_git
        self.previous_tip = git.ref_sha_at(world_dir, line) if track_git else None
        self.previous_head = git.head_state(world_dir) if track_git else None
        self.snapshots: dict[Path, bytes | None] = {}
        self.created_dirs: list[Path] = []

    def snapshot(self, path: Path) -> None:
        if path in self.snapshots:
            return
        try:
            self.snapshots[path] = path.read_bytes()
        except FileNotFoundError:
            self.snapshots[path] = None
        except OSError as exc:
            raise WorkspaceInconsistent(f"Cannot read {path} before writing: {exc}") from exc

    def mkdirs(self, directory: Path) -> None:
        resolved = directory.resolve()
        if resolved != self.root and not resolved.is_relative_to(self.root):
            raise ValueError(f"directory escapes the world: {directory}")
        missing: list[Path] = []
        current = directory
        while current != self.world_dir and not current.exists():
            missing.append(current)
            current = current.parent
        directory.mkdir(parents=True, exist_ok=True)
        self.created_dirs.extend(reversed(missing))

    def rollback(self) -> list[str]:
        """Best-effort restore; returns the failures that left the world dirty."""
        failures: list[str] = []
        for path, content in self.snapshots.items():
            try:
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(content)
            except OSError as exc:
                failures.append(f"restore {path}: {exc}")
        for directory in sorted(self.created_dirs, key=lambda item: len(item.parts), reverse=True):
            try:
                directory.rmdir()
            except OSError as exc:
                failures.append(f"remove directory {directory}: {exc}")
        if not self.track_git:
            return failures
        try:
            if self.previous_tip:
                if git.ref_sha_at(self.world_dir, self.line) != self.previous_tip:
                    git.set_ref(self.world_dir, self.line, self.previous_tip)
                    logger.warning("Rollback restored %s to %s", self.line, self.previous_tip)
            elif git.ref_sha_at(self.world_dir, self.line) is not None:
                git.delete_ref(self.world_dir, self.line)
                logger.warning(
                    "Rollback removed the line %s created by the failed commit", self.line
                )
        except Exception as exc:
            failures.append(f"restore line {self.line}: {exc}")
        try:
            if git.head_state(self.world_dir) != self.previous_head:
                git.restore_head(self.world_dir, self.previous_head)
                logger.warning("Rollback restored HEAD")
        except Exception as exc:
            failures.append(f"restore HEAD: {exc}")
        try:
            git.reset_index(self.world_dir)
        except Exception as exc:
            failures.append(f"reset index: {exc}")
        return failures

    def resolve(self, relative: str) -> Path:
        """Resolve an already validated world-relative path inside the root.

        Symbolic links are refused, and so is a path whose *resolved* form
        enters a hidden directory: Python reports junctions as non-symlinks, so
        a junction named ``pub`` pointing at ``.git`` would otherwise let a
        validated path write into repository internals.
        """
        target = self.world_dir / relative
        if files.path_uses_alias(self.world_dir, relative):
            raise ValueError(f"path uses a symbolic link or junction alias: {relative}")
        resolved = target.resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError(f"path escapes the world directory: {relative}")
        if resolved != self.root:
            current = self.root
            for part in resolved.relative_to(self.root).parts:
                if part.startswith("."):
                    raise ValueError(f"path resolves into a hidden directory: {relative}")
                current = current / part
                if current.is_symlink():
                    raise ValueError(f"path uses a symbolic link: {relative}")
        return target


def _require_clean(world_dir: Path, owned: ev.AppOwned) -> None:
    changes = git.worktree_changes(world_dir)
    if changes.staged:
        raise WorkspaceInconsistent(
            "The world repository has staged changes; commit or unstage them first"
        )
    residual = [path for path in changes.dirty if not owns_path(world_dir, path, owned)]
    if residual:
        raise WorkspaceInconsistent(
            "The world working tree has uncommitted changes; restore it before committing: "
            + ", ".join(residual)
        )
    stale = stale_paths(world_dir, owned.expected_hashes)
    if stale:
        raise WorkspaceInconsistent(
            "The applied change sets no longer match the working tree: " + ", ".join(stale)
        )


def _overlaps(path: str, prefix: str) -> bool:
    prefix = prefix.rstrip("/")
    return path == prefix or path.startswith(f"{prefix}/")


def _intersecting(paths: Sequence[str], prefixes: Sequence[str]) -> list[str]:
    return sorted(
        {
            path
            for path in paths
            if any(_overlaps(path, prefix) or _overlaps(prefix, path) for prefix in prefixes)
        }
    )


def _require_interaction_clean(
    world_dir: Path, commit_paths: Sequence[str], owned: ev.AppOwned
) -> None:
    """Records may not run with staged changes or a hand edit under the commit.

    The app's own staging log and applied change-set paths are exempt; any
    other dirty path inside the committed tree is refused so a hand edit is
    never swept into the node.
    """
    changes = git.worktree_changes(world_dir)
    if changes.staged:
        raise WorkspaceInconsistent(
            "The world repository has staged changes; commit or unstage them first"
        )
    dirty = [path for path in changes.dirty if not owns_path(world_dir, path, owned)]
    conflicts = _intersecting(dirty, commit_paths)
    if conflicts:
        raise WorkspaceInconsistent(
            "The world working tree has uncommitted changes under " + ", ".join(conflicts)
        )


def _abort(transaction: _Transaction, exc: BaseException, *, wrap: bool) -> None:
    """Raises: the original error, or an inconsistent-world error when rollback failed."""
    failures = transaction.rollback()
    if failures:
        raise WorkspaceInconsistent(
            "commit failed and rollback was incomplete: " + "; ".join(failures)
        ) from exc
    if wrap:
        raise EffectFailed(
            "the effect failed and the world was restored", details=str(exc)
        ) from exc
    raise exc


def stage_records(
    world_dir: Path,
    *,
    line: str,
    round_no: int,
    records: Sequence[dict],
    owned: ev.AppOwned | None = None,
) -> None:
    """Append records to the round log *without* committing them.

    The open interaction's events live in the working tree until the terminal
    event commits them. Transactional: a failure restores the previous file
    contents. Callers must hold the per-world lock.
    """
    if round_no < 1:
        raise ValueError("round number must be positive")
    if not records:
        raise ValueError("staging needs at least one record")
    if owned is None:
        owned = ls.app_owned_paths(world_dir)
    # Staging only writes the log, so that is the only path it claims: an
    # unrelated file in the round directory neither blocks staging nor gets
    # picked up by the later commit.
    log_relative = rounds.round_relative_path(round_no, DIRECTOR_LOG_FILE)
    _require_interaction_clean(world_dir, [log_relative], owned)
    transaction = _Transaction(world_dir, line, owned=owned)
    try:
        transaction.snapshot(director_log_path(world_dir, round_no))
        transaction.mkdirs(round_dir(world_dir, round_no))
        rounds.append_records(world_dir, round_no, records)
        revision.bump(world_dir)
    except BaseException as exc:
        _abort(transaction, exc, wrap=True)
    finally:
        ev.invalidate_round_cache(world_dir, round_no)
        ls.invalidate_status_cache(world_dir)
    logger.info("Staged %d record(s) on round %02d (uncommitted)", len(records), round_no)


def _validate_change_set(ops: Sequence[ev.FileOp], *, round_no: int) -> None:
    reason = files.validate_ops(
        ops,
        narrative_path=rounds.round_relative_path(round_no, NARRATIVE_FILE),
    )
    if reason is not None:
        raise ValueError(reason)


def preflight_change_set(
    world_dir: Path,
    ops: Sequence[ev.FileOp],
    *,
    round_no: int,
    owned: ev.AppOwned,
) -> None:
    """Read-only validation shared by the engine write path and apply transaction."""
    if not ops:
        raise ValueError("a change set needs at least one file operation")
    _validate_change_set(ops, round_no=round_no)
    for file in ops:
        if files.path_uses_alias(world_dir, file.path):
            raise ValueError(f"path uses a symbolic link or junction alias: {file.path}")
    for file in ops:
        parts = file.path.split("/")
        for depth in range(1, len(parts) + 1):
            candidate = "/".join(parts[:depth])
            existing = existing_path_case(world_dir, candidate)
            if existing is not None and existing != candidate:
                raise ValueError(
                    f"path {file.path!r} differs only by case from existing {existing!r}"
                )
        if file.op == "delete":
            target = world_dir / file.path
            if not target.exists():
                continue
            if not target.is_file():
                raise ValueError(f"delete target {file.path!r} is not a regular file")
        for owned_path in owned.expected_hashes:
            if owned_path != file.path and path_key(owned_path) == path_key(file.path):
                raise ValueError(
                    f"path {file.path!r} differs only by case from already applied {owned_path!r}"
                )


def _validate_apply_request(
    world_dir: Path,
    ops: Sequence[ev.FileOp],
    *,
    round_no: int,
    owned: ev.AppOwned,
) -> None:
    preflight_change_set(world_dir, ops, round_no=round_no, owned=owned)


def _write_change_set_ops(transaction: _Transaction, ops: Sequence[ev.FileOp]) -> None:
    for file in ops:
        target = transaction.resolve(file.path)
        if file.op == "delete":
            if not target.exists():
                continue
            transaction.snapshot(target)
            target.unlink()
            continue
        transaction.snapshot(target)
        transaction.mkdirs(target.parent)
        write_text_atomic(target, file.content)


def apply_change_set(
    world_dir: Path,
    *,
    line: str,
    round_no: int,
    applied: Sequence[ev.FileOp],
    owned: ev.AppOwned | None = None,
) -> ev.AppOwned:
    """Write an approved change set to the working tree without committing.

    The transaction restores every touched file on failure. The applied paths
    stay dirty on purpose; the terminal commit picks them up. Returns the
    updated :class:`AppOwned` so the caller can stage the approval event
    without forgetting the new hashes.
    """
    if owned is None:
        owned = ls.app_owned_paths(world_dir)
    _validate_apply_request(world_dir, applied, round_no=round_no, owned=owned)
    _require_clean(world_dir, owned)
    transaction = _Transaction(world_dir, line, owned=owned)
    try:
        _write_change_set_ops(transaction, applied)
    except BaseException as exc:
        _abort(transaction, exc, wrap=True)
    revision.bump(world_dir)
    logger.info(
        "Applied a change set of %d path(s) on round %02d (uncommitted)",
        len(applied),
        round_no,
    )
    expected_hashes = dict(owned.expected_hashes)
    expected_hashes.update(ev.applied_hashes(applied))
    return ev.AppOwned(log=owned.log, expected_hashes=expected_hashes, draft=owned.draft)


def apply_and_approve(
    world_dir: Path,
    *,
    line: str,
    round_no: int,
    change_set: dict,
    applied: Sequence[ev.FileOp],
    seq: int,
    auto: bool,
) -> ev.AppOwned:
    """Apply one change set and stage its approval event in one transaction.

    The author's approval and an immersive auto-approval differ only in who
    decided and where ``seq`` comes from, so both take this one path.
    """
    if round_no < 1:
        raise ValueError("round number must be positive")
    owned = ls.app_owned_paths(world_dir)
    _validate_apply_request(world_dir, applied, round_no=round_no, owned=owned)
    event = ev.approved_event(
        interaction_id=str(change_set.get("interaction_id") or ""),
        change_set_id=str(change_set.get("event_id") or ""),
        round_no=round_no,
        step=int(change_set.get("step") or 0),
        seq=seq,
        files=[{"path": file.path, "op": file.op} for file in applied],
        auto=auto,
    )
    _require_clean(world_dir, owned)
    log_relative = rounds.round_relative_path(round_no, DIRECTOR_LOG_FILE)
    _require_interaction_clean(world_dir, [log_relative], owned)
    transaction = _Transaction(world_dir, line, owned=owned)
    try:
        _write_change_set_ops(transaction, applied)
        transaction.snapshot(director_log_path(world_dir, round_no))
        transaction.mkdirs(round_dir(world_dir, round_no))
        rounds.append_records(world_dir, round_no, (event,))
        revision.bump(world_dir)
    except BaseException as exc:
        _abort(transaction, exc, wrap=True)
    finally:
        ev.invalidate_round_cache(world_dir, round_no)
        ls.invalidate_status_cache(world_dir)
    logger.info(
        "Applied and approved a change set of %d path(s) on round %02d (uncommitted)",
        len(applied),
        round_no,
    )
    expected_hashes = dict(owned.expected_hashes)
    expected_hashes.update(ev.applied_hashes(applied))
    return ev.AppOwned(log=owned.log, expected_hashes=expected_hashes, draft=owned.draft)


def with_player_action(
    world_dir: Path,
    round_no: int,
    applied: Sequence[ev.FileOp],
    *,
    already_applied: Collection[str] = (),
) -> tuple[ev.FileOp, ...]:
    """Fold the round's player-action draft into a change set writing its narrative.

    The draft stays an uncommitted, app-owned file until a change set writes
    this round's ``narrative.md``; then it is part of the same change set (and
    so of its approval/commit). A world-update-only change set never takes it.
    A draft already applied earlier in the same interaction is not folded again.
    """
    narrative = rounds.round_relative_path(round_no, NARRATIVE_FILE)
    if not any(file.path == narrative and file.op != "delete" for file in applied):
        return tuple(applied)
    action_path = rounds.round_relative_path(round_no, PLAYER_ACTION_FILE)
    if action_path in already_applied or any(file.path == action_path for file in applied):
        return tuple(applied)
    text = files.read_world_text(world_dir, action_path)
    if text is None or not text.strip():
        return tuple(applied)
    op = "create" if action_path in git.worktree_changes(world_dir).untracked else "update"
    return (*applied, ev.FileOp(path=action_path, op=op, content=text))


def finalize_interaction(
    world_dir: Path,
    *,
    line: str,
    round_no: int,
    records: Sequence[dict],
    applied: Sequence[ev.FileOp],
    owned: ev.AppOwned | None = None,
    require: str | None = None,
    verify_applied: bool = True,
) -> str:
    """Append the terminal records and commit the interaction as one node.

    ``applied`` is the interaction's complete net effect: content already on
    disk, which this call claims for the node. ``require`` decides the
    acceptance rule: ``narrative`` demands a non-empty round narrative, and
    ``None`` accepts anything; a world-scope change set is validated before it
    is staged, so it only has to exist.

    ``verify_applied=False`` means the interaction is being *settled without
    claiming* its applied content (a stale or hand-edited workspace). Then
    ``applied`` must be empty and only the director log is committed: the
    previously applied files stay dirty for the author, and nothing under the
    round tree is swept in by accident. The commit subject is built here from
    the interaction's stored round number, interaction number and user input.
    """
    if round_no < 1:
        raise ValueError("round number must be positive")
    if not records:
        raise ValueError("a finalized interaction needs at least one record")
    interaction_id = node_link.id_of_records(records)
    existing = [
        event
        for _index, event in round_events_cached(world_dir, round_no)
        if event.get("interaction_id") == interaction_id
    ]
    if not existing:
        raise ValueError("a finalized interaction must already have events in its round log")
    if terminal_event(existing) is not None:
        raise ValueError("the interaction already has a terminal event")
    user = ev.first_user_of(existing)
    if user is None:
        raise ValueError("a finalized interaction needs a user event in its round log")
    message = node_link.message(
        node_link.subject(round_no, user.get("interaction_no"), user.get("text")),
        interaction_id,
    )
    log_relative = rounds.round_relative_path(round_no, DIRECTOR_LOG_FILE)
    if not verify_applied and applied:
        raise ValueError("settling without claiming applied content requires applied=()")
    if owned is None:
        # The caller passes the interaction's complete net effect, so that is
        # the authoritative allowance for the normal path. When content is
        # being dropped, the allowance comes from the log instead.
        owned = (
            ev.AppOwned(log=log_relative, expected_hashes=ev.applied_hashes(applied))
            if verify_applied
            else ls.app_owned_paths(world_dir)
        )
    if verify_applied:
        stale = stale_paths(world_dir, ev.applied_hashes(applied))
        if stale:
            raise WorkspaceInconsistent(
                "the applied change sets no longer match the working tree: " + ", ".join(stale)
            )
    if require == "narrative":
        narrative_relative = rounds.round_relative_path(round_no, NARRATIVE_FILE)
        narrative = next(
            (file for file in applied if file.path == narrative_relative and file.op != "delete"),
            None,
        )
        if narrative is None or not narrative.content.strip():
            raise ValueError("the interaction does not write the round narrative")

    if verify_applied:
        # Claim exactly what is known: the log plus the applied paths. The
        # round *directory* is deliberately not a commit path, otherwise any
        # unrelated hand edit that happens to live under it would be swept into
        # the node (or block the commit forever).
        commit_paths = sorted({log_relative, *(file.path for file in applied)})
        _require_interaction_clean(world_dir, commit_paths, owned)
    else:
        # Only the log is claimed. Committing exactly that path means nothing
        # else can be swept into the node, so settling never depends on the
        # rest of the working tree being clean.
        if git.worktree_changes(world_dir).staged:
            raise WorkspaceInconsistent(
                "The world repository has staged changes; commit or unstage them first"
            )
        commit_paths = [log_relative]
    transaction = _Transaction(world_dir, line, owned=owned, track_git=True)
    try:
        transaction.snapshot(director_log_path(world_dir, round_no))
        transaction.mkdirs(round_dir(world_dir, round_no))
        rounds.append_records(world_dir, round_no, records)
        tip = git.commit_paths(world_dir, message=message, line=line, paths=commit_paths)
    except BaseException as exc:
        _abort(transaction, exc, wrap=False)
    finally:
        ev.invalidate_round_cache(world_dir, round_no)
        ls.invalidate_status_cache(world_dir)
    revision.bump(world_dir)
    logger.info("Interaction committed on %s: %s", line, tip[:12])
    return tip


def commit_manual_edit(
    world_dir: Path,
    *,
    line: str,
    round_no: int,
    paths: Sequence[str],
    message: str,
    record: dict | None = None,
) -> str:
    """Commit manual creative edits, optionally appending one in-round log event.

    When ``record`` is provided (an in-round edit after the round prefix was
    frozen), it is appended to that round's ``director.jsonl`` and committed
    atomically with ``paths`` inside the same transaction.
    """
    if not paths:
        raise ValueError("a manual commit needs at least one path")
    commit_paths = sorted(set(paths))
    log_relative: str | None = None
    if record is not None:
        log_relative = rounds.round_relative_path(round_no, DIRECTOR_LOG_FILE)
        commit_paths = sorted({log_relative, *commit_paths})
    transaction = _Transaction(world_dir, line, owned=ev.AppOwned(), track_git=True)
    try:
        if record is not None:
            transaction.snapshot(director_log_path(world_dir, round_no))
            transaction.mkdirs(round_dir(world_dir, round_no))
            rounds.append_records(world_dir, round_no, (record,))
        tip = git.commit_paths(world_dir, message=message, line=line, paths=commit_paths)
    except BaseException as exc:
        _abort(transaction, exc, wrap=False)
    finally:
        if record is not None:
            ev.invalidate_round_cache(world_dir, round_no)
            ls.invalidate_status_cache(world_dir)
    revision.bump(world_dir)
    logger.info("Manual edit committed on %s: %s (%d file(s))", line, tip[:12], len(paths))
    return tip


def bytes_sha256(content: bytes | None) -> str | None:
    """The sha256 of workspace bytes, or None when the path is absent."""
    return None if content is None else hashlib.sha256(content).hexdigest()


def base_state_hashes(world_dir: Path, paths: Sequence[str]) -> dict[str, str | None]:
    """Capture the sha256 of each path's workspace bytes, in first-seen order."""
    hashes: dict[str, str | None] = {}
    for path in paths:
        if path not in hashes:
            hashes[path] = bytes_sha256(files.read_world_bytes(world_dir, path))
    return hashes
