"""Tests for the runtime data layout and workspace state."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from server.runtime import dirs, fs
from server.runtime.dirs import DataLayout, build_layout, resolve_data_root
from server.runtime.state import WorkspaceState, load_workspace, save_workspace


def test_resolve_data_root_prefers_env(tmp_path, monkeypatch):
    target = tmp_path / "runtime"
    monkeypatch.setenv(dirs.DATA_DIR_ENV, str(target))

    assert resolve_data_root() == target.resolve()


def test_resolve_data_root_defaults_to_repo_data(monkeypatch):
    monkeypatch.delenv(dirs.DATA_DIR_ENV, raising=False)

    assert resolve_data_root() == dirs.REPO_ROOT / "data"


def test_build_layout_uses_env_root(tmp_path, monkeypatch):
    target = tmp_path / "runtime"
    monkeypatch.setenv(dirs.DATA_DIR_ENV, str(target))

    layout = build_layout()

    assert layout.root == target.resolve()
    assert layout.worlds == target.resolve() / "worlds"


def test_data_layout_normalizes_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    layout = DataLayout(root=Path("data"))

    assert layout.root == tmp_path.resolve() / "data"


def test_ensure_creates_only_m0_directories(tmp_path):
    layout = DataLayout(root=tmp_path / "data")

    layout.ensure()

    assert layout.worlds.is_dir()
    assert layout.state.is_dir()
    assert layout.tmp.is_dir()
    assert not (layout.root / "prompts").exists()
    assert not (layout.root / "credentials.json").exists()


def test_clear_tmp_removes_leftovers(tmp_path):
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    staging = layout.tmp / "staging-1"
    staging.mkdir()
    (staging / "world.json").write_text("{}", encoding="utf-8")
    (layout.tmp / "loose.txt").write_text("x", encoding="utf-8")

    assert layout.clear_tmp() == []

    assert list(layout.tmp.iterdir()) == []


def test_clear_tmp_is_best_effort(tmp_path, monkeypatch):
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    staging = layout.tmp / "staging-1"
    staging.mkdir()

    def failing_rmtree(*args, **kwargs):
        raise OSError("locked")

    monkeypatch.setattr(dirs.shutil, "rmtree", failing_rmtree)

    failed = layout.clear_tmp()

    assert failed == [staging]
    assert staging.is_dir()


def test_workspace_round_trip(tmp_path):
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    saved = WorkspaceState(current_world_id="world-1", current_line="main")

    save_workspace(layout, saved)

    assert load_workspace(layout) == saved
    payload = json.loads(layout.workspace_state_file.read_text(encoding="utf-8"))
    assert payload["current_world_id"] == "world-1"
    assert list(layout.state.glob("*.tmp")) == []


def test_save_workspace_keeps_target_and_removes_temp_on_failure(tmp_path, monkeypatch):
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    save_workspace(layout, WorkspaceState(current_world_id="world-1", current_line="main"))
    original = layout.workspace_state_file.read_text(encoding="utf-8")

    def failing_replace(*args, **kwargs):
        raise OSError("replace failed")

    monkeypatch.setattr(fs.os, "replace", failing_replace)

    with pytest.raises(OSError):
        save_workspace(layout, WorkspaceState(current_world_id="world-2", current_line="main"))

    assert layout.workspace_state_file.read_text(encoding="utf-8") == original
    assert list(layout.state.glob("*.tmp")) == []


def test_load_workspace_missing_file_is_empty(tmp_path):
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()

    assert load_workspace(layout) == WorkspaceState.empty()


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        json.dumps({"current_world_id": 1}),
        json.dumps({"schema_version": "1"}),
        json.dumps({"schema_version": True}),
        json.dumps({"schema_version": 99}),
        json.dumps({"unexpected": True}),
    ],
)
def test_load_workspace_invalid_content_is_empty(tmp_path, payload):
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    layout.workspace_state_file.write_text(payload, encoding="utf-8")

    assert load_workspace(layout) == WorkspaceState.empty()


def test_read_json_reports_why_a_file_has_no_payload(tmp_path):
    path = tmp_path / "state.json"

    assert fs.read_json(path) == (None, "missing")

    path.write_bytes(b'{"a": 1}\xff')  # not UTF-8
    assert fs.read_json(path) == (None, "unreadable")
    path.write_text("{not json", encoding="utf-8")
    assert fs.read_json(path) == (None, "invalid_json")

    # The payload is whatever json.loads made of the text, ``None`` included:
    # a caller must branch on the reason, not on the payload.
    path.write_text('{"a": 1}', encoding="utf-8")
    assert fs.read_json(path) == ({"a": 1}, None)
    path.write_text("null", encoding="utf-8")
    assert fs.read_json(path) == (None, None)


def test_save_workspace_keeps_non_ascii_world_ids(tmp_path):
    layout = DataLayout(root=tmp_path / "data")
    state = WorkspaceState(current_world_id="世界-1", current_line="main")

    save_workspace(layout, state)

    text = layout.workspace_state_file.read_text(encoding="utf-8")
    assert "世界-1" in text
    assert load_workspace(layout) == state


def test_per_world_read_state_distinguishes_invalid_json_from_unreadable(tmp_path: Path):
    from server.runtime import per_world
    from server.runtime.modes import MODES_SCHEMA_VERSION, ModesFile

    path = tmp_path / "modes.json"
    path.write_bytes(b'{"schema_version": 1}\xff')
    assert per_world.read_state(path, ModesFile, MODES_SCHEMA_VERSION) == (None, "unreadable")

    path.write_text("{broken", encoding="utf-8")
    assert per_world.read_state(path, ModesFile, MODES_SCHEMA_VERSION) == (None, "invalid_json")
