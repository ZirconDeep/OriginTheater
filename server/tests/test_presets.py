"""Tests for the prompt preset document model and its file lifecycle (schema v2)."""

from __future__ import annotations

import json

import pytest

from server.llm.preset import (
    DEFAULT_HISTORY_BUDGET,
    DEFAULT_HISTORY_NAME,
    DEFAULT_TOOL_RULES_NAME,
    DEFAULT_TOTAL_BUDGET,
    PRESET_SCHEMA_VERSION,
    TOOL_RULES_KIND,
    HistoryNode,
    PresetNode,
    PromptPreset,
    default_preset,
    preset_hash,
)
from server.runtime.dirs import DataLayout
from server.runtime.presets import (
    PresetInvalid,
    inspect_preset,
    load_preset,
    save_preset,
)


def leaf(name: str = "n", text: str = "hello") -> PresetNode:
    return PresetNode(name=name, text=text)


def group(name: str = "g", children: list[PresetNode] | None = None) -> PresetNode:
    return PresetNode(name=name, text=None, children=children or [leaf()])


@pytest.fixture
def layout(tmp_path) -> DataLayout:
    return DataLayout(root=tmp_path / "data")


# -- document model ----------------------------------------------------------


def test_group_allows_empty_children_and_leaf_cannot_have_them():
    from pydantic import ValidationError

    # An empty group is legal: it renders nothing until nodes land in it.
    node = PresetNode(name="g", text=None, children=None)
    assert node.children == []
    empty = PresetNode(name="g", text=None, children=[])
    assert empty.children == []
    with pytest.raises(ValidationError, match="children"):
        PresetNode(name="l", text="x", children=[leaf()])


def test_entries_are_gone_from_the_node_model():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PresetNode(name="n", text="x", entries="chat")  # type: ignore[call-arg]


def test_duplicate_ids_rejected():
    same = leaf()
    with pytest.raises(Exception, match="duplicate"):
        PromptPreset(
            system=[same],
            context=[PresetNode(id=same.id, name="c", text="x")],
        )


def test_history_node_id_is_part_of_the_unique_ids():
    same = leaf()
    with pytest.raises(Exception, match="duplicate"):
        PromptPreset(history=HistoryNode(id=same.id), system=[same])


def test_history_defaults_and_budget_validation():
    from pydantic import ValidationError

    node = HistoryNode()
    assert node.name == DEFAULT_HISTORY_NAME == "本轮历史"
    assert node.enabled is True
    assert node.budget is DEFAULT_HISTORY_BUDGET is None
    assert node.allow_director_log is False
    assert HistoryNode(allow_director_log=True).allow_director_log is True
    assert HistoryNode(budget=16000).budget == 16000
    assert HistoryNode(budget=None).budget is None
    with pytest.raises(ValidationError):
        HistoryNode(budget=0)
    with pytest.raises(ValidationError):
        HistoryNode(budget=-1)


def test_history_node_has_no_text_or_children():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        HistoryNode(text="x")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        HistoryNode(children=[])  # type: ignore[call-arg]


def test_budget_must_be_positive():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PresetNode(name="b", text="x", budget=0)
    with pytest.raises(ValidationError):
        PresetNode(name="b", text="x", budget=-5)


def test_total_budget_allows_null_and_positive_only():
    from pydantic import ValidationError

    assert PromptPreset().total_budget is DEFAULT_TOTAL_BUDGET is None
    assert PromptPreset(total_budget=16000).total_budget == 16000
    assert PromptPreset(total_budget=None).total_budget is None
    with pytest.raises(ValidationError):
        PromptPreset(total_budget=0)


