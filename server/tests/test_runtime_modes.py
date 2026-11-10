"""Tests for the per-world mode store."""

from __future__ import annotations

from pathlib import Path

import pytest

from server.runtime import modes
from server.runtime.dirs import DataLayout


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def test_missing_file_defaults_to_immersive(layout: DataLayout):
    assert modes.get_mode(layout, "w1") == "immersive"
    assert not layout.modes_state_file.exists()


def test_modes_round_trip_and_are_per_world(layout: DataLayout):
    modes.set_mode(layout, "w1", "creative")

    assert modes.get_mode(layout, "w1") == "creative"
    assert modes.get_mode(layout, "w2") == "immersive"


def test_unknown_mode_is_rejected(layout: DataLayout):
    with pytest.raises(ValueError):
        modes.set_mode(layout, "w1", "nope")


def test_a_corrupt_file_is_not_overwritten(layout: DataLayout):
    layout.modes_state_file.write_text("{not json", encoding="utf-8")

    with pytest.raises(modes.ModesStateError):
        modes.set_mode(layout, "w1", "creative")

    assert layout.modes_state_file.read_text(encoding="utf-8") == "{not json"
    assert modes.get_mode(layout, "w1") == "immersive"


def test_an_unsupported_schema_is_not_overwritten(layout: DataLayout):
    original = '{"schema_version": 99, "modes": {}}'
    layout.modes_state_file.write_text(original, encoding="utf-8")

    with pytest.raises(modes.ModesStateError):
        modes.set_mode(layout, "w1", "creative")

    assert layout.modes_state_file.read_text(encoding="utf-8") == original


def test_a_valid_file_is_updated_in_place(layout: DataLayout):
    modes.set_mode(layout, "w1", "creative")
    modes.set_mode(layout, "w2", "creative")

    state = modes.load_modes(layout)

    assert state.modes == {"w1": "creative", "w2": "creative"}
