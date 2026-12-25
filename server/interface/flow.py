"""Interface layer: the write flows over one world.

Each flow takes the per-world lock for its whole state transition. Model
calls are never made here; a generation flow validates the request, claims
the world and schedules the background task.

History operations live in ``server.interface.history``, modes/grants/player
and read views in ``server.interface.views``, and shared admission helpers in
``server.interface._common``. Public flows are re-exported here.
"""

from __future__ import annotations

import asyncio
import logging

from server.engine import approval, session, sources
from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.errors import Conflict, InvalidRequest, NotFound
from server.interface._common import (
    admit,
    context,
    credentials,
    inspect,
    next_seq,
    require_idle,
    status_of,
    validate_trigger,
)
from server.interface.history import (
    activate_line,
    branch_line,
    cleanup_preview,
    cleanup_run,
    gated_opened,
    history_view,
    lines,
    require_node,
    rollback,
    round_count,
    switch_line,
)
from server.interface.views import (
    choose_player,
    current,
    director_thread,
    external_roots,
    get_player_action,
    grant_external_root,
    revoke_external_root,
    save_player_action,
    story,
    switch_mode,
    world_tree,
)
from server.runtime import modes as runtime_modes
from server.runtime import players as runtime_players
from server.runtime.dirs import DataLayout
from server.runtime.presets import PresetInvalid
from server.world import attribution as att
from server.world import commit, effects, git, revision, rounds
from server.world import events as ev
from server.world.errors import WorkspaceInconsistent
from server.world.paths import NARRATIVE_FILE

logger = logging.getLogger(__name__)

__all__ = [
    "approve",
    "branch_line",
    "cancel",
    "choose_player",
    "cleanup_preview",
    "cleanup_run",
    "current",
    "director_thread",
    "edit_input",
    "external_roots",
    "generate",
    "grant_external_root",
    "get_player_action",
    "history_view",
    "lines",
    "reject",
    "save_player_action",
    "revoke_external_root",
    "rollback",
    "send_director_message",
    "story",
    "switch_line",
    "switch_mode",
    "validate_trigger",
    "world_tree",
]


async def _prepare_snapshot(runner: GenerationRunner, ctx, *, round_no: int):
    """Freeze or render the round snapshot synchronously before returning 202."""
    narrative_path = rounds.round_relative_path(round_no, NARRATIVE_FILE)
    try:
        return await asyncio.to_thread(
            runner.assembly.prefix_snapshot_for,
            ctx,
            round_no=round_no,
            narrative_path=narrative_path,
        )
    except PresetInvalid as exc:
        raise InvalidRequest(str(exc)) from None


async def generate(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    trigger: dict,
) -> dict:
    async with locks.get(world_id):
        opened, mode, status = await admit(layout, runner, world_id)
        if mode != "immersive":
            raise Conflict(
                "story-page generation is only available in immersive mode; "
                "in creative mode the story input is a player-action draft",
                reason="mode_blocked",
            )
        normalized = validate_trigger(trigger)
        await require_idle(opened, status)
        # Validate credentials and render the round snapshot before touching disk.
        profile_name, profile = credentials(layout)
        source = await asyncio.to_thread(
            sources.interaction_source,
            layout,
            world_id,
            opened.path,
            world_name=opened.identity.name,
            include_player=False,
            include_chat_recent=False,
        )
        round_no = source.round_no
        ctx = context(
            layout,
            world_id,
            opened,
            profile_name,
            profile,
            player=source.player,
            player_id=source.player_id,
        )
        snapshot = await _prepare_snapshot(runner, ctx, round_no=round_no)
        if normalized.get("text"):
            # Immersive auto-generation: the story input is first written as
            # the round's uncommitted player-action draft. An empty continue
            # leaves any existing draft as it is.
            await asyncio.to_thread(
                rounds.write_player_action, opened.path, round_no, normalized["text"]
            )
            await asyncio.to_thread(revision.bump, opened.path)
            player_action = normalized["text"]
        else:
            player_action = await asyncio.to_thread(
                rounds.read_player_action, opened.path, round_no
            )
        runner.runs.spawn(
            world_id,
            runner.start_story_turn(
                ctx,
                round_no=round_no,
                mode=mode,
                trigger=normalized,
                player_action=player_action,
                snapshot=snapshot,
            ),
        )
    logger.info(
        "Started generation for world %s (round %02d, mode=%s)",
        world_id,
        round_no,
        mode,
    )
    return {"mode": mode, "round": round_no}


