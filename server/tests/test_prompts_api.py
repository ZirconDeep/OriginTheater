"""Contract tests for the prompt preset endpoints (schema v2 / context tree)."""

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


def _world(layout: DataLayout, name: str = "预览世界") -> tuple[str, Path]:
    from server.world.skeleton import create_world

    identity = create_world(layout, name)
    return identity.id, layout.worlds / f"{name}-{identity.id[:8]}"


def _interaction_records(
    number: int,
    *,
    interaction_id: str = "preview-old",
    index: int = 0,
    text: str = "旧问题",
    reply: str = "旧回答",
    mode: str = "creative",
) -> tuple[dict, ...]:
    from server.world import events as ev

    user_id = f"user-{interaction_id}"
    return (
        ev.user_event(
            interaction_no=index + 1,
            interaction_id=interaction_id,
            event_id=user_id,
            round_no=number,
            mode=mode,
            channel=ev.CHANNEL_DIRECTOR,
            kind=ev.KIND_MESSAGE,
            text=text,
            player="hero",
            player_action="旧行动",
        ),
        ev.model_reply_event(
            interaction_id=interaction_id,
            in_reply_to=user_id,
            round_no=number,
            mode=mode,
            step=0,
            raw=reply,
            text=reply,
            generator={},
            prompt={},
            event_id=f"model-{interaction_id}",
        ),
        ev.assistant_event(
            interaction_id=interaction_id,
            in_reply_to=user_id,
            round_no=number,
            mode=mode,
            text=reply,
            raw=reply,
            event_id=f"assistant-{interaction_id}",
            seq=1,
        ),
    )


def _complete_interaction(
    path: Path, number: int, text: str = "旧问题", reply: str = "旧回答"
) -> None:
    from server.world import effects, rounds

    effects.stage_records(
        path,
        line="main",
        round_no=number,
        records=_interaction_records(number, text=text, reply=reply),
    )
    rounds.round_numbers(path)


def test_get_returns_the_default_without_seeding(client, layout):
    response = client.get("/api/prompts")
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    preset = body["preset"]
    assert preset["schema_version"] == 2
    names = [node["name"] for node in preset["system"]]
    assert names == ["导演人格", "导演规则", "模式规则", "概念规则", "工具规则"]
    assert preset["system"][-1]["kind"] == "tool_rules"
    assert body["tool_rules_text"]
    assert [node["name"] for node in preset["context"]] == ["最近正文"]
    assert preset["total_budget"] is None
    assert preset["history"]["name"] == "本轮历史"
    assert preset["history"]["enabled"] is True
    assert preset["history"]["budget"] is None
    assert "user" not in preset
    assert all("entries" not in node for node in preset["system"])
    # A01: the missing file is NOT seeded by the GET view.
    assert not layout.preset_file.exists()


def test_preview_of_missing_preset_is_valid_without_seeding(client, layout):
    response = client.post("/api/prompts/preview", json={"world_id": None})

    assert response.status_code == 200
    body = response.json()
    assert "preset_valid" not in body
    diagnostics = {item["variable"]: item["reason"] for item in body["diagnostics"]}
    assert diagnostics == {"{{round.narrative_path}}": "no_data"}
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
    assert stored["schema_version"] == 2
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


def test_put_rejects_duplicates_and_removed_entry_field(client, layout):
    payload = preset_payload()
    payload["system"][0]["id"] = payload["system"][1]["id"]
    response = client.put("/api/prompts", json=payload)
    assert response.status_code == 422
    assert not layout.preset_file.exists()

    payload = preset_payload()
    payload["context"][0]["entries"] = "both"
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


def test_v1_file_reports_unsupported_version(client, layout):
    payload = {
        "schema_version": 1,
        "preset_id": "old-id",
        "total_budget": 16000,
        "system": [],
        "user": [],
    }
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    layout.preset_file.write_text(json.dumps(payload), encoding="utf-8")

    body = client.get("/api/prompts").json()
    assert body["valid"] is False
    assert "版本" in body["error"]
    assert client.post("/api/prompts/preview", json={"world_id": None}).status_code == 422


