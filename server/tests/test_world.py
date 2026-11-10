"""Tests for the world bundle: naming, creation, Git wrapper and loader."""

from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path

import pytest
from dulwich import porcelain
from dulwich.objects import Blob

from server.runtime.dirs import DataLayout
from server.world import git, rounds, skeleton
from server.world.errors import (
    InvalidWorldName,
    WorkspaceInconsistent,
    WorldCorrupt,
    WorldNameConflict,
    WorldNotFound,
)
from server.world.loader import find_world, list_worlds, load_world
from server.world.paths import INDEX_FILE, WORLD_FILE
from server.world.skeleton import create_world, slugify, validate_world_name, world_dir_name
from server.world.world_file import WorldIdentity, read_world_identity, write_world_identity


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def world_path(layout: DataLayout, name: str, world_id: str) -> Path:
    return layout.worlds / world_dir_name(name, world_id)


def test_validate_world_name_normalizes_whitespace():
    assert validate_world_name("  雾  港 ") == "雾 港"


@pytest.mark.parametrize("raw", ["", "   ", "x" * 81])
def test_validate_world_name_rejects_invalid(raw: str):
    with pytest.raises(InvalidWorldName):
        validate_world_name(raw)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Mist Harbor", "mist-harbor"),
        ("雾港", "雾港"),
        ("  A__B  ", "a-b"),
        ("../evil", "evil"),
        ("!!!", "world"),
    ],
)
def test_slugify(name: str, expected: str):
    assert slugify(name) == expected


def test_create_world_writes_bundle_and_first_commit(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)

    assert read_world_identity(path) == identity
    assert (path / INDEX_FILE).is_file()
    assert "type: Index" in (path / INDEX_FILE).read_text(encoding="utf-8")
    assert not (path / "plot").exists()
    with git.repo_at(path) as repo:
        assert git.active_line(repo) == "main"
        assert git.line_list(repo) == ["main"]
        assert sum(1 for _ in repo.get_walker()) == 1
        tip = git.ref_sha(repo, "main")
        assert tip is not None
        assert repo[tip.encode()].message.decode("utf-8").startswith('init: create world "雾港"')
    assert list(layout.tmp.iterdir()) == []


def test_create_world_rejects_duplicate_name(layout: DataLayout):
    create_world(layout, "雾港")

    with pytest.raises(WorldNameConflict):
        create_world(layout, "雾港")


def test_create_world_rejects_case_insensitive_duplicate(layout: DataLayout):
    create_world(layout, "Mist Harbor")

    with pytest.raises(WorldNameConflict):
        create_world(layout, "mist  harbor")


def test_create_world_serializes_concurrent_duplicates(layout: DataLayout):
    results: list[str] = []
    barrier = threading.Barrier(2)

    def attempt() -> None:
        barrier.wait()
        try:
            create_world(layout, "雾港")
            results.append("created")
        except WorldNameConflict:
            results.append("conflict")

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(results) == ["conflict", "created"]
    assert len(list(layout.worlds.iterdir())) == 1


def test_create_world_rolls_back_when_promotion_fails(layout: DataLayout, monkeypatch):
    def failing_replace(source: Path, target: Path) -> None:
        raise OSError("rename failed")

    monkeypatch.setattr(skeleton.os, "replace", failing_replace)

    with pytest.raises(OSError):
        create_world(layout, "雾港")

    assert list(layout.worlds.iterdir()) == []
    assert list(layout.tmp.iterdir()) == []


@pytest.mark.parametrize(
    "payload",
    [
        {
            "schema_version": 1,
            "id": "not-a-uuid",
            "name": "x",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "schema_version": 1,
            "id": "0" * 32,
            "name": "x",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "schema_version": 1,
            "id": "6f1a5b1e-3f4d-4a2b-8c9d-1e2f3a4b5c6d",
            "name": " ",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "schema_version": 1,
            "id": "6f1a5b1e-3f4d-4a2b-8c9d-1e2f3a4b5c6d",
            "name": "x",
            "created_at": "2026-01-01T00:00:00",
        },
    ],
)
def test_world_file_rejects_invalid_identity(layout: DataLayout, payload: dict):
    broken = layout.worlds / "broken-0000"
    broken.mkdir()
    (broken / WORLD_FILE).write_text(json.dumps(payload), encoding="utf-8")

    infos = list_worlds(layout)

    assert len(infos) == 1
    assert infos[0].corrupt is True
    assert infos[0].corrupt_reason


def test_world_file_round_trip(layout: DataLayout):
    identity = WorldIdentity(
        id="6f1a5b1e-3f4d-4a2b-8c9d-1e2f3a4b5c6d",
        name="雾港",
        created_at="2026-01-01T00:00:00+00:00",
    )
    directory = layout.worlds / "manual-0000"
    directory.mkdir()

    write_world_identity(directory, identity)

    assert read_world_identity(directory) == identity


def test_create_world_rolls_back_on_failure(layout: DataLayout, monkeypatch):
    def failing_commit(path: Path, message: str) -> str:
        raise WorldCorrupt("boom")

    monkeypatch.setattr(skeleton.git, "commit_paths", failing_commit)

    with pytest.raises(WorldCorrupt):
        create_world(layout, "雾港")

    assert list(layout.worlds.iterdir()) == []
    assert list(layout.tmp.iterdir()) == []


