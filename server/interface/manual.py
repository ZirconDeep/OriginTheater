"""Interface flows for manual creative edits and external working-tree changes."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.errors import Conflict, InvalidRequest, NotFound
from server.interface._common import inspect, require_no_open, status_of
from server.runtime.dirs import DataLayout
from server.world import loader, manual


def _blocked_reason(
    runner: GenerationRunner,
    world_id: str,
    status,
    snapshot: manual.ManualChangesSnapshot,
) -> str | None:
    if runner.runs.is_generating(world_id):
        return "generating"
    if status.pending_change_set is not None:
        return "pending"
    if status.open is not None:
        return "interrupted"
    if snapshot.staged:
        return "staged"
    if any(not item.allowed for item in snapshot.files):
        return "forbidden_changes"
    return None


def _inspect_recoverable(layout: DataLayout, world_id: str) -> Path:
    """Resolve a world, falling back to HEAD ``world.json`` for dirty recovery."""
    try:
        return inspect(layout, world_id).path
    except NotFound:
        path = loader.find_world_by_head_id(layout, world_id)
        if path is None:
            raise
        return path


async def list_changes(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
) -> dict[str, Any]:
    async with locks.get(world_id):
        world_dir = await asyncio.to_thread(_inspect_recoverable, layout, world_id)
        status = await asyncio.to_thread(status_of, world_dir)
        snapshot = await asyncio.to_thread(manual.inspect_changes, world_dir)
        blocked = _blocked_reason(runner, world_id, status, snapshot)
    return {
        "staged": list(snapshot.staged),
        "round": snapshot.round_no,
        "in_round": snapshot.in_round,
        "can_commit": blocked is None and bool(snapshot.files),
        "blocked_reason": blocked,
        "files": [
            {
                "path": item.path,
                "op": item.op,
                "allowed": item.allowed,
                "reason": item.reason,
                "warning": item.warning,
                "diff": item.diff,
                "before_chars": item.before_chars,
                "after_chars": item.after_chars,
            }
            for item in snapshot.files
        ],
    }


async def read_file(
    layout: DataLayout,
    locks: WorldLocks,
    world_id: str,
    *,
    path: str,
) -> dict[str, Any]:
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        try:
            content, warning, sha256 = await asyncio.to_thread(
                manual.read_creative_file, opened.path, path
            )
        except FileNotFoundError as exc:
            raise NotFound(f"File not found: {path}", reason="file") from exc
        except ValueError as exc:
            raise InvalidRequest(str(exc)) from exc
    return {"path": path, "content": content, "warning": warning, "sha256": sha256}


async def _require_no_active_interaction(
    runner: GenerationRunner, opened, world_id: str
) -> None:
    if runner.runs.is_generating(world_id):
        raise Conflict("a generation is already running", reason="generating")
    status = await asyncio.to_thread(status_of, opened.path)
    require_no_open(status)


async def write_file(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    path: str,
    content: str,
    before_sha256: str | None = None,
) -> dict[str, Any]:
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        await _require_no_active_interaction(runner, opened, world_id)
        try:
            warning = await asyncio.to_thread(
                manual.write_creative_file,
                opened.path,
                path,
                content,
                before_sha256=before_sha256,
            )
        except manual.StaleFileError as exc:
            raise Conflict(
                "文件已被外部修改，请重新载入后再保存", reason="stale"
            ) from exc
        except ValueError as exc:
            raise InvalidRequest(str(exc)) from exc
    return {"path": path, "warning": warning}


async def delete_file(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    path: str,
) -> dict[str, Any]:
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        await _require_no_active_interaction(runner, opened, world_id)
        try:
            await asyncio.to_thread(manual.delete_creative_file, opened.path, path)
        except FileNotFoundError as exc:
            raise NotFound(f"File not found: {path}", reason="file") from exc
        except ValueError as exc:
            raise InvalidRequest(str(exc)) from exc
    return {"path": path}


async def commit_changes(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    note: str | None = None,
) -> dict[str, Any]:
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        await _require_no_active_interaction(runner, opened, world_id)
        try:
            return await asyncio.to_thread(
                manual.commit_changes, opened.path, line=opened.line, note=note
            )
        except manual.StagedChangesError as exc:
            raise Conflict(
                "the world repository has staged changes; commit or unstage them first",
                reason="staged",
            ) from exc
        except manual.ForbiddenManualChanges as exc:
            raise Conflict(
                "some dirty paths cannot be committed as manual creative edits",
                reason="forbidden_changes",
                details={"paths": exc.paths},
            ) from exc
        except ValueError as exc:
            raise InvalidRequest(str(exc)) from exc


async def discard_changes(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    paths: Sequence[str] | None = None,
) -> dict[str, Any]:
    async with locks.get(world_id):
        world_dir = await asyncio.to_thread(_inspect_recoverable, layout, world_id)
        if runner.runs.is_generating(world_id):
            raise Conflict("a generation is already running", reason="generating")
        status = await asyncio.to_thread(status_of, world_dir)
        require_no_open(status)
        try:
            discarded = await asyncio.to_thread(manual.discard_changes, world_dir, paths=paths)
        except manual.StagedChangesError as exc:
            raise Conflict(
                "the world repository has staged changes; commit or unstage them first",
                reason="staged",
            ) from exc
        except ValueError as exc:
            raise InvalidRequest(str(exc)) from exc
    return {"discarded": discarded}
