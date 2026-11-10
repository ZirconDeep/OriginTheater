"""High-risk M0 contracts not covered by the spine and unit tests."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from dulwich.objects import Commit, Tree
from fastapi.testclient import TestClient

from server.app import create_app
from server.engine import session
from server.runtime.dirs import DataLayout
from server.runtime.state import WorkspaceState, load_workspace, save_workspace
from server.world import effects, git
from server.world import events as ev
from server.world.loader import find_world, list_worlds
from server.world.paths import INDEX_FILE
from server.world.skeleton import create_world, world_dir_name

INTERACTION = "1" * 32
USER_EVENT = "u" * 32
CHANGE_SET = "a" * 32


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


@pytest.fixture
def world(layout: DataLayout) -> Path:
    identity = create_world(layout, "雾港")
    return layout.worlds / world_dir_name("雾港", identity.id)


def _tree_paths(repo, tree_id: bytes, prefix: str = "") -> set[str]:
    tree = repo.object_store[tree_id]
    assert isinstance(tree, Tree)
    paths: set[str] = set()
    for entry in tree.iteritems():
        path = f"{prefix}{entry.path.decode()}"
        paths.add(path)
        if entry.mode & 0o40000:
            paths.update(_tree_paths(repo, entry.sha, f"{path}/"))
    return paths


def _records() -> list[dict]:
    """One rejected interaction: request, change set and decision."""
    user = ev.user_event(
        interaction_no=1,
        interaction_id=INTERACTION,
        event_id=USER_EVENT,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    change_set = ev.change_set_event(
        interaction_id=INTERACTION,
        in_reply_to=USER_EVENT,
        event_id=CHANGE_SET,
        round_no=1,
        mode="creative",
        step=0,
        files=[],
        before_sha256={},
    )
    rejected = ev.rejected_event(
        interaction_id=INTERACTION,
        change_set_id=CHANGE_SET,
        round_no=1,
    )
    return [user, change_set, rejected]


def test_world_commits_use_fixed_author_and_committer(world: Path):
    with git.repo_at(world) as repo:
        initial = repo[git.ref_sha(repo, "main").encode()]
        assert isinstance(initial, Commit)
        assert initial.author == git.AUTHOR
        assert initial.committer == git.AUTHOR

    records = _records()
    effects.stage_records(world, line="main", round_no=1, records=records[:2])
    tip = effects.finalize_interaction(
        world,
        line="main",
        round_no=1,
        records=records[2:],
        applied=(),
        require=None,
    )

    with git.repo_at(world) as repo:
        commit = repo[tip.encode()]
        assert isinstance(commit, Commit)
        assert commit.author == git.AUTHOR
        assert commit.committer == git.AUTHOR


def test_interaction_commit_preserves_the_index_and_commits_only_round_files(world: Path):
    index_before = (world / INDEX_FILE).read_bytes()
    records = _records()
    effects.stage_records(world, line="main", round_no=1, records=records[:2])
    tip = effects.finalize_interaction(
        world,
        line="main",
        round_no=1,
        records=records[2:],
        applied=(),
        require=None,
    )

    assert (world / INDEX_FILE).read_bytes() == index_before
    with git.repo_at(world) as repo:
        commit = repo[tip.encode()]
        assert isinstance(commit, Commit)
        assert _tree_paths(repo, commit.tree) == {
            "index.md",
            "world.json",
            "plot",
            "plot/round-01",
            "plot/round-01/director.jsonl",
        }


def test_restart_recovers_invalid_workspace_line_to_git_line(
    layout: DataLayout, world: Path, tmp_path: Path
):
    identity = next(info.identity for info in list_worlds(layout) if info.path == world)
    session.open_world(layout, identity.id)
    save_workspace(
        layout,
        WorkspaceState(current_world_id=identity.id, current_line="missing"),
    )

    client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))

    workspace = client.get("/api/workspace").json()
    assert workspace["world"]["id"] == identity.id
    assert workspace["world"]["line"] == "main"
    assert load_workspace(layout).current_line == "main"


def test_unreadable_git_metadata_is_listed_corrupt_and_cannot_open(
    layout: DataLayout, tmp_path: Path
):
    identity = create_world(layout, "雾港")
    path = layout.worlds / world_dir_name("雾港", identity.id)
    (path / ".git" / "HEAD").write_text("ref: refs/heads/does-not-exist\n", encoding="utf-8")
    shutil.rmtree(path / ".git" / "objects")

    info = find_world(layout, identity.id)
    assert info.corrupt is True
    assert info.corrupt_reason

    client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))
    listed = next(
        item for item in client.get("/api/worlds").json()["worlds"] if item["id"] == identity.id
    )
    assert listed["corrupt"] is True
    response = client.post(f"/api/worlds/{identity.id}/open")
    assert response.status_code == 409
    assert response.json()["code"] == "world_corrupt"