async def send_director_message(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    text: str,
) -> dict:
    """One director exchange: a new chat interaction."""
    cleaned = text.strip()
    if not cleaned:
        raise InvalidRequest("the message must not be empty")
    async with locks.get(world_id):
        opened, mode, status = await admit(layout, runner, world_id)
        if mode != "creative":
            raise Conflict(
                "the director conversation is only available in creative mode",
                reason="mode_blocked",
            )
        await require_idle(opened, status)
        profile_name, profile = credentials(layout)
        source = await asyncio.to_thread(
            sources.interaction_source,
            layout,
            world_id,
            opened.path,
            world_name=opened.identity.name,
            include_player=False,
            include_chat_recent=False,
        )
        round_no = source.round_no
        ctx = context(
            layout,
            world_id,
            opened,
            profile_name,
            profile,
            player=source.player,
            player_id=source.player_id,
        )
        snapshot = await _prepare_snapshot(runner, ctx, round_no=round_no)
        player_action = await asyncio.to_thread(rounds.read_player_action, opened.path, round_no)
        runner.runs.spawn(
            world_id,
            runner.start_director_turn(
                ctx,
                round_no=round_no,
                user_text=cleaned,
                player_action=player_action,
                snapshot=snapshot,
            ),
        )
    logger.info("Started director chat for world %s (round %02d)", world_id, round_no)
    return {"mode": mode, "round": round_no}


async def edit_input(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    node_sha: str,
    text: str | None,
) -> dict:
    """Reset the current line before one input and resend the edited version.

    The input node is the child of the reset point: checking out its first
    parent hides that input and every later node without creating a line. The
    user event at the node supplies its channel and kind, so the client cannot
    replay a director message as a story action or vice versa. All
    non-destructive validation happens before the checkout, and the new
    operation starts in the same lock acquisition so a reset can never be left
    without its follow-up generation.
    """
    cleaned = (text or "").strip()
    async with locks.get(world_id):
        opened = await gated_opened(layout, runner, world_id, clean=True)
        tip = await asyncio.to_thread(git.ref_sha_at, opened.path, opened.line)
        if tip is None:
            raise Conflict("current line ref is missing", reason="line_missing")
        await require_node(opened, node_sha)
        if not await asyncio.to_thread(git.is_ancestor, opened.path, tip, node_sha):
            raise InvalidRequest("the target node is not on the current line")
        parent = await asyncio.to_thread(git.parent_sha_at, opened.path, node_sha)
        if parent is None:
            raise InvalidRequest("the input node has no parent to reset to")
        editable = await asyncio.to_thread(att.input_nodes, opened.path)
        input_record = editable.get(node_sha)
        if input_record is None:
            raise InvalidRequest("the target node does not introduce an editable input")
        is_director = input_record.get("channel") == ev.CHANNEL_DIRECTOR
        if is_director and not cleaned:
            raise InvalidRequest("the message must not be empty")
        mode = await asyncio.to_thread(runtime_modes.get_mode, layout, world_id)
        if is_director and mode != "creative":
            raise Conflict(
                "the director conversation is only available in creative mode",
                reason="mode_blocked",
            )
        if not is_director and mode != "immersive":
            raise Conflict(
                "story-page input is a player-action draft only in creative mode; "
                "it does not trigger generation",
                reason="mode_blocked",
            )
        profile_name, profile = credentials(layout)

        await activate_line(layout, world_id, opened, opened.line, parent)
        try:
            # The runtime pointer may name a character that only exists after
            # the reset point. Re-read it from the rebuilt tree so a replay can
            # never carry a player who is absent from the reset state.
            frozen = await asyncio.to_thread(
                sources.interaction_source,
                layout,
                world_id,
                opened.path,
                world_name=opened.identity.name,
                include_player=False,
                include_chat_recent=False,
            )
            round_no = frozen.round_no
            ctx = context(
                layout,
                world_id,
                opened,
                profile_name,
                profile,
                player=frozen.player,
                player_id=frozen.player_id,
            )
            snapshot = await _prepare_snapshot(runner, ctx, round_no=round_no)
            rounds_total = await asyncio.to_thread(round_count, opened.path)
            if is_director:
                player_action = await asyncio.to_thread(
                    rounds.read_player_action, opened.path, round_no
                )
                operation = runner.start_director_turn(
                    ctx,
                    round_no=round_no,
                    user_text=cleaned,
                    player_action=player_action,
                    snapshot=snapshot,
                )
            else:
                if cleaned:
                    await asyncio.to_thread(
                        rounds.write_player_action, opened.path, round_no, cleaned
                    )
                    player_action = cleaned
                else:
                    player_action = await asyncio.to_thread(
                        rounds.read_player_action, opened.path, round_no
                    )
                operation = runner.start_story_turn(
                    ctx,
                    round_no=round_no,
                    mode=mode,
                    trigger={
                        "type": ev.KIND_PLAYER_ACTION if cleaned else ev.KIND_CONTINUE,
                        "text": cleaned or None,
                    },
                    player_action=player_action,
                    snapshot=snapshot,
                )
        except BaseException:
            # None of these validations can be completed before the checkout;
            # put the original tip back so a rejected edit is not destructive.
            await activate_line(layout, world_id, opened, opened.line, tip)
            raise
        runner.runs.spawn(world_id, operation)
    logger.info(
        "Reset world %s to %s and started the edited input (round %02d, mode=%s)",
        world_id,
        parent[:8],
        round_no,
        mode,
    )
    return {
        "opened": opened,
        "line": opened.line,
        "tip": parent,
        "round": round_no,
        "rounds": rounds_total,
    }


