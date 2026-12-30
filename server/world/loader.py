"""List, load and reconcile world bundles against their Git history."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from server.runtime.dirs import DataLayout
from server.world import git
from server.world.errors import WorldCorrupt, WorldNotFound
from server.world.files.paths import is_alias
from server.world.world_file import WorldIdentity, read_world_identity


@dataclass(frozen=True)
class WorldInfo:
    dir_name: str
    path: Path
    identity: WorldIdentity | None
    line: str | None
    tip: str | None
    corrupt: bool
    corrupt_reason: str | None = None

    def require_identity(self) -> WorldIdentity:
        if self.identity is None:
            raise WorldCorrupt(
                f"World {self.dir_name} has no readable identity",
                details={"dir_name": self.dir_name},
            )
        return self.identity


def list_worlds(layout: DataLayout) -> list[WorldInfo]:
    if not layout.worlds.is_dir():
        return []
    infos = [
        inspect_world(child)
        for child in layout.worlds.iterdir()
        if child.is_dir() and not child.name.startswith(".") and not is_alias(child)
    ]
    return sorted(
        infos,
        key=lambda info: (
            info.corrupt,
            info.identity.created_at if info.identity else "",
            info.dir_name,
        ),
    )


def inspect_world(path: Path) -> WorldInfo:
    """Inspect one world directory without modifying it."""
    try:
        identity = read_world_identity(path)
    except WorldCorrupt as exc:
        return WorldInfo(path.name, path, None, None, None, True, corrupt_reason=exc.message)

    if not git.is_repo(path):
        return WorldInfo(
            path.name,
            path,
            identity,
            None,
            None,
            True,
            corrupt_reason="Not a Git repository",
        )
    try:
        with git.repo_at(path) as repo:
            line, tip = resolve_line(repo)
    except WorldCorrupt as exc:
        return WorldInfo(path.name, path, identity, None, None, True, corrupt_reason=exc.message)
    return WorldInfo(path.name, path, identity, line, tip, False)


def resolve_line(repo: git.Repo) -> tuple[str, str]:
    """Return (line, tip) for HEAD's active line, or raise ``WorldCorrupt``."""
    active = git.active_line(repo)
    if not active:
        raise WorldCorrupt("World repository HEAD does not point to a valid line")
    sha = git.ref_sha(repo, active)
    if not sha:
        raise WorldCorrupt(f"World repository line ref is missing or invalid: {active}")
    return active, sha


def find_world(layout: DataLayout, world_id: str) -> WorldInfo:
    for info in list_worlds(layout):
        if info.identity and info.identity.id == world_id:
            return info
    raise WorldNotFound(f"World not found: {world_id}")


def load_world(layout: DataLayout, world_id: str) -> WorldInfo:
    info = find_world(layout, world_id)
    if info.corrupt:
        raise WorldCorrupt(
            f"World {info.dir_name} is damaged: {info.corrupt_reason}",
            details={"dir_name": info.dir_name},
        )
    return info


def find_world_by_head_id(layout: DataLayout, world_id: str) -> Path | None:
    """Locate a world directory whose HEAD ``world.json`` matches ``world_id``.

    Used only by manual-change inspection and discard so a user who
    externally corrupted or deleted ``world.json`` can still see it and restore
    it. A damaged unrelated repository is skipped so it cannot block recovery.
    """
    if not layout.worlds.is_dir():
        return None
    for child in layout.worlds.iterdir():
        if (
            not child.is_dir()
            or child.name.startswith(".")
            or is_alias(child)
            or not git.is_repo(child)
        ):
            continue
        try:
            raw = git.head_blob_bytes(child, "world.json")
        except WorldCorrupt:
            continue
        if raw is None:
            continue
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("id") == world_id:
            return child
    return None
