"""Contract tests for the prompt preset endpoints (test-definition A/G)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.llm.preset import default_preset
from server.runtime.dirs import DataLayout
from server.tests.support import make_app


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


@pytest.fixture
def client(layout: DataLayout, tmp_path: Path) -> TestClient:
    with TestClient(make_app(layout, tmp_path)) as test_client:
        yield test_client


def preset_payload(**overrides) -> dict:
    payload = default_preset().model_dump(mode="json")
    payload.update(overrides)
    return payload


def test_get_returns_the_default_without_seeding(client, layout):
    response = client.get("/api/prompts")
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    names = [node["name"] for node in body["preset"]["system"]]
    assert names == ["导演人格", "写作要求", "对话规则", "概念规则"]
    # A01: the missing file is NOT seeded by the GET view.
    assert not layout.preset_file.exists()


def test_preview_of_missing_preset_is_valid_without_seeding(client, layout):
    response = client.post("/api/prompts/preview", json={"world_id": None})

    assert response.status_code == 200
    body = response.json()
    assert "preset_valid" not in body
    diagnostics = {item["variable"]: item["reason"] for item in body["diagnostics"]}
    assert diagnostics == {"{{round.narrative_path}}": "no_data"}
    assert len(body["diagnostics"]) == 1
    assert not layout.preset_file.exists()


def test_preview_rejects_a_damaged_preset(client, layout):
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    layout.preset_file.write_text("{ broken", encoding="utf-8")
    damaged_bytes = layout.preset_file.read_bytes()

    response = client.post("/api/prompts/preview", json={"world_id": None})

    assert response.status_code == 422
    assert "JSON" in response.json()["message"]
    assert layout.preset_file.read_bytes() == damaged_bytes


def test_preview_single_node_of_fresh_default_matches_preset_view(client, layout):
    view = client.get("/api/prompts").json()["preset"]
    node = next(item for item in view["system"] if item["name"] == "概念规则")

    response = client.post(
        "/api/prompts/preview", json={"world_id": None, "include_node": node["id"]}
    )

    assert response.status_code == 200
    body = response.json()
    assert "preset_valid" not in body
    assert [item["node_id"] for item in body["node_stats"]] == [node["id"]]
    assert not layout.preset_file.exists()
    assert client.get("/api/prompts").json()["preset"]["preset_id"] == view["preset_id"]


def test_put_saves_and_reads_back(client, layout):
    payload = preset_payload(total_budget=None)
    response = client.put("/api/prompts", json=payload)
    assert response.status_code == 200
    assert response.json()["valid"] is True
    stored = json.loads(layout.preset_file.read_text(encoding="utf-8"))
    assert stored["total_budget"] is None
    again = client.get("/api/prompts")
    assert again.json()["preset"]["total_budget"] is None


def test_put_keeps_the_stored_preset_id(client, layout):
    first = client.put("/api/prompts", json=preset_payload()).json()
    stored_id = first["preset"]["preset_id"]
    edited = preset_payload(preset_id="intruder")
    second = client.put("/api/prompts", json=edited).json()
    assert second["preset"]["preset_id"] == stored_id


def test_put_omitted_preset_id_keeps_the_stored_one(client, layout):
    first = client.put("/api/prompts", json=preset_payload()).json()
    stored_id = first["preset"]["preset_id"]
    payload = preset_payload()
    payload.pop("preset_id")
    second = client.put("/api/prompts", json=payload).json()
    assert second["preset"]["preset_id"] == stored_id


def test_put_rejects_duplicates_and_bad_enums(client, layout):
    payload = preset_payload()
    payload["system"][0]["id"] = payload["system"][1]["id"]
    response = client.put("/api/prompts", json=payload)
    assert response.status_code == 422
    assert not layout.preset_file.exists()

    payload = preset_payload()
    payload["user"][0]["entries"] = "foo"
    assert client.put("/api/prompts", json=payload).status_code == 422


def test_damaged_file_reports_invalid_and_recovers(client, layout):
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    layout.preset_file.write_text("{ broken", encoding="utf-8")
    body = client.get("/api/prompts").json()
    assert body["valid"] is False
    assert body["error"]
    # The damaged view still carries the default content to repair with.
    assert body["preset"] is not None
    assert [n["name"] for n in body["preset"]["system"]][0] == "导演人格"

    response = client.put("/api/prompts", json=body["preset"])
    assert response.status_code == 200
    assert client.get("/api/prompts").json()["valid"] is True


def test_preview_expands_without_side_effects(client, layout, tmp_path):
    from server.world.skeleton import create_world

    identity = create_world(layout, "预览世界")
    info = layout.worlds / f"预览世界-{identity.id[:8]}"
    (info / "lore").mkdir(exist_ok=True)
    (info / "lore" / "magic.md").write_text(
        "---\ntype: Lore\ntitle: 魔法\ndescription: 体系\n---\n\n法则", encoding="utf-8"
    )

    state_before = sorted(p.name for p in layout.state.glob("*.json"))
    response = client.post(
        "/api/prompts/preview",
        json={"world_id": identity.id, "entry": "advance"},
    )
    assert response.status_code == 200
    body = response.json()
    roles = [message["role"] for message in body["messages"]]
    assert roles == ["system", "user"]
    # The system message ends with the engine-owned tool rules.
    assert body["messages"][0]["content"].endswith("不要用文字模拟工具调用。")
    assert "预览世界" in body["messages"][1]["content"]
    assert "魔法" in body["messages"][1]["content"]  # concepts data source
    assert body["preset_hash"]
    assert body["node_stats"]

    # G05: preview writes nothing anywhere.
    assert not any(info.rglob("*.tmp"))
    state_files = sorted(p.name for p in layout.state.glob("*.json"))
    assert state_files == state_before


def test_preview_without_world_lists_world_variables_unresolved(client):
    payload = {"world_id": None, "entry": "chat"}
    body = client.post("/api/prompts/preview", json=payload).json()
    assert body["messages"]
    # G04: without a world the world-dependent variables resolve as
    # unresolved — the narrative path lacks its data, and any path variable
    # has no world to read from.
    reasons = {d["reason"] for d in body["diagnostics"]}
    assert "no_data" in reasons
    assert reasons <= {"path_not_found", "no_data"}


def test_preview_chat_entry_reads_the_conversation_rounds(client, layout, tmp_path):
    from server.world.skeleton import create_world

    identity = create_world(layout, "对话世界")

    advance_body = client.post(
        "/api/prompts/preview", json={"world_id": identity.id, "entry": "advance"}
    ).json()
    chat_body = client.post(
        "/api/prompts/preview", json={"world_id": identity.id, "entry": "chat"}
    ).json()

    # G02: the chat-only nodes appear only in the chat expansion, and each
    # entry closes its user message with its own line.
    assert "当前是创作模式" in chat_body["messages"][1]["content"]
    assert "当前是创作模式" not in advance_body["messages"][1]["content"]
    assert "请回复作者" in chat_body["messages"][1]["content"]
    assert "请决定下一步" in advance_body["messages"][1]["content"]


def test_preview_player_over_budget_maps_to_422(client, layout, tmp_path):
    from server.llm.preset import default_preset
    from server.world.skeleton import create_world

    identity = create_world(layout, "超限世界")
    info = layout.worlds / f"超限世界-{identity.id[:8]}"
    (info / "characters").mkdir(exist_ok=True)
    (info / "characters" / "hero.md").write_text(
        "---\ntype: Character\ntitle: 主角\ndescription: 玩家\nentity: hero\n---\n\n" + "长" * 500,
        encoding="utf-8",
    )
    from server.runtime import players as runtime_players

    runtime_players.set_player(layout, identity.id, "hero")

    preset = default_preset().model_copy(update={"total_budget": 100})
    client.put("/api/prompts", json=json.loads(preset.model_dump_json()))
    response = client.post(
        "/api/prompts/preview", json={"world_id": identity.id, "entry": "advance"}
    )
    assert response.status_code == 422
    assert "player" in response.json()["message"] or "玩家" in response.json()["message"]


def test_preview_single_node_subtree(client, layout, tmp_path):
    from server.world.skeleton import create_world

    identity = create_world(layout, "子树世界")
    default = client.get("/api/prompts").json()["preset"]
    stored = client.put("/api/prompts", json=default).json()["preset"]
    concept_node = next(n for n in stored["system"] if n["name"] == "概念规则")

    body = client.post(
        "/api/prompts/preview",
        json={"world_id": identity.id, "entry": "advance", "include_node": concept_node["id"]},
    ).json()
    # The system message renders the concept rules node plus the tool tail;
    # the other default nodes are absent.
    assert "概念文件用 Markdown" in body["messages"][0]["content"]
    assert "你是这个世界的叙事导演" not in body["messages"][0]["content"]
    # The per-node stat carries the rendered text for inline previews.
    stats = {s["name"]: s for s in body["node_stats"]}
    assert stats["概念规则"]["text"].startswith("- 概念文件用 Markdown")

    missing = client.post(
        "/api/prompts/preview", json={"world_id": identity.id, "include_node": "nope"}
    )
    assert missing.status_code == 422


def test_preview_unknown_world_is_404(client):
    response = client.post("/api/prompts/preview", json={"world_id": "missing", "entry": "advance"})
    assert response.status_code == 404


def test_preview_reports_bad_references_with_reasons(client, layout, tmp_path):
    from server.llm.preset import PresetNode, default_preset

    preset = default_preset().model_copy(deep=True)
    preset.user.append(PresetNode(name="坏引用", text="{{path:lore/ghost.md}} {{summary.x}}"))
    client.put("/api/prompts", json=json.loads(preset.model_dump_json()))

    from server.world.skeleton import create_world

    identity = create_world(layout, "诊断世界")
    body = client.post(
        "/api/prompts/preview", json={"world_id": identity.id, "entry": "advance"}
    ).json()
    reasons = {d["variable"]: d["reason"] for d in body["diagnostics"]}
    assert reasons.get("{{path:lore/ghost.md}}") == "path_not_found"
    assert reasons.get("{{summary.x}}") == "not_implemented"
    # Silent deletion: neither reference appears in the messages.
    for message in body["messages"]:
        assert "ghost" not in message["content"]
        assert "summary" not in message["content"]


def test_preview_rejects_invalid_entry_and_include_group(client):
    bad_entry = client.post("/api/prompts/preview", json={"entry": "bogus"})
    assert bad_entry.status_code == 422

    bad_group = client.post("/api/prompts/preview", json={"include_group": "bogus"})
    assert bad_group.status_code == 422