def test_list_worlds_marks_unreadable_worlds_corrupt(layout: DataLayout):
    identity = create_world(layout, "雾港")
    broken = layout.worlds / "broken-0000"
    broken.mkdir()
    (broken / WORLD_FILE).write_text("not json", encoding="utf-8")

    infos = {info.dir_name: info for info in list_worlds(layout)}

    assert infos[world_dir_name("雾港", identity.id)].corrupt is False
    assert infos["broken-0000"].corrupt is True
    assert infos["broken-0000"].corrupt_reason


def test_list_worlds_marks_missing_repo_corrupt(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    shutil.rmtree(path / ".git")

    info = find_world(layout, identity.id)

    assert info.corrupt is True
    assert info.corrupt_reason == "Not a Git repository"
    with pytest.raises(WorldCorrupt):
        load_world(layout, identity.id)


def test_load_world_rejects_unknown_id(layout: DataLayout):
    with pytest.raises(WorldNotFound):
        load_world(layout, "missing")


def test_loader_marks_zeroed_ref_corrupt(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    with git.repo_at(path) as repo:
        repo.refs[b"refs/heads/main"] = b"0" * 40

    info = find_world(layout, identity.id)

    assert info.corrupt is True
    assert info.corrupt_reason
    with pytest.raises(WorldCorrupt):
        load_world(layout, identity.id)


def test_loader_marks_missing_ref_corrupt_even_with_other_branch(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    with git.repo_at(path) as repo:
        tip = git.ref_sha(repo, "main")
        repo.refs[b"refs/heads/beta"] = tip.encode()
        repo.refs[b"refs/heads/main"] = b"0" * 40

    info = find_world(layout, identity.id)

    assert info.corrupt is True
    assert info.corrupt_reason


def test_loader_marks_multi_branch_missing_ref_corrupt(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    with git.repo_at(path) as repo:
        base_tip = git.ref_sha(repo, "main")
    git.create_line(path, "alt", base_tip or "")
    (path / "alt.md").write_text("alt\n", encoding="utf-8", newline="\n")
    git.commit_paths(path, "alt: branch", line="alt")
    git.set_head(path, "main")
    (path / "main.md").write_text("main\n", encoding="utf-8", newline="\n")
    git.commit_paths(path, "main: ahead", line="main")
    (path / ".git" / "refs" / "heads" / "main").unlink()

    info = find_world(layout, identity.id)

    assert info.corrupt is True
    assert info.corrupt_reason


def test_loader_marks_detached_head_corrupt(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    tip = git.ref_sha_at(path, "main")
    (path / ".git" / "HEAD").write_text(f"{tip}\n", encoding="utf-8", newline="\n")

    info = find_world(layout, identity.id)

    assert info.corrupt is True
    assert info.corrupt_reason


def test_round_numbers_ignore_other_entries(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    plot = path / "plot"
    (plot / "round-01").mkdir(parents=True)
    (plot / "round-02").mkdir()
    (plot / "notes.txt").write_text("x", encoding="utf-8")

    assert len(rounds.round_numbers(path)) == 2


def test_ref_pointing_to_a_non_commit_is_corrupt(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    with git.repo_at(path) as repo:
        blob = Blob.from_string(b"not a commit")
        repo.object_store.add_object(blob)
        repo.refs[b"refs/heads/main"] = blob.id

    info = find_world(layout, identity.id)

    assert info.corrupt is True
    assert info.corrupt_reason


def test_repo_without_commits_is_corrupt(layout: DataLayout):
    broken = layout.worlds / "broken-0001"
    broken.mkdir()
    write_world_identity(
        broken,
        WorldIdentity(
            id="6f1a5b1e-3f4d-4a2b-8c9d-1e2f3a4b5c6d",
            name="破港",
            created_at="2026-01-01T00:00:00+00:00",
        ),
    )
    git.init_repo(broken)
    with git.repo_at(broken) as repo:
        blob = Blob.from_string(b"not a commit")
        repo.object_store.add_object(blob)
        repo.refs[b"refs/heads/main"] = blob.id

    info = list_worlds(layout)[0]

    assert info.corrupt is True
    assert info.corrupt_reason


def test_commit_paths_refuses_pre_staged_changes(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    (path / "manual.txt").write_text("manual", encoding="utf-8")
    (path / "note.txt").write_text("note", encoding="utf-8")
    with git.repo_at(path) as repo:
        porcelain.add(repo, ["manual.txt"])

    with pytest.raises(WorkspaceInconsistent):
        git.commit_paths(path, "round-01: advance", paths=["note.txt"])

    with git.repo_at(path) as repo:
        assert sum(1 for _ in repo.get_walker()) == 1
        assert b"manual.txt" in porcelain.status(repo).staged["add"]


def test_commit_paths_and_reset_index(layout: DataLayout):
    identity = create_world(layout, "雾港")
    path = world_path(layout, "雾港", identity.id)
    (path / "note.txt").write_text("hello", encoding="utf-8")

    sha = git.commit_paths(path, "round-01: advance")

    with git.repo_at(path) as repo:
        assert sum(1 for _ in repo.get_walker()) == 2
        assert git.ref_sha(repo, "main") == sha

    (path / "other.txt").write_text("staged", encoding="utf-8")
    with git.repo_at(path) as repo:
        porcelain.add(repo)
        assert porcelain.status(repo).staged["add"]
    git.reset_index(path)
    with git.repo_at(path) as repo:
        status = porcelain.status(repo)
        assert not status.staged["add"]
        assert not status.staged["modify"]
