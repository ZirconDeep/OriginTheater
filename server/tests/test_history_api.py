"""API tests for the history endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import commit_file, make_app, make_pending, open_world, world_dir

from server.runtime.dirs import DataLayout
from server.world import git


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def seed(client, layout: DataLayout) -> tuple[dict, Path, str, str]:
    world = open_world(client, layout)
    path = world_dir(layout, world)
    first = commit_file(path, "plot/round-01/narrative.md", "一", "round-01: advance")
    second = commit_file(path, "plot/round-01/narrative.md", "二", "round-01: approve")
    return world, path, first, second


def test_history_lists_the_whole_graph(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world, _path, first, second = seed(client, layout)

        response = client.get(f"/api/worlds/{world['id']}/history")

    assert response.status_code == 200
    body = response.json()
    assert body["current_line"] == "main"
    assert body["world"]["tip"] == second
    assert all("category" not in node for node in body["nodes"])
    shas = [node["sha"] for node in body["nodes"]]
    assert shas.index(first) < shas.index(second)
    assert body["nodes"][-1]["tips"] == ["main"]
    assert body["lines"] == [{"name": "main", "tip": second, "current": True}]


def test_rollback_endpoint_moves_the_line(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world, _path, first, second = seed(client, layout)
        world_id = world["id"]

        ok = client.post(f"/api/worlds/{world_id}/history/rollback", json={"node_sha": first})
        same = client.post(f"/api/worlds/{world_id}/history/rollback", json={"node_sha": first})
        missing = client.post(
            f"/api/worlds/{world_id}/history/rollback", json={"node_sha": "0" * 40}
        )

    assert ok.status_code == 200
    assert ok.json()["tip"] == first
    assert ok.json()["world"]["tip"] == first
    assert same.status_code == 422
    assert missing.status_code == 404
    assert second != first


def test_branch_and_switch_endpoints(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world, _path, first, _second = seed(client, layout)
        world_id = world["id"]

        created = client.post(
            f"/api/worlds/{world_id}/history/branch", json={"node_sha": first, "name": "alt"}
        )
        duplicate = client.post(
            f"/api/worlds/{world_id}/history/branch", json={"node_sha": first, "name": "alt"}
        )
        invalid = client.post(
            f"/api/worlds/{world_id}/history/branch", json={"node_sha": first, "name": "bad name"}
        )
        hostile = client.post(
            f"/api/worlds/{world_id}/history/branch", json={"node_sha": first, "name": "a<b"}
        )
        overlong = client.post(
            f"/api/worlds/{world_id}/history/branch",
            json={"node_sha": first, "name": "x" * 65},
        )
        reserved = client.post(
            f"/api/worlds/{world_id}/history/branch",
            json={"node_sha": first, "name": "NUL"},
        )
        switched = client.post(f"/api/worlds/{world_id}/history/switch", json={"line": "main"})
        ghost = client.post(f"/api/worlds/{world_id}/history/switch", json={"line": "ghost"})
        branches = client.get(f"/api/worlds/{world_id}/branches")

    assert created.status_code == 200
    assert created.json()["line"] == "alt"
    assert created.json()["line"] == "alt"
    assert duplicate.status_code == 409
    assert duplicate.json()["details"]["reason"] == "branch_exists"
    assert invalid.status_code == 422
    assert hostile.status_code == 422
    assert overlong.status_code == 422
    assert reserved.status_code == 422
    assert switched.status_code == 200
    assert switched.json()["line"] == "main"
    assert ghost.status_code == 404
    names = {branch["name"]: branch["current"] for branch in branches.json()["lines"]}
    assert names == {"main": True, "alt": False}


def test_cleanup_preview_and_run_endpoints(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world, _path, first, _second = seed(client, layout)
        world_id = world["id"]
        client.post(f"/api/worlds/{world_id}/history/rollback", json={"node_sha": first})

        preview = client.get(f"/api/worlds/{world_id}/history/gc")
        ran = client.post(f"/api/worlds/{world_id}/history/gc")
        after = client.get(f"/api/worlds/{world_id}/history/gc")

    assert preview.status_code == 200
    assert preview.json()["objects"]["count"] > 0
    assert preview.json()["objects"]["types"]
    assert preview.json()["commits"]
    assert ran.status_code == 200
    assert ran.json()["pruned_objects"] > 0
    assert after.json()["objects"]["count"] == 0


def test_cleanup_endpoints_reject_missing_current_line_ref(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world, path, first, second = seed(client, layout)
        world_id = world["id"]
        (path / ".git" / "refs" / "heads" / "main").unlink()

        preview = client.get(f"/api/worlds/{world_id}/history/gc")
        ran = client.post(f"/api/worlds/{world_id}/history/gc")

    assert preview.status_code == 409
    assert preview.json()["code"] == "world_corrupt"
    assert ran.status_code == 409
    assert ran.json()["code"] == "world_corrupt"
    assert git.ref_sha_at(path, "main") is None
    assert git.commit_exists(path, first) is True
    assert git.commit_exists(path, second) is True


def test_startup_settle_skips_missing_ref_without_root_commit(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        _world, path, _first, second = seed(client, layout)
        make_pending(path)
        (path / ".git" / "refs" / "heads" / "main").unlink()

    with TestClient(make_app(layout, tmp_path)):
        pass

    assert git.ref_sha_at(path, "main") is None
    assert git.commit_exists(path, second) is True


def test_history_gates_return_conflict(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world, path, first, _second = seed(client, layout)
        world_id = world["id"]
        make_pending(path)

        response = client.post(f"/api/worlds/{world_id}/history/rollback", json={"node_sha": first})

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "pending"


def test_history_unknown_world_is_not_found(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        response = client.get("/api/worlds/ghost/history")

    assert response.status_code == 404


def test_history_nodes_only_expose_commit_and_graph_fields(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world = open_world(client, layout)
        path = world_dir(layout, world)
        round_one = commit_file(path, "plot/round-01/narrative.md", "一", "round-01: advance")
        round_two = commit_file(path, "plot/round-02/narrative.md", "三", "round-02: advance")

        nodes = client.get(f"/api/worlds/{world['id']}/history").json()["nodes"]

    by_sha = {node["sha"]: node for node in nodes}
    assert by_sha[round_one]["subject"] == "round-01: advance"
    assert by_sha[round_two]["subject"] == "round-02: advance"
    for node in nodes:
        assert "category" not in node
        assert "round" not in node
        assert "action" not in node
        assert {"sha", "short", "subject", "at", "parents", "tips", "branch_point"} <= set(node)