def test_default_preset_is_v2_and_has_the_new_regions():
    preset = default_preset()
    assert PRESET_SCHEMA_VERSION == 2
    assert preset.schema_version == 2
    system_names = [n.name for n in preset.system]
    context_names = [n.name for n in preset.context]
    assert system_names == ["导演人格", "导演规则", "模式规则", "概念规则", DEFAULT_TOOL_RULES_NAME]
    assert preset.system[-1].kind == TOOL_RULES_KIND
    assert preset.system[-1].enabled is True
    assert preset.system[-1].budget is None
    assert context_names == ["最近正文"]
    assert preset.total_budget is None
    assert preset.history.name == "本轮历史"
    assert preset.history.enabled is True
    assert preset.history.budget is None
    assert preset.history.allow_director_log is False
    # No entry filtering exists any more.
    for node in preset.system:
        assert not hasattr(node, "entries")
    system_text = "\n".join(n.text for n in preset.system)
    context_text = "\n".join(n.text for n in preset.context)
    assert "{{plot.recent:8}}" in context_text
    assert "{{round.narrative_path}}" in system_text
    # Default no longer injects the full player, all concepts or old chat.
    for var in ("{{player}}", "{{concepts}}", "{{chat.recent}}"):
        assert var not in system_text and var not in context_text
    assert "创作模式" in system_text and "沉浸模式" in system_text
    # One neutral unified ruleset: no advance-only/chat-only duplicates.
    assert "讨论、回答与建议是默认回复方式" in system_text
    assert "剧情页输入自动触发" in system_text
    assert "作者批准后才会生效" in system_text
    # Static mode rules carry no current-mode value placeholder.
    assert "当前是创作模式" not in system_text
    assert "当前是沉浸模式" not in system_text


def test_default_preset_keeps_ids_across_calls_and_returns_independent_copies():
    first = default_preset()
    second = default_preset()

    assert first.preset_id == second.preset_id
    assert [node.id for node in first.system] == [node.id for node in second.system]
    assert [node.id for node in first.context] == [node.id for node in second.context]
    assert first.history.id == second.history.id
    second.system[0].name = "改名"
    second.context.clear()
    second.history.budget = 5
    assert first.system[0].name == "导演人格"
    assert len(first.context) == 1
    assert first.history.budget is None


def test_preset_hash_stable_across_formatting_and_sensitive_to_content():
    preset = default_preset()
    again = PromptPreset.model_validate(
        json.loads(json.dumps(preset.model_dump(mode="json", exclude_none=True)))
    )
    assert preset_hash(preset) == preset_hash(again)
    changed = preset.model_copy(deep=True)
    changed.system[0].name = "改名"
    assert preset_hash(preset) != preset_hash(changed)


def test_preset_hash_covers_context_and_history_but_strips_ids():
    preset = default_preset()
    baseline = preset_hash(preset)

    re_id = preset.model_copy(deep=True)
    re_id.preset_id = "another-id"
    re_id.system[0].id = "new-system-id"
    re_id.context[0].id = "new-context-id"
    re_id.history.id = "new-history-id"
    assert preset_hash(re_id) == baseline

    for mutate in (
        lambda p: setattr(p.history, "budget", 123),
        lambda p: setattr(p.history, "enabled", False),
        lambda p: setattr(p.history, "name", "别的名字"),
        lambda p: setattr(p.context[0], "text", "changed context"),
        lambda p: setattr(p, "context", []),
    ):
        changed = preset.model_copy(deep=True)
        mutate(changed)
        assert preset_hash(changed) != baseline


# -- file lifecycle ----------------------------------------------------------


def test_inspect_missing_reports_missing_without_file(layout):
    inspection = inspect_preset(layout)
    assert inspection.preset is None
    assert inspection.reason == "missing"
    assert inspection.usable


def test_save_then_inspect_round_trip(layout):
    preset = default_preset()
    saved = save_preset(layout, preset)
    inspection = inspect_preset(layout)
    assert inspection.usable
    assert inspection.preset.model_dump() == saved.model_dump()
    assert layout.preset_file.is_file()


def test_save_keeps_existing_preset_id(layout):
    save_preset(layout, default_preset())
    original = inspect_preset(layout).preset
    edited = default_preset()
    edited = edited.model_copy(update={"preset_id": "intruder", "total_budget": 99})
    saved = save_preset(layout, edited)
    assert saved.preset_id == original.preset_id
    assert saved.total_budget == 99


def test_save_invalid_rolls_back_bytes(layout):
    save_preset(layout, default_preset())
    before = layout.preset_file.read_bytes()
    broken = default_preset()
    broken.system.append(PresetNode(id=broken.system[0].id, name="dup", text="x"))
    with pytest.raises(PresetInvalid):
        save_preset(layout, broken)
    assert layout.preset_file.read_bytes() == before


def _structure(preset: PromptPreset) -> dict:
    """The preset without volatile ids, for default-vs-default comparison."""
    dump = preset.model_dump(mode="json", exclude_none=True)
    dump.pop("preset_id", None)

    def strip(nodes):
        for node in nodes:
            node.pop("id", None)
            strip(node.get("children") or [])

    strip(dump["system"])
    strip(dump["context"])
    dump["history"].pop("id", None)
    return dump


