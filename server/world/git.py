"""Thin synchronous wrapper around dulwich for world repositories.

Every function here blocks; callers in async code must run them in a thread.
"""

from __future__ import annotations

import contextlib
import heapq
import logging
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from dulwich import porcelain
from dulwich.diff_tree import tree_changes
from dulwich.errors import NotGitRepository
from dulwich.gc import GCStats, find_unreachable_objects, garbage_collect
from dulwich.objects import Commit
from dulwich.repo import Repo

from server.world.errors import WorkspaceInconsistent, WorldCorrupt
from server.world.paths import DEFAULT_LINE

logger = logging.getLogger(__name__)

AUTHOR = b"OriginTheater <origintheater@localhost>"
HEAD_PREFIX = b"ref: refs/heads/"
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _line_ref(name: str) -> bytes:
    return f"refs/heads/{name}".encode()


def commit_at(repo: Repo, sha: str | bytes) -> Commit | None:
    """The commit object ``sha`` names, or None when it is missing or malformed.

    Malformed ids must read as "not found" rather than raise, because callers
    turn them into 404/422 responses instead of internal errors. This is the
    one lookup of a commit by sha, so a missing, damaged or non-commit object
    reads the same everywhere. Refs and parent fields hand over bytes.
    """
    key = sha.decode("ascii", "replace") if isinstance(sha, bytes) else sha
    if not _SHA_RE.fullmatch(key):
        return None
    try:
        obj = repo.object_store[key.encode()]
    except (KeyError, ValueError, AssertionError):
        return None
    return obj if isinstance(obj, Commit) else None


def is_repo(path: Path) -> bool:
    return (path / ".git").is_dir()


def init_repo(path: Path, line: str = DEFAULT_LINE) -> None:
    """Create a repository whose first commit lands on ``line`` (dulwich defaults to master).

    The repository also pins ``core.autocrlf=false`` locally: workspace bytes
    are the app's fact source (applied-content hashes), so a user's global
    ``autocrlf=true`` must never make checkout rewrite LF blobs into CRLF.
    """
    repo = porcelain.init(str(path))
    try:
        repo.refs.set_symbolic_ref(b"HEAD", f"refs/heads/{line}".encode())
        config = repo.get_config()
        config.set(b"core", b"autocrlf", b"false")
        config.set(b"core", b"eol", b"lf")
        config.write_to_path()
    finally:
        repo.close()


def open_repo(path: Path) -> Repo:
    try:
        return Repo(str(path))
    except (OSError, NotGitRepository, ValueError) as exc:
        raise WorldCorrupt(f"Cannot open the world repository at {path}", details=str(exc)) from exc


@contextmanager
def repo_at(path: Path) -> Iterator[Repo]:
    repo = open_repo(path)
    try:
        yield repo
    finally:
        repo.close()


def active_line(repo: Repo) -> str | None:
    """The branch HEAD points at, or None when HEAD is detached or unreadable."""
    raw = repo.refs.read_ref(b"HEAD")
    if raw and raw.startswith(HEAD_PREFIX):
        return raw[len(HEAD_PREFIX) :].decode("utf-8", "replace")
    return None


def ref_sha(repo: Repo, line: str) -> str | None:
    """The commit a line points at, or None when the ref is missing or not a commit."""
    sha = repo.refs.read_ref(f"refs/heads/{line}".encode())
    if not sha:
        return None
    return sha.decode() if commit_at(repo, sha) is not None else None


def set_ref(path: Path, line: str, sha: str) -> None:
    with repo_at(path) as repo:
        repo.refs[f"refs/heads/{line}".encode()] = sha.encode()


def set_head(path: Path, line: str) -> None:
    with repo_at(path) as repo:
        repo.refs.set_symbolic_ref(b"HEAD", f"refs/heads/{line}".encode())


def ref_sha_at(path: Path, line: str) -> str | None:
    with repo_at(path) as repo:
        return ref_sha(repo, line)


