"""Unit tests for Git branch, graph, ancestor, checkout and cleanup primitives."""

from __future__ import annotations

from pathlib import Path

import pytest

from server.runtime.dirs import DataLayout
from server.world import git
from server.world.errors import WorldCorrupt
from server.world.skeleton import create_world, world_dir_name


@pytest.fixture
def world(tmp_path: Path) -> Path:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    identity = create_world(layout, "雾港")
    return layout.worlds / world_dir_name("雾港", identity.id)


def _commit_file(world: Path, relative: str, content: str, message: str, line: str = "main") -> str:
    target = world / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.encode("utf-8"))
    return git.commit_paths(world, message=message, line=line, paths=[relative])


@pytest.mark.parametrize("name", ["main", "alt-line", "中文线路", "a_b.1"])
def test_line_name_error_accepts_valid_names(name: str):
    assert git.line_name_error(name) is None


@pytest.mark.parametrize(
    "name",
    [
        "",
        " main",
        "main ",
        "-lead",
        ".hidden",
        "/slash",
        "trail/",
        "trail.",
        "topic.lock",
        "a..b",
        "a@{b}",
        "a//b",
        "@",
        "bad\nname",
        "bad name",
        "x" * 65,
        "CON",
        "nul",
        "Prn.txt",
        "AUX",
        "COM1",
        "lpt1",
    ],
)
def test_line_name_error_rejects_invalid_names(name: str):
    assert git.line_name_error(name) is not None


def test_create_line_exists_tips_and_checkout_line(world: Path):
    base_sha = git.ref_sha_at(world, "main")
    assert base_sha is not None
    c1 = _commit_file(world, "lore/a.md", "v1\n", "commit one")
    c2 = _commit_file(world, "lore/b.md", "v2\n", "commit two")

    assert git.line_exists(world, "alt-line") is False
    git.create_line(world, "alt-line", c1)
    assert git.line_exists(world, "alt-line") is True
    assert git.line_tips(world) == {"main": c2, "alt-line": c1}

    git.checkout_line(world, "alt-line", c1)
    assert (world / "lore" / "a.md").exists()
    assert not (world / "lore" / "b.md").exists()

    git.checkout_line(world, "main", c2)
    assert (world / "lore" / "b.md").read_text(encoding="utf-8") == "v2\n"


def test_create_line_and_checkout_line_reject_unknown_sha_or_line(world: Path):
    unknown = "0" * 40
    with pytest.raises(WorldCorrupt):
        git.create_line(world, "alt-line", unknown)
    with pytest.raises(WorldCorrupt):
        git.checkout_line(world, "main", unknown)
    base_sha = git.ref_sha_at(world, "main")
    assert base_sha is not None
    with pytest.raises(WorldCorrupt):
        git.checkout_line(world, "missing-line", base_sha)


def test_graph_ancestors_parent_and_changed_paths(world: Path):
    root = git.ref_sha_at(world, "main")
    assert root is not None
    c1 = _commit_file(world, "lore/a.md", "a1\n", "add a")
    c2 = _commit_file(world, "lore/b.md", "b1\n", "add b")
    git.create_line(world, "side", c1)
    git.checkout_line(world, "side", c1)
    side = _commit_file(world, "lore/c.md", "c1\n", "add c", line="side")

    assert git.commit_exists(world, c2) is True
    assert git.commit_exists(world, "0" * 40) is False
    assert git.parent_sha_at(world, root) is None
    assert git.parent_sha_at(world, c1) == root
    assert git.parent_sha_at(world, c2) == c1
    assert git.parent_sha_at(world, side) == c1

    assert git.is_ancestor(world, c2, c2) is True
    assert git.is_ancestor(world, c2, root) is True
    assert git.is_ancestor(world, side, c1) is True
    assert git.is_ancestor(world, side, c2) is False
    assert git.is_ancestor(world, c2, side) is False

    assert git.changed_paths(world, root) == []
    assert git.changed_paths(world, c1) == ["lore/a.md"]
    assert git.changed_paths(world, c2) == ["lore/b.md"]
    assert git.changed_paths(world, side) == ["lore/c.md"]

    commits, tips = git.graph(world)
    shas = [item.sha for item in commits]
    assert tips == {"main": c2, "side": side}
    assert set(shas) == {root, c1, c2, side}
    assert shas.index(root) < shas.index(c1) < shas.index(c2)
    assert shas.index(c1) < shas.index(side)


def test_unreachable_summary_and_run_cleanup(world: Path):
    c1 = _commit_file(world, "lore/a.md", "a1\n", "keep")
    orphan = _commit_file(world, "lore/b.md", "b1\n", "drop")

    git.checkout_line(world, "main", c1)
    summary = git.unreachable_summary(world)
    assert summary.count > 0
    assert orphan in {item.sha for item in summary.commits}

    git.run_cleanup(world)
    after = git.unreachable_summary(world)
    assert after.count == 0


def test_commit_paths_refuses_missing_line_ref_when_commits_exist(world: Path):
    from server.world.errors import WorkspaceInconsistent

    (world / ".git" / "refs" / "heads" / "main").unlink()
    (world / "note.md").write_text("x\n", encoding="utf-8", newline="\n")

    with pytest.raises(WorkspaceInconsistent, match="missing line ref"):
        git.commit_paths(world, message="should fail", line="main")
