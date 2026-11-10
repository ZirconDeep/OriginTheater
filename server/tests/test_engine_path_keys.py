"""Engine regressions for Windows path identity across approvals."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from test_engine_loop import (
    CONCEPT,
    approve_pending,
    make_context,
    make_world,
    runner_for,
    write,
)

from server.world import events as ev
from server.world import log_state as ls


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
async def test_case_alias_second_approval_is_rejected_without_stale_state(tmp_path: Path):
    world = make_world(tmp_path)
    runner = runner_for(
        [
            lambda messages: write(messages, "lore/X.md", CONCEPT),
            lambda messages: write(messages, "lore/x.md", CONCEPT),
            "完成。",
        ]
    )
    ctx = make_context(world)

    runner.runs.begin("world-1")
    interaction_id = await runner.start_director_turn(
        ctx, round_no=1, conversation=(), user_text="补设定"
    )
    runner.runs.end("world-1")
    first = ls.pending_change_set(world)
    assert first is not None
    approve_pending(world, first)

    runner.runs.begin("world-1")
    await runner.resume(ctx, interaction_id=interaction_id)
    runner.runs.end("world-1")
    assert ls.pending_change_set(world) is None
    assert (world / "lore" / "X.md").read_text(encoding="utf-8") == CONCEPT
    failed = [event for event in ev.read_events(world, 1) if ev.event_type(event) == ev.FAILED]
    assert failed and "differs only by case" in str(failed[-1]["error"]["message"])