def line_list(repo: Repo) -> list[str]:
    return [name.decode("utf-8", "replace") for name in porcelain.branch_list(repo)]


def commit_time(repo: Repo, sha: str) -> int:
    commit = commit_at(repo, sha)
    return commit.commit_time if commit is not None else -1


def has_commits(repo: Repo) -> bool:
    """Whether ``repo.object_store`` already contains at least one commit."""
    return any(isinstance(repo.object_store[sha], Commit) for sha in repo.object_store)


def head_state(path: Path) -> bytes | None:
    """The raw HEAD content: a symbolic ref or a detached commit sha."""
    with repo_at(path) as repo:
        return repo.refs.read_ref(b"HEAD")


def restore_head(path: Path, state: bytes | None) -> None:
    if state is None:
        return
    with repo_at(path) as repo:
        if state.startswith(b"ref: "):
            repo.refs.set_symbolic_ref(b"HEAD", state[len(b"ref: ") :].strip())
        else:
            repo.refs[b"HEAD"] = state.strip()


def delete_ref(path: Path, line: str) -> None:
    with repo_at(path) as repo, contextlib.suppress(KeyError):
        del repo.refs[f"refs/heads/{line}".encode()]


def _has_staged_changes(status: porcelain.GitStatus) -> bool:
    return any(status.staged.values())


def _status_path(raw: bytes) -> str:
    """A status entry as a world-relative POSIX path, without a trailing slash."""
    return os.fsdecode(raw).replace("\\", "/").rstrip("/")


@dataclass(frozen=True)
class WorktreeChanges:
    """Working-tree changes relative to the current Git node."""

    staged: tuple[str, ...]
    added: tuple[str, ...]
    modified: tuple[str, ...]
    untracked: tuple[str, ...]

    @property
    def dirty(self) -> tuple[str, ...]:
        """Unstaged tracked changes plus untracked files, in path order."""
        return self.modified + self.untracked

    def is_empty(self) -> bool:
        return not (self.staged or self.modified or self.untracked)


def worktree_changes(path: Path) -> WorktreeChanges:
    """Staged, modified and untracked paths relative to the current node."""
    with repo_at(path) as repo:
        status = porcelain.status(repo, untracked_files="all")
    staged = tuple(
        sorted({_status_path(item) for items in status.staged.values() for item in items})
    )
    added = tuple(sorted({_status_path(item) for item in status.staged.get("add", [])}))
    modified = tuple(sorted({_status_path(item) for item in status.unstaged}))
    untracked = tuple(sorted({_status_path(item) for item in status.untracked}))
    return WorktreeChanges(staged=staged, added=added, modified=modified, untracked=untracked)


def has_worktree_changes(path: Path) -> bool:
    """Whether tracked, staged, or untracked files differ from the current Git node."""
    return not worktree_changes(path).is_empty()


def commit_paths(
    path: Path,
    message: str,
    line: str = DEFAULT_LINE,
    paths: list[str] | None = None,
) -> str:
    """Commit ``paths`` on ``line``; without paths every change is staged.

    A commit writes the whole index, so a known write set requires a clean
    index; otherwise pre-staged files would be swept into the commit.
    """
    with repo_at(path) as repo:
        if paths is not None:
            status = porcelain.status(repo)
            if _has_staged_changes(status):
                raise WorkspaceInconsistent(
                    "The world repository has staged changes; commit or unstage them first"
                )
        if has_commits(repo) and ref_sha(repo, line) is None:
            raise WorkspaceInconsistent(f"Cannot commit on missing line ref: {line}")
        if active_line(repo) != line:
            repo.refs.set_symbolic_ref(b"HEAD", f"refs/heads/{line}".encode())
        _staged, ignored = porcelain.add(repo, paths)
        if paths is not None and ignored:
            names = ", ".join(
                item.decode("utf-8", "replace") if isinstance(item, bytes) else str(item)
                for item in ignored
            )
            raise WorkspaceInconsistent(f"Refused to commit ignored paths: {names}")
        sha = porcelain.commit(
            repo,
            message=message.encode("utf-8"),
            author=AUTHOR,
            committer=AUTHOR,
        )
    logger.debug("Committed %s on %s: %s", sha.decode()[:12], line, message.splitlines()[0])
    return sha.decode()


