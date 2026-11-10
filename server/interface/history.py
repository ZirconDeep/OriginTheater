"""Interface flows for world history, branches, rollback, and cleanup."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
from typing import Any

from server.engine import session
from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.errors import Conflict, InvalidRequest, NotFound
from server.interface._common import inspect, require_no_open
from server.runtime.dirs import DataLayout
from server.world import git, revision, rounds
from server.world import log_state as ls
from server.world import views as vw

logger = logging.getLogger(__name__)


def _history_gates(opened, runner: GenerationRunner, world_id: str, *, clean: bool) -> None:
    """Shared admission for history operations (M3-D5/M3-D6).

    A running generation, an open interaction or a pending decision blocks
    every history operation; a dirty worktree blocks the ones that rebuild it,
    so a hand edit is never silently overwritten.
    """
    if runner.runs.is_generating(world_id):
        raise Conflict("a generation is already running", reason="generating")
    status = ls.status_snapshot(opened.path)
    require_no_open(status)
    if clean and git.has_worktree_changes(opened.path):
        raise Conflict(
            "the world working tree has uncommitted changes",
            reason="workspace_dirty",
        )


async def gated_opened(layout: DataLayout, runner: GenerationRunner, world_id: str, *, clean: bool):
    """Validate the world and apply the history admission gates."""
    opened = await asyncio.to_thread(inspect, layout, world_id)
    # The log scan and the Git status walk are both blocking.
    await asyncio.to_thread(_history_gates, opened, runner, world_id, clean=clean)
    return opened


async def require_node(opened, node_sha: str) -> None:
    if not await asyncio.to_thread(git.commit_exists, opened.path, node_sha):
        raise NotFound("History node not found", reason="node")


def round_count(world_dir: Path) -> int:
    return len(rounds.narrative_rounds(world_dir))


async def activate_line(layout: DataLayout, world_id: str, opened, line: str, tip: str) -> None:
    """Rebuild the worktree on ``line`` and record the pointer for this world."""
    await asyncio.to_thread(git.checkout_line, opened.path, line, tip)
    await asyncio.to_thread(session.set_line, layout, world_id, line)
    revision.bump(opened.path)


async def history_view(layout: DataLayout, locks: WorldLocks, world_id: str) -> dict[str, Any]:
    """The whole-library node graph; read-only and never writes a node."""
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        graph = await asyncio.to_thread(vw.graph, opened.path)
        rounds_total = await asyncio.to_thread(round_count, opened.path)
    return {"opened": opened, "graph": graph, "rounds": rounds_total}


async def lines(layout: DataLayout, locks: WorldLocks, world_id: str) -> dict[str, Any]:
    """The lines of the world; read-only."""
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        tips = await asyncio.to_thread(vw.lines, opened.path)
        rounds_total = await asyncio.to_thread(round_count, opened.path)
    return {"opened": opened, "lines": tips, "rounds": rounds_total}


async def rollback(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    node_sha: str,
) -> dict:
    """Move the current line back to ``node_sha`` and rebuild the worktree (M3-D2)."""
    async with locks.get(world_id):
        opened = await gated_opened(layout, runner, world_id, clean=True)
        tip = await asyncio.to_thread(git.ref_sha_at, opened.path, opened.line)
        if tip is None:
            raise Conflict("current line ref is missing", reason="line_missing")
        if node_sha == tip:
            raise InvalidRequest("the target node is already the current tip")
        await require_node(opened, node_sha)
        if not await asyncio.to_thread(git.is_ancestor, opened.path, tip, node_sha):
            raise InvalidRequest("the target node is not on the current line")
        await activate_line(layout, world_id, opened, opened.line, node_sha)
        rounds_total = await asyncio.to_thread(round_count, opened.path)
    logger.info("Rolled world %s back to %s", world_id, node_sha[:8])
    return {"opened": opened, "line": opened.line, "tip": node_sha, "rounds": rounds_total}


async def branch_line(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    node_sha: str,
    name: str,
) -> dict:
    """Create a line at ``node_sha`` and switch to it (M3-D3)."""
    error = git.line_name_error(name)
    if error is not None:
        raise InvalidRequest(f"invalid line name: {error}")
    async with locks.get(world_id):
        opened = await gated_opened(layout, runner, world_id, clean=True)
        if await asyncio.to_thread(git.line_exists, opened.path, name):
            raise Conflict(f"a line named {name!r} already exists", reason="branch_exists")
        await require_node(opened, node_sha)
        await asyncio.to_thread(git.create_line, opened.path, name, node_sha)
        try:
            await activate_line(layout, world_id, opened, name, node_sha)
        except BaseException:
            with contextlib.suppress(Exception):
                await activate_line(layout, world_id, opened, opened.line, opened.tip)
            with contextlib.suppress(Exception):
                await asyncio.to_thread(git.delete_ref, opened.path, name)
            raise
        rounds_total = await asyncio.to_thread(round_count, opened.path)
    logger.info("Created line %s in world %s at %s", name, world_id, node_sha[:8])
    return {"opened": opened, "line": name, "tip": node_sha, "rounds": rounds_total}


async def switch_line(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    line: str,
) -> dict:
    """Switch to an existing line and rebuild the worktree (M3-D4)."""
    async with locks.get(world_id):
        opened = await gated_opened(layout, runner, world_id, clean=True)
        tip = await asyncio.to_thread(git.ref_sha_at, opened.path, line)
        if tip is None:
            raise NotFound(f"Line not found: {line}", reason="line")
        await activate_line(layout, world_id, opened, line, tip)
        rounds_total = await asyncio.to_thread(round_count, opened.path)
    logger.info("Switched world %s to line %s", world_id, line)
    return {"opened": opened, "line": line, "tip": tip, "rounds": rounds_total}


async def cleanup_preview(layout: DataLayout, locks: WorldLocks, world_id: str) -> dict[str, Any]:
    """The unreachable objects a cleanup would remove; read-only (M3-D6)."""
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        if await asyncio.to_thread(git.ref_sha_at, opened.path, opened.line) is None:
            raise Conflict("current line ref is missing", reason="line_missing")
        summary = await asyncio.to_thread(git.unreachable_summary, opened.path)
    return {"summary": summary}


async def cleanup_run(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
) -> dict[str, Any]:
    """Prune the unreachable objects; the worktree may stay dirty (M3-D6)."""
    async with locks.get(world_id):
        opened = await gated_opened(layout, runner, world_id, clean=False)
        if await asyncio.to_thread(git.ref_sha_at, opened.path, opened.line) is None:
            raise Conflict("current line ref is missing", reason="line_missing")
        stats = await asyncio.to_thread(git.run_cleanup, opened.path)
        revision.bump(opened.path)
    logger.info("Cleaned up world %s: %d object(s)", world_id, len(stats.pruned_objects))
    return {"stats": stats}
