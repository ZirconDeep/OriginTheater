"""Path normalization, containment, alias checks, and external read grants."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Sequence
from pathlib import Path

from server.world.paths import DIRECTOR_LOG_FILE, INDEX_FILE, PLOT_DIR, path_key

_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:/")


_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)


def _path_parts(path: str, *, host_guard: bool = True) -> list[str] | None:
    """The normalised segments of a world-relative path, or None when unsafe.

    The structural checks (empty, NUL, absolute, backslash, empty/``.``/``..``
    segments) hold on every host. ``host_guard`` adds the Windows-only rules:
    ``:`` is refused because ``C:foo`` is a drive-relative path that NTFS
    resolves against the process working directory, a way out of the world; a
    segment with surrounding dots or spaces is refused because Windows strips
    them, so ``lore./x.md`` and ``lore /x.md`` would name the real ``lore/x.md``
    while the recorded path differs, which desynchronises the applied-path
    hashes; reserved device names are refused as in Git refs. Only callers that
    restore what the host itself already holds may switch it off.

    Being conservative here is free: the model writes the paths it is told to
    write, and the world bundle never needs a trailing dot to be meaningful.
    """
    if not path or "\x00" in path or path.startswith("/") or "\\" in path:
        return None
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    if not host_guard:
        return parts
    if ":" in path:
        return None
    for part in parts:
        if part != part.strip() or part != part.rstrip("."):
            return None
        if part.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
            return None
    return parts


def _resolved_inside(world_dir: Path, target: Path) -> Path | None:
    """Resolve ``target`` and accept it only when it stays inside the world.

    The *resolved* segments are checked for hidden ones as well: a Windows 8.3
    short name (``GIT~1``) or a junction can name ``.git`` without the input
    string ever containing a dot.
    """
    root = world_dir.resolve()
    try:
        resolved = target.resolve()
    except OSError:
        return None
    if not resolved.is_relative_to(root):
        return None
    return resolved


def _hidden_resolved(world_dir: Path, resolved: Path) -> bool:
    root = world_dir.resolve()
    relative = resolved.relative_to(root).as_posix()
    return _has_hidden_segment(relative)


def _same_path_key(left: str, right: str) -> bool:
    return path_key(left) == path_key(right)


def _is_plot_path(path: str) -> bool:
    return path_key(path).startswith(f"{path_key(PLOT_DIR)}/")


def is_root_index(path: str) -> bool:
    """Whether ``path`` names the world root ``index.md`` (host casing rules)."""
    return _same_path_key(path, INDEX_FILE)


def is_index_path(path: str) -> bool:
    """Whether ``path`` names a navigation ``index.md`` outside ``plot/``."""
    return not _is_plot_path(path) and _same_path_key(path.rsplit("/", 1)[-1], INDEX_FILE)


def is_exact_index_path(path: str) -> bool:
    """Whether ``path`` names a navigation ``index.md`` with exact lowercase spelling."""
    return not _is_plot_path(path) and path.rsplit("/", 1)[-1] == INDEX_FILE


def is_director_log_path(path: str) -> bool:
    """Whether ``path`` names a round's ``director.jsonl`` inside ``plot/``."""
    return _is_plot_path(path) and _same_path_key(path.rsplit("/", 1)[-1], DIRECTOR_LOG_FILE)


def _is_alias(path: Path) -> bool:
    if path.is_symlink():
        return True
    if os.name != "nt":
        return False
    try:
        attributes = os.lstat(path).st_file_attributes
    except (OSError, AttributeError):
        return False
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def relative_path_parts(path: str, *, host_guard: bool = True) -> tuple[str, ...] | None:
    """Validated relative path segments inside a world, or ``None`` if unsafe.

    ``host_guard=False`` keeps only the structural checks, for callers that act
    on paths the host filesystem already accepted (restoring an external file).
    """
    parts = _path_parts(path, host_guard=host_guard)
    return tuple(parts) if parts is not None else None


def path_uses_alias(world_dir: Path, path: str) -> bool:
    """Whether any original path component is a symlink, junction or reparse point."""
    parts = _path_parts(path)
    if parts is None:
        return True
    current = world_dir
    for part in parts:
        current = current / part
        if _is_alias(current):
            return True
    return False


def contained_file(world_dir: Path, path: str) -> Path | None:
    """The resolved regular file a world-relative path names, or None.

    Absolute paths, traversal, backslashes, drive letters, symbolic links,
    hidden segments (before or after resolution) and resolved paths outside
    the world root are all refused, so reads can never escape the bundle.
    """
    parts = _path_parts(path)
    if parts is None or _has_hidden_segment(path) or path_uses_alias(world_dir, path):
        return None
    target = world_dir
    for part in parts:
        target = target / part
    resolved = _resolved_inside(world_dir, target)
    if resolved is None or not resolved.is_file() or _hidden_resolved(world_dir, resolved):
        return None
    return resolved