def reset_index(path: Path) -> None:
    """Reset the index to HEAD without touching the working tree."""
    with repo_at(path) as repo:
        porcelain.reset(repo, mode="mixed", treeish="HEAD")


@dataclass(frozen=True)
class CommitInfo:
    """One commit of the history graph, without repository semantics."""

    sha: str
    subject: str
    at: int
    parents: tuple[str, ...]


@dataclass(frozen=True)
class UnreachableSummary:
    """The objects no branch can reach, grouped for a cleanup preview."""

    type_counts: dict[str, int]
    count: int
    bytes: int
    commits: tuple[CommitInfo, ...]


def _line_tips(repo: Repo) -> dict[str, bytes]:
    """The tip sha of every line ref, keyed by line name."""
    return {name: sha for name in line_list(repo) if (sha := repo.refs.read_ref(_line_ref(name)))}


def _reachable_commits(repo: Repo) -> dict[str, Commit]:
    """Every commit reachable from any line ref, keyed by sha.

    The walk follows parent links from each line tip, so it covers all lines
    of the graph regardless of which one HEAD points at. App-managed repos keep
    HEAD symbolic, so a branch-only walk is complete for them.
    """
    seen: dict[str, Commit] = {}
    stack = list(_line_tips(repo).values())
    while stack:
        raw = stack.pop()
        key = raw.decode()
        if key in seen:
            continue
        commit = commit_at(repo, raw)
        if commit is None:
            continue
        seen[key] = commit
        stack.extend(commit.parents)
    return seen


def _commit_info(sha: str, commit: Commit) -> CommitInfo:
    message = commit.message.decode("utf-8", "replace")
    subject = message.splitlines()[0] if message else ""
    return CommitInfo(
        sha=sha,
        subject=subject,
        at=commit.commit_time or 0,
        parents=tuple(parent.decode() for parent in commit.parents),
    )


def _topological_order(commits: list[CommitInfo]) -> list[CommitInfo]:
    """Parents before children; siblings by commit time then sha.

    Commit timestamps have one-second resolution, so the parent links are the
    only reliable ordering; ties break deterministically by time and sha.
    """
    by_sha = {commit.sha: commit for commit in commits}
    children: dict[str, list[str]] = {}
    indegree: dict[str, int] = {}
    for commit in commits:
        parents = [parent for parent in commit.parents if parent in by_sha]
        indegree[commit.sha] = len(parents)
        for parent in parents:
            children.setdefault(parent, []).append(commit.sha)
    ready = [(by_sha[sha].at, sha) for sha, count in indegree.items() if count == 0]
    heapq.heapify(ready)
    ordered: list[CommitInfo] = []
    while ready:
        _at, sha = heapq.heappop(ready)
        ordered.append(by_sha[sha])
        for child in children.get(sha, ()):
            indegree[child] -= 1
            if indegree[child] == 0:
                heapq.heappush(ready, (by_sha[child].at, child))
    return ordered


def graph(path: Path) -> tuple[list[CommitInfo], dict[str, str]]:
    """Every commit reachable from any line (parents first) and the line tips."""
    with repo_at(path) as repo:
        commits = [_commit_info(sha, commit) for sha, commit in _reachable_commits(repo).items()]
        tips = _line_tips(repo)
    return _topological_order(commits), {name: sha.decode() for name, sha in tips.items()}


def changed_paths(path: Path, sha: str) -> list[str]:
    """The world-relative paths a commit changed against its first parent.

    Root commits have no parent to diff, so they report no changed paths. The
    result is a best-effort classification input, never a validation.
    """
    with repo_at(path) as repo:
        commit = commit_at(repo, sha)
        if commit is None or not commit.parents:
            return []
        parent = commit_at(repo, commit.parents[0])
        if parent is None:
            return []
        return [
            (change.new or change.old).path.decode("utf-8", "replace")
            for change in tree_changes(repo.object_store, parent.tree, commit.tree)
        ]


