"""API tests for the world tree and the player pointer."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import (
    LORE,
    commit_total,
    concept_response,
    delete_response,
    designate_player,
    last_commit_message,
    make_app,
    narrative_response,
    once,
    open_world,
    switch,
    wait_until_idle,
    world_dir,
    write_credentials,
)

from server.runtime.dirs import DataLayout
from server.world import files, git
from server.world.paths import NARRATIVE_FILE


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def test_player_designation_switches_and_clears(layout: DataLayout, tmp_path: Path):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_world(client, layout)
        path = world_dir(layout, world)
        designate_player(layout, world["id"], path, path="characters/hero.md")
        (path / "lore").mkdir(exist_ok=True)
        (path / "lore" / "setting.md").write_text(LORE, encoding="utf-8")
        git.commit_paths(path, "add lore", paths=["lore/setting.md"])
        endpoint = f"/api/worlds/{world['id']}/player"

        chose = client.post(endpoint, json={"player_entity": "characters/hero.md"})
        legacy = client.post(endpoint, json={"path": "characters/hero.md"})
        tree = client.get(f"/api/worlds/{world['id']}/tree").json()
        non_character = client.post(endpoint, json={"player_entity": "lore/setting.md"})
        missing = client.post(endpoint, json={"player_entity": "characters/missing.md"})
        cleared = client.post(endpoint, json={"player_entity": None})
        tree_after = client.get(f"/api/worlds/{world['id']}/tree").json()

    assert chose.status_code == 200
    assert chose.json()["player_entity"] == "characters/hero.md"
    assert legacy.status_code == 422
    assert tree["player_entity"] == "characters/hero.md"
    assert any(item["path"] == "characters/hero.md" for item in tree["concepts"])
    assert non_character.status_code == 422
    assert missing.status_code == 404
    assert cleared.status_code == 200
    assert tree_after["player_entity"] is None


def test_tree_marks_invalid_frontmatter_and_is_read_only(layout: DataLayout, tmp_path: Path):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_world(client, layout)
        path = world_dir(layout, world)
        (path / "characters").mkdir(exist_ok=True)
        (path / "characters" / "broken.md").write_text(
            "---\ntype: Character\ntitle: 有\n---\n\n缺说明\n", encoding="utf-8"
        )
        git.commit_paths(path, "broken concept", paths=["characters/broken.md"])
        before = commit_total(path)

        first = client.get(f"/api/worlds/{world['id']}/tree")
        second = client.get(f"/api/worlds/{world['id']}/tree")

    assert first.status_code == 200
    assert first.json() == second.json()
    concepts = first.json()["concepts"]
    broken = [item for item in concepts if item["path"] == "characters/broken.md"]
    assert broken and broken[0]["invalid"] is True
    assert first.json()["index"]
    assert commit_total(path) == before


def test_tree_scans_concept_rows_once(layout: DataLayout, tmp_path: Path, monkeypatch):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_world(client, layout, player=True)
        calls = 0
        original = files.concepts._scan_rows

        def counting(path: Path):
            nonlocal calls
            calls += 1
            return original(path)

        monkeypatch.setattr(files.concepts, "_scan_rows", counting)
        response = client.get(f"/api/worlds/{world['id']}/tree")

    assert response.status_code == 200
    assert calls == 1


def test_approve_reports_stale_paths(layout: DataLayout, tmp_path: Path):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_world(client, layout, player=True)
        switch(client, world["id"], "creative")
        client.post(
            f"/api/worlds/{world['id']}/director/messages",
            json={"text": "推进"},
        )
        pending = wait_until_idle(client, world["id"])["pending_change_set"]
        path = world_dir(layout, world)
        (path / "plot" / "round-01").mkdir(parents=True, exist_ok=True)
        (path / "plot" / "round-01" / NARRATIVE_FILE).write_text(
            "外部抢先写的正文", encoding="utf-8"
        )

        response = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )

    assert response.status_code == 409
    details = response.json()["details"]
    assert details["reason"] == "stale"
    assert details["paths"] == [f"plot/round-01/{NARRATIVE_FILE}"]


def test_approve_reports_a_dirty_workspace(layout: DataLayout, tmp_path: Path):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_world(client, layout, player=True)
        switch(client, world["id"], "creative")
        client.post(
            f"/api/worlds/{world['id']}/director/messages",
            json={"text": "推进"},
        )
        pending = wait_until_idle(client, world["id"])["pending_change_set"]
        path = world_dir(layout, world)
        (path / "manual.txt").write_text("手改", encoding="utf-8")

        response = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "workspace_dirty"


def test_chat_world_plan_is_approved_with_a_world_commit(layout: DataLayout, tmp_path: Path):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, once(concept_response("lore/x.md")))) as client:
        world = open_world(client, layout)
        switch(client, world["id"], "creative")
        assert (
            client.post(
                f"/api/worlds/{world['id']}/director/messages",
                json={"text": "记一下设定"},
            ).status_code
            == 202
        )
        pending = wait_until_idle(client, world["id"])["pending_change_set"]
        assert pending["change_kind"] == "world"

        approved = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )
        wait_until_idle(client, world["id"])
        path = world_dir(layout, world)

    assert approved.status_code == 202, approved.text
    assert (path / "lore" / "x.md").is_file()
    assert last_commit_message(path).startswith("round-01 #1")


def test_player_designation_is_blocked_by_a_pending_plan(layout: DataLayout, tmp_path: Path):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, once(concept_response("lore/x.md")))) as client:
        world = open_world(client, layout)
        switch(client, world["id"], "creative")
        assert (
            client.post(
                f"/api/worlds/{world['id']}/director/messages",
                json={"text": "记一下设定"},
            ).status_code
            == 202
        )
        wait_until_idle(client, world["id"])

        response = client.post(
            f"/api/worlds/{world['id']}/player", json={"player_entity": "characters/hero.md"}
        )

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "pending"


def test_a_chat_world_delete_removes_a_concept(layout: DataLayout, tmp_path: Path):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, once(delete_response("lore/old.md")))) as client:
        world = open_world(client, layout)
        switch(client, world["id"], "creative")
        path = world_dir(layout, world)
        (path / "lore").mkdir(exist_ok=True)
        (path / "lore" / "old.md").write_text(LORE, encoding="utf-8", newline="\n")
        git.commit_paths(path, "add lore", paths=["lore/old.md"])

        assert (
            client.post(
                f"/api/worlds/{world['id']}/director/messages",
                json={"text": "删掉旧设定"},
            ).status_code
            == 202
        )
        pending = wait_until_idle(client, world["id"])["pending_change_set"]
        assert pending["files"] == [
            {"path": "lore/old.md", "op": "delete", "before": LORE, "after": ""}
        ]
        assert (path / "lore" / "old.md").exists()

        approved = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )
        wait_until_idle(client, world["id"])

    assert approved.status_code == 202, approved.text
    assert not (path / "lore" / "old.md").exists()
    assert last_commit_message(path).startswith("round-01 #1")


def test_tree_includes_subdirectory_index_and_director_can_delete_it(
    layout: DataLayout, tmp_path: Path
):
    write_credentials(layout)
    with TestClient(
        make_app(layout, tmp_path, once(delete_response("characters/index.md")))
    ) as client:
        world = open_world(client, layout)
        switch(client, world["id"], "creative")
        path = world_dir(layout, world)
        (path / "characters").mkdir(exist_ok=True)
        (path / "characters" / "index.md").write_text(
            "# 角色导航\n", encoding="utf-8", newline="\n"
        )
        git.commit_paths(path, "add subdir index", paths=["characters/index.md"])

        tree = client.get(f"/api/worlds/{world['id']}/tree").json()
        entries = {item["path"]: item for item in tree["concepts"]}
        assert "characters/index.md" in entries
        assert entries["characters/index.md"]["type"] == "Index"
        assert entries["characters/index.md"]["invalid"] is False

        assert (
            client.post(
                f"/api/worlds/{world['id']}/director/messages",
                json={"text": "删掉角色目录导航"},
            ).status_code
            == 202
        )
        pending = wait_until_idle(client, world["id"])["pending_change_set"]
        assert pending["files"] == [
            {
                "path": "characters/index.md",
                "op": "delete",
                "before": "# 角色导航\n",
                "after": "",
            }
        ]
        approved = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )
        wait_until_idle(client, world["id"])

    assert approved.status_code == 202, approved.text
    assert not (path / "characters" / "index.md").exists()


def test_yaml_character_can_be_player_and_binary_file_omits_content(
    layout: DataLayout, tmp_path: Path
):
    write_credentials(layout)
    with TestClient(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_world(client, layout)
        path = world_dir(layout, world)
        (path / "characters").mkdir(exist_ok=True)
        (path / "characters" / "role_a.yaml").write_text(
            "type: Character\ntitle: 角色甲\ndescription: 角色说明\n",
            encoding="utf-8",
        )
        (path / "assets").mkdir(exist_ok=True)
        (path / "assets" / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        git.commit_paths(
            path,
            "add yaml character and binary",
            paths=["characters/role_a.yaml", "assets/cover.png"],
        )

        tree = client.get(f"/api/worlds/{world['id']}/tree")
        chose = client.post(
            f"/api/worlds/{world['id']}/player",
            json={"player_entity": "characters/role_a.yaml"},
        )

    assert tree.status_code == 200, tree.text
    by_path = {item["path"]: item for item in tree.json()["concepts"]}
    assert by_path["characters/role_a.yaml"]["type"] == "Character"
    assert by_path["characters/role_a.yaml"]["title"] == "角色甲"
    assert by_path["characters/role_a.yaml"]["invalid"] is False
    assert by_path["assets/cover.png"]["raw"] is None
    assert by_path["assets/cover.png"]["invalid"] is False
    assert chose.status_code == 200, chose.text
    assert chose.json()["player_entity"] == "characters/role_a.yaml"
