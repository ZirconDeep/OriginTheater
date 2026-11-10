"""Unit tests for per-world external read grants stored outside world Git."""

from __future__ import annotations

from pathlib import Path

import pytest

from server.runtime.dirs import DataLayout
from server.runtime.grants import (
    GRANTS_SCHEMA_VERSION,
    GrantsFile,
    GrantsStateError,
    InvalidGrant,
    add_grant,
    load_grants,
    remove_grant,
    resolve_grant,
    roots_for,
)


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def test_defaults_are_empty(layout: DataLayout):
    loaded = load_grants(layout)
    assert isinstance(loaded, GrantsFile)
    assert loaded.schema_version == GRANTS_SCHEMA_VERSION
    assert loaded.grants == {}
    assert roots_for(layout, "world-a") == ()


def test_resolve_grant_accepts_existing_external_directory(layout: DataLayout, tmp_path: Path):
    external = tmp_path / "notes"
    external.mkdir()

    assert resolve_grant(layout, f"  {external}  ") == external.resolve()


@pytest.mark.parametrize("raw", ["", "   ", "relative/dir"])
def test_resolve_grant_rejects_empty_and_relative_paths(layout: DataLayout, raw: str):
    with pytest.raises(InvalidGrant):
        resolve_grant(layout, raw)


def test_resolve_grant_rejects_missing_path_and_regular_file(layout: DataLayout, tmp_path: Path):
    missing = tmp_path / "does-not-exist"
    file_path = tmp_path / "plain.txt"
    file_path.write_text("hello", encoding="utf-8")

    with pytest.raises(InvalidGrant):
        resolve_grant(layout, str(missing))
    with pytest.raises(InvalidGrant):
        resolve_grant(layout, str(file_path))


def test_resolve_grant_rejects_data_root_children_and_parents(layout: DataLayout):
    child = layout.root / "inside"
    child.mkdir(parents=True)
    parent = layout.root.parent

    with pytest.raises(InvalidGrant):
        resolve_grant(layout, str(layout.root))
    with pytest.raises(InvalidGrant):
        resolve_grant(layout, str(child))
    with pytest.raises(InvalidGrant):
        resolve_grant(layout, str(parent))


def test_add_grant_persists_posix_deduplicates_and_isolates_worlds(
    layout: DataLayout, tmp_path: Path
):
    notes = tmp_path / "notes"
    lore = tmp_path / "lore"
    notes.mkdir()
    lore.mkdir()

    first = add_grant(layout, "world-a", str(notes))
    second = add_grant(layout, "world-a", str(notes))
    other = add_grant(layout, "world-b", str(lore))

    assert first == (notes.resolve().as_posix(),)
    assert second == first
    assert other == (lore.resolve().as_posix(),)
    assert roots_for(layout, "world-a") == (notes.resolve(),)
    assert roots_for(layout, "world-b") == (lore.resolve(),)


def test_remove_grant_revokes_existing_and_deleted_directories(layout: DataLayout, tmp_path: Path):
    notes = tmp_path / "notes"
    notes.mkdir()
    add_grant(layout, "world-a", str(notes))

    notes.rmdir()
    remaining = remove_grant(layout, "world-a", str(notes))

    assert remaining == ()
    assert roots_for(layout, "world-a") == ()
    assert "world-a" not in load_grants(layout).grants


@pytest.mark.parametrize("raw", ["", "   ", "relative/dir"])
def test_remove_grant_rejects_empty_and_relative_paths(layout: DataLayout, raw: str):
    with pytest.raises(InvalidGrant):
        remove_grant(layout, "world-a", raw)


@pytest.mark.parametrize(
    "payload",
    [
        "{not json",
        '{"schema_version": 999, "grants": {}}',
    ],
)
def test_corrupt_grants_file_refuses_updates_without_overwriting(
    layout: DataLayout, tmp_path: Path, payload: str
):
    external = tmp_path / "notes"
    external.mkdir()
    layout.grants_state_file.parent.mkdir(parents=True, exist_ok=True)
    layout.grants_state_file.write_text(payload, encoding="utf-8")

    with pytest.raises(GrantsStateError):
        add_grant(layout, "world-a", str(external))
    assert layout.grants_state_file.read_text(encoding="utf-8") == payload

    with pytest.raises(GrantsStateError):
        remove_grant(layout, "world-a", str(external))
    assert layout.grants_state_file.read_text(encoding="utf-8") == payload
