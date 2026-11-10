"""Tests for the world, workspace and story endpoints."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.runtime.dirs import DataLayout
from server.world import effects, git
from server.world import events as ev
from server.world.skeleton import world_dir_name

ATTEMPT = "a" * 32
USER_EVENT = "u" * 32
INTERACTION = "1" * 32
GENERATOR = {"profile": "local", "model": "m", "base_url": "http://x"}


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


@pytest.fixture
def app(layout: DataLayout, tmp_path: Path):
    return create_app(layout=layout, web_dist=tmp_path / "missing-dist")


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


def create_world(client: TestClient, name: str = "雾港") -> dict:
    response = client.post("/api/worlds", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def world_path(layout: DataLayout, world: dict) -> Path:
    return layout.worlds / world_dir_name("雾港", world["id"])


def add_narrative(layout: DataLayout, world: dict, number: int = 1) -> None:
    directory = world_path(layout, world) / "plot" / f"round-{number:02d}"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "narrative.md").write_text(
        f"---\ntype: Narrative\nround: {number}\n---\n\n第 {number} 轮正文\n",
        encoding="utf-8",
    )
    relative = f"plot/round-{number:02d}"
    git.commit_paths(world_path(layout, world), f"round-{number:02d}: advance", paths=[relative])


def test_world_list_starts_empty(client: TestClient):
    response = client.get("/api/worlds")

    assert response.status_code == 200
    assert response.json() == {"worlds": [], "current_world_id": None}
    assert client.get("/api/workspace").json() == {"world": None}


def test_create_world_returns_payload_without_opening(client: TestClient, layout: DataLayout):
    world = create_world(client)

    assert world["name"] == "雾港"
    assert world["line"] == "main"
    assert world["tip"]
    assert world["round_count"] == 0
    assert world_path(layout, world).is_dir()
    assert client.get("/api/workspace").json() == {"world": None}

    opened = client.post(f"/api/worlds/{world['id']}/open")
    assert opened.status_code == 200
    assert opened.json()["id"] == world["id"]

    workspace = client.get("/api/workspace").json()
    assert workspace["world"]["id"] == world["id"]
    listed = client.get("/api/worlds").json()
    assert listed["current_world_id"] == world["id"]
    assert listed["worlds"][0]["is_current"] is True


def test_create_world_rejects_duplicates_and_invalid_names(client: TestClient):
    create_world(client)

    assert client.post("/api/worlds", json={"name": "雾港"}).status_code == 409
    assert client.post("/api/worlds", json={"name": "   "}).json()["code"] == "invalid_world_name"
    assert client.post("/api/worlds", json={"name": ""}).json()["code"] == "invalid_request"


def test_open_world_rejects_unknown_id(client: TestClient):
    response = client.post("/api/worlds/missing/open")

    assert response.status_code == 404
    assert response.json()["code"] == "world_not_found"


def test_open_world_is_idempotent(client: TestClient, layout: DataLayout):
    world = create_world(client)

    first = client.post(f"/api/worlds/{world['id']}/open")
    second = client.post(f"/api/worlds/{world['id']}/open")

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(list(layout.state.glob("*.json"))) == 1


def test_story_lists_only_effective_rounds(client: TestClient, layout: DataLayout):
    world = create_world(client)
    add_narrative(layout, world, 1)
    add_narrative(layout, world, 2)
    user = ev.user_event(
        interaction_no=1,
        interaction_id=INTERACTION,
        event_id=USER_EVENT,
        round_no=3,
        mode="immersive",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    failed = ev.failed_event(
        interaction_id=INTERACTION,
        in_reply_to=USER_EVENT,
        round_no=3,
        mode="immersive",
        phase="model",
        error={"cause": "timeout", "message": "no"},
    )
    effects.stage_records(
        world_path(layout, world), line="main", round_no=3, records=(user, failed)
    )

    payload = client.get(f"/api/worlds/{world['id']}/story").json()

    assert [item["number"] for item in payload["rounds"]] == [1, 2]
    assert "第 2 轮正文" in payload["rounds"][1]["narrative"]
    assert payload["mode"] == "immersive"
    assert payload["world"]["round_count"] == 2


def test_run_reports_a_pending_change_set(client: TestClient, layout: DataLayout):
    world = create_world(client)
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
        event_id=ATTEMPT,
        round_no=1,
        mode="creative",
        step=0,
        files=[{"path": "plot/round-01/narrative.md", "op": "create", "content": "正文"}],
        before_sha256={},
    )
    effects.stage_records(
        world_path(layout, world), line="main", round_no=1, records=(user, change_set)
    )

    payload = client.get(f"/api/worlds/{world['id']}/story").json()

    assert payload["rounds"] == []
    run = client.get(f"/api/worlds/{world['id']}/run").json()
    assert run["pending_change_set"]["change_set_id"] == ATTEMPT
    assert run["pending_change_set"]["interaction_id"] == INTERACTION
    assert run["pending_change_set"]["round"] == 1


def test_story_before_any_round_is_empty(client: TestClient):
    world = create_world(client)

    payload = client.get(f"/api/worlds/{world['id']}/story").json()

    assert payload["rounds"] == []
    assert payload["world"]["round_count"] == 0
    assert payload["mode"] == "immersive"


def test_story_of_unknown_world_is_404(client: TestClient):
    response = client.get("/api/worlds/missing/story")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    assert response.json()["details"]["reason"] == "world"


def test_corrupt_world_is_listed_but_cannot_be_opened(client: TestClient, layout: DataLayout):
    world = create_world(client)
    shutil.rmtree(world_path(layout, world) / ".git")

    listed = client.get("/api/worlds").json()
    entry = next(item for item in listed["worlds"] if item["id"] == world["id"])
    assert entry["corrupt"] is True
    assert entry["corrupt_reason"] == "Not a Git repository"

    response = client.post(f"/api/worlds/{world['id']}/open")
    assert response.status_code == 409
    assert response.json()["code"] == "world_corrupt"


def test_restart_keeps_the_current_world(layout: DataLayout, tmp_path: Path):
    first_client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))
    world = create_world(first_client)
    first_client.post(f"/api/worlds/{world['id']}/open")

    restarted = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))
    workspace = restarted.get("/api/workspace").json()

    assert workspace["world"]["id"] == world["id"]


def test_workspace_pointer_is_cleared_when_the_world_disappears(layout: DataLayout, tmp_path: Path):
    client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))
    world = create_world(client)
    shutil.rmtree(world_path(layout, world))

    response = client.get("/api/workspace")

    assert response.json() == {"world": None}


def test_workspace_pointer_to_a_corrupt_world_is_cleared(layout: DataLayout, tmp_path: Path):
    client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))
    world = create_world(client)
    client.post(f"/api/worlds/{world['id']}/open")
    shutil.rmtree(world_path(layout, world) / ".git")

    assert client.get("/api/workspace").json() == {"world": None}


def test_story_rejects_a_symlinked_narrative(client: TestClient, layout: DataLayout):
    world = create_world(client)
    plot = world_path(layout, world) / "plot" / "round-01"
    plot.mkdir(parents=True)
    outside = layout.root / "outside.md"
    outside.write_text("---\ntype: Narrative\n---\n\n秘密\n", encoding="utf-8")
    link = plot / "narrative.md"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")

    response = client.get(f"/api/worlds/{world['id']}/story")

    assert response.status_code == 409
    assert response.json()["code"] == "world_corrupt"
