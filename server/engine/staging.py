"""Staging: the user turn, the loop's events and the pending change set.

Everything written here goes through the world's lock, because a staged record
and an applied change set must not interleave with another task's write.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from server.engine.interaction import LoopFailure, LoopState, Request
from server.engine.locks import WorldLocks
from server.world import effects
from server.world import events as ev
from server.world import log_state as ls


class Staging:
    """Writes the interaction's events and applies its pending change set."""

    def __init__(self, locks: WorldLocks, assembly) -> None:
        self._locks = locks
        # The assembly owns the preset loader and the round prefix snapshots.
        self._assembly = assembly

    async def stage_user(self, request: Request) -> None:
        async with self._locks.get(request.ctx.world_id):
            interaction_no = await asyncio.to_thread(
                ls.next_interaction_no, request.ctx.world_dir, request.round_no
            )
            snapshot = request.snapshot
            if snapshot is None:
                snapshot = await asyncio.to_thread(self._assembly.prefix_snapshot, request)
            user = ev.user_event(
                interaction_id=request.interaction_id,
                event_id=request.user_event_id,
                round_no=request.round_no,
                interaction_no=interaction_no,
                mode=request.mode,
                channel=request.channel,
                kind=request.kind,
                text=request.text,
                at=request.started_at,
                player=request.player_id,
                player_action=request.player_action,
                system_snapshot=snapshot.system,
                context_snapshot=snapshot.context,
                history_enabled=snapshot.history_enabled,
                history_budget=snapshot.history_budget,
                history_allow_director_log=snapshot.history_allow_director_log,
                preset_id=snapshot.preset_id,
                preset_hash=snapshot.preset_hash,
            )
            await asyncio.to_thread(
                effects.stage_records,
                request.ctx.world_dir,
                line=request.ctx.line,
                round_no=request.round_no,
                records=(user,),
            )

    async def stage_events(
        self, request: Request, state: LoopState, events: Sequence[dict]
    ) -> None:
        if not events:
            return
        numbered = []
        for event in events:
            copy = dict(event)
            copy["seq"] = state.take_seq()
            numbered.append(copy)
            if isinstance(copy.get("event_id"), str):
                state.last_event_id = copy["event_id"]
        async with self._locks.get(request.ctx.world_id):
            await asyncio.to_thread(
                effects.stage_records,
                request.ctx.world_dir,
                line=request.ctx.line,
                round_no=request.round_no,
                records=tuple(numbered),
            )

    async def apply_pending(self, request: Request, state: LoopState, *, auto: bool) -> None:
        """Apply the pending change set and record the approval (not a commit)."""
        async with self._locks.get(request.ctx.world_id):
            await asyncio.to_thread(self.apply_pending_locked, request, state, auto=auto)

    def apply_pending_locked(self, request: Request, state: LoopState, *, auto: bool) -> None:
        world_dir = request.ctx.world_dir
        events = ls.find_interaction(world_dir, request.interaction_id)
        pending = ev.undecided_change_set(events)
        if pending is None:
            raise LoopFailure("state", "the pending change set disappeared", "apply")
        applied = ev.change_set_ops(pending)
        effects.apply_and_approve(
            world_dir,
            line=request.ctx.line,
            round_no=request.round_no,
            change_set=pending,
            applied=applied,
            seq=state.take_seq(),
            auto=auto,
        )
        for file in applied:
            state.applied[file.path] = file
        state.approved_change_sets += 1