def test_preview_expands_without_side_effects(client, layout, tmp_path):
    identity, info = _world(layout)
    (info / "lore").mkdir(exist_ok=True)
    (info / "lore" / "magic.md").write_text(
        "---\ntype: Lore\ntitle: 魔法\ndescription: 体系\n---\n\n法则", encoding="utf-8"
    )

    state_before = sorted(p.name for p in layout.state.glob("*.json"))
    response = client.post("/api/prompts/preview", json={"world_id": identity})
    assert response.status_code == 200
    body = response.json()
    roles = [message["role"] for message in body["messages"]]
    # system + context snapshot + current input tail placeholder.
    assert roles == ["system", "user", "user"]
    assert body["messages"][0]["content"].endswith("不要用文字模拟工具调用。")
    # The default context only carries the latest narrative; concepts are no
    # longer auto-injected (the model reads them on demand).
    assert "魔法" not in body["messages"][1]["content"]
    assert "最近正文" in body["messages"][1]["content"]
    # The current input tail placeholder is the last message (default mode is immersive).
    tail = body["messages"][-1]["content"]
    assert "当前模式：沉浸模式" in tail
    assert "玩家行动：（预览）玩家行动示例" in tail
    assert "（预览）作者消息示例" not in tail
    assert body["preset_hash"]
    assert body["node_stats"]
    assert body["history_included"] == 0
    assert body["history_available"] is True

    # G05: preview writes nothing anywhere.
    assert not any(info.rglob("*.tmp"))
    state_files = sorted(p.name for p in layout.state.glob("*.json"))
    assert state_files == state_before


def test_preview_without_world_lists_world_variables_unresolved(client):
    body = client.post("/api/prompts/preview", json={"world_id": None}).json()
    assert body["messages"]
    assert body["history_available"] is False
    assert [m["role"] for m in body["messages"]] == ["system", "user", "user"]
    reasons = {d["reason"] for d in body["diagnostics"]}
    assert "no_data" in reasons
    assert reasons <= {"path_not_found", "no_data"}


def test_preview_uses_current_mode_player_and_player_action(client, layout):
    identity, info = _world(layout)
    from server.runtime import players as runtime_players

    runtime_players.set_player(layout, identity, "hero")
    client.post(f"/api/worlds/{identity}/mode", json={"mode": "creative"})
    client.put(f"/api/worlds/{identity}/player-action", json={"text": "今晚去码头"})

    body = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    tail = body["messages"][-1]["content"]
    assert "当前模式：创作模式" in tail
    assert "当前玩家角色：hero" in tail
    assert "玩家行动：今晚去码头" in tail
    assert "（预览）作者消息示例" in tail
    # The player action is not part of the frozen context snapshot.
    assert "今晚去码头" not in body["messages"][1]["content"]


def test_preview_immersive_mode_with_draft_dedupes_player_action(client, layout):
    identity, _info = _world(layout)
    client.post(f"/api/worlds/{identity}/mode", json={"mode": "immersive"})
    client.put(f"/api/worlds/{identity}/player-action", json={"text": "推开木门"})

    body = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    tail = body["messages"][-1]["content"]
    assert "当前模式：沉浸模式" in tail
    assert tail.count("推开木门") == 1
    assert "（预览）作者消息示例" not in tail
    assert "（预览）玩家行动示例" not in tail


