"""Tests for the history graph, interaction node links, lines and cleanup."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from support import active_line_helper as _active_line
from support import commit_file

from server.runtime.dirs import DataLayout
from server.world import attribution as att
from server.world import effects, git
from server.world import events as ev
from server.world import views as vw
from server.world.errors import WorldCorrupt
from server.world.skeleton import create_world, world_dir_name


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


@pytest.fixture
def world(layout: DataLayout) -> Path:
    identity = create_world(layout, "雾港")
    return layout.worlds / world_dir_name("雾港", identity.id)


def test_graph_covers_all_lines_and_marks_branch_points(world: Path):
    first = commit_file(world, "plot/round-01/narrative.md", "一", "round-01: advance")
    git.create_line(world, "alt", first)
    second = commit_file(world, "plot/round-01/narrative.md", "二", "round-01: approve")
    third = commit_file(world, "plot/round-01/narrative.md", "三", "round-01: advance", line="alt")

    commits, tips = git.graph(world)

    shas = [commit.sha for commit in commits]
    assert shas.index(first) < shas.index(second)
    assert shas.index(first) < shas.index(third)
    assert tips == {"main": second, "alt": third}

    graph = vw.graph(world)
    by_sha = {node.sha: node for node in graph.nodes}
    assert by_sha[second].tips == ("main",)
    assert by_sha[third].tips == ("alt",)
    assert by_sha[first].branch_point is True
    assert by_sha[third].parents == (first,)
    assert by_sha[third].subject == "round-01: advance"
    assert graph.lines == (("alt", third), ("main", second))


def test_graph_contains_the_root_node(world: Path):
    graph = vw.graph(world)
    assert len(graph.nodes) == 1
    root = graph.nodes[0]
    assert root.parents == ()
    assert root.branch_point is False


def test_changed_paths_lists_the_touched_files(world: Path):
    commit_file(world, "characters/hero.md", "x", "world: update")
    changes = git.changed_paths(world, git.ref_sha_at(world, "main") or "")
    assert changes == ["characters/hero.md"]


def test_line_name_error_accepts_and_rejects():
    assert git.line_name_error("alt") is None
    assert git.line_name_error("feature/x") is None
    rejected = (
        "",
        "a b",
        "-x",
        ".x",
        "x.",
        "x..y",
        "x.lock",
        "x\\y",
        "x^y",
        "a@{b",
        "x//y",
        "x/.y",
        "a.lock/b",
        "@",
        "CON",
        "nul",
        "com1",
        "LPT9",
        "con.txt",
    )
    for bad in rejected:
        assert git.line_name_error(bad) is not None, bad


def test_checkout_line_requires_a_commit_and_an_existing_line(world: Path):
    tip = commit_file(world, "a.md", "1", "world: update")

    with pytest.raises(WorldCorrupt):
        git.checkout_line(world, "missing", tip)
    with pytest.raises(WorldCorrupt):
        git.checkout_line(world, "main", "0" * 40)
    with pytest.raises(WorldCorrupt):
        git.create_line(world, "ghost", "not-a-sha")

    assert git.ref_sha_at(world, "main") == tip
    assert git.line_exists(world, "ghost") is False
    assert git.line_exists(world, "missing") is False


def test_create_line_and_checkout_rebuilds_the_worktree(world: Path):
    base = commit_file(world, "plot/round-01/narrative.md", "一", "round-01: advance")
    tip = commit_file(world, "plot/round-01/narrative.md", "二", "round-01: approve")

    git.create_line(world, "alt", base)
    assert git.line_exists(world, "alt") is True

    git.checkout_line(world, "alt", base)

    assert _active_line(world) == "alt"
    assert git.ref_sha_at(world, "alt") == base
    assert (world / "plot/round-01/narrative.md").read_text(encoding="utf-8") == "一"
    assert git.ref_sha_at(world, "main") == tip


@pytest.mark.parametrize(
    ("step", "head_after"),
    [("the ref", "main"), ("HEAD", "alt"), ("the worktree", "main")],
)
def test_a_restore_step_that_fails_is_logged_and_the_checkout_error_stays(
    world: Path, monkeypatch, caplog, step: str, head_after: str
):
    """The heal after a failed checkout stays best-effort: a step that fails
    neither stops the other steps nor replaces the checkout's own error, but it
    is logged, since the world is then only half-restored."""
    base = commit_file(world, "plot/round-01/narrative.md", "一", "round-01: advance")
    tip = commit_file(world, "plot/round-01/narrative.md", "二", "round-01: approve")
    git.create_line(world, "alt", base)
    disk = OSError("disk full")  # what the checkout itself runs into
    stuck = OSError("still full")  # what the heal runs into on one of its steps
    resets: list[bytes | None] = []
    with git.repo_at(world) as repo:
        container = type(repo.refs)  # dulwich's on-disk refs
    set_item, set_symbolic = container.__setitem__, container.set_symbolic_ref
    real_reset = git.porcelain.reset

    def guarded_set_item(self, name, ref):  # only the heal moves main back to the tip
        if step == "the ref" and ref == tip.encode():
            raise stuck
        set_item(self, name, ref)

    def guarded_set_symbolic(self, name, other, *args, **kwargs):
        if step == "HEAD" and other == b"refs/heads/main":
            raise stuck
        set_symbolic(self, name, other, *args, **kwargs)

    def failing_reset(repo, *args, treeish=None, **kwargs):
        resets.append(treeish)
        if len(resets) == 1:
            raise disk  # the checkout fails on its own reset
        if step == "the worktree":
            raise stuck
        return real_reset(repo, *args, treeish=treeish, **kwargs)

    monkeypatch.setattr(container, "__setitem__", guarded_set_item)
    monkeypatch.setattr(container, "set_symbolic_ref", guarded_set_symbolic)
    monkeypatch.setattr(git, "porcelain", SimpleNamespace(reset=failing_reset))
    caplog.set_level(logging.WARNING, logger="server.world.git")

    with pytest.raises(OSError) as raised:
        git.checkout_line(world, "alt", base)

    assert raised.value is disk  # the checkout's error, never the heal's
    assert resets == [base.encode(), tip.encode()]  # the heal still ran to its end
    assert _active_line(world) == head_after
    (warning,) = [record for record in caplog.records if record.name == "server.world.git"]
    assert warning.getMessage() == (
        f"Could not restore {step} of line 'main' in world {world} after a failed "
        "checkout: OSError: still full"
    )


def test_is_ancestor_and_commit_exists(world: Path):
    first = commit_file(world, "a.md", "1", "world: update")
    second = commit_file(world, "a.md", "2", "world: update")

    assert git.commit_exists(world, first) is True
    assert git.commit_exists(world, "0" * 40) is False
    assert git.is_ancestor(world, second, first) is True
    assert git.is_ancestor(world, second, second) is True
    assert git.is_ancestor(world, first, second) is False


def test_unreachable_summary_and_cleanup_prune_rolled_back_nodes(world: Path):
    first = commit_file(world, "a.md", "1", "world: update")
    second = commit_file(world, "a.md", "2", "world: update")

    git.checkout_line(world, "main", first)

    summary = git.unreachable_summary(world)
    assert summary.count > 0
    assert summary.commits and summary.commits[0].sha == second
    assert summary.type_counts.get("commit", 0) >= 1
    # M3-E01: the unreachable commit detail is newest first.
    times = [commit.at for commit in summary.commits]
    assert times == sorted(times, reverse=True)

    git.run_cleanup(world)

    assert git.unreachable_summary(world).count == 0
    assert git.commit_exists(world, second) is False
    assert git.ref_sha_at(world, "main") == first


def test_unreachable_summary_tolerates_a_damaged_object(world: Path):
    first = commit_file(world, "a.md", "1", "world: update")
    second = commit_file(world, "a.md", "2", "world: update")
    git.checkout_line(world, "main", first)

    loose = world / ".git" / "objects" / second[:2] / second[2:]
    loose.chmod(0o644)
    loose.write_bytes(b"damaged")

    summary = git.unreachable_summary(world)

    assert summary.count >= 1


def commit_interaction(
    world: Path, interaction_id: str, *, line: str = "main", number: int = 1
) -> str:
    """Stage a user event and commit its rejected terminal as one node."""
    user = ev.user_event(
        interaction_no=1,
        interaction_id=interaction_id,
        event_id="e" * 32,
        round_no=number,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    effects.stage_records(world, line=line, round_no=number, records=(user,))
    terminal = ev.rejected_event(
        interaction_id=interaction_id,
        change_set_id="d" * 32,
        round_no=number,
    )
    return effects.finalize_interaction(
        world,
        line=line,
        round_no=number,
        records=(terminal,),
        applied=(),
        require=None,
    )


def test_interaction_nodes_map_each_id_to_its_commit(world: Path):
    first = commit_interaction(world, "a" * 32)
    second = commit_interaction(world, "b" * 32)

    assert att.interaction_nodes(world) == {"a" * 32: first, "b" * 32: second}


def test_interaction_nodes_map_all_events_through_their_interaction_id(world: Path):
    user = ev.user_event(
        interaction_no=1,
        interaction_id="a" * 32,
        event_id="e" * 32,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    reply = ev.assistant_event(
        interaction_id="a" * 32,
        in_reply_to="e" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )
    effects.stage_records(world, line="main", round_no=1, records=(user,))
    sha = effects.finalize_interaction(
        world,
        line="main",
        round_no=1,
        records=(reply,),
        applied=(),
        require=None,
    )

    assert att.interaction_nodes(world) == {"a" * 32: sha}


def test_interaction_nodes_follow_the_current_line_and_ignore_staged_inputs(world: Path):
    base = commit_interaction(world, "a" * 32)
    git.create_line(world, "alt", base)
    git.checkout_line(world, "alt", base)
    alt = commit_interaction(world, "b" * 32, line="alt")
    git.checkout_line(world, "main", base)
    main = commit_interaction(world, "c" * 32)
    pending = ev.user_event(
        interaction_no=1,
        interaction_id="f" * 32,
        event_id="e" * 32,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    effects.stage_records(world, line="main", round_no=1, records=(pending,))

    assert att.interaction_nodes(world) == {"a" * 32: base, "c" * 32: main}

    git.checkout_line(world, "alt", alt)
    assert att.interaction_nodes(world) == {"a" * 32: base, "b" * 32: alt}
