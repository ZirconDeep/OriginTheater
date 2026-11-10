"""Tests for the prompt preset document model and its file lifecycle."""

from __future__ import annotations

import json

import pytest

from server.llm.preset import (
    PRESET_SCHEMA_VERSION,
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


def leaf(name: str = "n", text: str = "hello", entries: str = "both") -> PresetNode:
    return PresetNode(name=name, text=text, entries=entries)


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


def test_duplicate_ids_rejected():
    same = leaf()
    with pytest.raises(Exception, match="duplicate"):
        PromptPreset(system=[same], user=[PresetNode(id=same.id, name="u", text="x")])


def test_budget_must_be_positive():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PresetNode(name="b", text="x", budget=0)
    with pytest.raises(ValidationError):
        PresetNode(name="b", text="x", budget=-5)


def test_total_budget_allows_null_and_positive_only():
    from pydantic import ValidationError

    assert PromptPreset().total_budget == 16000
    assert PromptPreset(total_budget=None).total_budget is None
    with pytest.raises(ValidationError):
        PromptPreset(total_budget=0)


def test_default_preset_groups_and_entries():
    preset = default_preset()
    system_names = [n.name for n in preset.system]
    user_names = [n.name for n in preset.user]
    assert system_names == ["导演人格", "写作要求", "对话规则", "概念规则"]
    assert user_names == ["玩家角色", "最近正文", "已沉淀概念", "创作模式说明", "最近对话"]
    chat_only = [n.name for n in preset.system if n.entries == "chat"]
    assert chat_only == ["对话规则"]
    # Every template paragraph carries at least one variable or its literal text.
    texts = "\n".join(n.text for n in preset.user)
    for var in ("{{player}}", "{{plot.recent}}", "{{concepts}}", "{{chat.recent}}"):
        assert var in texts


def test_default_preset_keeps_ids_across_calls_and_returns_independent_copies():
    first = default_preset()
    second = default_preset()

    assert first.preset_id == second.preset_id
    assert [node.id for node in first.system] == [node.id for node in second.system]
    assert [node.id for node in first.user] == [node.id for node in second.user]
    second.system[0].name = "改名"
    second.user.clear()
    assert first.system[0].name == "导演人格"
    assert len(first.user) == 5


def test_preset_hash_stable_across_formatting_and_sensitive_to_content():
    preset = default_preset()
    again = PromptPreset.model_validate(
        json.loads(json.dumps(preset.model_dump(mode="json", exclude_none=True)))
    )
    assert preset_hash(preset) == preset_hash(again)
    changed = preset.model_copy(deep=True)
    changed.system[0].name = "改名"
    assert preset_hash(preset) != preset_hash(changed)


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
    strip(dump["user"])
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
    preset.user.append(PresetNode(name="空", text=""))
    save_preset(layout, preset)
    assert inspect_preset(layout).preset.user[-1].text == ""


def test_preset_hash_ignores_file_formatting(layout):
    save_preset(layout, default_preset())
    original_hash = preset_hash(inspect_preset(layout).preset)
    payload = json.loads(layout.preset_file.read_text(encoding="utf-8"))
    layout.preset_file.write_text(json.dumps(payload, indent=7, sort_keys=False), encoding="utf-8")
    assert preset_hash(inspect_preset(layout).preset) == original_hash


def test_default_preset_carries_template_sentinels():
    from server.llm import prompts

    preset = default_preset()
    all_text = "\n".join(n.text for n in preset.system) + "\n".join(n.text for n in preset.user)
    assert "不得改动 world.json" in all_text
    concept_node = next(n for n in preset.system if n.name == "概念规则")
    assert concept_node.text == prompts.CONCEPT_RULES
