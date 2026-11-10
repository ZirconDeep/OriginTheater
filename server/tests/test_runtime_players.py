"""Tests for the per-world current player pointer."""

from __future__ import annotations

from pathlib import Path

import pytest

from server.runtime import fs as runtime_fs
from server.runtime import players
from server.runtime.dirs import DataLayout


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def test_missing_file_means_no_player(layout: DataLayout):
    assert players.get_player(layout, "w1") is None
    assert not layout.players_state_file.exists()


def test_players_round_trip_and_are_per_world(layout: DataLayout):
    players.set_player(layout, "w1", "characters/hero.md")

    assert players.get_player(layout, "w1") == "characters/hero.md"
    assert players.get_player(layout, "w2") is None


def test_setting_none_clears_the_pointer(layout: DataLayout):
    players.set_player(layout, "w1", "characters/hero.md")
    players.set_player(layout, "w1", None)

    assert players.get_player(layout, "w1") is None


def test_a_corrupt_file_reads_as_unset_and_is_not_overwritten(layout: DataLayout):
    layout.players_state_file.write_text("{not json", encoding="utf-8")

    assert players.get_player(layout, "w1") is None
    with pytest.raises(players.PlayersStateError):
        players.set_player(layout, "w1", "characters/hero.md")

    assert layout.players_state_file.read_text(encoding="utf-8") == "{not json"


def test_an_unsupported_schema_is_not_overwritten(layout: DataLayout):
    original = '{"schema_version": 99, "players": {}}'
    layout.players_state_file.write_text(original, encoding="utf-8")

    assert players.get_player(layout, "w1") is None
    with pytest.raises(players.PlayersStateError):
        players.set_player(layout, "w1", "characters/hero.md")

    assert layout.players_state_file.read_text(encoding="utf-8") == original


def test_a_valid_file_is_updated_in_place(layout: DataLayout):
    players.set_player(layout, "w1", "characters/a.md")
    players.set_player(layout, "w2", "characters/b.md")

    state = players.load_players(layout)

    assert state.players == {"w1": "characters/a.md", "w2": "characters/b.md"}


def test_a_failed_write_leaves_the_previous_file_intact(layout: DataLayout, monkeypatch):
    players.set_player(layout, "w1", "characters/a.md")
    original = layout.players_state_file.read_bytes()

    def fail_replace(source, target):
        raise OSError("replace failed")

    monkeypatch.setattr(runtime_fs.os, "replace", fail_replace)
    with pytest.raises(OSError):
        players.set_player(layout, "w1", "characters/b.md")

    assert layout.players_state_file.read_bytes() == original
    assert list(layout.players_state_file.parent.glob(".*.tmp")) == []