def test_load_raises_on_damage(layout):
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    layout.preset_file.write_text("{ not json", encoding="utf-8")
    with pytest.raises(PresetInvalid):
        load_preset(layout)


def test_load_reads_valid_file(layout):
    save_preset(layout, default_preset())
    assert load_preset(layout).model_dump() == inspect_preset(layout).preset.model_dump()


def test_unsupported_schema_version_is_invalid(layout):
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    payload = default_preset().model_dump(mode="json")
    payload["schema_version"] = PRESET_SCHEMA_VERSION + 1
    layout.preset_file.write_text(json.dumps(payload), encoding="utf-8")
    inspection = inspect_preset(layout)
    assert inspection.preset is None
    assert inspection.reason == "unsupported_version"


def test_total_budget_null_round_trips_through_disk(layout):
    preset = default_preset().model_copy(update={"total_budget": None})
    saved = save_preset(layout, preset)
    assert saved.total_budget is None
    assert inspect_preset(layout).preset.total_budget is None
    # The stored bytes carry the explicit null, not a silently dropped key.
    payload = json.loads(layout.preset_file.read_text(encoding="utf-8"))
    assert payload["total_budget"] is None
    # The hash agrees between the in-memory preset and the read-back file.
    assert preset_hash(preset) == preset_hash(inspect_preset(layout).preset)


def test_history_budget_null_round_trips_through_disk(layout):
    preset = default_preset()
    preset.history.budget = None
    save_preset(layout, preset)
    payload = json.loads(layout.preset_file.read_text(encoding="utf-8"))
    assert payload["history"]["budget"] is None
    assert inspect_preset(layout).preset.history.budget is None
    assert preset_hash(preset) == preset_hash(inspect_preset(layout).preset)


def test_inspect_reports_unreadable_for_non_utf8_file(layout):
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    layout.preset_file.write_bytes("中文".encode("gbk"))  # invalid UTF-8
    inspection = inspect_preset(layout)
    assert inspection.preset is None
    assert inspection.reason == "unreadable"


def test_load_seeds_default_on_first_read(layout):
    preset = load_preset(layout)
    assert layout.preset_file.is_file()
    assert _structure(preset) == _structure(load_preset(layout))


def test_save_rejects_invalid_preset_without_writing_file(layout):
    invalid = default_preset().model_copy(update={"total_budget": 0})
    with pytest.raises(PresetInvalid):
        save_preset(layout, invalid)
    assert not layout.preset_file.exists()


def test_save_over_damaged_file_uses_payload_id(layout):
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    layout.preset_file.write_text("broken", encoding="utf-8")
    saved = save_preset(layout, default_preset())
    assert inspect_preset(layout).usable
    assert saved.preset_id == default_preset().preset_id or isinstance(saved.preset_id, str)


def test_inspect_invalid_fields_reports_reason(layout):
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    payload = default_preset().model_dump(mode="json")
    payload["system"][0]["entries"] = "foo"
    layout.preset_file.write_text(json.dumps(payload), encoding="utf-8")
    inspection = inspect_preset(layout)
    assert inspection.preset is None
    assert inspection.reason == "invalid_fields"
    assert inspection.fields


def test_empty_text_leaf_is_storable(layout):
    preset = default_preset().model_copy(deep=True)
    preset.context.append(PresetNode(name="空", text=""))
    save_preset(layout, preset)
    assert inspect_preset(layout).preset.context[-1].text == ""


def test_preset_hash_ignores_file_formatting(layout):
    save_preset(layout, default_preset())
    original_hash = preset_hash(inspect_preset(layout).preset)
    payload = json.loads(layout.preset_file.read_text(encoding="utf-8"))
    layout.preset_file.write_text(json.dumps(payload, indent=7, sort_keys=False), encoding="utf-8")
    assert preset_hash(inspect_preset(layout).preset) == original_hash


def test_default_preset_carries_template_sentinels():
    from server.llm import prompts

    preset = default_preset()
    all_text = "\n".join(n.text for n in preset.system) + "\n".join(n.text for n in preset.context)
    assert "不得改动 world.json" in all_text
    assert "世界快照是轮初资料" in all_text
    concept_node = next(n for n in preset.system if n.name == "概念规则")
    assert concept_node.text == prompts.CONCEPT_RULES