def test_preview_renders_completed_same_round_history(client, layout):
    identity, info = _world(layout)
    _complete_interaction(info, 1)

    body = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    contents = [message["content"] for message in body["messages"]]
    roles = [message["role"] for message in body["messages"]]
    assert roles == ["system", "user", "user", "assistant", "user"]
    # History T is rebuilt from the user event's stored dynamic values.
    assert "旧行动" in contents[2] and "旧问题" in contents[2]
    assert "当前玩家角色：hero" in contents[2]
    assert contents[3] == "旧回答"
    assert body["history_included"] == 1
    assert body["history_evicted"] == 0
    assert body["history_completed"] == 1
    assert body["history_chars"] > 0

    history_only = client.post(
        "/api/prompts/preview", json={"world_id": identity, "include_group": "history"}
    ).json()
    assert [m["role"] for m in history_only["messages"]] == ["user", "assistant"]
    assert history_only["system_chars"] == 0
    assert history_only["context_chars"] == 0
    assert len(history_only["node_stats"]) == 1
    assert history_only["node_stats"][0]["truncated"] is False


def test_preview_group_and_node_selection(client, layout):
    identity, info = _world(layout)
    stored = client.get("/api/prompts").json()["preset"]
    context_node = stored["context"][0]

    system_only = client.post(
        "/api/prompts/preview", json={"world_id": identity, "include_group": "system"}
    ).json()
    assert [m["role"] for m in system_only["messages"]] == ["system"]
    assert system_only["messages"][0]["content"].endswith("不要用文字模拟工具调用。")
    assert system_only["context_chars"] == 0

    context_only = client.post(
        "/api/prompts/preview", json={"world_id": identity, "include_group": "context"}
    ).json()
    assert [m["role"] for m in context_only["messages"]] == ["user"]
    assert "最近正文" in context_only["messages"][0]["content"]
    assert context_only["system_chars"] == 0

    node_only = client.post(
        "/api/prompts/preview",
        json={"world_id": identity, "include_node": context_node["id"]},
    ).json()
    assert [m["role"] for m in node_only["messages"]] == ["user"]
    assert "最近正文" in node_only["messages"][0]["content"]

    history_node = client.post(
        "/api/prompts/preview",
        json={"world_id": identity, "include_node": stored["history"]["id"]},
    ).json()
    assert history_node["messages"] == []
    assert [item["node_id"] for item in history_node["node_stats"]] == [stored["history"]["id"]]


def test_preview_player_variable_is_identifier_only_and_context_truncates(client, layout, tmp_path):
    from server.llm.preset import PresetNode
    from server.runtime import players as runtime_players

    identity, info = _world(layout, "超限世界")
    (info / "characters").mkdir(exist_ok=True)
    (info / "characters" / "hero.md").write_text(
        "---\ntype: Character\ntitle: 主角\ndescription: 玩家\nentity: hero\n---\n\n" + "长" * 500,
        encoding="utf-8",
    )
    runtime_players.set_player(layout, identity, "hero")

    preset = default_preset().model_copy(deep=True)
    preset.context.append(PresetNode(name="玩家角色", text="{{player}}"))
    preset.context.append(PresetNode(name="长资料", text="很长的资料" * 100))
    preset = preset.model_copy(update={"total_budget": 100})
    client.put("/api/prompts", json=json.loads(preset.model_dump_json()))
    response = client.post("/api/prompts/preview", json={"world_id": identity})
    assert response.status_code == 200
    body = response.json()
    context = body["messages"][1]["content"]
    # The legacy variable resolves to the runtime identifier, never the body.
    assert "hero" in context
    assert "长" * 50 not in context
    assert body["context_warning"] is True


def test_preview_single_node_subtree(client, layout, tmp_path):
    identity, _info = _world(layout, "子树世界")
    default = client.get("/api/prompts").json()["preset"]
    stored = client.put("/api/prompts", json=default).json()["preset"]
    concept_node = next(n for n in stored["system"] if n["name"] == "概念规则")

    body = client.post(
        "/api/prompts/preview",
        json={"world_id": identity, "include_node": concept_node["id"]},
    ).json()
    # Single-node system preview shows only that node, without appending tool_rules.
    assert "概念文件用 Markdown" in body["messages"][0]["content"]
    assert "你是这个世界的叙事导演" not in body["messages"][0]["content"]
    assert "不要用文字模拟工具调用。" not in body["messages"][0]["content"]
    # The per-node stat carries the rendered text for inline previews.
    stats = {s["name"]: s for s in body["node_stats"]}
    assert stats["概念规则"]["text"].startswith("- 概念文件用 Markdown")
    assert body["system_chars"] == len(stats["概念规则"]["text"])

    missing = client.post(
        "/api/prompts/preview", json={"world_id": identity, "include_node": "nope"}
    )
    assert missing.status_code == 422


