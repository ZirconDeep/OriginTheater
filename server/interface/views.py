"""Interface flows for modes, grants, players, and read-only world views."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from server.engine import approval, sources
from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.errors import Conflict, InvalidRequest, NotFound
from server.interface._common import inspect, require_no_open, status_of
from server.interface.modes import require_switch_allowed
from server.runtime import grants as runtime_grants
from server.runtime import modes as runtime_modes
from server.runtime import players as runtime_players
from server.runtime.dirs import DataLayout
from server.world import attribution as att
from server.world import files, manual, revision, rounds
from server.world import views as vw
from server.world.paths import INDEX_FILE

logger = logging.getLogger(__name__)


async def switch_mode(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    mode: str,
) -> dict:
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        current_mode = await asyncio.to_thread(runtime_modes.get_mode, layout, world_id)
        status = await asyncio.to_thread(status_of, opened.path)
        require_switch_allowed(
            current_mode,
            mode,
            generating=runner.runs.is_generating(world_id),
            has_pending=(status.pending_change_set is not None or status.open is not None),
        )
        if current_mode != mode:
            await asyncio.to_thread(runtime_modes.set_mode, layout, world_id, mode)
            revision.bump(opened.path)
            logger.info("World %s mode set to %s", world_id, mode)
    return {"mode": mode}


async def external_roots(layout: DataLayout, world_id: str) -> dict[str, Any]:
    """The author-granted external read roots of one world."""
    await asyncio.to_thread(inspect, layout, world_id)
    roots = await asyncio.to_thread(runtime_grants.roots_for, layout, world_id)
    return {"roots": [root.as_posix() for root in roots]}


async def grant_external_root(layout: DataLayout, world_id: str, *, path: str) -> dict[str, Any]:
    """Grant one read-only directory on first need; repeats are a no-op."""
    await asyncio.to_thread(inspect, layout, world_id)
    try:
        roots = await asyncio.to_thread(runtime_grants.add_grant, layout, world_id, path)
    except runtime_grants.InvalidGrant as exc:
        raise InvalidRequest(str(exc)) from exc
    except runtime_grants.GrantsStateError as exc:
        raise Conflict("the external read grants cannot be updated", reason="grants_state") from exc
    return {"roots": list(roots)}


async def revoke_external_root(layout: DataLayout, world_id: str, *, path: str) -> dict[str, Any]:
    """Revoke one grant; a revoke never needs the directory to still exist."""
    await asyncio.to_thread(inspect, layout, world_id)
    try:
        roots = await asyncio.to_thread(runtime_grants.remove_grant, layout, world_id, path)
    except runtime_grants.InvalidGrant as exc:
        raise InvalidRequest(str(exc)) from exc
    except runtime_grants.GrantsStateError as exc:
        raise Conflict("the external read grants cannot be updated", reason="grants_state") from exc
    return {"roots": list(roots)}


async def current(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
) -> dict[str, Any]:
    # Only the snapshot and idle manual-change summary run under the lock;
    # rendering reads world files and would otherwise hold the lock per poll.
    async with locks.get(world_id):
        live = runner.runs.run_state(world_id)
        opened = await asyncio.to_thread(inspect, layout, world_id)
        mode = await asyncio.to_thread(runtime_modes.get_mode, layout, world_id)
        status = await asyncio.to_thread(status_of, opened.path)
        rev = revision.current(opened.path)
        summary = (
            await asyncio.to_thread(manual.changes_summary, opened.path)
            if not live["busy"] and status.open is None
            else manual.ManualChangesSummary(count=0, signature="")
        )
    pending = (
        await asyncio.to_thread(approval.render, opened.path, status.pending_change_set)
        if status.pending_change_set is not None
        else None
    )
    step = (
        max(
            (
                int(event.get("step") or 0)
                for event in (status.open.events if status.open else ())
                if isinstance(event.get("step"), int)
            ),
            default=-1,
        )
        + 1
    )
    return {
        "mode": mode,
        "rev": rev,
        "busy": live["busy"],
        "cancelling": live["cancelling"],
        "interaction_id": status.open.interaction_id if status.open else None,
        "channel": status.open.channel if status.open else None,
        "round": status.open.round_no if status.open else None,
        "phase": live["phase"],
        "step": live["step"] if live["busy"] else (step if status.open else 0),
        "live": live["live"],
        "pending_change_set": pending,
        "last_decision": status.last_decision,
        "last_failure": status.last_failure,
        "manual_changes_count": summary.count,
        "manual_changes_sig": summary.signature,
    }


async def director_thread(layout: DataLayout, locks: WorldLocks, world_id: str) -> dict[str, Any]:
    """The director conversation thread; read-only and never writes a node."""
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        status = await asyncio.to_thread(status_of, opened.path)
        numbers = await asyncio.to_thread(sources.director_thread_rounds, opened.path, status)
        records = await asyncio.to_thread(vw.read_rounds_events, opened.path, numbers)
        nodes = await asyncio.to_thread(att.interaction_nodes, opened.path)
    return {
        "opened": opened,
        "events": [
            (round_no, index, record, nodes.get(str(record.get("interaction_id"))))
            for round_no, index, record in records
        ],
    }


async def story(layout: DataLayout, locks: WorldLocks, world_id: str) -> dict[str, Any]:
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        mode = await asyncio.to_thread(runtime_modes.get_mode, layout, world_id)
        nodes = await asyncio.to_thread(att.interaction_nodes, opened.path)
    return {"opened": opened, "mode": mode, "nodes": nodes}


async def choose_player(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    player_entity: str | None,
) -> dict:
    """Designate, switch or clear the current player entity (runtime only)."""
    cleaned = player_entity.strip() if player_entity is not None else None
    if player_entity is not None and not cleaned:
        raise InvalidRequest("the player entity must not be empty")
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        if runner.runs.is_generating(world_id):
            raise Conflict("a generation is already running", reason="generating")
        status = await asyncio.to_thread(status_of, opened.path)
        require_no_open(status)
        if cleaned is not None:
            members = await asyncio.to_thread(sources.entity_members, opened.path, cleaned)
            if not members:
                raise NotFound("Player entity not found", reason="player")
            if not any(member.type == files.CHARACTER_TYPE for member in members):
                raise InvalidRequest("the player entity must be a character")
        await asyncio.to_thread(runtime_players.set_player, layout, world_id, cleaned)
        revision.bump(opened.path)
    logger.info("World %s player entity set to %s", world_id, cleaned)
    return {"player_entity": cleaned}


async def get_player_action(
    layout: DataLayout,
    locks: WorldLocks,
    world_id: str,
) -> dict[str, Any]:
    """The target round's uncommitted player-action draft ('' when absent)."""
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        round_no = await asyncio.to_thread(rounds.target_round_number, opened.path)
        text = await asyncio.to_thread(rounds.read_player_action, opened.path, round_no)
    return {"text": text}