def parent_sha_at(path: Path, sha: str) -> str | None:
    """The first parent of ``sha``, or None for a missing commit or root commit."""
    with repo_at(path) as repo:
        commit = commit_at(repo, sha)
        if commit is None or not commit.parents:
            return None
        return commit.parents[0].decode()


def commit_exists(path: Path, sha: str) -> bool:
    with repo_at(path) as repo:
        return commit_at(repo, sha) is not None


def is_ancestor(path: Path, sha: str, ancestor: str) -> bool:
    """Whether ``ancestor`` is ``sha`` itself or reachable from it through parents."""
    if sha == ancestor:
        return True
    with repo_at(path) as repo:
        stack = [sha]
        seen: set[str] = set()
        while stack:
            current = stack.pop()
            if current == ancestor:
                return True
            if current in seen:
                continue
            seen.add(current)
            commit = commit_at(repo, current)
            if commit is not None:
                stack.extend(parent.decode() for parent in commit.parents)
        return False


_INVALID_BRANCH_CHARS = set(' ~^:?*[\\<>:"|')
_BRANCH_NAME_MAX = 64
# Windows resolves these as devices, so a ref file can never be created and the
# raw write would raise FileExistsError instead of a clean rejection.
_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)


def line_name_error(name: str) -> str | None:
    """A Git ref rule subset for user-named lines, or None when the name is fine.

    The name becomes a ``.git/refs/heads/<name>.lock`` file, so Windows-hostile
    characters, a Windows reserved device name and an over-long name are rejected
    to avoid a raw OSError.
    """
    if not name or len(name) > _BRANCH_NAME_MAX:
        return f"a line name must be 1-{_BRANCH_NAME_MAX} characters"
    if name != name.strip():
        return "a line name must not have surrounding whitespace"
    if name[0] in "-./":
        return "a line name must not start with - . or /"
    if name.endswith(("/", ".")) or name.endswith(".lock"):
        return "a line name has an invalid ending"
    if ".." in name or "@{" in name or "//" in name:
        return "a line name must not contain .. @{ or //"
    if name == "@":
        return "a line name must not be @"
    for part in name.split("/"):
        if part.startswith(".") or part.endswith(".lock"):
            return "a line name has an invalid component"
        if part.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
            return "a line name uses a reserved device name"
    if any(char in _INVALID_BRANCH_CHARS or ord(char) < 32 or ord(char) == 127 for char in name):
        return "a line name contains an invalid character"
    return None


def line_exists(path: Path, name: str) -> bool:
    with repo_at(path) as repo:
        return repo.refs.read_ref(_line_ref(name)) is not None


def line_tips(path: Path) -> dict[str, str]:
    """The tip sha of every line ref, keyed by line name."""
    with repo_at(path) as repo:
        return {name: sha.decode() for name, sha in _line_tips(repo).items()}


def create_line(path: Path, name: str, sha: str) -> None:
    """Create a line ref at ``sha``; the target must be an existing commit."""
    with repo_at(path) as repo:
        if commit_at(repo, sha) is None:
            raise WorldCorrupt(f"Cannot create a line at a non-commit: {sha!r}")
        repo.refs[_line_ref(name)] = sha.encode()


