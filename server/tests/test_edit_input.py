"""API tests for the reset-based edit-and-resend endpoint."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import (
    PLAYER_CONCEPT,
    commit_file,
    concept_response,
    first_turn,
    make_app,
    make_pending,
    open_world,
    wait_until_idle,
    world_dir,
    write_credentials,
)

from server.runtime.dirs import DataLayout


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    write_credentials(layout)
    return layout


def generate(client, world_id: str, text: str) -> None:
    response = client.post(
        f"/api/worlds/{world_id}/generations",
        json={"trigger": {"type": "player_action", "text": text}},
    )
    assert response.status_code == 202, response.text
    wait_until_idle(client, world_id)


def story_inputs(client, world_id: str) -> list[dict]:
    story = client.get(f"/api/worlds/{world_id}/story").json()
    return [
        item
        for round_payload in story["rounds"]
        for item in round_payload["flow"]
        if item["part"] == "input"
    ]


def flow_outline(flow: list[dict]) -> list[dict]:
    keys = ("part", "channel", "kind", "text", "status")
    return [{key: item[key] for key in keys if key in item} for item in flow]


def test_edit_input_resets_before_the_input_and_resends(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world = open_world(client, layout, player=True)
        world_id = world["id"]
        generate(client, world_id, "第一次")
        generate(client, world_id, "第二次")

        inputs = story_inputs(client, world_id)
        assert [item["text"] for item in inputs] == ["第一次", "第二次"]
        target = inputs[0]["node"]
        old_tip = client.get(f"/api/worlds/{world_id}/story").json()["world"]["tip"]

        response = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": target, "text": "改写后的第一次"},
        )

        assert response.status_code == 202, response.text
        body = response.json()
        assert body["line"] == "main"
        assert body["tip"] != old_tip
        assert body["world"]["tip"] == body["tip"]
        assert body["round"] == 1

        wait_until_idle(client, world_id)
        story = client.get(f"/api/worlds/{world_id}/story").json()

    assert [item["number"] for item in story["rounds"]] == [1]
    flow = story["rounds"][0]["flow"]
    assert flow_outline(flow) == [
        {
            "part": "input",
            "channel": "story",
            "kind": "player_action",
            "text": "改写后的第一次",
            "status": "replied",
        },
        {"part": "narrative"},
    ]


def test_edit_input_accepts_an_empty_story_turn_as_continue(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world = open_world(client, layout, player=True)
        world_id = world["id"]
        generate(client, world_id, "第一次")
        target = story_inputs(client, world_id)[0]["node"]

        response = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": target},
        )
        assert response.status_code == 202, response.text
        wait_until_idle(client, world_id)
        inputs = story_inputs(client, world_id)

    assert inputs[0]["kind"] == "continue"
    assert inputs[0]["text"] is None


def test_edit_input_rejects_non_input_missing_and_off_line_nodes(
    layout: DataLayout, tmp_path: Path
):
    with TestClient(make_app(layout, tmp_path)) as client:
        world = open_world(client, layout, player=True)
        world_id = world["id"]
        generate(client, world_id, "一次")
        target = story_inputs(client, world_id)[0]["node"]

        missing = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": "0" * 40, "text": None},
        )

        history = client.get(f"/api/worlds/{world_id}/history").json()
        root = history["nodes"][0]["sha"]
        root_response = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": root, "text": None},
        )
        player_node = next(
            node["sha"] for node in history["nodes"] if node["subject"] == "add player character"
        )
        non_input = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": player_node, "text": None},
        )

        branched = client.post(
            f"/api/worlds/{world_id}/history/branch",
            json={"node_sha": root, "name": "alt"},
        )
        assert branched.status_code == 200, branched.text
        switched = client.post(f"/api/worlds/{world_id}/history/switch", json={"line": "alt"})
        assert switched.status_code == 200, switched.text
        off_line = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": target, "text": None},
        )

    assert missing.status_code == 404
    assert root_response.status_code == 422
    assert non_input.status_code == 422
    assert off_line.status_code == 422

    assert player_node != root


def test_edit_input_works_when_the_player_is_not_at_the_reset_point(
    layout: DataLayout, tmp_path: Path
):
    with TestClient(make_app(layout, tmp_path)) as client:
        world = open_world(client, layout, player=True)
        world_id = world["id"]
        path = world_dir(layout, world)
        generate(client, world_id, "一次")
        target = story_inputs(client, world_id)[0]["node"]

        commit_file(path, "characters/other.md", PLAYER_CONCEPT, "world: add other player")
        chosen = client.post(
            f"/api/worlds/{world_id}/player", json={"player_entity": "characters/other.md"}
        )
        assert chosen.status_code == 200, chosen.text
        before = client.get(f"/api/worlds/{world_id}/story").json()

        response = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": target},
        )
        wait_until_idle(client, world_id)
        after = client.get(f"/api/worlds/{world_id}/story").json()

    # The pointer names a file outside the reset tree, which reads as unset;
    # the edit still runs because a player is no longer required.
    assert response.status_code == 202, response.text
    assert after["world"]["tip"] != before["world"]["tip"]


def test_edit_input_is_gated_by_a_pending_plan(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world = open_world(client, layout, player=True)
        path = world_dir(layout, world)
        generate(client, world["id"], "一次")
        target = story_inputs(client, world["id"])[0]["node"]
        make_pending(path)

        response = client.post(
            f"/api/worlds/{world['id']}/history/edit-input",
            json={"node_sha": target},
        )

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "pending"


def test_edit_chat_input_rewinds_and_resends_in_creative_mode(layout: DataLayout, tmp_path: Path):
    def responder(_messages):
        return "导演回复"

    with TestClient(make_app(layout, tmp_path, responder=responder)) as client:
        world = open_world(client, layout, player=True)
        world_id = world["id"]
        changed = client.post(f"/api/worlds/{world_id}/mode", json={"mode": "creative"})
        assert changed.status_code == 200, changed.text

        started = client.post(f"/api/worlds/{world_id}/director/messages", json={"text": "原问题"})
        assert started.status_code == 202, started.text
        wait_until_idle(client, world_id)
        messages = client.get(f"/api/worlds/{world_id}/director/messages").json()["events"]
        assert [item["text"] for item in messages if item["event"] == "user"] == ["原问题"]
        target = messages[0]["node"]

        blank = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": target, "text": ""},
        )
        assert blank.status_code == 422

        empty = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": target, "text": "  "},
        )
        assert empty.status_code == 422

        switched = client.post(f"/api/worlds/{world_id}/mode", json={"mode": "immersive"})
        assert switched.status_code == 200, switched.text
        blocked = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": target, "text": "新问题"},
        )
        assert blocked.status_code == 409
        assert blocked.json()["details"]["reason"] == "mode_blocked"
        assert (
            client.post(f"/api/worlds/{world_id}/mode", json={"mode": "creative"}).status_code
            == 200
        )

        edited = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": target, "text": "新问题"},
        )
        assert edited.status_code == 202, edited.text
        wait_until_idle(client, world_id)
        after = client.get(f"/api/worlds/{world_id}/director/messages").json()["events"]

    assert [item["event"] for item in after] == ["user", "assistant"]
    assert after[0]["text"] == "新问题"
    assert after[0]["channel"] == "director"
    assert after[0]["kind"] == "message"
    assert after[1]["text"] == "导演回复"


def test_edit_a_director_world_change_set_replays_the_director_exchange(
    layout: DataLayout, tmp_path: Path
):
    with TestClient(
        make_app(layout, tmp_path, responder=first_turn(concept_response("lore/mist.md")))
    ) as client:
        world = open_world(client, layout)
        world_id = world["id"]
        changed = client.post(f"/api/worlds/{world_id}/mode", json={"mode": "creative"})
        assert changed.status_code == 200, changed.text

        started = client.post(
            f"/api/worlds/{world_id}/director/messages",
            json={"text": "先做一个世界设定"},
        )
        assert started.status_code == 202, started.text
        pending = wait_until_idle(client, world_id)["pending_change_set"]
        assert pending["change_kind"] == "world"
        messages = client.get(f"/api/worlds/{world_id}/director/messages").json()["events"]
        assert [item["event"] for item in messages] == [
            "user",
            "tool_call",
            "tool_result",
            "change_set",
        ]
        assert messages[0]["channel"] == "director"
        assert messages[0]["kind"] == "message"
        assert messages[0]["text"] == "先做一个世界设定"
        approved = client.post(
            f"/api/worlds/{world_id}/change-sets/{pending['change_set_id']}/approve"
        )
        assert approved.status_code == 202, approved.text
        wait_until_idle(client, world_id)

        messages = client.get(f"/api/worlds/{world_id}/director/messages").json()["events"]
        request = next(item for item in messages if item["event"] == "user")
        edited = client.post(
            f"/api/worlds/{world_id}/history/edit-input",
            json={"node_sha": request["node"], "text": "改成另一个世界设定"},
        )
        assert edited.status_code == 202, edited.text
        wait_until_idle(client, world_id)
        after = client.get(f"/api/worlds/{world_id}/director/messages").json()["events"]

    assert [item["event"] for item in after] == [
        "user",
        "tool_call",
        "tool_result",
        "change_set",
    ]
    assert after[0]["channel"] == "director"
    assert after[0]["kind"] == "message"
    assert after[0]["text"] == "改成另一个世界设定"


def test_edit_input_refuses_a_node_without_an_interaction_link(layout: DataLayout, tmp_path: Path):
    with TestClient(make_app(layout, tmp_path)) as client:
        world = open_world(client, layout)
        path = world_dir(layout, world)
        node = commit_file(path, "notes.md", "手工", "手工提交")
        tip = client.get(f"/api/worlds/{world['id']}/story").json()["world"]["tip"]

        response = client.post(
            f"/api/worlds/{world['id']}/history/edit-input",
            json={"node_sha": node, "text": "改写"},
        )

        assert response.status_code == 422
        assert client.get(f"/api/worlds/{world['id']}/story").json()["world"]["tip"] == tip