def test_preview_single_node_respects_disabled_parent(client, layout):
    from server.llm.preset import PresetNode

    identity, _info = _world(layout, "禁用父组世界")
    preset = default_preset().model_copy(deep=True)
    hidden_child = PresetNode(name="隐藏子节点", text="看不见")
    disabled_group = PresetNode(
        name="禁用组", text=None, enabled=False, children=[hidden_child]
    )
    preset.context = [disabled_group]
    saved = client.put("/api/prompts", json=json.loads(preset.model_dump_json())).json()["preset"]

    hidden_preview = client.post(
        "/api/prompts/preview",
        json={"world_id": identity, "include_node": saved["context"][0]["children"][0]["id"]},
    ).json()
    assert hidden_preview["messages"] == []
    assert hidden_preview["node_stats"] == []


def test_preview_single_node_respects_sibling_budgets_with_plot_recent(client, layout):
    from server.llm.preset import PresetNode

    identity, info = _world(layout, "预算预览世界")
    for round_no in (1, 2, 3):
        round_dir = info / "plot" / f"round-{round_no:02d}"
        round_dir.mkdir(parents=True, exist_ok=True)
        (round_dir / "narrative.md").write_text(f"正文{round_no}" + "细" * 30, encoding="utf-8")

    preset = default_preset().model_copy(deep=True)
    first = PresetNode(name="前兄弟", text="甲" * 40)
    second = PresetNode(name="后兄弟", text="{{plot.recent:3}}")
    preset.context = [first, second]
    preset = preset.model_copy(update={"total_budget": 100})
    saved = client.put("/api/prompts", json=json.loads(preset.model_dump_json())).json()["preset"]

    second_id = saved["context"][1]["id"]
    full = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    full_second = next(s for s in full["node_stats"] if s["node_id"] == second_id)
    single = client.post(
        "/api/prompts/preview",
        json={"world_id": identity, "include_node": second_id},
    ).json()
    assert single["context_chars"] == full_second["chars"]
    assert single["node_stats"][0]["truncated"] is True
    assert full_second["truncated"] is True
    assert "正文3" in single["messages"][0]["content"]
    assert "正文1" not in single["messages"][0]["content"]


def test_preview_unknown_world_is_404(client):
    response = client.post("/api/prompts/preview", json={"world_id": "missing"})
    assert response.status_code == 404


def test_preview_reports_bad_references_with_reasons(client, layout, tmp_path):
    from server.llm.preset import PresetNode, default_preset

    preset = default_preset().model_copy(deep=True)
    preset.context.append(PresetNode(name="坏引用", text="{{path:lore/ghost.md}} {{summary.x}}"))
    client.put("/api/prompts", json=json.loads(preset.model_dump_json()))

    identity, _info = _world(layout, "诊断世界")
    body = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    reasons = {d["variable"]: d["reason"] for d in body["diagnostics"]}
    assert reasons.get("{{path:lore/ghost.md}}") == "path_not_found"
    assert reasons.get("{{summary.x}}") == "not_implemented"
    # Silent deletion: neither reference appears in the messages.
    for message in body["messages"]:
        assert "ghost" not in message["content"]
        assert "summary" not in message["content"]


def test_preview_rejects_invalid_include_group_and_removed_entry(client):
    bad_group = client.post("/api/prompts/preview", json={"include_group": "user"})
    assert bad_group.status_code == 422

    # The removed v1 `entry` field is rejected rather than silently ignored.
    assert (
        client.post("/api/prompts/preview", json={"world_id": None, "entry": "advance"}).status_code
        == 422
    )
    assert (
        client.post("/api/prompts/preview", json={"world_id": None, "entry": "chat"}).status_code
        == 422
    )


