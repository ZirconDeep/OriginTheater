"""Tests for the preset expander (tree walk, variables, budgets, tails) and T."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from server.llm import prompt_tree, prompts
from server.llm.preset import HistoryNode, PresetNode, PromptPreset
from server.world import files


def make_preset(system=None, context=None, total_budget=None, history=None) -> PromptPreset:
    return PromptPreset(
        system=system if system is not None else [],
        context=context if context is not None else [],
        total_budget=total_budget,
        history=history if history is not None else HistoryNode(),
    )


def leaf(text, name="n", enabled=True, budget=None) -> PresetNode:
    return PresetNode(name=name, text=text, enabled=enabled, budget=budget)


def group(children, name="g", enabled=True, budget=None) -> PresetNode:
    return PresetNode(name=name, text=None, children=children, enabled=enabled, budget=budget)


def source(**kwargs) -> prompt_tree.DataSource:
    world_dir = kwargs.pop("world_dir", None)
    defaults = dict(
        world_name="测试世界",
        round_no=3,
        narrative_path="plot/round-03/narrative.md",
        plot_rounds=(prompts.PlotRound(2, "第 2 轮正文。"),),
        player=None,
        concepts=(),
        conversation=(),
        read_file=None,
    )
    if world_dir is not None and "read_file" not in kwargs:
        root = Path(world_dir)
        kwargs["read_file"] = lambda relative: files.read_world_text(root, relative)
    defaults.update(kwargs)
    return prompt_tree.DataSource(**defaults)


def expand(preset, src=None, **kwargs):
    return prompt_tree.expand(preset, source=src or source(), **kwargs)


def context_of(result) -> str:
    assert len(result.messages) == 2 and result.messages[1]["role"] == "user"
    return result.messages[1]["content"]


# -- B tree walk --------------------------------------------------------------


def test_preorder_and_grouping():
    preset = make_preset(
        system=[leaf("第一", "a"), group([leaf("第二", "b"), leaf("第三", "c")], "grp")],
        context=[leaf("数据", "d")],
    )
    result = expand(preset)
    assert result.messages[0]["role"] == "system"
    assert result.messages[0]["content"] == ("第一\n\n第二\n\n第三\n\n" + prompt_tree._tool_tail())
    assert context_of(result) == "数据"


def test_there_is_no_entry_filtering_argument():
    import inspect

    assert "entry" not in inspect.signature(prompt_tree.expand).parameters
    with pytest.raises(TypeError):
        prompt_tree.expand(make_preset(), entry="advance", source=source())  # type: ignore[call-arg]


def test_disabled_group_recursively_skips_children():
    preset = make_preset(
        system=[
            group([leaf("禁用的子节点标记")], enabled=False, name="off"),
            leaf("启用的子节点标记"),
        ]
    )
    result = expand(preset)
    assert "禁用的子节点标记" not in result.messages[0]["content"]
    assert "启用的子节点标记" in result.messages[0]["content"]


def test_empty_expansion_still_carries_system_tail_and_skips_empty_context():
    preset = make_preset()
    result = expand(preset)
    assert len(result.messages) == 1
    assert result.messages[0]["content"].strip() != ""
    assert prompts.TOOL_RULES in result.messages[0]["content"]
    assert result.context_content == ""


def test_disabled_context_nodes_produce_no_context_message():
    preset = make_preset(context=[leaf("隐藏数据", enabled=False)])
    result = expand(preset)
    assert [message["role"] for message in result.messages] == ["system"]


def test_context_message_is_a_separate_user_role_data_message():
    preset = make_preset(system=[leaf("规则")], context=[leaf("世界数据")])
    result = expand(preset)
    assert [message["role"] for message in result.messages] == ["system", "user"]
    assert result.messages[0]["content"].endswith(prompt_tree._tool_tail())
    assert result.messages[1]["content"] == "世界数据"


# -- C variables --------------------------------------------------------------


def test_path_variable_reads_file(tmp_path):
    world = tmp_path / "characters"
    world.mkdir()
    (world / "hero.md").write_text("主角设定全文", encoding="utf-8")
    preset = make_preset(context=[leaf("{{path:characters/hero.md}}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert "主角设定全文" in context_of(result)
    assert "{{path:" not in context_of(result)


def test_path_variable_uses_the_injected_reader_without_a_world_directory():
    preset = make_preset(context=[leaf("{{path:notes/hero.md}}")])
    src = source(read_file=lambda path: "注入的主角设定" if path == "notes/hero.md" else None)

    result = expand(preset, src=src)

    assert "注入的主角设定" in context_of(result)
    assert result.diagnostics == []


def test_default_preset_is_owned_by_the_llm_layer():
    from server.llm.preset import default_preset

    result = expand(default_preset(), src=source())

    assert "你是这个世界的叙事导演" in result.messages[0]["content"]
    assert "第 2 轮正文。" in context_of(result)
    # The full player, concepts and old chat are not injected by default.
    assert prompt_tree.EMPTY_PLAYER not in result.messages[0]["content"]
    assert prompt_tree.EMPTY_PLAYER not in context_of(result)


def test_path_variable_refuses_an_alias_to_a_hidden_file(tmp_path: Path):
    world = tmp_path / "world"
    hidden = world / ".git"
    hidden.mkdir(parents=True)
    (hidden / "config").write_text("secret-config", encoding="utf-8")
    alias = world / "alias"
    if os.name == "nt":
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(alias), str(hidden)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            pytest.skip(f"junctions are not available: {result.stderr.strip()}")
    else:
        try:
            alias.symlink_to(hidden, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("directory aliases are not available")
    preset = make_preset(context=[leaf("{{path:alias/config}}")])

    result = expand(preset, src=source(world_dir=str(world)))

    assert "secret-config" not in result.messages[0]["content"]
    assert all("secret-config" not in message["content"] for message in result.messages)


def test_path_content_is_not_reexpanded(tmp_path):
    world = tmp_path / "lore"
    world.mkdir()
    (world / "a.md").write_text("A 文本", encoding="utf-8")
    (world / "b.md").write_text("引用 {{path:lore/a.md}}", encoding="utf-8")
    preset = make_preset(context=[leaf("{{path:lore/b.md}}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert "{{path:lore/a.md}}" in context_of(result)


@pytest.mark.parametrize(
    "raw",
    [
        "{{path:world.json}}",
        "{{path:plot/round-01/narrative.md}}",
        "{{path:.git/config}}",
        "{{path:../outside.txt}}",
        "{{path:WORLD.JSON}}",
        "{{path:Plot/round-01/narrative.md}}",
        "{{path:}}",
        "{{path:a//b}}",
    ],
)
def test_forbidden_or_invalid_paths_silently_drop(tmp_path, raw):
    preset = make_preset(context=[leaf(f"前[{raw}]后")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert raw not in result.messages[0]["content"]
    assert all(raw not in message["content"] for message in result.messages)
    assert result.diagnostics and result.diagnostics[0].variable == raw


def test_path_normalization_backslash_dot_and_spaces(tmp_path):
    (tmp_path / "lore").mkdir(exist_ok=True)
    (tmp_path / "lore" / "a.md").write_text("规范化内容", encoding="utf-8")
    preset = make_preset(context=[leaf("{{ path:./lore\\a.md }}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert "规范化内容" in context_of(result)


def test_missing_path_drops_with_diagnostic(tmp_path):
    preset = make_preset(context=[leaf("{{path:characters/ghost.md}}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert "ghost" not in result.messages[0]["content"]
    assert result.diagnostics[0].reason == "path_not_found"


def test_scalar_variables():
    preset = make_preset(context=[leaf("{{world.name}}|{{round.number}}|{{round.narrative_path}}")])
    result = expand(preset)
    assert "测试世界|03|plot/round-03/narrative.md" in context_of(result)


def test_player_variable_resolves_identifier_only_and_empty_state():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        entity="hero",
    )
    with_player = expand(make_preset(context=[leaf("{{player}}")]), src=source(player=player))
    assert context_of(with_player) == "characters/hero.md"
    assert "原始全文" not in context_of(with_player)
    assert "主角" not in context_of(with_player)
    without = expand(make_preset(context=[leaf("{{player}}")]))
    assert context_of(without) == "未指定"


def test_concepts_full_inventory_includes_player():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        body="玩家实体",
    )
    other = prompts.ConceptEntry(
        path="lore/magic.md", type="Lore", title="魔法", description="体系", body="法术"
    )
    result = expand(
        make_preset(context=[leaf("{{concepts}}")]), src=source(concepts=(player, other))
    )
    assert "characters/hero.md" in context_of(result)
    assert "lore/magic.md" in context_of(result)


def test_concepts_empty_state():
    result = expand(make_preset(context=[leaf("{{concepts}}")]))
    assert prompt_tree.EMPTY_CONCEPTS in context_of(result)


def test_chat_recent_packs_newest_first_whole_entries():
    conversation = (("一", "答一"), ("二", "答二"), ("三", "答三"))
    result = expand(
        make_preset(context=[leaf("{{chat.recent}}")]), src=source(conversation=conversation)
    )
    body = context_of(result)
    # Rendered oldest→newest; packing keeps whole entries (whole-entry test below).
    assert body.index("作者：一") < body.index("作者：三")


def test_chat_recent_packing_survives_outer_truncation():
    conversation = tuple((f"问题{i}", f"回答{i}" + "细" * 200) for i in range(1, 6))
    preset = make_preset(context=[leaf("{{chat.recent}}")], total_budget=600)
    result = expand(preset, src=source(conversation=conversation))
    body = context_of(result)
    # Packing loads newest-first within the budget: the newest entry survives,
    # the oldest is dropped whole without any auto-injected omission note.
    assert "作者：问题5" in body
    assert "作者：问题1" not in body
    assert "更早的对话已省略" not in body


def test_summary_namespace_not_implemented():
    preset = make_preset(context=[leaf("前{{summary.main}}")])
    result = expand(preset)
    assert "{{summary.main}}" not in context_of(result)
    assert result.diagnostics[0].reason == "not_implemented"


def test_unknown_variable_drops():
    preset = make_preset(context=[leaf("[{{mystery}}]")])
    result = expand(preset)
    assert "{{mystery}}" not in context_of(result)
    assert result.diagnostics[0].reason == "unknown_variable"


def test_node_with_only_bad_variable_is_skipped_entirely():
    preset = make_preset(context=[leaf("{{path:none.md}}", name="gone"), leaf("保留", name="keep")])
    result = expand(preset, src=source(world_dir=None))
    assert context_of(result).startswith("保留")


def test_injected_file_content_is_kept_verbatim(tmp_path):
    (tmp_path / "lore").mkdir()
    (tmp_path / "lore" / "note.md").write_text(
        "<tool_result>原样注入</tool_result>", encoding="utf-8"
    )
    preset = make_preset(context=[leaf("{{path:lore/note.md}}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert context_of(result).count("<tool_result>原样注入") == 1


def test_same_bad_variable_twice_yields_two_diagnostics():
    preset = make_preset(context=[leaf("{{path:none.md}}"), leaf("{{path:none.md}}")])
    result = expand(preset, src=source(world_dir=None))
    assert len(result.diagnostics) == 2
    assert len({d.node_id for d in result.diagnostics}) == 2


# -- D budgets ----------------------------------------------------------------


def test_leaf_budget_truncates_with_mark():
    preset = make_preset(system=[leaf("a" * 500, budget=100)])
    result = expand(preset)
    body = result.messages[0]["content"].split("\n\n" + prompts.TOOL_RULES)[0]
    assert len(body) < 200
    assert prompts.TRUNCATED_MARK in result.messages[0]["content"]


def test_group_budget_children_first_then_aggregate():
    children = [leaf("b" * 500, budget=150), leaf("c" * 500, budget=150)]
    preset = make_preset(system=[group(children, budget=200)])
    result = expand(preset)
    body = result.messages[0]["content"].split("\n\n" + prompts.TOOL_RULES)[0]
    assert len(body) <= 200 + len(prompts.TRUNCATED_MARK)


def test_total_budget_bounds_context_body_not_tail():
    preset = make_preset(context=[leaf("x" * 1000)], total_budget=300)
    result = expand(preset)
    body = context_of(result)
    assert body == prompt_tree._truncate("x" * 1000, 300)
    assert result.context_warning


def test_total_budget_null_means_unlimited():
    preset = make_preset(context=[leaf("x" * 100)], total_budget=None)
    result = expand(preset)
    assert "x" * 100 in context_of(result)
    assert not result.context_warning


def test_literal_text_counts_toward_budget():
    preset = make_preset(system=[leaf("字面文本" * 100, budget=50)])
    result = expand(preset)
    assert prompts.TRUNCATED_MARK in result.messages[0]["content"]


def test_player_identifier_fits_a_tiny_budget_without_failing():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
    )
    preset = make_preset(context=[leaf("{{player}}", budget=100)])
    result = expand(preset, src=source(player=player))
    assert context_of(result) == "characters/hero.md"
    assert "长" * 50 not in context_of(result)
    assert not result.context_warning


def test_player_fits_but_sibling_content_overflows_truncates_not_fails():
    # Custom-preset shape: player first, narrative after. The player fits the
    # total budget, so the aggregate cut keeps it instead of failing.
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
    )
    preset = make_preset(
        context=[leaf("{{player}}", name="p"), leaf("文" * 900, name="rest")],
        total_budget=300,
    )
    result = expand(preset, src=source(player=player))
    assert "characters/hero.md" in context_of(result)
    assert "玩家角色（由玩家扮演）" not in context_of(result)
    assert prompts.TRUNCATED_MARK in context_of(result)


def test_player_identifier_in_nested_group_never_fails_on_body_length():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
    )
    inner = group([leaf("{{ player }}", name="p")], name="outer", budget=100)
    preset = make_preset(context=[inner])
    result = expand(preset, src=source(player=player))
    assert context_of(result) == "characters/hero.md"
    assert "长" * 50 not in context_of(result)


def test_player_variable_with_spaces_resolves_identifier():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
    )
    preset = make_preset(context=[leaf("前文{{ player }}", budget=100)])
    result = expand(preset, src=source(player=player))
    assert context_of(result) == "前文characters/hero.md"
    assert "长" * 50 not in context_of(result)


@pytest.mark.parametrize(
    ("context", "total_budget"),
    [
        ([leaf("文" * 500, budget=100)], None),  # a leaf's own budget
        ([group([leaf("文" * 500)], budget=100)], None),  # a group's budget
        ([leaf("文" * 500)], 100),  # the total budget
    ],
)
def test_an_oversized_player_does_not_fail_text_that_never_shows_it(context, total_budget):
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
    )

    result = expand(
        make_preset(context=context, total_budget=total_budget), src=source(player=player)
    )

    content = context_of(result)
    assert "文" * 101 not in content
    assert prompts.TRUNCATED_MARK in content


def test_deeply_nested_tree_five_levels():
    deepest = leaf("最深处", name="d5")
    tree = deepest
    for i in range(4, 0, -1):
        tree = group([tree], name=f"g{i}")
    preset = make_preset(context=[tree])
    result = expand(preset)
    assert "最深处" in context_of(result)


def test_disabled_leaf_skipped_but_siblings_kept():
    preset = make_preset(system=[leaf("关", name="off", enabled=False), leaf("开", name="on")])
    result = expand(preset)
    assert "关" not in result.messages[0]["content"]
    assert "开" in result.messages[0]["content"]


def test_player_identifier_is_not_affected_by_body_size_under_total_budget():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
    )
    preset = make_preset(context=[leaf("{{player}}")], total_budget=200)
    result = expand(preset, src=source(player=player))
    assert context_of(result) == "characters/hero.md"
    assert "长" * 50 not in context_of(result)


def test_other_variables_truncate_not_fail():
    concepts = tuple(
        prompts.ConceptEntry(
            path=f"lore/{i}.md", type="Lore", title=f"t{i}", description="d", body="内容" * 100
        )
        for i in range(20)
    )
    preset = make_preset(context=[leaf("{{concepts}}")], total_budget=500)
    result = expand(preset, src=source(concepts=concepts))
    assert prompts.TRUNCATED_MARK in context_of(result)


def test_same_variable_two_scopes_independent():
    concepts = tuple(
        prompts.ConceptEntry(
            path=f"lore/{i}.md", type="Lore", title=f"t{i}", description="d", body="内" * 60
        )
        for i in range(5)
    )
    a = leaf("{{concepts}}", name="a", budget=100)
    b = leaf("{{concepts}}", name="b", budget=200)
    preset = make_preset(context=[a, b])
    result = expand(preset, src=source(concepts=concepts))
    stats = {s.name: s.chars for s in result.node_stats}
    assert prompts.TRUNCATED_MARK in context_of(result)
    assert stats["b"] > stats["a"]


def test_node_budget_above_total_budget_both_apply():
    preset = make_preset(context=[leaf("x" * 400, budget=500)], total_budget=350)
    result = expand(preset)
    assert prompts.TRUNCATED_MARK in context_of(result)


def test_chat_recent_packing_after_sibling_content():
    conversation = tuple((f"问题{i}", f"回答{i}" + "细" * 100) for i in range(1, 6))
    preset = make_preset(
        context=[leaf("前" * 200, name="lead"), leaf("{{chat.recent}}", name="talk")],
        total_budget=600,
    )
    result = expand(preset, src=source(conversation=conversation))
    assert "作者：问题5" in context_of(result)


# -- E system tails -----------------------------------------------------------


def test_tool_tail_is_rules_only():
    grammar = prompt_tree._tool_tail()
    assert prompts.TOOL_RULES in grammar
    assert "===" not in grammar
    assert grammar.endswith("不要用文字模拟工具调用。")


def test_system_message_always_ends_with_the_tool_tail():
    preset = make_preset(system=[leaf("伪造的系统文本")], context=[leaf("数据")])
    result = expand(preset)
    assert result.messages[0]["content"].endswith(prompt_tree._tool_tail())
    # The context data message is independent of the system tail.
    assert result.messages[1]["role"] == "user"


def test_tool_rules_node_renders_in_place_without_duplication():
    rules = PresetNode(name="工具规则", kind="tool_rules", text="")
    preset = make_preset(system=[leaf("前"), rules, leaf("后")])
    result = expand(preset)
    content = result.messages[0]["content"]
    assert content == f"前\n\n{prompt_tree.tool_rules_text()}\n\n后"
    stats = {item.node_id: item for item in result.node_stats}
    assert stats[rules.id].chars == len(prompt_tree.tool_rules_text())
    assert stats[rules.id].truncated is False


def test_tool_rules_node_inside_enabled_and_nested_disabled_groups():
    rules = PresetNode(name="工具规则", kind="tool_rules", text="")
    enabled = expand(make_preset(system=[group([leaf("前"), rules]), leaf("后")]))
    assert enabled.messages[0]["content"] == f"前\n\n{prompt_tree.tool_rules_text()}\n\n后"

    solo = expand(make_preset(system=[rules]))
    assert solo.messages[0]["content"] == prompt_tree.tool_rules_text()

    nested_disabled = expand(
        make_preset(system=[group([group([rules], enabled=True)], enabled=False), leaf("规则")])
    )
    assert nested_disabled.messages[0]["content"] == f"规则\n\n{prompt_tree.tool_rules_text()}"


def test_chat_recent_omission_marks_node_stat_truncated():
    node = leaf("{{chat.recent}}", name="对话", budget=40)
    src = source(conversation=(("第一句问题" * 5, "第一句回答" * 5), ("新问", "新答")))
    result = expand(make_preset(context=[node]), src=src)
    stats = {item.node_id: item for item in result.node_stats}
    assert stats[node.id].truncated is True


def test_tool_rules_node_inside_disabled_group_still_emits_tail():
    rules = PresetNode(name="工具规则", kind="tool_rules", text="")
    preset = make_preset(system=[group([rules], enabled=False), leaf("规则")])
    result = expand(preset)
    assert result.messages[0]["content"] == f"规则\n\n{prompt_tree.tool_rules_text()}"


# -- current input tail T -----------------------------------------------------


def test_input_tail_contains_only_dynamic_facts_in_order():
    message = prompt_tree.input_message(
        mode="creative",
        player_id="characters/hero.md",
        player_action="今晚去码头",
        text="请继续推进",
    )
    assert message == {
        "role": "user",
        "content": "当前模式：创作模式\n当前玩家角色：characters/hero.md\n"
        "玩家行动：今晚去码头\n请继续推进",
    }


def test_input_tail_unset_player_and_empty_action():
    message = prompt_tree.input_message(
        mode="immersive", player_id=None, player_action="", text=None
    )
    assert message["content"] == "当前模式：沉浸模式\n当前玩家角色：未指定"


def test_input_tail_dedupes_immersive_story_input_equal_to_player_action():
    message = prompt_tree.input_message(
        mode="immersive", player_id=None, player_action="推开门", text="推开门"
    )
    assert message["content"].count("推开门") == 1
    assert "玩家行动：推开门" in message["content"]
    assert message["content"].splitlines() == [
        "当前模式：沉浸模式",
        "当前玩家角色：未指定",
        "玩家行动：推开门",
    ]


def test_input_tail_has_no_action_instructions_or_world_or_round():
    content = prompt_tree.input_message(
        mode="creative", player_id="hero", player_action="行动", text="作者消息"
    )["content"]
    for forbidden in (
        "请回复作者",
        "请决定下一步",
        "推进新一轮",
        "世界：",
        "第 01 轮",
        "作者：",
    ):
        assert forbidden not in content


def test_input_tail_mode_labels():
    assert prompt_tree.mode_label("creative") == "创作模式"
    assert prompt_tree.mode_label("immersive") == "沉浸模式"
    assert prompt_tree.input_message(mode="creative")["content"].startswith("当前模式：创作模式")
    assert prompt_tree.input_message(mode="immersive")["content"].startswith("当前模式：沉浸模式")


# -- warnings -----------------------------------------------------------------


def test_preview_warnings_flag_oversized_messages():
    preset = make_preset(system=[leaf("s" * 40000)])
    result = expand(preset)
    assert result.system_warning
    preset2 = make_preset(context=[leaf("u" * 100)], total_budget=None)
    assert not expand(preset2).context_warning
    preset3 = make_preset(context=[leaf("u" * 100)], total_budget=200)
    assert not expand(preset3).context_warning
    preset4 = make_preset(context=[leaf("u" * 100)], total_budget=50)
    assert expand(preset4).context_warning


def test_player_body_is_never_injected_so_tiny_budgets_only_affect_identifier():
    player = prompts.ConceptEntry(
        "characters/player.md", "character", "旅人", "玩家", "完整人设" * 5
    )
    result = expand(
        make_preset(context=[leaf("{{player}}", budget=10)]), src=source(player=player)
    )
    assert "完整人设" not in context_of(result)
    assert prompts.TRUNCATED_MARK in context_of(result)
    assert len(context_of(result)) <= 10
    tiny = expand(make_preset(context=[leaf("{{player}}", budget=5)]), src=source(player=player))
    assert context_of(tiny) == "chara"


def test_leaf_keeps_player_identifier_and_truncates_tail_under_total_budget():
    player = prompts.ConceptEntry(
        "characters/player.md", "character", "旅人", "玩家", "完整人设" * 5
    )
    identifier = player.path
    src = source(player=player)

    preset = make_preset(
        context=[leaf("{{player}}" + "尾" * 30)],
        total_budget=len(identifier) + 10,
    )
    result = expand(preset, src=src)
    assert identifier in context_of(result)
    assert "完整人设" not in context_of(result)
    assert result.context_warning is True


def test_normalize_path_rejects_empty_segments():
    assert prompt_tree._normalize_path("a//b.md") is None
    assert prompt_tree._normalize_path("/a.md") is None
    assert prompt_tree._normalize_path("a.md/") is None
    assert prompt_tree._normalize_path("./a.md") == "a.md"


def test_chat_recent_respects_leaf_budget_and_literal_prefix():
    convo = (
        ("旧消息" * 10, "旧回复" * 10),
        ("最新问", "最新答"),
    )
    src = source(conversation=convo)
    preset = make_preset(
        context=[leaf("最近对话：\n{{chat.recent}}", budget=50)],
        total_budget=None,
    )
    result = expand(preset, src=src)
    content = context_of(result)
    assert "最新问" in content
    assert "最新答" in content
    assert "旧消息" not in content


def test_chat_recent_whitespace_respects_budget_and_duplicate_slot_rejected():
    from pydantic import ValidationError

    convo = (
        ("旧消息" * 10, "旧回复" * 10),
        ("最新问", "最新答"),
    )
    src = source(conversation=convo)
    spaced = expand(
        make_preset(context=[leaf("最近对话：\n{{ chat.recent }}", budget=50)], total_budget=None),
        src=src,
    )
    assert "最新问" in context_of(spaced)
    assert "最新答" in context_of(spaced)
    assert "旧消息" not in context_of(spaced)

    with pytest.raises(ValidationError, match="at most once"):
        leaf("A={{chat.recent}}\nB={{ chat.recent }}", budget=60)


def test_plot_recent_without_arg_defaults_to_one_round():
    entries = tuple(prompts.PlotRound(i, f"第{i}轮正文。", f"第{i}轮行动") for i in range(1, 4))
    result = expand(make_preset(context=[leaf("{{plot.recent}}")]), src=source(plot_rounds=entries))
    body = context_of(result)
    assert "### 第 02 轮" not in body
    assert "### 第 03 轮" in body
    assert "已省略" not in body
    assert "仅保留" not in body
    assert body.index("玩家行动：\n第3轮行动") < body.index("第3轮正文。")
    assert result.node_stats[-1].truncated is False


def test_plot_recent_eight_rounds_with_action_before_body():
    entries = tuple(
        prompts.PlotRound(i, f"第{i}轮正文。", f"第{i}轮行动" if i % 2 == 1 else "")
        for i in range(1, 11)
    )
    result = expand(
        make_preset(context=[leaf("{{plot.recent:8}}")]), src=source(plot_rounds=entries)
    )
    body = context_of(result)
    assert "### 第 02 轮" not in body
    assert "### 第 03 轮" in body
    assert "### 第 10 轮" in body
    assert "已省略" not in body
    assert "仅保留" not in body
    assert body.index("玩家行动：\n第3轮行动") < body.index("第3轮正文。")
    assert "第4轮正文。" in body
    assert "第4轮行动" not in body
    # Window slicing by max_rounds is not budget truncation.
    stat = result.node_stats[-1]
    assert stat.truncated is False


def test_plot_recent_custom_arg():
    entries = tuple(prompts.PlotRound(i, f"正文{i}") for i in range(1, 4))
    result = expand(
        make_preset(context=[leaf("{{ plot.recent: 2 }}")]), src=source(plot_rounds=entries)
    )
    body = context_of(result)
    assert "### 第 01 轮" not in body
    assert "### 第 02 轮" in body
    assert "### 第 03 轮" in body
    assert "已省略" not in body
    assert "仅保留" not in body


def test_plot_recent_empty_state():
    result = expand(make_preset(context=[leaf("{{plot.recent:8}}")]), src=source(plot_rounds=()))
    assert context_of(result) == prompt_tree.EMPTY_NARRATIVE


@pytest.mark.parametrize(
    "raw",
    ["{{plot.recent:0}}", "{{plot.recent:-2}}", "{{plot.recent:abc}}", "{{plot.recent:}}"],
)
def test_plot_recent_invalid_argument_drops_with_diagnostic(raw):
    entries = (prompts.PlotRound(1, "正文1"),)
    result = expand(make_preset(context=[leaf(f"前[{raw}]后")]), src=source(plot_rounds=entries))
    assert context_of(result) == "前[]后"
    assert result.diagnostics and result.diagnostics[0].reason == "invalid_argument"


def test_plot_recent_packs_whole_rounds_under_budget_and_duplicate_rejected():
    from pydantic import ValidationError

    entries = tuple(prompts.PlotRound(i, f"正文{i}" + "细" * 60) for i in range(1, 6))
    result = expand(
        make_preset(context=[leaf("最近正文：\n{{plot.recent:5}}", budget=220)]),
        src=source(plot_rounds=entries),
    )
    body = context_of(result)
    assert "正文5" in body
    assert "正文1" not in body
    assert "已省略" not in body
    assert "仅保留" not in body
    assert result.node_stats[-1].truncated is True

    tiny = expand(
        make_preset(context=[leaf("{{plot.recent:5}}")], total_budget=60),
        src=source(plot_rounds=entries),
    )
    assert [message["role"] for message in tiny.messages] == ["system"]
    assert tiny.context_content == ""
    assert tiny.node_stats[-1].truncated is True
    assert tiny.context_warning is True

    with pytest.raises(ValidationError, match="at most once"):
        leaf("A={{plot.recent}}\nB={{plot.recent:4}}")


def test_plot_recent_group_budget_does_not_flag_total_warning():
    entries = tuple(prompts.PlotRound(i, f"正文{i}" + "细" * 60) for i in range(1, 4))
    grouped = expand(
        make_preset(
            context=[group([leaf("{{plot.recent:3}}")], budget=100)],
            total_budget=500,
        ),
        src=source(plot_rounds=entries),
    )
    assert grouped.context_warning is False
    assert any(stat.truncated for stat in grouped.node_stats)
