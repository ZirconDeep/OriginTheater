"""Write/edit/delete operation validation and folding."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import yaml

from server.world.events import FileOp
from server.world.files.concepts import (
    _parse_post,
    _required_field_reason,
    is_markdown_path,
    is_yaml_path,
)
from server.world.files.paths import (
    _has_hidden_segment,
    _is_plot_path,
    _path_parts,
    _same_path_key,
    is_exact_index_path,
    is_index_path,
    is_root_index,
)
from server.world.paths import PLAYER_ACTION_FILE, WORLD_FILE, path_key

_NARRATIVE_PATH_PATTERN = re.compile(r"^plot/round-\d+/narrative\.md$")
_PLAYER_ACTION_SUFFIX = f"/{PLAYER_ACTION_FILE}"


Effects = dict[str, tuple[str, str | None]]


@dataclass(frozen=True)
class FileWrite:
    path: str
    content: str


@dataclass(frozen=True)
class FileEdit:
    path: str
    old: str
    new: str


@dataclass(frozen=True)
class FileDelete:
    path: str


FileOperation = FileWrite | FileEdit | FileDelete


def _relative_path_reason(path: str) -> str | None:
    """The shared rejection reason for a non-normalised path, or None.

    Delegates to :func:`_path_parts` so a path the read side refuses can never
    be written either: ``:`` (drive-relative / NTFS ADS), a backslash, a hidden
    segment, and a segment with surrounding dots or spaces (Windows strips
    them, so the recorded path would not name the file actually written) are
    all rejected here too.
    """
    if _has_hidden_segment(path):
        return "path contains a hidden segment"
    if _path_parts(path) is None:
        return "path must be a normalised relative POSIX path"
    return None


def validate_path(path: str, *, narrative_path: str) -> str | None:
    """Returns a rejection reason, or None when the path may be written.

    ``narrative_path`` itself must be a well-formed round narrative path so a
    caller mistake cannot widen the allowlist.
    """
    if not _NARRATIVE_PATH_PATTERN.fullmatch(narrative_path):
        raise ValueError("narrative_path must match plot/round-XX/narrative.md")
    relative_reason = _relative_path_reason(path)
    if relative_reason is not None:
        return relative_reason
    if path == narrative_path or is_exact_index_path(path):
        return None
    if _same_path_key(path, narrative_path) or is_index_path(path):
        return "reserved path must use exact casing"
    if _same_path_key(path, WORLD_FILE):
        return "world.json is program-managed"
    if _is_plot_path(path):
        return "only the round narrative may be written under plot/"
    return None


def validate_delete_path(path: str) -> str | None:
    """Returns a rejection reason, or None when the path may be deleted.

    Deletion covers any non-reserved file (including concepts, other text
    files, and subdirectory ``index.md`` navigation pages); files under
    ``plot/``, root ``index.md``, and ``world.json`` are never deleted by a
    plan.
    """
    relative_reason = _relative_path_reason(path)
    if relative_reason is not None:
        return relative_reason
    if is_root_index(path) or _same_path_key(path, WORLD_FILE) or _is_plot_path(path):
        return "plot files, root index.md and world.json cannot be deleted"
    if is_index_path(path) and not is_exact_index_path(path):
        return "reserved path must use exact casing"
    return None


def validate_concept(content: str) -> str | None:
    """Returns a frontmatter rejection reason, or None when acceptable.

    Only the required fields are checked: ``type`` is a free-form string, so
    the path and the type never have to agree.
    """
    parsed = _parse_post(content)
    if parsed is None:
        return "frontmatter is not valid YAML"
    return _required_field_reason(parsed[0])


def validate_file_content(path: str, content: str) -> str | None:
    """Validate content by file format for non-narrative, non-index paths."""
    if is_markdown_path(path):
        return validate_concept(content)
    if is_yaml_path(path):
        try:
            yaml.safe_load(content)
        except (yaml.YAMLError, RecursionError) as exc:
            return f"invalid YAML: {exc}"
        return None
    if path.lower().endswith(".json"):
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            return f"invalid JSON: {exc}"
        return None
    return None


def apply_one(
    effects: Effects,
    operation: FileOperation,
    *,
    narrative_path: str,
    read_file: Callable[[str], str | None],
    file_exists: Callable[[str], bool] | None = None,
) -> tuple[str | None, tuple[str, ...]]:
    """Apply one operation to ``effects`` in place.

    Returns ``(label, warnings)``: ``label`` is the path's new net effect
    (``create`` / ``update`` / ``edit`` / ``delete``) or None when the
    operation was dropped; ``warnings`` explains the duplicate-path notice and
    any drop, in the order the caller would have emitted them before the
    split. Operations collapse into one ordered net effect per path: a write
    after a delete recreates the path and a delete after a write removes it.
    """

    def current_content(path: str) -> str | None:
        if path in effects:
            return effects[path][1]
        return read_file(path)

    duplicate = (
        f"duplicate path {operation.path}: applying in order" if operation.path in effects else None
    )

    def outcome(label: str | None, *extra: str | None) -> tuple[str | None, tuple[str, ...]]:
        warnings = tuple(item for item in (duplicate, *extra) if item is not None)
        return label, warnings

    case_alias = next(
        (
            existing
            for existing in effects
            if existing != operation.path and _same_path_key(existing, operation.path)
        ),
        None,
    )
    if case_alias is not None:
        return outcome(
            None,
            f"dropped {operation.path}: path differs only by case from {case_alias}",
        )

    if isinstance(operation, FileDelete):
        reason = validate_delete_path(operation.path)
        if reason is not None:
            return outcome(None, f"dropped delete {operation.path}: {reason}")
        current = current_content(operation.path)
        if (
            current is None
            and operation.path not in effects
            and (file_exists is None or not file_exists(operation.path))
        ):
            return outcome(None, f"dropped delete {operation.path}: file does not exist")
        effects[operation.path] = ("delete", None)
        return outcome("delete")
    reason = validate_path(operation.path, narrative_path=narrative_path)
    if reason is not None:
        return outcome(None, f"dropped {operation.path}: {reason}")
    current = current_content(operation.path)

    if isinstance(operation, FileWrite):
        content = operation.content
        label = "update" if current is not None else "create"
    else:
        if not operation.old:
            return outcome(None, f"dropped edit {operation.path}: snippet must not be empty")
        if current is None:
            return outcome(None, f"dropped edit {operation.path}: file does not exist")
        occurrences = current.count(operation.old)
        if occurrences != 1:
            return outcome(
                None, f"dropped edit {operation.path}: snippet occurs {occurrences} times"
            )
        content = current.replace(operation.old, operation.new, 1)
        label = "edit"

    if _same_path_key(operation.path, narrative_path) and not content.strip():
        return outcome(None, f"dropped {label} {operation.path}: narrative must not be empty")
    if not (_same_path_key(operation.path, narrative_path) or is_index_path(operation.path)):
        content_reason = validate_file_content(operation.path, content)
        if content_reason is not None:
            return outcome(None, f"dropped {label} {operation.path}: {content_reason}")

    effects[operation.path] = (label, content)
    return outcome(label)


def to_file_ops(effects: Effects) -> tuple[FileOp, ...]:
    """Turn the accumulated net effects into the value callers consume."""
    return tuple(
        FileOp(path=path, op=label, content=content if content is not None else "")
        for path, (label, content) in effects.items()
    )


def validate_ops(ops: Sequence[FileOp], *, narrative_path: str) -> str | None:
    """The reason this change set is invalid, or None when it may be applied.

    One rule for both the loop (which fails before a card exists) and the
    application transaction, so a change set that passes one cannot fail the
    other.
    """
    if not _NARRATIVE_PATH_PATTERN.fullmatch(narrative_path):
        raise ValueError("narrative_path must match plot/round-XX/narrative.md")
    action_path = narrative_path.rsplit("/", 1)[0] + _PLAYER_ACTION_SUFFIX
    has_narrative = any(file.path == narrative_path and file.op != "delete" for file in ops)
    seen: dict[str, str] = {}
    for file in ops:
        key = path_key(file.path)
        previous = seen.get(key)
        if previous is not None and previous != file.path:
            return f"invalid change-set path {file.path!r}: differs only by case from {previous!r}"
        seen[key] = file.path
        if file.path == action_path and has_narrative and file.op != "delete":
            # Engine-included operation: the round's player-action draft is
            # folded into the change set that writes the round narrative.
            # Model tools never reach this branch: validate_path (used while
            # folding write/edit/delete calls) still refuses every plot path.
            if not file.content.strip():
                return f"invalid player action {file.path!r}: player action must not be empty"
            continue
        if file.op == "delete":
            reason = validate_delete_path(file.path)
        else:
            reason = validate_path(file.path, narrative_path=narrative_path)
        if reason is not None:
            return f"invalid change-set path {file.path!r}: {reason}"
        if file.op == "delete":
            continue
        if _same_path_key(file.path, narrative_path):
            if not file.content.strip():
                return f"invalid narrative {file.path!r}: narrative must not be empty"
            continue
        if is_index_path(file.path):
            continue
        content_reason = validate_file_content(file.path, file.content)
        if content_reason is not None:
            return f"invalid content {file.path!r}: {content_reason}"
    return None