async def save_player_action(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    text: str,
) -> dict[str, Any]:
    """Save or clear the target round's draft; never generates or commits."""
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        if runner.runs.is_generating(world_id):
            raise Conflict("a generation is already running", reason="generating")
        status = await asyncio.to_thread(status_of, opened.path)
        require_no_open(status)
        round_no = await asyncio.to_thread(rounds.target_round_number, opened.path)
        try:
            stored = await asyncio.to_thread(
                rounds.write_player_action, opened.path, round_no, text
            )
        except (OSError, ValueError) as exc:
            raise InvalidRequest(str(exc)) from exc
        await asyncio.to_thread(revision.bump, opened.path)
    logger.info(
        "World %s player action saved (round %02d, %d chars)", world_id, round_no, len(stored)
    )
    return {"text": stored}


async def world_tree(layout: DataLayout, locks: WorldLocks, world_id: str) -> dict[str, Any]:
    """The read-only world tree: index, concepts (invalid marked) and the player."""
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        concepts, valid_concepts = await asyncio.to_thread(files.scan_snapshot, opened.path)
        index = await asyncio.to_thread(files.read_world_text, opened.path, INDEX_FILE)
        player = await asyncio.to_thread(
            sources.player_character_entry,
            layout,
            opened.path,
            world_id,
            concepts=valid_concepts,
        )
    return {
        "index": index,
        "concepts": concepts,
        "player_entity": player.path if player is not None else None,
    }