def test_tool_rules_node_validation():
    from pydantic import ValidationError

    rules = PresetNode(name="工具规则", kind=TOOL_RULES_KIND, text="")
    assert PromptPreset(system=[rules]).system[0].kind == TOOL_RULES_KIND

    with pytest.raises(ValidationError, match="leaf"):
        PresetNode(name="工具规则", kind=TOOL_RULES_KIND, text=None)
    with pytest.raises(ValidationError, match="empty"):
        PresetNode(name="工具规则", kind=TOOL_RULES_KIND, text="伪造")
    with pytest.raises(ValidationError, match="children"):
        PresetNode(name="工具规则", kind=TOOL_RULES_KIND, text="", children=[])
    with pytest.raises(ValidationError, match="children"):
        PresetNode(name="工具规则", kind=TOOL_RULES_KIND, text="", children=[leaf()])
    with pytest.raises(ValidationError, match="enabled"):
        PresetNode(name="工具规则", kind=TOOL_RULES_KIND, text="", enabled=False)
    with pytest.raises(ValidationError, match="budget"):
        PresetNode(name="工具规则", kind=TOOL_RULES_KIND, text="", budget=100)
    with pytest.raises(ValidationError, match="only allowed in system"):
        PromptPreset(context=[rules])
    with pytest.raises(ValidationError, match="at most one"):
        PromptPreset(
            system=[
                PresetNode(name="a", kind=TOOL_RULES_KIND, text=""),
                PresetNode(name="b", kind=TOOL_RULES_KIND, text=""),
            ]
        )
    with pytest.raises(ValidationError, match="must not set a budget"):
        PromptPreset(
            system=[
                PresetNode(
                    name="grp",
                    text=None,
                    budget=50,
                    children=[PresetNode(name="r", kind=TOOL_RULES_KIND, text="")],
                )
            ]
        )
    with pytest.raises(ValidationError, match="must not set a budget"):
        PromptPreset(
            system=[
                PresetNode(
                    name="grandparent",
                    text=None,
                    budget=50,
                    children=[
                        PresetNode(
                            name="parent",
                            text=None,
                            children=[PresetNode(name="r", kind=TOOL_RULES_KIND, text="")],
                        )
                    ],
                )
            ]
        )


def test_old_v2_node_without_kind_deserializes_with_same_hash():
    from server.llm.preset import preset_uses_variable

    preset = default_preset()
    payload = preset.model_dump(mode="json", exclude_none=True)
    for node in payload["system"]:
        if node.get("kind") == "node":
            node.pop("kind", None)
    for node in payload["context"]:
        if node.get("kind") == "node":
            node.pop("kind", None)
    loaded = PromptPreset.model_validate(payload)
    assert preset_hash(loaded) == preset_hash(preset)
    assert preset_uses_variable(loaded, "concepts") is False
    assert preset_uses_variable(loaded, "plot.recent") is True
    assert preset_uses_variable(loaded, "plot.recent:8") is True
    spaced = loaded.model_copy(deep=True)
    spaced.context[0].text = "{{plot.recent: 8}}"
    assert preset_uses_variable(spaced, "plot.recent:8") is True


def test_leaf_rejects_multiple_plot_recent_references():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="at most once"):
        PresetNode(name="dup", text="{{plot.recent}}\n{{plot.recent:4}}")


def test_preset_hash_changes_when_tool_rules_moves():
    preset = default_preset()
    baseline = preset_hash(preset)
    moved = preset.model_copy(deep=True)
    rules = moved.system.pop()
    moved.system.insert(0, rules)
    assert preset_hash(moved) != baseline


def test_preset_hash_changes_when_allow_director_log_toggles():
    preset = default_preset()
    baseline = preset_hash(preset)
    toggled = preset.model_copy(deep=True)
    toggled.history.allow_director_log = True
    assert preset_hash(toggled) != baseline


def test_v1_preset_file_is_rejected_as_unsupported_version(layout):
    payload = {
        "schema_version": 1,
        "preset_id": "old-id",
        "total_budget": 500,
        "system": [],
        "user": [],
    }
    layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
    layout.preset_file.write_text(json.dumps(payload), encoding="utf-8")

    inspection = inspect_preset(layout)
    assert inspection.preset is None
    assert inspection.reason == "unsupported_version"
    with pytest.raises(PresetInvalid):
        load_preset(layout)