async def approve(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    change_set_id: str,
) -> dict:
    """Apply a pending change set and resume the loop (does not commit)."""
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        if runner.runs.is_generating(world_id):
            raise Conflict("a generation is already running", reason="generating")
        pending = await asyncio.to_thread(approval.require_pending, opened.path, change_set_id)
        stale = await asyncio.to_thread(approval.stale_paths, opened.path, pending.change_set)
        if stale:
            raise Conflict(
                "the world changed since the change set was generated",
                reason="stale",
                details={"paths": stale},
            )
        applied = ev.change_set_ops(pending.change_set)
        # Resolve the credentials before writing anything: a missing profile
        # must fail the request without leaving applied content behind.
        profile_name, profile = credentials(layout)
        await asyncio.to_thread(
            _apply_and_record,
            opened,
            pending,
            applied,
        )
        player = await asyncio.to_thread(
            sources.player_character_entry, layout, opened.path, world_id
        )
        player_id = await asyncio.to_thread(runtime_players.get_player, layout, world_id)
        ctx = context(
            layout,
            world_id,
            opened,
            profile_name,
            profile,
            player=player,
            player_id=player_id,
        )
        interaction_id = str(pending.change_set.get("interaction_id"))
        runner.runs.spawn(world_id, runner.resume(ctx, interaction_id=interaction_id))
    logger.info("Approved change set %s of round %d", change_set_id[:8], pending.round_no)
    return {
        "change_set_id": change_set_id,
        "applied": [file.path for file in applied],
    }


def _apply_and_record(opened, pending, applied) -> None:
    """Apply the change set and stage its approval, in one lock acquisition."""
    try:
        effects.apply_and_approve(
            opened.path,
            line=opened.line,
            round_no=pending.round_no,
            change_set=pending.change_set,
            applied=applied,
            seq=next_seq(opened.path, str(pending.change_set.get("interaction_id") or "")),
            auto=False,
        )
    except WorkspaceInconsistent as exc:
        raise Conflict(
            "the world working tree has uncommitted changes", reason="workspace_dirty"
        ) from exc
    except ValueError as exc:
        # A change set that cannot be applied is a request problem, never an
        # internal error: the log may hold one produced by an older template or
        # a hand-edited record.
        raise Conflict(
            f"the change set cannot be applied: {exc}", reason="invalid_change_set"
        ) from exc


async def reject(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
    *,
    change_set_id: str,
) -> dict:
    """Reject the pending change set, end the interaction and commit it.

    Rejection never depends on the already-approved content being untouched: if
    it was hand-edited, the node records the rejection without claiming that
    content (which stays in the working tree), the same way cancellation does.
    """
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        if runner.runs.is_generating(world_id):
            raise Conflict("a generation is already running", reason="generating")
        pending = await asyncio.to_thread(approval.require_pending, opened.path, change_set_id)
        applied = await asyncio.to_thread(approval.applied_so_far, opened.path)
        stale = await asyncio.to_thread(effects.stale_applied, opened.path, applied)
        record = ev.rejected_event(
            interaction_id=str(pending.change_set.get("interaction_id") or ""),
            change_set_id=change_set_id,
            round_no=pending.round_no,
            seq=next_seq(opened.path, str(pending.change_set.get("interaction_id") or "")),
        )
        try:
            commit_sha = await asyncio.to_thread(
                commit.commit_interaction,
                opened.path,
                commit.Operation(
                    round_no=pending.round_no,
                    line=opened.line,
                    records=(record,),
                    applied=applied,
                    require=None,
                    claim=not stale,
                ),
            )
        except WorkspaceInconsistent as exc:
            raise Conflict(
                "the world working tree has uncommitted changes", reason="workspace_dirty"
            ) from exc
    logger.info("Rejected change set %s of round %d", change_set_id[:8], pending.round_no)
    return {"commit": commit_sha, "round": pending.round_no}


async def cancel(
    layout: DataLayout,
    runner: GenerationRunner,
    locks: WorldLocks,
    world_id: str,
) -> dict:
    """Close the open interaction: cancel the task or settle a waiting one.

    Settling never fails because of a hand edit: if the applied content no
    longer matches, the cancellation is still recorded (without claiming that
    content) so the world can never be left with an interaction nobody can
    close. Abandoned interactions (damage from a hand-edited log or a second
    writer) are closed in the same call, which is the recovery path.
    """
    async with locks.get(world_id):
        opened = await asyncio.to_thread(inspect, layout, world_id)
        if runner.runs.is_generating(world_id):
            runner.runs.request_cancel(world_id)
            return {"cancelling": True}
        status = await asyncio.to_thread(status_of, opened.path)
        if status.open is None:
            raise NotFound("no interaction is in progress", reason="interaction")
        try:
            settled = await asyncio.to_thread(session.settle_open_interactions, layout, world_id)
        except WorkspaceInconsistent as exc:
            raise Conflict(
                "the world repository has staged changes; unstage them before settling",
                reason="workspace_dirty",
            ) from exc
    commit_sha = settled[-1].commit if settled else None
    logger.info(
        "Cancelled interaction %s for world %s (%d abandoned)",
        status.open.interaction_id[:8],
        world_id,
        len(settled) - 1,
    )
    return {"cancelling": False, "commit": commit_sha, "round": status.open.round_no}
