"""Tests for the history write flows over one world."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from support import active_line_helper as _active_line
from support import commit_file, make_pending

from server.engine import session
from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.errors import Conflict, InvalidRequest, NotFound
from server.interface import flow
from server.runtime.dirs import DataLayout
from server.world import events as ev
from server.world import git
from server.world.skeleton import create_world, world_dir_name


@dataclass(frozen=True)
class WorldCase:
    id: str
    path: Path


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


@pytest.fixture
def world(layout: DataLayout) -> WorldCase:
    identity = create_world(layout, "雾港")
    path = layout.worlds / world_dir_name("雾港", identity.id)
    return WorldCase(id=identity.id, path=path)


@pytest.fixture
def runner(locks: WorldLocks) -> GenerationRunner:
    from server.llm.preset import default_preset

    return GenerationRunner(locks, preset_loader=default_preset)


@pytest.fixture
def locks() -> WorldLocks:
    return WorldLocks()


def two_commits(world: Path) -> tuple[str, str]:
    first = commit_file(world, "plot/round-01/narrative.md", "一", "round-01: advance")
    second = commit_file(world, "plot/round-01/narrative.md", "二", "round-01: approve")
    return first, second


async def test_history_returns_the_whole_graph(layout, world, locks):
    first, second = two_commits(world.path)
    git.create_line(world.path, "alt", first)

    result = await flow.history_view(layout, locks, world.id)

    graph = result["graph"]
    shas = [node.sha for node in graph.nodes]
    assert len(shas) == 3
    assert shas.index(first) < shas.index(second)
    assert graph.lines == (("alt", first), ("main", second))

    branches = await flow.lines(layout, locks, world.id)
    assert branches["lines"] == (("alt", first), ("main", second))


async def test_rollback_moves_the_line_and_rejects_bad_targets(layout, world, runner, locks):
    first, _second = two_commits(world.path)

    result = await flow.rollback(layout, runner, locks, world.id, node_sha=first)

    assert (result["line"], result["tip"]) == ("main", first)
    assert git.ref_sha_at(world.path, "main") == first

    with pytest.raises(InvalidRequest):
        await flow.rollback(layout, runner, locks, world.id, node_sha=first)
    with pytest.raises(NotFound):
        await flow.rollback(layout, runner, locks, world.id, node_sha="0" * 40)

    third = commit_file(world.path, "plot/round-01/narrative.md", "三", "round-01: advance")
    git.create_line(world.path, "alt", first)
    git.checkout_line(world.path, "alt", first)
    assert git.ref_sha_at(world.path, "main") == third
    with pytest.raises(InvalidRequest):
        await flow.rollback(layout, runner, locks, world.id, node_sha=third)


async def test_branch_creates_switches_and_rejects(layout, world, runner, locks):
    first, second = two_commits(world.path)

    result = await flow.branch_line(layout, runner, locks, world.id, node_sha=first, name="alt")

    assert (result["line"], result["tip"]) == ("alt", first)
    assert _active_line(world.path) == "alt"
    assert git.ref_sha_at(world.path, "main") == second

    with pytest.raises(Conflict):
        await flow.branch_line(layout, runner, locks, world.id, node_sha=second, name="alt")
    with pytest.raises(InvalidRequest):
        await flow.branch_line(layout, runner, locks, world.id, node_sha=second, name="bad name")
    with pytest.raises(NotFound):
        await flow.branch_line(layout, runner, locks, world.id, node_sha="0" * 40, name="other")


async def test_switch_line_rebuilds_and_rejects_missing(layout, world, runner, locks):
    first, second = two_commits(world.path)
    git.create_line(world.path, "alt", first)

    result = await flow.switch_line(layout, runner, locks, world.id, line="alt")

    assert (result["line"], result["tip"]) == ("alt", first)
    assert (world.path / "plot/round-01/narrative.md").read_text(encoding="utf-8") == "一"
    with pytest.raises(NotFound):
        await flow.switch_line(layout, runner, locks, world.id, line="ghost")
    assert git.ref_sha_at(world.path, "main") == second


async def test_switch_line_persists_and_reports_the_line(layout, world, runner, locks):
    first, _second = two_commits(world.path)
    git.create_line(world.path, "alt", first)
    session.save_workspace(
        layout, session.WorkspaceState(current_world_id=world.id, current_line="main")
    )

    await flow.switch_line(layout, runner, locks, world.id, line="alt")

    assert session.load_workspace(layout).current_line == "alt"
    reopened = session.inspect_world(layout, world.id)
    assert (reopened.line, reopened.tip) == ("alt", first)
    assert session.current_world(layout).line == "alt"


async def test_history_operations_create_no_node_or_record(layout, world, runner, locks):
    first, second = two_commits(world.path)
    before = {commit.sha for commit in git.graph(world.path)[0]}

    await flow.branch_line(layout, runner, locks, world.id, node_sha=second, name="alt")
    await flow.switch_line(layout, runner, locks, world.id, line="alt")
    await flow.switch_line(layout, runner, locks, world.id, line="main")
    await flow.cleanup_preview(layout, locks, world.id)
    await flow.cleanup_run(layout, runner, locks, world.id)
    await flow.rollback(layout, runner, locks, world.id, node_sha=first)

    after = {commit.sha for commit in git.graph(world.path)[0]}
    assert after == before  # no new node; the branch ref keeps `second` reachable
    assert git.ref_sha_at(world.path, "main") == first
    assert git.commit_exists(world.path, second) is True
    assert ev.read_events(world.path, 1) == []


async def test_history_gates_block_generating_and_pending(layout, world, runner, locks):
    first, _second = two_commits(world.path)
    ref_before = git.ref_sha_at(world.path, "main")

    runner.runs.begin(world.id)
    try:
        with pytest.raises(Conflict) as caught:
            await flow.rollback(layout, runner, locks, world.id, node_sha=first)
        assert caught.value.details["reason"] == "generating"
    finally:
        runner.runs.end(world.id)
    # The blocked operation left the line untouched, so a generation bound to
    # the node at request start still lands on that node (DESIGN §3.1, M3-F01/F07).
    assert git.ref_sha_at(world.path, "main") == ref_before

    make_pending(world.path)
    with pytest.raises(Conflict):
        await flow.switch_line(layout, runner, locks, world.id, line="main")


async def test_cleanup_keeps_objects_reachable_from_another_line(layout, world, runner, locks):
    first, second = two_commits(world.path)
    git.create_line(world.path, "alt", second)
    third = commit_file(world.path, "plot/round-01/narrative.md", "三", "round-01: advance")
    git.checkout_line(world.path, "main", first)  # drop second/third from main

    summary = await flow.cleanup_preview(layout, locks, world.id)
    unreachable = {commit.sha for commit in summary["summary"].commits}
    assert second not in unreachable  # still reachable through the other line
    assert third in unreachable

    await flow.cleanup_run(layout, runner, locks, world.id)

    assert git.commit_exists(world.path, second) is True
    assert git.commit_exists(world.path, third) is False


async def test_cleanup_preview_is_read_only_and_the_run_is_gated(layout, world, runner, locks):
    _first, second = two_commits(world.path)
    doomed = commit_file(world.path, "plot/round-01/narrative.md", "三", "round-01: advance")
    git.checkout_line(world.path, "main", second)  # make `doomed` unreachable
    tip_before = git.ref_sha_at(world.path, "main")
    assert {commit.sha for commit in git.unreachable_summary(world.path).commits} == {doomed}

    make_pending(world.path)

    # M3-E09: the preview is read-only, so a pending plan does not block it and
    # it still reports exactly the unreachable commit.
    preview = await flow.cleanup_preview(layout, locks, world.id)
    assert {commit.sha for commit in preview["summary"].commits} == {doomed}

    with pytest.raises(Conflict) as pending:
        await flow.cleanup_run(layout, runner, locks, world.id)
    assert pending.value.details["reason"] == "pending"

    git.checkout_line(world.path, "main", tip_before)  # drop the pending node
    runner.runs.begin(world.id)
    try:
        preview = await flow.cleanup_preview(layout, locks, world.id)
        assert doomed in {commit.sha for commit in preview["summary"].commits}
        with pytest.raises(Conflict) as generating:
            await flow.cleanup_run(layout, runner, locks, world.id)
        assert generating.value.details["reason"] == "generating"
    finally:
        runner.runs.end(world.id)
    assert git.ref_sha_at(world.path, "main") == second == tip_before


async def test_history_gates_block_a_dirty_worktree(layout, world, runner, locks):
    first, second = two_commits(world.path)
    (world.path / "hand.md").write_text("edited", encoding="utf-8")

    with pytest.raises(Conflict) as caught:
        await flow.rollback(layout, runner, locks, world.id, node_sha=first)

    assert caught.value.details["reason"] == "workspace_dirty"
    assert git.ref_sha_at(world.path, "main") == second


async def test_cleanup_preview_and_run(layout, world, runner, locks):
    first, second = two_commits(world.path)
    git.checkout_line(world.path, "main", first)

    preview = await flow.cleanup_preview(layout, locks, world.id)
    assert preview["summary"].count > 0

    result = await flow.cleanup_run(layout, runner, locks, world.id)
    assert result["stats"].pruned_objects

    assert (await flow.cleanup_preview(layout, locks, world.id))["summary"].count == 0
    assert git.commit_exists(world.path, second) is False
