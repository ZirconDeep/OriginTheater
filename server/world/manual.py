"""Manual creative edits and external working-tree change management.

Both in-app edits and external editor changes (VS Code, Obsidian, etc.) share
this single model: uncommitted edits live in the working tree outside
``AppOwned``, are inspected with unified diffs, validated against a
creative-only allowlist, and committed explicitly as either an ordinary Git
node (out-of-round) or a self-terminal ``manual_edit`` v3 event (in-round,
leaving the frozen round prefix untouched).

This module belongs to the ``world`` layer and must not import ``server.engine``.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from server.runtime.fs import write_text_atomic
from server.world import effects, files, git, node_link, revision, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world.paths import (
    DIRECTOR_LOG_FILE,
    PLOT_DIR,
    WORLD_FILE,
    existing_path_case,
    path_key,
)

ManualOp = Literal["create", "update", "delete"]

_NARRATIVE_RE = re.compile(r"^plot/round-(\d+)/narrative\.md$")
_PLAYER_ACTION_RE = re.compile(r"^plot/round-(\d+)/player-action\.md$")


class StagedChangesError(Exception):
    """The Git index has staged changes; manual commit/discard cannot proceed."""


class StaleFileError(Exception):
    """The file no longer holds the bytes the editor started from."""


class ForbiddenManualChanges(Exception):
    """One or more dirty paths cannot be committed as manual creative edits."""

    def __init__(self, paths: Sequence[str]) -> None:
        self.paths = list(paths)
        super().__init__("forbidden manual changes: " + ", ".join(self.paths))


@dataclass(frozen=True)
class ManualChangeFile:
    path: str
    op: ManualOp
    allowed: bool
    reason: str | None
    warning: str | None
    diff: str
    before_chars: int | None
    after_chars: int | None


@dataclass(frozen=True)
class ManualChangesSnapshot:
    staged: tuple[str, ...]
    files: tuple[ManualChangeFile, ...]
    round_no: int
    in_round: bool


@dataclass(frozen=True)
class ManualChangesSummary:
    count: int
    signature: str


def _is_plot_path(path: str) -> bool:
    return path_key(path).startswith(f"{path_key(PLOT_DIR)}/")


def _is_director_log_path(path: str) -> bool:
    return _is_plot_path(path) and path_key(path.rsplit("/", 1)[-1]) == path_key(DIRECTOR_LOG_FILE)


_NO_NEWLINE_MARKER = "\\ No newline at end of file"


def _trailing_newline_diff(path: str, before: str, lines: list[str]) -> str:
    """The diff of a file whose only change is its final newline."""
    count = len(lines)
    header = [f"--- a/{path}", f"+++ b/{path}", f"@@ -{count},1 +{count},1 @@", f"-{lines[-1]}"]
    if before.endswith("\n"):
        return "\n".join([*header, f"+{lines[-1]}", _NO_NEWLINE_MARKER])
    return "\n".join([*header, _NO_NEWLINE_MARKER, f"+{lines[-1]}"])


def unified_diff_text(path: str, before: str | None, after: str | None) -> str:
    """Standard unified diff text between ``before`` and ``after``."""
    before_lines = [] if before is None else before.splitlines()
    after_lines = [] if after is None else after.splitlines()
    fromfile = "/dev/null" if before is None else f"a/{path}"
    tofile = "/dev/null" if after is None else f"b/{path}"
    if (
        before is not None
        and after is not None
        and before != after
        and before_lines == after_lines
    ):
        # Only the final newline changed: splitlines() hides it, so the review
        # page would show an empty diff for a real change.
        return _trailing_newline_diff(path, before, before_lines)
    return "\n".join(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=fromfile,
            tofile=tofile,
            lineterm="",
            n=3,
        )
    )


def _decode_utf8_text(raw: bytes | None) -> str | None:
    if raw is None or b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _round_has_frozen_prefix(world_dir: Path, round_no: int) -> bool:
    return any(
        ev.event_type(event) == ev.USER
        for _index, event in ev.round_events_cached(world_dir, round_no)
    )


def validate_creative_path(
    world_dir: Path,
    path: str,
    *,
    op: str,
    head_paths: Collection[str] | None = None,
) -> str | None:
    """Return a Chinese rejection reason when ``path`` is not editable, else None."""
    if files.has_hidden_segment(path):
        return "隐藏文件或系统目录不能手动修改"
    if files.relative_path_parts(path) is None:
        return "文件路径不合法"
    if files.path_uses_alias(world_dir, path):
        return "符号链接或重解析点不能手动修改"
    if op != "delete" and not files.resolved_inside_without_hidden(world_dir, path):
        return "文件路径超出世界目录或指向隐藏目录"
    if path_key(path) == path_key(WORLD_FILE):
        return "world.json 是系统文件，不能手动修改"
    if op == "delete" and files.is_root_index(path):
        return "根目录 index.md 不能删除"
    if files.is_index_path(path) and not files.is_exact_index_path(path):
        return "保留文件名 index.md 需使用小写"
    if _is_plot_path(path):
        if _is_director_log_path(path):
            return "director.jsonl 是系统交互日志，不能手动修改"
        if _NARRATIVE_RE.fullmatch(path):
            in_head = (
                path in head_paths
                if head_paths is not None
                else git.head_has_path(world_dir, path)
            )
            if op == "update" and in_head:
                return None
            return "只能修改已有轮次的 narrative.md，不能新建或删除剧情正文"
        action_match = _PLAYER_ACTION_RE.fullmatch(path)
        if action_match is not None:
            narrative_rel = f"plot/round-{action_match.group(1)}/narrative.md"
            in_head = (
                narrative_rel in head_paths
                if head_paths is not None
                else git.head_has_path(world_dir, narrative_rel)
            )
            if in_head:
                return None
            return "只能修改已完成轮次的 player-action.md"
        return "plot/ 下仅允许修改已有轮次的剧情正文与玩家行动"
    return None


def _non_blocking_warning(path: str, text: str) -> str | None:
    if _is_plot_path(path) or files.is_index_path(path):
        return None
    return files.validate_file_content(path, text)


def _foreign_dirty(world_dir: Path) -> tuple[git.WorktreeChanges, list[str]]:
    changes = git.worktree_changes(world_dir)
    owned = ls.app_owned_paths(world_dir)
    foreign = [p for p in changes.dirty if not effects.owns_path(world_dir, p, owned)]
    return changes, foreign


def _case_collision_reason(
    paths: Sequence[str], head_paths: Collection[str]
) -> dict[str, str]:
    reasons: dict[str, str] = {}
    by_key: dict[str, list[str]] = {}
    for p in paths:
        by_key.setdefault(path_key(p), []).append(p)
    for group in by_key.values():
        if len(group) > 1:
            for p in group:
                reasons[p] = "存在仅大小写不同的冲突路径"
    head_by_key: dict[str, set[str]] = {}
    for h in head_paths:
        head_by_key.setdefault(path_key(h), set()).add(h)
    for p in paths:
        if p in reasons:
            continue
        matching = head_by_key.get(path_key(p))
        if matching and any(h != p for h in matching):
            reasons[p] = "与已有追踪文件仅大小写不同，请先还原"
    return reasons


def inspect_changes(world_dir: Path) -> ManualChangesSnapshot:
    """Inspect all non-AppOwned dirty paths in ``world_dir`` with unified diffs."""
    changes, foreign = _foreign_dirty(world_dir)
    head_blobs, head_paths = git.head_snapshot(world_dir, foreign)
    collisions = _case_collision_reason(foreign, head_paths)
    items: list[ManualChangeFile] = []

    for rel in foreign:
        head_bytes = head_blobs.get(rel)
        parts = files.relative_path_parts(rel)
        exists_on_disk = parts is not None and os.path.lexists(world_dir.joinpath(*parts))
        if head_bytes is not None and not exists_on_disk:
            op: ManualOp = "delete"
        elif head_bytes is not None:
            op = "update"
        else:
            op = "create"

        reason = collisions.get(rel) or validate_creative_path(
            world_dir, rel, op=op, head_paths=head_paths
        )
        if reason is not None:
            items.append(
                ManualChangeFile(
                    path=rel, op=op, allowed=False, reason=reason, warning=None,
                    diff="", before_chars=None, after_chars=None,
                )
            )
            continue
        before_text = _decode_utf8_text(head_bytes) if head_bytes is not None else None
        after_text: str | None = None
        warning: str | None = None

        if op != "delete" and not files.path_uses_alias(world_dir, rel):
            target = world_dir.joinpath(*parts)
            if not target.is_file():
                reason = "不是普通文件，不能作为创作内容提交"
            else:
                try:
                    after_bytes = target.read_bytes()
                except OSError:
                    after_bytes = None
                    reason = "无法读取文件内容"
                if after_bytes is not None:
                    decoded = _decode_utf8_text(after_bytes)
                    if decoded is None:
                        reason = "非 UTF-8 文本文件，不能作为创作内容提交"
                    else:
                        after_text = decoded
                        if _NARRATIVE_RE.fullmatch(rel) and not after_text.strip():
                            reason = "剧情正文不能为空"
                        if reason is None:
                            warning = _non_blocking_warning(rel, after_text)

        if (
            (op != "delete" and after_text is None)
            or (head_bytes is not None and before_text is None)
        ):
            diff = ""
        else:
            diff = unified_diff_text(rel, before_text, after_text)

        items.append(
            ManualChangeFile(
                path=rel,
                op=op,
                allowed=reason is None,
                reason=reason,
                warning=warning,
                diff=diff,
                before_chars=len(before_text) if before_text is not None else None,
                after_chars=len(after_text) if after_text is not None else None,
            )
        )

    round_no = rounds.target_round_number(world_dir)
    in_round = _round_has_frozen_prefix(world_dir, round_no)
    return ManualChangesSnapshot(
        staged=changes.staged,
        files=tuple(items),
        round_no=round_no,
        in_round=in_round,
    )


def changes_summary(world_dir: Path) -> ManualChangesSummary:
    """Lightweight count + stat signature for idle ``/run`` polling."""
    changes, foreign = _foreign_dirty(world_dir)
    count = len(set(changes.staged) | set(foreign))
    if count == 0:
        return ManualChangesSummary(count=0, signature="")
    hasher = hashlib.sha256()
    hasher.update(repr(changes.staged).encode("utf-8"))
    for rel in foreign:
        parts = files.relative_path_parts(rel)
        if parts is None:
            hasher.update(f"{rel}:bad\n".encode())
            continue
        target = world_dir.joinpath(*parts)
        try:
            st = os.lstat(target)
            entry = f"{rel}:1:{st.st_size}:{st.st_mtime_ns}\n"
        except OSError:
            entry = f"{rel}:0:-1:-1\n"
        hasher.update(entry.encode("utf-8"))
    return ManualChangesSummary(count=count, signature=hasher.hexdigest()[:16])


def read_creative_file(world_dir: Path, path: str) -> tuple[str, str | None, str]:
    """Read one creative file for in-app editing.

    Returns ``(content, warning, sha256)``; the hash is the file's current
    bytes on disk, the base state a later save is checked against.
    """
    reason = validate_creative_path(world_dir, path, op="update")
    if reason is not None:
        raise ValueError(reason)
    raw = files.read_world_bytes(world_dir, path)
    if raw is None:
        raise FileNotFoundError(path)
    text = _decode_utf8_text(raw)
    if text is None:
        raise ValueError("非 UTF-8 文本文件，无法在线编辑")
    return text, _non_blocking_warning(path, text), hashlib.sha256(raw).hexdigest()


def _check_case_collision_on_disk(
    world_dir: Path, path: str, head_paths: Collection[str]
) -> None:
    target_key = path_key(path)
    for tracked in head_paths:
        if tracked != path and path_key(tracked) == target_key:
            raise ValueError(f"路径 {path!r} 与已有追踪路径 {tracked!r} 仅大小写不同")
    parts = path.split("/")
    for depth in range(1, len(parts) + 1):
        candidate = "/".join(parts[:depth])
        existing = existing_path_case(world_dir, candidate)
        if existing is not None and existing != candidate:
            raise ValueError(f"路径 {path!r} 与已有路径 {existing!r} 仅大小写不同")


def write_creative_file(
    world_dir: Path, path: str, content: str, *, before_sha256: str | None = None
) -> str | None:
    """Save one creative file into the working tree without committing.

    ``before_sha256`` is the hash of the bytes the editor started from: when it
    is given, the file must still hold exactly those bytes, so an external
    edit between load and save is reported instead of overwritten.
    """
    if "\x00" in content:
        raise ValueError("文件内容包含非法空字节")
    parts = files.relative_path_parts(path)
    if parts is None:
        raise ValueError("文件路径不合法")
    head_paths = git.head_tree_paths(world_dir)
    is_plot = _is_plot_path(path)
    exists_on_disk = files.contained_file(world_dir, path) is not None
    head_exists = path in head_paths if is_plot else False
    op: ManualOp = "update" if (exists_on_disk or head_exists) else "create"
    reason = validate_creative_path(world_dir, path, op=op, head_paths=head_paths)
    if reason is not None:
        raise ValueError(reason)
    _check_case_collision_on_disk(world_dir, path, head_paths)
    if _NARRATIVE_RE.fullmatch(path) and not content.strip():
        raise ValueError("剧情正文不能为空")
    if before_sha256:
        current = files.read_world_bytes(world_dir, path)
        if current is None or hashlib.sha256(current).hexdigest() != before_sha256:
            raise StaleFileError(path)
    target = world_dir.joinpath(*parts)
    if target.exists() and target.is_dir():
        raise ValueError("目标路径是目录，不能写入")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError) as exc:
        raise ValueError("父路径已被同名文件占用") from exc
    write_text_atomic(target, content)
    revision.bump(world_dir)
    return _non_blocking_warning(path, content)


def delete_creative_file(world_dir: Path, path: str) -> None:
    """Delete one creative file from the working tree without committing."""
    reason = validate_creative_path(world_dir, path, op="delete")
    if reason is not None:
        raise ValueError(reason)
    resolved = files.contained_file(world_dir, path)
    if resolved is None:
        raise FileNotFoundError(path)
    resolved.unlink()
    files.prune_empty_parents(world_dir.resolve(), resolved.parent)
    revision.bump(world_dir)


def commit_changes(world_dir: Path, *, line: str, note: str | None = None) -> dict:
    """Commit all current manual creative edits atomically."""
    snapshot = inspect_changes(world_dir)
    if snapshot.staged:
        raise StagedChangesError(
            "The world repository has staged changes; commit or unstage them first"
        )
    if not snapshot.files:
        raise ValueError("没有可提交的手动修改")
    forbidden = [item.path for item in snapshot.files if not item.allowed]
    if forbidden:
        raise ForbiddenManualChanges(forbidden)
    note_text = (note or "").strip() or None
    paths = [item.path for item in snapshot.files]
    record: dict | None = None
    if snapshot.in_round:
        interaction_id = ev.new_interaction_id()
        record = ev.manual_edit_event(
            interaction_id=interaction_id,
            round_no=snapshot.round_no,
            files=[
                {"path": item.path, "op": item.op, "diff": item.diff}
                for item in snapshot.files
            ],
            note=note_text,
        )
        message = node_link.message(
            node_link.manual_subject(paths, note_text, round_no=snapshot.round_no),
            interaction_id,
        )
    else:
        message = node_link.manual_subject(paths, note_text)
    tip = effects.commit_manual_edit(
        world_dir,
        line=line,
        round_no=snapshot.round_no,
        paths=paths,
        message=message,
        record=record,
    )
    return {
        "commit": tip,
        "round": snapshot.round_no,
        "in_round": snapshot.in_round,
        "files": paths,
    }


def discard_changes(world_dir: Path, *, paths: Sequence[str] | None = None) -> list[str]:
    """Restore selected (or all) non-AppOwned dirty paths to HEAD."""
    changes, foreign = _foreign_dirty(world_dir)
    if changes.staged:
        raise StagedChangesError(
            "The world repository has staged changes; commit or unstage them first"
        )
    if paths is None:
        targets = list(foreign)
    else:
        if not paths:
            raise ValueError("请指定要还原的文件路径")
        foreign_set = set(foreign)
        seen: set[str] = set()
        targets = []
        for p in paths:
            if p not in foreign_set:
                raise ValueError(f"路径不在未提交的手动修改中: {p}")
            if p not in seen:
                seen.add(p)
                targets.append(p)
    if not targets:
        return []
    before_rounds = set(rounds.round_numbers(world_dir))
    try:
        git.discard_paths(world_dir, targets)
    finally:
        for round_no in before_rounds | set(rounds.round_numbers(world_dir)):
            ev.invalidate_round_cache(world_dir, round_no)
        ls.invalidate_status_cache(world_dir)
        revision.bump(world_dir)
    return targets
