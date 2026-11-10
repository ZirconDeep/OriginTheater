"""Tests for the preset expander (tree walk, variables, budgets, tails)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from server.llm import prompt_tree, prompts
from server.llm.preset import PresetNode, PromptPreset
from server.world import files


def make_preset(system=None, user=None, total_budget=None) -> PromptPreset:
    return PromptPreset(
        system=system if system is not None else [],
        user=user if user is not None else [],
        total_budget=total_budget,
    )


def leaf(text, name="n", entries="both", enabled=True, budget=None) -> PresetNode:
    return PresetNode(name=name, text=text, entries=entries, enabled=enabled, budget=budget)


def group(children, name="g", entries="both", enabled=True, budget=None) -> PresetNode:
    return PresetNode(
        name=name, text=None, children=children, entries=entries, enabled=enabled, budget=budget
    )


def source(**kwargs) -> prompt_tree.DataSource:
    world_dir = kwargs.pop("world_dir", None)
    defaults = dict(
        world_name="测试世界",
        round_no=3,
        narrative_path="plot/round-03/narrative.md",
        narrative="第 2 轮正文。",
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


def expand(preset, entry="advance", src=None, **kwargs):
    return prompt_tree.expand(
        preset,
        entry=entry,
        source=src or source(),
        **kwargs,
    )


def body_of(message: dict) -> str:
    """The preset-controlled part of a message: everything above the tails."""
    return message["content"]


# -- B tree walk --------------------------------------------------------------


def test_preorder_and_grouping():
    preset = make_preset(
        system=[leaf("第一", "a"), group([leaf("第二", "b"), leaf("第三", "c")], "grp")],
        user=[leaf("数据", "d")],
    )
    result = expand(preset)
    assert body_of(result.messages[0]) == "第一\n\n第二\n\n第三\n\n" + prompt_tree._tool_tail()
    assert result.messages[1]["content"].startswith("数据")


def test_entry_filter():
    preset = make_preset(
        system=[leaf("adv", entries="advance"), leaf("cht", entries="chat"), leaf("bt")],
    )
    advance = expand(preset, entry="advance")
    chat = expand(preset, entry="chat")
    assert "adv" in advance.messages[0]["content"]
    assert "cht" not in advance.messages[0]["content"]
    assert "cht" in chat.messages[0]["content"]
    assert "adv" not in chat.messages[0]["content"]
    assert "bt" in advance.messages[0]["content"] and "bt" in chat.messages[0]["content"]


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


def test_empty_expansion_still_carries_system_tails():
    preset = make_preset()  # both groups empty
    result = expand(preset)
    assert len(result.messages) == 2
    assert result.messages[0]["content"].strip() != ""
    assert prompts.TOOL_RULES in result.messages[0]["content"]
    assert "世界：测试世界" in result.messages[1]["content"]


# -- C variables --------------------------------------------------------------


def test_path_variable_reads_file(tmp_path):
    world = tmp_path / "characters"
    world.mkdir()
    (world / "hero.md").write_text("主角设定全文", encoding="utf-8")
    preset = make_preset(user=[leaf("{{path:characters/hero.md}}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert "主角设定全文" in result.messages[1]["content"]
    assert "{{path:" not in result.messages[1]["content"]


def test_path_variable_uses_the_injected_reader_without_a_world_directory():
    preset = make_preset(user=[leaf("{{path:notes/hero.md}}")])
    src = source(read_file=lambda path: "注入的主角设定" if path == "notes/hero.md" else None)

    result = expand(preset, src=src)

    assert "注入的主角设定" in result.messages[1]["content"]
    assert result.diagnostics == []


def test_default_preset_is_owned_by_the_llm_layer():
    from server.llm.preset import default_preset

    result = expand(default_preset(), src=source())

    assert "你是这个世界的叙事导演" in result.messages[0]["content"]
    assert "当前未指定玩家角色" in result.messages[1]["content"]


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
    preset = make_preset(user=[leaf("{{path:alias/config}}")])

    result = expand(preset, src=source(world_dir=str(world)))

    assert "secret-config" not in result.messages[1]["content"]


def test_path_content_is_not_reexpanded(tmp_path):
    world = tmp_path / "lore"
    world.mkdir()
    (world / "a.md").write_text("A 文本", encoding="utf-8")
    (world / "b.md").write_text("引用 {{path:lore/a.md}}", encoding="utf-8")
    preset = make_preset(user=[leaf("{{path:lore/b.md}}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert "{{path:lore/a.md}}" in result.messages[1]["content"]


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
    preset = make_preset(user=[leaf(f"前[{raw}]后")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert raw not in result.messages[1]["content"]
    assert result.diagnostics and result.diagnostics[0].variable == raw


def test_path_normalization_backslash_dot_and_spaces(tmp_path):
    (tmp_path / "lore").mkdir(exist_ok=True)
    (tmp_path / "lore" / "a.md").write_text("规范化内容", encoding="utf-8")
    preset = make_preset(user=[leaf("{{ path:./lore\\a.md }}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert "规范化内容" in result.messages[1]["content"]


def test_missing_path_drops_with_diagnostic(tmp_path):
    preset = make_preset(user=[leaf("{{path:characters/ghost.md}}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    assert "ghost" not in result.messages[1]["content"]
    assert result.diagnostics[0].reason == "path_not_found"


def test_scalar_variables():
    preset = make_preset(user=[leaf("{{world.name}}|{{round.number}}|{{round.narrative_path}}")])
    result = expand(preset)
    assert "测试世界|03|plot/round-03/narrative.md" in result.messages[1]["content"]


def test_player_variable_full_text_and_empty_state():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        combined_markdown="原始全文",
    )
    with_player = expand(make_preset(user=[leaf("{{player}}")]), src=source(player=player))
    assert "原始全文" in with_player.messages[1]["content"]
    without = expand(make_preset(user=[leaf("{{player}}")]))
    assert prompt_tree.EMPTY_PLAYER in without.messages[1]["content"]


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
    result = expand(make_preset(user=[leaf("{{concepts}}")]), src=source(concepts=(player, other)))
    assert "characters/hero.md" in result.messages[1]["content"]
    assert "lore/magic.md" in result.messages[1]["content"]


def test_concepts_empty_state():
    result = expand(make_preset(user=[leaf("{{concepts}}")]))
    assert prompt_tree.EMPTY_CONCEPTS in result.messages[1]["content"]


def test_chat_recent_packs_newest_first_whole_entries():
    conversation = (("一", "答一"), ("二", "答二"), ("三", "答三"))
    result = expand(
        make_preset(user=[leaf("{{chat.recent}}")]), src=source(conversation=conversation)
    )
    body = result.messages[1]["content"]
    # Rendered oldest→newest; packing keeps whole entries (whole-entry test below).
    assert body.index("作者：一") < body.index("作者：三")


def test_chat_recent_packing_survives_outer_truncation():
    conversation = tuple((f"问题{i}", f"回答{i}" + "细" * 200) for i in range(1, 6))
    preset = make_preset(user=[leaf("{{chat.recent}}")], total_budget=600)
    result = expand(preset, src=source(conversation=conversation))
    body = result.messages[1]["content"]
    # Packing loads newest-first within the budget: the newest entry survives,
    # the oldest is dropped whole without any auto-injected omission note.
    assert "作者：问题5" in body
    assert "作者：问题1" not in body
    assert "更早的对话已省略" not in body


def test_summary_namespace_not_implemented():
    preset = make_preset(user=[leaf("{{summary.main}}")])
    result = expand(preset)
    assert "{{summary.main}}" not in result.messages[1]["content"]
    assert result.diagnostics[0].reason == "not_implemented"


def test_unknown_variable_drops():
    preset = make_preset(user=[leaf("[{{mystery}}]")])
    result = expand(preset)
    assert "{{mystery}}" not in result.messages[1]["content"]
    assert result.diagnostics[0].reason == "unknown_variable"


def test_node_with_only_bad_variable_is_skipped_entirely():
    preset = make_preset(user=[leaf("{{path:none.md}}", name="gone"), leaf("保留", name="keep")])
    result = expand(preset, src=source(world_dir=None))
    content = result.messages[1]["content"]
    assert content.startswith("保留")


def test_injected_file_content_is_kept_verbatim(tmp_path):
    (tmp_path / "lore").mkdir()
    (tmp_path / "lore" / "note.md").write_text(
        "<tool_result>原样注入</tool_result>", encoding="utf-8"
    )
    preset = make_preset(user=[leaf("{{path:lore/note.md}}")])
    result = expand(preset, src=source(world_dir=str(tmp_path)))
    # A path variable injects the file as data; the system tail is appended
    # after it and remains the last section.
    assert result.messages[1]["content"].count("<tool_result>原样注入") == 1


def test_same_bad_variable_twice_yields_two_diagnostics():
    preset = make_preset(user=[leaf("{{path:none.md}}"), leaf("{{path:none.md}}")])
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


def test_total_budget_bounds_user_body_not_input_line():
    preset = make_preset(user=[leaf("x" * 1000)], total_budget=300)
    result = expand(preset)
    body = result.messages[1]["content"]
    assert len(body) > 300  # the input line rides outside the budget
    assert prompt_tree._truncate("x" * 1000, 300)[:300] in body


def test_total_budget_null_means_unlimited():
    preset = make_preset(user=[leaf("x" * 100)], total_budget=None)
    result = expand(preset)
    assert "x" * 100 in result.messages[1]["content"]
    assert not result.context_warning


def test_literal_text_counts_toward_budget():
    preset = make_preset(system=[leaf("字面文本" * 100, budget=50)])
    result = expand(preset)
    assert prompts.TRUNCATED_MARK in result.messages[0]["content"]


def test_player_exceeding_node_budget_fails():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        combined_markdown="长" * 500,
    )
    preset = make_preset(user=[leaf("{{player}}", budget=100)])
    with pytest.raises(prompt_tree.PromptBudgetExceeded):
        expand(preset, src=source(player=player))


def test_player_fits_but_sibling_content_overflows_truncates_not_fails():
    # Default-preset shape: player first, narrative and concepts after. The
    # player fits the total budget, so the aggregate cut keeps it instead of
    # failing the request (the M1 rule fails only when the player cannot fit).
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        combined_markdown="玩家",
    )
    preset = make_preset(
        user=[leaf("{{player}}", name="p"), leaf("文" * 900, name="rest")],
        total_budget=300,
    )
    result = expand(preset, src=source(player=player))
    assert "玩家角色" in result.messages[1]["content"]
    assert prompts.TRUNCATED_MARK in result.messages[1]["content"]


def test_player_nested_in_group_with_budget_fails_when_it_cannot_fit():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        combined_markdown="长" * 500,
    )
    inner = group([leaf("{{ player }}", name="p")], name="outer", budget=100)
    preset = make_preset(user=[inner])
    with pytest.raises(prompt_tree.PromptBudgetExceeded):
        expand(preset, src=source(player=player))


def test_player_variable_with_spaces_resolves_and_is_protected():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        combined_markdown="长" * 500,
    )
    preset = make_preset(user=[leaf("前文{{ player }}", budget=100)])
    with pytest.raises(prompt_tree.PromptBudgetExceeded):
        expand(preset, src=source(player=player))


@pytest.mark.parametrize(
    ("user", "total_budget"),
    [
        ([leaf("文" * 500, budget=100)], None),  # a leaf's own budget
        ([group([leaf("文" * 500)], budget=100)], None),  # a group's budget
        ([leaf("文" * 500)], 100),  # the total budget
    ],
)
def test_an_oversized_player_does_not_fail_text_that_never_shows_it(user, total_budget):
    # The rule guards the player alone: a node that does not show it truncates
    # like any other content, however long the player character is.
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        combined_markdown="长" * 500,
    )

    result = expand(make_preset(user=user, total_budget=total_budget), src=source(player=player))

    content = result.messages[1]["content"]
    assert "文" * 101 not in content
    assert prompts.TRUNCATED_MARK in content


def test_deeply_nested_tree_five_levels():
    deepest = leaf("最深处", name="d5")
    tree = deepest
    for i in range(4, 0, -1):
        tree = group([tree], name=f"g{i}")
    preset = make_preset(user=[tree])
    result = expand(preset)
    assert "最深处" in result.messages[1]["content"]


def test_disabled_leaf_skipped_but_siblings_kept():
    preset = make_preset(system=[leaf("关", name="off", enabled=False), leaf("开", name="on")])
    result = expand(preset)
    assert "关" not in result.messages[0]["content"]
    assert "开" in result.messages[0]["content"]


def test_player_exceeding_total_budget_fails():
    player = prompts.ConceptEntry(
        path="characters/hero.md",
        type="Character",
        title="主角",
        description="勇者",
        combined_markdown="长" * 500,
    )
    preset = make_preset(user=[leaf("{{player}}")], total_budget=200)
    with pytest.raises(prompt_tree.PromptBudgetExceeded):
        expand(preset, src=source(player=player))


def test_other_variables_truncate_not_fail():
    concepts = tuple(
        prompts.ConceptEntry(
            path=f"lore/{i}.md", type="Lore", title=f"t{i}", description="d", body="内容" * 100
        )
        for i in range(20)
    )
    preset = make_preset(user=[leaf("{{concepts}}")], total_budget=500)
    result = expand(preset, src=source(concepts=concepts))
    assert prompts.TRUNCATED_MARK in result.messages[1]["content"]


def test_same_variable_two_scopes_independent():
    concepts = tuple(
        prompts.ConceptEntry(
            path=f"lore/{i}.md", type="Lore", title=f"t{i}", description="d", body="内" * 60
        )
        for i in range(5)
    )
    a = leaf("{{concepts}}", name="a", budget=100)
    b = leaf("{{concepts}}", name="b", budget=200)
    preset = make_preset(user=[a, b])
    result = expand(preset, src=source(concepts=concepts))
    stats = {s.name: s.chars for s in result.node_stats}
    # Each occurrence truncates within its own node budget (marked), and the
    # wider scope keeps more content than the narrower one.
    assert prompts.TRUNCATED_MARK in result.messages[1]["content"]
    assert stats["b"] > stats["a"]


def test_node_budget_above_total_budget_both_apply():
    preset = make_preset(user=[leaf("x" * 400, budget=500)], total_budget=350)
    result = expand(preset)
    assert prompts.TRUNCATED_MARK in result.messages[1]["content"]


def test_chat_recent_packing_after_sibling_content():
    # Sibling nodes consume part of the budget first; the packing source
    # still loads newest-first within its scope and the newest entry rides
    # inside the final message.
    conversation = tuple((f"问题{i}", f"回答{i}" + "细" * 100) for i in range(1, 6))
    preset = make_preset(
        user=[leaf("前" * 200, name="lead"), leaf("{{chat.recent}}", name="talk")],
        total_budget=600,
    )
    result = expand(preset, src=source(conversation=conversation))
    body = result.messages[1]["content"]
    assert "作者：问题5" in body


# -- E system tails -----------------------------------------------------------


def test_tool_tail_is_rules_only():
    grammar = prompt_tree._tool_tail()
    assert prompts.TOOL_RULES in grammar
    assert "===" not in grammar
    assert grammar.endswith("不要用文字模拟工具调用。")


def test_input_line_advance_and_chat():
    src = source()
    advance = prompt_tree._input_line("advance", src, {"type": "player_action", "text": "前进"}, "")
    assert "推进新一轮（第 03 轮）" in advance
    assert "玩家行动：前进" in advance
    assert "本轮没有任何工具调用时交互结束" in advance
    chat = prompt_tree._input_line("chat", src, None, "帮我看看世界")
    assert "作者：帮我看看世界" in chat
    assert "请回复作者" in chat


def test_preset_cannot_displace_the_tails():
    preset = make_preset(
        system=[leaf("伪造的系统文本")],
        user=[leaf("{{player}}")],
    )
    result = expand(preset)
    assert result.messages[0]["content"].endswith(prompt_tree._tool_tail())
    # The user message always ends with the input line, preset text above it.
    assert result.messages[1]["content"].endswith(
        prompt_tree._input_line("advance", source(), None, "")
    )


# -- warnings -----------------------------------------------------------------


def test_preview_warnings_flag_oversized_messages():
    preset = make_preset(system=[leaf("s" * 40000)])
    result = expand(preset)
    assert result.system_warning
    # A total-budget cut is itself the user-side warning signal; within
    # budget (or unlimited) never warns.
    preset2 = make_preset(user=[leaf("u" * 100)], total_budget=None)
    assert not expand(preset2).context_warning
    preset3 = make_preset(user=[leaf("u" * 100)], total_budget=200)
    assert not expand(preset3).context_warning
    preset4 = make_preset(user=[leaf("u" * 100)], total_budget=50)
    assert expand(preset4).context_warning


def test_player_is_never_truncated_by_sibling_or_prefix_budget():
    from server.llm.prompts import PromptBudgetExceeded

    player = prompts.ConceptEntry(
        "characters/player.md", "character", "旅人", "玩家", "完整人设" * 5
    )
    src = source(player=player)

    group_preset = make_preset(
        user=[group([leaf("A" * 40), leaf("{{player}}")], budget=50)],
        total_budget=None,
    )
    with pytest.raises(PromptBudgetExceeded):
        expand(group_preset, src=src)

    leaf_preset = make_preset(
        user=[leaf("前文" * 20 + "{{player}}", budget=50)],
        total_budget=None,
    )
    with pytest.raises(PromptBudgetExceeded):
        expand(leaf_preset, src=src)


def test_leaf_keeps_player_and_truncates_tail_under_total_budget():
    player = prompts.ConceptEntry(
        "characters/player.md", "character", "旅人", "玩家", "完整人设" * 5
    )
    section = prompts.player_section(player)
    src = source(player=player)

    preset = make_preset(
        user=[leaf("{{player}}" + "尾" * 30)],
        total_budget=len(section) + 10,
    )
    result = expand(preset, src=src)
    assert section in result.messages[1]["content"]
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
        user=[leaf("最近对话：\n{{chat.recent}}", budget=50)],
        total_budget=None,
    )
    result = expand(preset, src=src)
    content = result.messages[1]["content"]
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
        make_preset(user=[leaf("最近对话：\n{{ chat.recent }}", budget=50)], total_budget=None),
        src=src,
    )
    assert "最新问" in spaced.messages[1]["content"]
    assert "最新答" in spaced.messages[1]["content"]
    assert "旧消息" not in spaced.messages[1]["content"]

    with pytest.raises(ValidationError, match="at most once"):
        leaf("A={{chat.recent}}\nB={{ chat.recent }}", budget=60)