def test_preview_reports_history_eviction(client, layout):
    identity, info = _world(layout)
    from server.world import effects

    records: tuple[dict, ...] = ()
    for index in range(2):
        records += _interaction_records(
            1,
            interaction_id=f"old-{index}",
            index=index,
            text="问" * 200,
            reply="答" * 200,
        )
    effects.stage_records(info, line="main", round_no=1, records=records)

    preset = client.get("/api/prompts").json()["preset"]
    preset["history"]["budget"] = 600
    client.put("/api/prompts", json=preset)

    body = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    assert body["history_completed"] == 2
    assert body["history_included"] == 1
    assert body["history_evicted"] == 1
    history_id = preset["history"]["id"]
    history_stat = next(item for item in body["node_stats"] if item["node_id"] == history_id)
    assert history_stat["truncated"] is True
    notes = [m for m in body["messages"] if "<engine_history_note>" in m.get("content", "")]
    assert len(notes) == 1
    assert "1 条" in notes[0]["content"]
    assert "plot/round-01/director.jsonl" not in notes[0]["content"]

    preset["history"]["allow_director_log"] = True
    client.put("/api/prompts", json=preset)
    body_allowed = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    notes_allowed = [
        m for m in body_allowed["messages"] if "<engine_history_note>" in m.get("content", "")
    ]
    assert len(notes_allowed) == 1
    assert "plot/round-01/director.jsonl" in notes_allowed[0]["content"]


def test_preview_tool_rules_node_renders_once_and_follows_position(client, layout):
    identity, _info = _world(layout)
    preset = client.get("/api/prompts").json()["preset"]
    rules_node = preset["system"].pop()
    preset["system"].insert(0, rules_node)
    saved = client.put("/api/prompts", json=preset).json()["preset"]

    full = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    system_text = full["messages"][0]["content"]
    rules_text = client.get("/api/prompts").json()["tool_rules_text"]
    assert system_text.startswith(rules_text)
    assert system_text.count(rules_text) == 1

    single = client.post(
        "/api/prompts/preview",
        json={"world_id": identity, "include_node": saved["system"][0]["id"]},
    ).json()
    assert single["messages"][0]["content"] == rules_text
    assert single["node_stats"][0]["chars"] == len(rules_text)
    assert single["node_stats"][0]["truncated"] is False


def test_preview_node_stats_marks_truncated_nodes(client, layout):
    from server.llm.preset import PresetNode

    identity, _info = _world(layout)
    preset = default_preset().model_copy(deep=True)
    preset.context.append(PresetNode(name="超长", text="甲" * 100, budget=20))
    saved = client.put("/api/prompts", json=json.loads(preset.model_dump_json())).json()["preset"]
    node_id = saved["context"][-1]["id"]

    body = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    stats = {item["node_id"]: item for item in body["node_stats"]}
    assert stats[node_id]["truncated"] is True
    assert stats[node_id]["chars"] <= 20


def test_put_rejects_invalid_tool_rules_and_disabled_history_has_no_stat(client, layout):
    identity, _info = _world(layout)
    base = client.get("/api/prompts").json()["preset"]

    in_context = json.loads(json.dumps(base))
    in_context["context"].append(
        {"id": "ctx-rules", "name": "规则", "kind": "tool_rules", "enabled": True, "text": ""}
    )
    assert client.put("/api/prompts", json=in_context).status_code == 422

    disabled_history = json.loads(json.dumps(base))
    disabled_history["history"]["enabled"] = False
    client.put("/api/prompts", json=disabled_history)
    body = client.post("/api/prompts/preview", json={"world_id": identity}).json()
    assert all(item["node_id"] != disabled_history["history"]["id"] for item in body["node_stats"])