def read_world_text(world_dir: Path, path: str) -> str | None:
    """The current working-tree text of a world-relative file, or None.

    A file that is not valid UTF-8 reads as absent rather than raising: one
    hand-written or externally generated file must not make the world
    unreadable (it would otherwise 500 the tree, the prompt assembly and every
    tool read).
    """
    resolved = contained_file(world_dir, path)
    if resolved is None:
        return None
    try:
        return resolved.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def read_world_bytes(world_dir: Path, path: str) -> bytes | None:
    """The raw working-tree bytes of a world-relative file, or None when absent.

    This is the single reader behind content hashing and change verification,
    so a hash always describes exactly the bytes on disk. An unreadable file
    raises instead of reading as absent: a verification failure must never
    look like a missing file.
    """
    resolved = contained_file(world_dir, path)
    if resolved is None:
        return None
    return resolved.read_bytes()


def has_hidden_segment(path: str) -> bool:
    """Whether any component in a POSIX path starts with ``.``."""
    return _has_hidden_segment(path)


def is_alias(path: Path) -> bool:
    """Whether ``path`` is a symlink, Windows junction or reparse point."""
    return _is_alias(path)


def resolved_inside_without_hidden(world_dir: Path, path: str) -> bool:
    """Whether ``path`` resolves inside ``world_dir`` without entering hidden dirs."""
    parts = _path_parts(path)
    if parts is None:
        return False
    target = world_dir.joinpath(*parts)
    resolved = _resolved_inside(world_dir, target)
    if resolved is None:
        return False
    root = world_dir.resolve()
    return resolved == root or not _hidden_resolved(world_dir, resolved)


def prune_empty_parents(root: Path, start: Path) -> None:
    """Remove empty parent directories starting at ``start``, stopping at ``root``."""
    current = start
    while current != root:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def _has_hidden_segment(path: str) -> bool:
    return any(part.startswith(".") and part not in (".", "..") for part in path.split("/"))


def contained_dir(world_dir: Path, path: str) -> Path | None:
    """The resolved directory a world-relative path names, or None.

    ``.`` names the world root. A single trailing slash is accepted because
    ``LIST`` shows directories that way. The same containment rules as
    :func:`contained_file` apply, including the resolved hidden-segment check.
    """
    if path in ("", "."):
        return world_dir.resolve()
    normalised = path[:-1] if path.endswith("/") else path
    parts = _path_parts(normalised)
    if parts is None or _has_hidden_segment(normalised) or path_uses_alias(world_dir, normalised):
        return None
    target = world_dir
    for part in parts:
        target = target / part
    resolved = _resolved_inside(world_dir, target)
    if resolved is None or not resolved.is_dir():
        return None
    if resolved != world_dir.resolve() and _hidden_resolved(world_dir, resolved):
        return None
    return resolved


def external_candidate(value: str) -> Path | None:
    """The absolute path a model wrote, or None when it is not external syntax.

    Only a drive path on Windows and a rooted path elsewhere count: a UNC
    share, a drive-relative ``C:foo`` and a backslash path are not external
    syntax, so they keep falling through to the world-relative rules and stay
    refused.
    """
    text = value.strip().replace("\\", "/")
    if not text:
        return None
    if os.name == "nt":
        if not _WINDOWS_ABS_RE.match(text) or text.startswith("//"):
            return None
        return Path(text)
    if text.startswith("//") or not text.startswith("/"):
        return None
    return Path(text)


def _external_reason(roots: Sequence[Path]) -> str:
    if not roots:
        return "outside the world: no external directory is granted yet"
    return "outside the world: the path is not inside a granted directory"


def granted_path(roots: Sequence[Path], path: str) -> Path | None:
    """The resolved path a grant allows, or None when no grant covers it.

    Containment is decided on the resolved path, so a symbolic link (or a
    Windows junction) that leaves the granted directory is refused; hidden
    segments inside the grant are refused too, so a granted folder still
    cannot expose ``.git`` or ``.ssh``.
    """
    candidate = external_candidate(path)
    if candidate is None:
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    for root in roots:
        try:
            if resolved != root and not resolved.is_relative_to(root):
                continue
            relative = "" if resolved == root else resolved.relative_to(root).as_posix()
        except (OSError, ValueError):
            continue
        if relative and (_path_parts(relative) is None or _has_hidden_segment(relative)):
            return None
        return resolved
    return None
