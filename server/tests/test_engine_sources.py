"""Contract tests for the interaction data-source assembly (engine.sources).

The preview and the live loop compose the same ``DataSource`` through
``sources.data_source``; these tests pin the gathering itself so a data
source added to one path cannot silently miss the other.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.engine import sources
from server.llm import prompts
from server.runtime import players as runtime_players
from server.runtime.dirs import DataLayout
from server.tests.support import LORE, commit_file, make_app, open_world, world_dir
from server.world import effects, git, rounds
from server.world import events as ev
from server.world.paths import DIRECTOR_LOG_FILE


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


@pytest.fixture
def client(layout: DataLayout, tmp_path: Path) -> TestClient:
    with TestClient(make_app(layout, tmp_path)) as test_client:
        yield test_client


def test_player_entry_reads_the_designated_entity(client, layout):
    world = open_world(client, layout, player=True)

    entry = sources.player_character_entry(layout, world_dir(layout, world), world["id"])

    assert entry is not None
    assert entry.path == "characters/player.md"
    assert entry.type == "Character"
    assert entry.entity == "characters/player.md"
    assert "人设" in entry.body


def test_player_entry_joins_the_members_of_a_multi_file_entity(client, layout):
    world = open_world(client, layout)
    path = world_dir(layout, world)
    commit_file(
        path,
        "characters/sovereign.md",
        "---\ntype: Character\ntitle: 主君\ndescription: 玩家扮演\nentity: 君主\n---\n\n人设正文\n",
        "add the character",
    )
    commit_file(
        path,
        "lore/blade.md",
        "---\ntype: Lore\ntitle: 佩剑\ndescription: 随身之物\nentity: 君主\n---\n\n剑的来历\n",
        "add the blade lore",
    )
    runtime_players.set_player(layout, world["id"], "君主")

    entry = sources.player_character_entry(layout, path, world["id"])

    assert entry is not None
    assert entry.path == "君主"
    assert entry.type == "Character"
    assert entry.title == "主君"
    assert entry.body == "人设正文\n\n剑的来历"


def test_player_entry_degrades_when_the_entity_is_gone_or_not_a_character(client, layout):
    world = open_world(client, layout)
    path = world_dir(layout, world)

    # A designated entity that does not exist reads as unset.
    runtime_players.set_player(layout, world["id"], "不存在的实体")
    assert sources.player_character_entry(layout, path, world["id"]) is None

    # An entity without a Character member is equally unset.
    commit_file(
        path,
        "lore/ghost.md",
        "---\ntype: Lore\ntitle: 幽灵\ndescription: 无角色\nentity: 幽灵\n---\n\n无\n",
        "add a characterless entity",
    )
    runtime_players.set_player(layout, world["id"], "幽灵")
    assert sources.player_character_entry(layout, path, world["id"]) is None


def test_narrative_target_advances_past_effective_rounds(client, layout):
    world = open_world(client, layout)
    path = world_dir(layout, world)

    assert sources.narrative_target(path) == (1, "plot/round-01/narrative.md")
    assert sources.plot_rounds(path) == ()

    commit_file(path, "plot/round-02/narrative.md", "正文\n", "round 2")

    assert sources.narrative_target(path) == (3, "plot/round-03/narrative.md")
    assert sources.plot_rounds(path) == (prompts.PlotRound(2, "正文\n", ""),)


def test_conversation_snapshot_is_empty_on_a_fresh_world(client, layout):
    world = open_world(client, layout)

    assert sources.legacy_chat_exchanges(world_dir(layout, world)) == ()


def test_data_source_reads_concepts_player_and_narrative(client, layout):
    world = open_world(client, layout, player=True)
    path = world_dir(layout, world)
    commit_file(path, "lore/city.md", LORE, "add lore")
    narrative = "---\ntitle: 第一章\n---\n\n旧雾散去。\n"
    commit_file(path, "plot/round-01/narrative.md", narrative, "round 1")

    number, narrative_path = sources.narrative_target(path)
    source = sources.data_source(
        world_name="雾港",
        world_dir=path,
        round_no=number,
        narrative_path=narrative_path,
        player=sources.player_character_entry(layout, path, world["id"]),
        conversation=sources.legacy_chat_exchanges(path),
    )

    assert {concept.path for concept in source.concepts} == {
        "characters/player.md",
        "lore/city.md",
    }
    assert source.player is not None
    assert source.plot_rounds == (prompts.PlotRound(1, "旧雾散去。\n", ""),)
    assert source.round_no == 2
    assert source.narrative_path == "plot/round-02/narrative.md"
    assert source.conversation == ()
    assert source.read_file is not None
    assert source.read_file("lore/city.md") == LORE
    assert source.read_file("../outside.md") is None


def test_data_source_skips_plot_rounds_when_disabled(client, layout):
    world = open_world(client, layout)
    path = world_dir(layout, world)
    commit_file(path, "plot/round-01/narrative.md", "第一轮正文\n", "round 1")

    source = sources.data_source(
        world_name="雾港",
        world_dir=path,
        round_no=2,
        narrative_path="plot/round-02/narrative.md",
        include_plot_recent=False,
    )

    assert source.plot_rounds == ()


def test_interaction_source_freezes_the_round_and_player(client, layout):
    world = open_world(client, layout, player=True)
    path = world_dir(layout, world)
    commit_file(path, "plot/round-01/narrative.md", "第一轮正文\n", "round 1")

    source = sources.interaction_source(
        layout,
        world["id"],
        path,
        world_name="雾港",
        include_player=True,
    )

    assert source.world_name == "雾港"
    assert source.round_no == 2
    assert source.narrative_path == "plot/round-02/narrative.md"
    assert source.player is not None
    assert source.player.path == "characters/player.md"
    assert source.player_id == "characters/player.md"
    assert source.conversation == ()


def test_interaction_source_chat_projection_is_available_to_custom_presets(client, layout):
    world = open_world(client, layout)
    path = world_dir(layout, world)
    commit_file(path, "plot/round-01/narrative.md", "第一轮正文\n", "round 1")
    records = (
        ev.user_event(
            interaction_no=1,
            interaction_id="chat-1",
            event_id="user-1",
            round_no=1,
            mode="creative",
            channel=ev.CHANNEL_DIRECTOR,
            kind=ev.KIND_MESSAGE,
            text="旧问题",
        ),
        ev.assistant_event(
            interaction_id="chat-1",
            in_reply_to="user-1",
            round_no=1,
            mode="creative",
            text="旧回答",
            raw="旧回答",
            event_id="assistant-1",
            seq=1,
        ),
    )
    effects.stage_records(path, line="main", round_no=1, records=records)
    git.commit_paths(
        path,
        message="round-01: reply",
        line="main",
        paths=[rounds.round_relative_path(1, DIRECTOR_LOG_FILE)],
    )

    frozen = sources.interaction_source(
        layout, world["id"], path, world_name="雾港", include_chat_recent=True
    )
    assert frozen.conversation == (("旧问题", "旧回答"),)

    effects.stage_records(
        path,
        line="main",
        round_no=2,
        records=(
            ev.user_event(
                interaction_no=1,
                interaction_id="chat-2",
                event_id="user-2",
                round_no=2,
                mode="creative",
                channel=ev.CHANNEL_DIRECTOR,
                kind=ev.KIND_MESSAGE,
                text="新问题",
            ),
        ),
    )
    assert frozen.conversation == (("旧问题", "旧回答"),)


def test_plot_rounds_returns_completed_rounds_with_their_own_player_actions(client, layout):
    world = open_world(client, layout)
    path = world_dir(layout, world)
    commit_file(path, "plot/round-01/narrative.md", "第一轮正文\n", "round 1")
    commit_file(path, "plot/round-01/player-action.md", "第一轮行动", "round 1 action")
    commit_file(path, "plot/round-02/narrative.md", "第二轮正文\n", "round 2")
    # A draft for the next unfinished round must not leak into plot_rounds.
    commit_file(path, "plot/round-03/player-action.md", "下一轮行动", "round 3 draft")

    entries = sources.plot_rounds(path)

    assert entries == (
        prompts.PlotRound(1, "第一轮正文\n", "第一轮行动"),
        prompts.PlotRound(2, "第二轮正文\n", ""),
    )


def test_plot_rounds_skips_unreadable_non_utf8_narrative(client, layout):
    world = open_world(client, layout)
    path = world_dir(layout, world)
    commit_file(path, "plot/round-01/narrative.md", "第一轮正文\n", "round 1")
    bad = path / "plot" / "round-02" / "narrative.md"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(b"\xff\xfe\x00invalid")
    commit_file(path, "plot/round-03/narrative.md", "第三轮正文\n", "round 3")

    entries = sources.plot_rounds(path)

    assert entries == (
        prompts.PlotRound(1, "第一轮正文\n", ""),
        prompts.PlotRound(3, "第三轮正文\n", ""),
    )


def test_data_source_without_a_world_reads_empty(layout):
    source = sources.data_source(
        world_name="",
        world_dir=None,
        round_no=1,
        narrative_path="plot/round-01/narrative.md",
    )

    assert source.plot_rounds == ()
    assert source.concepts == ()
    assert source.conversation == ()
    assert source.player is None
    assert source.read_file is None


def test_player_character_entry_combines_yaml_character_and_md_lore(client, layout):
    world = open_world(client, layout)
    path = world_dir(layout, world)
    commit_file(
        path,
        "characters/role_a.yaml",
        "type: Character\nentity: role_a\ntitle: 角色甲\n",
        "add yaml character",
    )
    commit_file(
        path,
        "lore/role_a.md",
        "---\ntype: Lore\ntitle: 背景\ndescription: 角色背景\nentity: role_a\n---\n\n补充设定。\n",
        "add md lore",
    )

    entry = sources.player_character_entry(layout, path, world["id"], entity_id="role_a")

    assert entry is not None
    assert entry.path == "role_a"
    assert entry.type == "Character"
    assert entry.title == "角色甲"
    assert entry.description == ""
    assert "type: Character" in entry.body
    assert "补充设定。" in entry.body