def _restore_checkout(
    repo: Repo,
    previous_line: str | None,
    previous_tip: str | None,
    previous_head: bytes | None,
) -> None:
    """Best-effort heal after a failed worktree reset: the previous line's ref,
    HEAD and worktree. The line a caller was moving is only restored when it is
    the previous line (rollback); a newly created line is removed by the caller.

    Every step is still tried after an earlier one failed, and a step that
    fails is logged rather than raised: the checkout's own error is what
    propagates, but a world left half-restored must not go unnoticed.
    """
    if previous_line and previous_tip:
        try:
            repo.refs[_line_ref(previous_line)] = previous_tip.encode()
        except Exception as exc:  # noqa: BLE001 - the heal stays best-effort
            _report_restore_failure(repo, previous_line, "the ref", exc)
    if previous_head is not None:
        try:
            if previous_head.startswith(b"ref: "):
                repo.refs.set_symbolic_ref(b"HEAD", previous_head[len(b"ref: ") :].strip())
            else:
                repo.refs[b"HEAD"] = previous_head
        except Exception as exc:  # noqa: BLE001 - the heal stays best-effort
            _report_restore_failure(repo, previous_line, "HEAD", exc)
    if previous_tip:
        try:
            porcelain.reset(repo, mode="hard", treeish=previous_tip.encode())
        except Exception as exc:  # noqa: BLE001 - the heal stays best-effort
            _report_restore_failure(repo, previous_line, "the worktree", exc)


def _report_restore_failure(repo: Repo, line: str | None, step: str, exc: Exception) -> None:
    logger.warning(
        "Could not restore %s of line %r in world %s after a failed checkout: %s: %s",
        step,
        line,
        repo.path,
        type(exc).__name__,
        exc,
    )


def checkout_line(path: Path, line: str, sha: str) -> None:
    """Move ``line`` to ``sha`` and rebuild the worktree (rollback or switch).

    The target must be an existing commit and the line must already exist, so a
    typo can never mint a line with no commits. ``porcelain.reset(mode="hard")``
    moves the ref and restores every tracked path, deleting files the target does
    not contain. Callers must hold the world lock and a clean worktree; on failure
    HEAD, the previous line's ref and the worktree are restored.
    """
    with repo_at(path) as repo:
        if commit_at(repo, sha) is None:
            raise WorldCorrupt(f"Cannot check out a non-commit: {sha!r}")
        if ref_sha(repo, line) is None:
            raise WorldCorrupt(f"Cannot check out a missing line: {line!r}")
        previous_head = repo.refs.read_ref(b"HEAD")
        previous_line = active_line(repo)
        previous_tip = ref_sha(repo, previous_line) if previous_line else None
        try:
            repo.refs[_line_ref(line)] = sha.encode()
            repo.refs.set_symbolic_ref(b"HEAD", _line_ref(line))
            porcelain.reset(repo, mode="hard", treeish=sha.encode())
        except BaseException:
            _restore_checkout(repo, previous_line, previous_tip, previous_head)
            raise


def unreachable_summary(path: Path) -> UnreachableSummary:
    """The objects no branch can reach, with type counts, bytes and commit details.

    Reachability ignores reflogs, matching the "no longer visible" rollback
    semantics; ``bytes`` is a serialized-size estimate, not the packed size the
    store will free. A damaged object is reported in the count without breaking
    the preview, so the user can still see and run a cleanup.
    """
    with repo_at(path) as repo:
        ids = find_unreachable_objects(repo.object_store, repo.refs, include_reflogs=False)
        counts: dict[str, int] = {}
        total = 0
        commits: list[CommitInfo] = []
        for oid in ids:
            try:
                obj = repo.object_store[oid]
            except Exception:  # noqa: BLE001 - a damaged object must not fail the preview
                continue
            object_type = type(obj).__name__.lower()
            counts[object_type] = counts.get(object_type, 0) + 1
            with contextlib.suppress(Exception):
                total += obj.raw_length()
            if isinstance(obj, Commit):
                commits.append(_commit_info(oid.decode(), obj))
    commits.sort(key=lambda item: (item.at, item.sha), reverse=True)
    return UnreachableSummary(
        type_counts=counts, count=len(ids), bytes=total, commits=tuple(commits)
    )


def run_cleanup(path: Path) -> GCStats:
    """Prune every unreachable object immediately and repack the store.

    A user-driven cleanup prunes without the default grace period: the preview
    already showed exactly what will be removed. Callers must hold the world
    lock and reject the run while a generation is pending.
    """
    with repo_at(path) as repo:
        return garbage_collect(repo, prune=True, grace_period=0)
