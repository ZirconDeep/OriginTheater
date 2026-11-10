"""M0 spine: the environment-configured data root, restart and a copied root.

The full narrative acceptance moves to the M1 core-loop test; this file keeps
the storage seams that unit tests keep apart.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.world import effects, git
from server.world import events as ev
from server.world.skeleton import world_dir_name

INTERACTION = "1" * 32
USER_EVENT = "u" * 32
CHANGE_SET = "a" * 32


def make_client(web_dist: Path, *, raise_server_exceptions: bool = True) -> TestClient:
    return TestClient(
        create_app(web_dist=web_dist),
        raise_server_exceptions=raise_server_exceptions,
    )


def _reject(world_dir: Path, line: str = "main", number: int = 1) -> str:
    """Commit one rejected interaction: request, change set and decision."""
    user = ev.user_event(
        interaction_no=1,
        interaction_id=INTERACTION,
        event_id=USER_EVENT,
        round_no=number,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    change_set = ev.change_set_event(
        interaction_id=INTERACTION,
        in_reply_to=USER_EVENT,
        event_id=CHANGE_SET,
        round_no=number,
        mode="creative",
        step=0,
        files=[],
        before_sha256={},
    )
    rejected = ev.rejected_event(
        interaction_id=INTERACTION,
        change_set_id=CHANGE_SET,
        round_no=number,
    )
    effects.stage_records(world_dir, line=line, round_no=number, records=(user, change_set))
    return effects.finalize_interaction(
        world_dir,
        line=line,
        round_no=number,
        records=(rejected,),
        applied=(),
        require=None,
    )


def test_m0_spine_end_to_end(tmp_path: Path, monkeypatch):
    data_root = tmp_path / "data"
    dist = tmp_path / "dist"
    monkeypatch.setenv("ORIGINTHEATER_DATA_DIR", str(data_root))

    client = make_client(dist)
    health_response = client.get("/api/health")
    assert health_response.status_code == 200
    health = health_response.json()
    assert health["status"] == "ok"
    assert health["version"]
    assert Path(health["data_dir"]) == data_root.resolve()

    created = client.post("/api/worlds", json={"name": "雾港"})
    assert created.status_code == 201, created.text
    world = created.json()
    world_dir = data_root / "worlds" / world_dir_name("雾港", world["id"])
    assert (world_dir / "world.json").is_file()
    assert (world_dir / "index.md").is_file()
    assert (world_dir / ".git").is_dir()
    with git.repo_at(world_dir) as repo:
        assert sum(1 for _ in repo.get_walker()) == 1

    assert client.post(f"/api/worlds/{world['id']}/open").status_code == 200
    story = client.get(f"/api/worlds/{world['id']}/story").json()
    assert story["rounds"] == []
    assert story["mode"] == "immersive"

    _reject(world_dir)
    with git.repo_at(world_dir) as repo:
        assert sum(1 for _ in repo.get_walker()) == 2

    restarted = make_client(dist)
    workspace = restarted.get("/api/workspace").json()
    assert workspace["world"]["id"] == world["id"]
    assert restarted.get(f"/api/worlds/{world['id']}/story").json()["rounds"] == []

    copied_root = tmp_path / "copied-data"
    shutil.copytree(data_root, copied_root)
    monkeypatch.setenv("ORIGINTHEATER_DATA_DIR", str(copied_root))
    copied_client = make_client(dist)
    copied_health = copied_client.get("/api/health").json()
    assert Path(copied_health["data_dir"]) == copied_root.resolve()
    listed = copied_client.get("/api/worlds").json()
    assert listed["current_world_id"] == world["id"]
    copied_dir = copied_root / "worlds" / world_dir_name("雾港", world["id"])
    assert [ev.event_type(event) for event in ev.read_events(copied_dir, 1)] == [
        "user",
        "change_set",
        "rejected",
    ]


def test_failed_creation_leaves_no_trace(tmp_path: Path, monkeypatch):
    data_root = tmp_path / "data"
    monkeypatch.setenv("ORIGINTHEATER_DATA_DIR", str(data_root))
    client = make_client(tmp_path / "dist", raise_server_exceptions=False)

    def failing_commit(path: Path, message: str, line: str = "main") -> str:
        raise OSError("disk full")

    monkeypatch.setattr("server.world.skeleton.git.commit_paths", failing_commit)

    response = client.post("/api/worlds", json={"name": "雾港"})

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert client.get("/api/worlds").json()["worlds"] == []
    assert client.get("/api/workspace").json() == {"world": None}
    assert list((data_root / "worlds").iterdir()) == []
    assert list((data_root / "tmp").iterdir()) == []


def test_restart_marks_world_corrupt_when_line_ref_is_lost(tmp_path: Path, monkeypatch):
    data_root = tmp_path / "data"
    dist = tmp_path / "dist"
    monkeypatch.setenv("ORIGINTHEATER_DATA_DIR", str(data_root))

    client = make_client(dist)
    world = client.post("/api/worlds", json={"name": "雾港"}).json()
    client.post(f"/api/worlds/{world['id']}/open")
    world_dir = data_root / "worlds" / world_dir_name("雾港", world["id"])
    _reject(world_dir)
    with git.repo_at(world_dir) as repo:
        repo.refs[b"refs/heads/main"] = b"0" * 40

    restarted = make_client(dist)
    workspace = restarted.get("/api/workspace").json()

    assert workspace["world"] is None
    listed = restarted.get("/api/worlds").json()
    assert listed["current_world_id"] is None
    assert listed["worlds"][0]["corrupt"] is True
    assert listed["worlds"][0]["is_current"] is False
    with git.repo_at(world_dir) as repo:
        assert git.ref_sha(repo, "main") is None
