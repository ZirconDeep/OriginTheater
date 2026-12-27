"""External read grants: the per-world store, the read barrier and the API."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import make_app, narrative_response, open_world, write_credentials

from server.runtime import grants
from server.runtime.dirs import DataLayout
from server.world import files


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def _world(tmp_path: Path) -> Path:
    world = tmp_path / "world"
    world.mkdir()
    (world / "world.json").write_text('{"schema_version": 1}', encoding="utf-8")
    return world


def _notes(tmp_path: Path) -> Path:
    notes = (tmp_path / "notes").resolve()
    notes.mkdir()
    (notes / "ref.md").write_text("外部资料", encoding="utf-8")
    (notes / "nested" / "deep.md").parent.mkdir()
    (notes / "nested" / "deep.md").write_text("深层", encoding="utf-8")
    return notes


# -- the store -----------------------------------------------------------


def test_grants_are_per_world_and_idempotent(layout: DataLayout, tmp_path: Path):
    notes = _notes(tmp_path)

    roots = grants.add_grant(layout, "world-a", str(notes))
    variant = str(notes).replace("/", "\\") if os.name == "nt" else f"{notes}/"
    again = grants.add_grant(layout, "world-a", variant)

    assert roots == (notes.as_posix(),)
    assert again == roots
    assert grants.roots_for(layout, "world-a") == (notes,)
    assert grants.roots_for(layout, "world-b") == ()
    assert grants.remove_grant(layout, "world-a", str(notes)) == ()
    assert grants.roots_for(layout, "world-a") == ()


def test_a_grant_must_be_an_absolute_existing_directory(layout: DataLayout, tmp_path: Path):
    notes = _notes(tmp_path)
    with pytest.raises(grants.InvalidGrant):
        grants.add_grant(layout, "w", "notes")
    with pytest.raises(grants.InvalidGrant):
        grants.add_grant(layout, "w", str(notes / "ref.md"))
    with pytest.raises(grants.InvalidGrant):
        grants.add_grant(layout, "w", str(tmp_path / "missing"))


def test_the_runtime_data_root_cannot_be_granted(layout: DataLayout, tmp_path: Path):
    with pytest.raises(grants.InvalidGrant):
        grants.add_grant(layout, "w", str(layout.root))
    with pytest.raises(grants.InvalidGrant):
        grants.add_grant(layout, "w", str(layout.root.parent))


# -- the read barrier ----------------------------------------------------


def test_an_external_read_needs_a_grant(tmp_path: Path):
    world = _world(tmp_path)
    notes = _notes(tmp_path)

    content, error = files.tool_read(world, str(notes / "ref.md"))

    assert content is None
    assert error == "outside the world: no external directory is granted yet"

    content, error = files.tool_read(world, str(notes / "ref.md"), (notes,))
    assert content == "外部资料"
    assert error is None


def test_an_external_read_accepts_backslashes(tmp_path: Path):
    world = _world(tmp_path)
    notes = _notes(tmp_path)

    content, error = files.tool_read(world, str(notes / "ref.md").replace("/", "\\"), (notes,))

    assert content == "外部资料"
    assert error is None


def test_an_ungranted_sibling_directory_is_refused(tmp_path: Path):
    world = _world(tmp_path)
    notes = _notes(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    (other / "secret.md").write_text("秘密", encoding="utf-8")

    content, error = files.tool_read(world, str(other / "secret.md"), (notes,))

    assert content is None
    assert error == "outside the world: the path is not inside a granted directory"


def test_traversal_and_hidden_segments_are_refused_inside_a_grant(tmp_path: Path):
    world = _world(tmp_path)
    notes = _notes(tmp_path)
    (notes / ".git").mkdir()
    (notes / ".git" / "config").write_text("[core]", encoding="utf-8")
    (tmp_path / "outside.md").write_text("外面", encoding="utf-8")

    assert files.tool_read(world, str(notes / ".git" / "config"), (notes,))[0] is None
    assert files.tool_read(world, str(notes / ".." / "outside.md"), (notes,))[0] is None


def test_an_external_listing_recurses_by_default_respects_depth_and_skips_hidden(tmp_path: Path):
    world = _world(tmp_path)
    notes = _notes(tmp_path)
    (notes / ".hidden").write_text("x", encoding="utf-8")
    (notes / ".hidden_dir").mkdir()
    (notes / ".hidden_dir" / "secret.md").write_text("x", encoding="utf-8")

    entries, error = files.tool_list(world, str(notes), (notes,))

    assert error is None
    assert entries == ("nested/", "  deep.md", "ref.md")
    assert files.tool_list(world, str(notes), (notes,), depth=1) == (
        ("nested/（1 项）", "ref.md"),
        None,
    )
    assert files.tool_list(world, str(notes), ()) == (
        (),
        "outside the world: no external directory is granted yet",
    )


def test_an_external_plot_directory_is_not_collapsed(tmp_path: Path):
    world = _world(tmp_path)
    notes = _notes(tmp_path)
    (notes / "plot" / "round-01").mkdir(parents=True)
    (notes / "plot" / "round-01" / "note.md").write_text("外部剧情笔记", encoding="utf-8")

    entries, error = files.tool_list(world, str(notes), (notes,))

    assert error is None
    assert "plot/" in entries
    assert "  round-01/" in entries
    assert "    note.md" in entries


def test_a_world_path_is_unaffected_by_grants(tmp_path: Path):
    world = _world(tmp_path)
    (world / "lore.md").write_text("# 设定\n", encoding="utf-8", newline="\n")
    notes = _notes(tmp_path)

    content, error = files.tool_read(world, "lore.md", (notes,))

    assert content == "# 设定\n"
    assert error is None


def test_a_missing_or_non_directory_path_inside_a_grant_says_so(tmp_path: Path):
    world = _world(tmp_path)
    notes = _notes(tmp_path)

    assert files.tool_read(world, str(notes / "missing.md"), (notes,)) == (
        None,
        "file does not exist",
    )
    assert files.tool_list(world, str(notes / "ref.md"), (notes,)) == (
        (),
        "directory does not exist",
    )


def test_a_grant_never_widens_writes(tmp_path: Path):
    notes = _notes(tmp_path)
    target = (notes / "ref.md").as_posix()

    assert files.validate_path(target, narrative_path="plot/round-01/narrative.md") is not None
    assert files.validate_delete_path(target) is not None


# -- the API -------------------------------------------------------------


def test_external_root_endpoints(layout: DataLayout, tmp_path: Path):
    write_credentials(layout)
    notes = _notes(tmp_path)
    with TestClient(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_world(client, layout)
        endpoint = f"/api/worlds/{world['id']}/external-roots"

        empty = client.get(endpoint)
        added = client.post(endpoint, json={"path": str(notes)})
        repeated = client.post(endpoint, json={"path": str(notes)})
        relative = client.post(endpoint, json={"path": "notes"})
        data_root = client.post(endpoint, json={"path": str(layout.root)})
        removed = client.request("DELETE", endpoint, json={"path": str(notes)})
        missing = client.get("/api/worlds/missing/external-roots")

    assert empty.status_code == 200
    assert empty.json() == {"roots": []}
    assert added.status_code == 200
    assert added.json() == {"roots": [notes.as_posix()]}
    assert repeated.json() == added.json()
    assert relative.status_code == 422
    assert data_root.status_code == 422
    assert removed.status_code == 200
    assert removed.json() == {"roots": []}
    assert missing.status_code == 404
