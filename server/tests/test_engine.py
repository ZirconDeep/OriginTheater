"""Tests for the world session: pointer handling and reconciliation."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from server.engine import session
from server.runtime.dirs import DataLayout
from server.runtime.state import WorkspaceState, load_workspace
from server.world import git
from server.world.errors import WorldNotFound
from server.world.loader import list_worlds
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


def test_open_world_sets_pointer(layout: DataLayout, world: Path):
    assert session.current_world(layout) is None
    world_id = next(info.identity.id for info in list_worlds(layout) if info.identity)

    opened = session.open_world(layout, world_id)

    assert opened.identity.id == world_id
    assert opened.line == "main"
    assert opened.tip
    state = load_workspace(layout)
    assert state.current_world_id == world_id
    assert state.current_line == "main"
    assert session.current_world(layout) is not None


def test_inspect_world_does_not_change_the_pointer(layout: DataLayout, world: Path):
    world_id = next(info.identity.id for info in list_worlds(layout) if info.identity)

    opened = session.inspect_world(layout, world_id)

    assert opened.identity.id == world_id
    assert load_workspace(layout) == WorkspaceState.empty()


def test_current_world_clears_pointer_to_missing_world(layout: DataLayout, world: Path):
    identity = create_world(layout, "旧港")
    session.open_world(layout, identity.id)
    shutil.rmtree(layout.worlds / world_dir_name("旧港", identity.id))

    assert session.current_world(layout) is None
    assert load_workspace(layout) == WorkspaceState.empty()


def test_current_world_clears_pointer_to_damaged_world(layout: DataLayout, world: Path):
    world_id = next(info.identity.id for info in list_worlds(layout) if info.identity)
    session.open_world(layout, world_id)
    shutil.rmtree(world / ".git")

    assert session.current_world(layout) is None
    assert load_workspace(layout) == WorkspaceState.empty()


def test_current_world_clears_pointer_when_line_ref_is_corrupt(layout: DataLayout, world: Path):
    world_id = next(info.identity.id for info in list_worlds(layout) if info.identity)
    session.open_world(layout, world_id)
    with git.repo_at(world) as repo:
        repo.refs[b"refs/heads/main"] = b"0" * 40

    assert session.current_world(layout) is None
    assert load_workspace(layout) == WorkspaceState.empty()
    with git.repo_at(world) as repo:
        assert git.ref_sha(repo, "main") is None


def test_open_world_rejects_unknown_id(layout: DataLayout):
    with pytest.raises(WorldNotFound):
        session.open_world(layout, "missing")
