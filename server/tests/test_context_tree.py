"""Tests for the context tree: T, history, round snapshots and player actions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import test_engine_loop as loop
from support import (
    client_for,
    commit_file,
    is_new_interaction,
    make_app,
    narrative_response,
    open_creative_world,
    open_world,
    run_state,
    start_and_wait,
    wait_until_idle,
    world_dir,
    write_call,
    write_credentials,
)

from server.engine import history, messages
from server.engine.interaction import LoopState, Request
from server.llm import prompt_tree
from server.llm.preset import HistoryNode, PresetNode, default_preset, preset_hash
from server.runtime.dirs import DataLayout
from server.world import commit, effects, files, git, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world.paths import NARRATIVE_FILE, PLAYER_ACTION_FILE


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    value = DataLayout(root=tmp_path / "data")
    value.ensure()
    write_credentials(value)
    return value


@pytest.fixture
def client(layout: DataLayout, tmp_path: Path):
    with client_for(make_app(layout, tmp_path)) as client:
        yield client


def _narrative_round(path: Path, number: int = 1) -> str:
    relative = rounds.round_relative_path(number, NARRATIVE_FILE)
    (path / relative).parent.mkdir(parents=True, exist_ok=True)
    (path / relative).write_text("正文\n", encoding="utf-8")
    return relative


def _action_path(number: int = 1) -> str:
    return rounds.round_relative_path(number, PLAYER_ACTION_FILE)


def _commit_record(
    interaction_id: str,
    number: int,
    *,
    index: int = 1,
    text: str = "问题",
    reply: str = "回答",
    terminal: str = "assistant",
    player: str | None = "hero",
    player_action: str | None = "行动",
) -> tuple[dict, ...]:
    user_id = f"u-{interaction_id}"
    records: list[dict] = [
        ev.user_event(
            interaction_no=index,
            interaction_id=interaction_id,
            event_id=user_id,
            round_no=number,
            mode="creative",
            channel=ev.CHANNEL_DIRECTOR,
            kind=ev.KIND_MESSAGE,
            text=text,
            player=player,
            player_action=player_action,
        ),
        ev.model_reply_event(
            interaction_id=interaction_id,
            in_reply_to=user_id,
            round_no=number,
            mode="creative",
            step=0,
            raw=reply,
            text=reply,
            generator={},
            prompt={},
            event_id=f"m-{interaction_id}",
        ),
    ]
    if terminal == "assistant":
        records.append(
            ev.assistant_event(
                interaction_id=interaction_id,
                in_reply_to=user_id,
                round_no=number,
                mode="creative",
                text=reply,
                raw=reply,
                event_id=f"a-{interaction_id}",
                seq=2,
            )
        )
    elif terminal == "rejected":
        records.append(
            ev.rejected_event(
                interaction_id=interaction_id,
                change_set_id=f"cs-{interaction_id}",
                round_no=number,
                event_id=f"r-{interaction_id}",
                seq=2,
            )
        )
    elif terminal == "cancelled":
        records.append(
            ev.failed_event(
                interaction_id=interaction_id,
                in_reply_to=user_id,
                round_no=number,
                mode="creative",
                phase="cancelled",
                error={"cause": "cancelled", "message": "cancelled"},
                event_id=f"f-{interaction_id}",
                seq=2,
            )
        )
    elif terminal == "failed":
        records.append(
            ev.failed_event(
                interaction_id=interaction_id,
                in_reply_to=user_id,
                round_no=number,
                mode="creative",
                phase="model",
                error={"cause": "model", "message": "boom"},
                event_id=f"f-{interaction_id}",
                seq=2,
            )
        )
    return tuple(records)


def _world_with_history(tmp_path: Path, *interactions: tuple[dict, ...]) -> Path:
    world = loop.make_world(tmp_path)
    records: tuple[dict, ...] = ()
    for interaction in interactions:
        records += interaction
    effects.stage_records(world, line="main", round_no=1, records=records)
    return world


# -- T rendering / user event snapshots --------------------------------------


def test_input_tail_dedupe_and_order():
    content = prompt_tree.input_content(
        mode="immersive", player_id="hero", player_action="推开门", text="推开门"
    )
    assert content == "当前模式：沉浸模式\n当前玩家角色：hero\n玩家行动：推开门"
    content = prompt_tree.input_content(
        mode="creative", player_id=None, player_action="推开门", text="请推进"
    )
    assert content == "当前模式：创作模式\n当前玩家角色：未指定\n玩家行动：推开门\n请推进"


def test_mode_label_rejects_unknown_mode():
    with pytest.raises(KeyError):
        prompt_tree.mode_label("unknown")
    with pytest.raises(KeyError):
        prompt_tree.mode_label("")


def test_cancelled_multi_tool_step_closes_unanswered_calls():
    user_id = "u-cancel"
    raw = json.dumps(
        {
            "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "read", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "write", "arguments": "{}"}},
            ],
        }
    )
    events = (
        ev.user_event(
            interaction_no=1,
            interaction_id="i-cancel",
            event_id=user_id,
            round_no=1,
            mode="creative",
            channel=ev.CHANNEL_DIRECTOR,
            kind=ev.KIND_MESSAGE,
            text="改设定",
            player="hero",
            player_action=None,
        ),
        ev.model_reply_event(
            interaction_id="i-cancel",
            in_reply_to=user_id,
            round_no=1,
            mode="creative",
            step=0,
            raw=raw,
            text="",
            generator={},
            prompt={},
            calls=[
                {"id": "c1", "name": "read", "arguments": "{}"},
                {"id": "c2", "name": "write", "arguments": "{}"},
            ],
            event_id="m-cancel",
        ),
        ev.tool_result_event(
            interaction_id="i-cancel",
            in_reply_to="m-cancel",
            round_no=1,
            step=0,
            call_id="c1",
            name="read",
            ok=True,
            summary="read ok",
            content="正文",
        ),
        ev.failed_event(
            interaction_id="i-cancel",
            in_reply_to=user_id,
            round_no=1,
            mode="creative",
            phase="cancelled",
            error={"cause": "cancelled", "message": "cancelled"},
            seq=2,
        ),
    )
    projected = history.project_interaction(events)
    assert [message["role"] for message in projected] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "user",
    ]
    assert projected[2] == {"role": "tool", "tool_call_id": "c1", "content": "正文"}
    assert projected[3] == {"role": "tool", "tool_call_id": "c2", "content": "cancelled"}
    assert '<engine_outcome status="cancelled">' in projected[4]["content"]


# -- history projection ------------------------------------------------------


def test_history_projection_is_t_plus_raw_replay_without_terminal_outcome():
    events = _commit_record("one", 1, text="旧问题", reply="旧回答")
    projected = history.project_interaction(events)
    assert [m["role"] for m in projected] == ["user", "assistant"]
    assert "旧问题" in projected[0]["content"]
    assert "玩家行动：行动" in projected[0]["content"]
    assert projected[1] == {"role": "assistant", "content": "旧回答"}
    # No synthetic outcome for a normal assistant terminal.
    assert not any("<engine_outcome" in m.get("content", "") for m in projected)


@pytest.mark.parametrize(
    ("terminal", "status"),
    [("rejected", "rejected"), ("cancelled", "cancelled"), ("failed", "failed")],
)
def test_non_assistant_terminals_append_a_distinct_synthetic_outcome(terminal, status):
    events = _commit_record("one", 1, reply="写到一半", terminal=terminal)
    projected = history.project_interaction(events)
    assert projected[-1]["role"] == "user"
    assert f'<engine_outcome status="{status}">' in projected[-1]["content"]
    assert "未应用的变更集没有生效" in projected[-1]["content"]
    # The synthetic message is not written to the log.
    assert all(ev.event_type(event) != "engine_outcome" for event in events)
    # And the projection is deterministic / never replayed as stored history.
    assert history.project_interaction(events) == projected


def test_history_projection_keeps_tool_and_change_set_feedback_but_not_user_event():
    user_id = "u-one"
    events = (
        ev.user_event(
            interaction_no=1,
            interaction_id="one",
            event_id=user_id,
            round_no=1,
            mode="creative",
            channel=ev.CHANNEL_DIRECTOR,
            kind=ev.KIND_MESSAGE,
            text="写",
            player="hero",
            player_action=None,
        ),
        ev.model_reply_event(
            interaction_id="one",
            in_reply_to=user_id,
            round_no=1,
            mode="creative",
            step=0,
            raw=json.dumps(
                {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "write", "arguments": "{}"},
                        }
                    ],
                }
            ),
            text="",
            generator={},
            prompt={},
            event_id="m-one",
            calls=[{"id": "c1", "name": "write", "arguments": "{}"}],
        ),
        ev.tool_result_event(
            interaction_id="one",
            in_reply_to="m-one",
            round_no=1,
            step=0,
            call_id="c1",
            name="write",
            ok=True,
            summary="ok",
            content="",
        ),
        ev.change_set_event(
            interaction_id="one",
            in_reply_to="m-one",
            round_no=1,
            mode="creative",
            step=0,
            event_id="cs-one",
            files=[{"path": "lore/a.md", "op": "create", "content": "x"}],
            before_sha256={"lore/a.md": None},
        ),
        ev.approved_event(
            interaction_id="one",
            change_set_id="cs-one",
            round_no=1,
            step=0,
            files=[{"path": "lore/a.md", "op": "create"}],
            auto=False,
            event_id="ap-one",
        ),
        ev.assistant_event(
            interaction_id="one",
            in_reply_to=user_id,
            round_no=1,
            mode="creative",
            text="完成",
            raw="完成",
            event_id="a-one",
            seq=3,
        ),
    )
    projected = history.project_interaction(events)
    assert [m["role"] for m in projected] == ["user", "assistant", "tool", "user"]
    # T is rebuilt once from the user event, never the stored user event itself.
    assert projected[0]["content"].startswith("当前模式：创作模式")
    assert projected[3]["content"].startswith('<change_set id="change-set-1" status="applied">')
    assert "lore/a.md" in projected[3]["content"]


# -- history selection / budget ----------------------------------------------


def _projections_and_costs(interactions):
    projections = [history.project_interaction(item) for item in interactions]
    return projections, [sum(history.message_chars(m) for m in p) for p in projections]


def test_history_budget_keeps_contiguous_newest_suffix_and_prepends_ephemeral_note(tmp_path):
    oldest = _commit_record("oldest", 1, index=1, text="最旧", reply="答一")
    middle = _commit_record("middle", 1, index=2, text="中间", reply="答二")
    newest = _commit_record("newest", 1, index=3, text="最新", reply="答三")
    world = _world_with_history(tmp_path, oldest, middle, newest)
    projections, costs = _projections_and_costs((oldest, middle, newest))

    # Exactly the newest interaction fits; the middle one would not.
    budget = costs[2] + 1
    node = HistoryNode(budget=budget)
    selected = history.select_history(node, world, round_no=1, exclude_interaction_id="current")
    assert selected.completed == 3
    assert selected.included == 1 and selected.evicted == 2
    assert selected.messages[0]["role"] == "user"
    assert "<engine_history_note>" in selected.messages[0]["content"]
    assert "2 条" in selected.messages[0]["content"]
    assert "plot/round-01/director.jsonl" not in selected.messages[0]["content"]
    assert selected.messages[1:] == projections[2]
    assert selected.chars == costs[2]

    allowed = history.select_history(
        HistoryNode(budget=budget, allow_director_log=True),
        world,
        round_no=1,
        exclude_interaction_id="current",
    )
    assert "plot/round-01/director.jsonl" in allowed.messages[0]["content"]

    # Ephemeral: not written to the log and recomputed on every request.
    assert all(
        "<engine_history_note>" not in str(event)
        for _index, event in ev.round_events_cached(world, 1)
    )
    again = history.select_history(node, world, round_no=1, exclude_interaction_id="current")
    assert again.messages == selected.messages
    # Next projection never treats the previous note as stored history.
    assert all("<engine_history_note>" not in str(m) for m in projections[2])


def test_history_selection_stops_at_the_first_too_large_interaction(tmp_path):
    oldest = _commit_record("oldest", 1, index=1, text="小", reply="小")
    middle = _commit_record("middle", 1, index=2, text="大" * 1000, reply="大" * 1000)
    newest = _commit_record("newest", 1, index=3, text="新", reply="新")
    world = _world_with_history(tmp_path, oldest, middle, newest)
    _, costs = _projections_and_costs((oldest, middle, newest))
    budget = costs[2] + costs[0]  # fits newest + oldest, but not the middle one
    selected = history.select_history(
        HistoryNode(budget=budget), world, round_no=1, exclude_interaction_id="current"
    )
    assert selected.included == 1 and selected.evicted == 2
    tails = [m for m in selected.messages if m["content"].startswith("当前模式：")]
    assert len(tails) == 1 and "新" in tails[0]["content"]
    assert all("大" not in m["content"] for m in selected.messages)
    assert all("小" not in m["content"] for m in selected.messages)


def test_history_newest_alone_too_large_leaves_only_the_note(tmp_path):
    events = _commit_record("one", 1, text="很长的输入" * 100, reply="很长的回答" * 100)
    world = _world_with_history(tmp_path, events)
    selected = history.select_history(
        HistoryNode(budget=10), world, round_no=1, exclude_interaction_id="current"
    )
    assert selected.included == 0 and selected.evicted == 1
    assert len(selected.messages) == 1
    assert "<engine_history_note>" in selected.messages[0]["content"]
    assert selected.chars == 0


def test_history_no_eviction_has_no_note_and_chronological_order(tmp_path):
    first = _commit_record("first", 1, index=1, text="一问", reply="一答")
    second = _commit_record("second", 1, index=2, text="二问", reply="二答")
    world = _world_with_history(tmp_path, first, second)
    selected = history.select_history(
        HistoryNode(budget=None), world, round_no=1, exclude_interaction_id="current"
    )
    assert selected.included == 2 and selected.evicted == 0
    assert not any("<engine_history_note>" in m["content"] for m in selected.messages)
    texts = [m["content"] for m in selected.messages]
    assert texts.index("一答") < texts.index("二答")


def test_history_disabled_and_current_interaction_excluded(tmp_path):
    first = _commit_record("first", 1, index=1)
    current = _commit_record("current", 1, index=2)[:1]  # open: no terminal
    world = _world_with_history(tmp_path, first, current)
    disabled = history.select_history(
        HistoryNode(enabled=False), world, round_no=1, exclude_interaction_id="current"
    )
    assert disabled.messages == []
    selected = history.select_history(
        HistoryNode(budget=None), world, round_no=1, exclude_interaction_id="current"
    )
    assert selected.completed == 1
    assert "current" not in str(selected.messages)


def test_history_budget_null_is_unlimited(tmp_path):
    events = _commit_record("one", 1, text="x" * 1000, reply="y" * 1000)
    world = _world_with_history(tmp_path, events)
    selected = history.select_history(
        HistoryNode(budget=None), world, round_no=1, exclude_interaction_id="current"
    )
    assert selected.included == 1 and selected.evicted == 0
    assert selected.chars > 2000


# -- round snapshot freeze ---------------------------------------------------


async def _chat(runner, ctx, number: int, text: str) -> None:
    runner.runs.begin(ctx.world_id)
    try:
        await runner.start_director_turn(ctx, round_no=number, user_text=text)
    finally:
        runner.runs.end(ctx.world_id)


async def test_resume_keeps_round_snapshot_prefix_and_tail_after_preset_and_world_changes(
    tmp_path: Path,
):
    world = loop.make_world(tmp_path)
    live = default_preset()
    edited = default_preset().model_copy(deep=True)
    edited.system.insert(0, PresetNode(name="变更后标记", text="变更后标记：新内容"))
    holder = {"preset": live}
    client = loop.ScriptedClient([lambda messages: loop.narrative(messages), "完成。"])
    runner = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=lambda: holder["preset"],
    )
    ctx = loop.make_context(world)
    await loop.generate(runner, ctx, trigger={"type": "continue", "text": None})
    pending = ls.pending_change_set(world)
    assert pending is not None
    loop.approve_pending(world, pending)

    # The preset and a world file change before the approval resume.
    holder["preset"] = edited
    (world / "characters" / "k.md").write_text(
        "---\ntype: Character\ntitle: 新康\ndescription: 改过\n---\n\n新正文\n",
        encoding="utf-8",
    )
    runner.runs.begin("world-1")
    await runner.resume(ctx, interaction_id=str(pending.change_set["interaction_id"]))
    runner.runs.end("world-1")

    first, resumed = client.calls[0], client.calls[-1]
    assert resumed[:3] == first[:3]
    assert "变更后标记" not in resumed[0]["content"]
    assert "变更后标记" not in resumed[1]["content"]


async def test_later_interaction_in_same_round_reuses_the_first_snapshot(tmp_path: Path):
    world = loop.make_world(tmp_path)
    live = default_preset()
    edited = default_preset().model_copy(deep=True)
    edited.system.insert(0, PresetNode(name="新规则", text="新规则：只在编辑后出现"))
    holder = {"preset": live}
    client = loop.ScriptedClient(["第一次回答。", "第二次回答。"])
    runner = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=lambda: holder["preset"],
    )
    ctx = loop.make_context(world)
    await _chat(runner, ctx, 1, "第一问")
    holder["preset"] = edited
    await _chat(runner, ctx, 1, "第二问")

    first, second = client.calls[0], client.calls[1]
    # Same round -> same frozen system/context prefix.
    assert second[0] == first[0]
    assert second[1] == first[1]
    assert "新规则" not in second[0]["content"]
    # History (first interaction) sits between context and the new T.
    assert second[2] == first[2]
    assert second[3]["content"] == "第一次回答。"
    assert second[4]["content"].startswith("当前模式：")
    assert "第二问" in second[4]["content"]


async def test_new_round_renders_a_fresh_prefix(tmp_path: Path):
    world = loop.make_world(tmp_path)
    live = default_preset()
    edited = default_preset().model_copy(deep=True)
    edited.system.insert(0, PresetNode(name="新规则", text="新规则：新轮次出现"))
    holder = {"preset": live}
    client = loop.ScriptedClient(
        [lambda messages: loop.narrative(messages), "完成。", "新轮回答。"]
    )
    runner = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=lambda: holder["preset"],
    )
    ctx = loop.make_context(world)
    await loop.generate(runner, ctx, trigger={"type": "continue", "text": None})
    pending = ls.pending_change_set(world)
    loop.approve_pending(world, pending)
    runner.runs.begin("world-1")
    await runner.resume(ctx, interaction_id=str(pending.change_set["interaction_id"]))
    runner.runs.end("world-1")

    holder["preset"] = edited
    await _chat(runner, ctx, 2, "第二轮")
    fresh = client.calls[-1]
    assert "新规则：新轮次出现" in fresh[0]["content"]
    # New round: no same-round history from round 1.
    assert [m["role"] for m in fresh[:3]] == ["system", "user", "user"]
    assert "当前模式：创作模式" in fresh[2]["content"]


def test_user_event_without_snapshots_or_with_bad_budget_raises(tmp_path: Path):
    from server.engine.assembly import Assembly, _snapshot_from_user_event
    from server.world.errors import WorldCorrupt

    world = loop.make_world(tmp_path)
    full = ev.user_event(
        interaction_no=1,
        interaction_id="old" * 8,
        event_id="u" * 32,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_DIRECTOR,
        kind=ev.KIND_MESSAGE,
        text="旧输入",
    )
    stripped = {
        key: value
        for key, value in full.items()
        if key not in ("system_snapshot", "context_snapshot", "history_enabled", "history_budget")
    }
    assert ev.validate_event(full) is True
    assert ev.validate_event(stripped) is False
    effects.stage_records(world, line="main", round_no=1, records=(stripped,))
    with pytest.raises(WorldCorrupt, match="Invalid v3 event"):
        ev.round_events_cached(world, 1)
    request = Request(
        ctx=loop.make_context(world),
        interaction_id="old" * 8,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_DIRECTOR,
        kind=ev.KIND_MESSAGE,
        text="旧输入",
        narrative_path=rounds.round_relative_path(1, NARRATIVE_FILE),
        user_event_id="u" * 32,
        resume=True,
    )
    with pytest.raises(WorldCorrupt, match="Invalid v3 event"):
        Assembly(loop.default_preset).assemble(request)
    with pytest.raises(KeyError):
        _snapshot_from_user_event(stripped)

    bad = dict(full, history_budget=0)
    assert ev.validate_event(bad) is False
    with pytest.raises(ValueError, match="history_budget"):
        _snapshot_from_user_event(bad)


def test_render_prefix_and_interaction_source_skip_unused_scans(
    tmp_path: Path, monkeypatch, layout
):
    from server.engine import sources
    from server.engine.assembly import Assembly
    from server.runtime import players as runtime_players

    world = loop.make_world(tmp_path)
    monkeypatch.setattr(
        sources,
        "concept_entries",
        lambda _world_dir: (_ for _ in ()).throw(AssertionError("should not scan concepts")),
    )
    monkeypatch.setattr(
        sources,
        "legacy_chat_exchanges",
        lambda _world_dir: (_ for _ in ()).throw(AssertionError("should not scan conversation")),
    )
    monkeypatch.setattr(
        sources,
        "player_character_entry",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not scan player")),
    )
    runtime_players.set_player(layout, "world-1", "characters/hero.md")
    frozen = sources.interaction_source(
        layout,
        "world-1",
        world,
        world_name="测试世界",
        include_player=False,
        include_chat_recent=False,
    )
    assert frozen.player is None
    assert frozen.player_id == "characters/hero.md"
    assert frozen.conversation == ()

    request = Request(
        ctx=loop.make_context(world),
        interaction_id="scan" * 8,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_DIRECTOR,
        kind=ev.KIND_MESSAGE,
        text="你好",
        narrative_path=rounds.round_relative_path(1, NARRATIVE_FILE),
        user_event_id="u" * 32,
    )
    snapshot = Assembly(loop.default_preset).render_prefix(request)
    assert snapshot.system.startswith("你是这个世界的叙事导演")


def test_invalid_preset_fails_synchronously_without_silent_202_or_draft_write(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, lambda _messages: "不应调用")) as client:
        world = open_world(client, layout)
        path = world_dir(layout, world)
        layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
        layout.preset_file.write_text(
            json.dumps({"schema_version": 1, "system": [], "user": []}), encoding="utf-8"
        )
        response = client.post(
            f"/api/worlds/{world['id']}/generations",
            json={"trigger": {"type": "player_action", "text": "推开门"}},
        )
        assert response.status_code == 422
        assert not (path / _action_path()).exists()
        assert ls.open_interaction(path) is None


def test_immersive_generate_without_credentials_does_not_write_draft(layout, tmp_path):
    from server.runtime import credentials as runtime_credentials
    from server.world import revision

    with client_for(make_app(layout, tmp_path, lambda _messages: "不应调用")) as client:
        world = open_world(client, layout)
        path = world_dir(layout, world)
        before_rev = revision.current(path)
        runtime_credentials.save_credentials(
            layout, runtime_credentials.CredentialsFile(active="", profiles={})
        )
        response = client.post(
            f"/api/worlds/{world['id']}/generations",
            json={"trigger": {"type": "player_action", "text": "推开门"}},
        )
        assert response.status_code == 503
        assert not (path / _action_path()).exists()
        assert revision.current(path) == before_rev


def test_second_narrative_change_set_in_same_interaction_does_not_refold_draft(layout, tmp_path):
    calls = {"n": 0}

    def responder(messages):
        calls["n"] += 1
        if calls["n"] == 1:
            return narrative_response(messages, body="第一稿正文")
        if calls["n"] == 2:
            return narrative_response(messages, body="第二稿正文")
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_creative_world(client, layout)[0]
        _draft(world["id"], client)

        first = start_and_wait(client, world["id"], "/director/messages")
        assert [(f["path"], f["op"]) for f in first["files"]] == [
            (rounds.round_relative_path(1, NARRATIVE_FILE), "create"),
            (_action_path(), "create"),
        ]
        approved = client.post(
            f"/api/worlds/{world['id']}/change-sets/{first['change_set_id']}/approve"
        )
        assert approved.status_code == 202
        second = wait_until_idle(client, world["id"])["pending_change_set"]
        assert second is not None
        assert [f["path"] for f in second["files"]] == [
            rounds.round_relative_path(1, NARRATIVE_FILE)
        ]


def test_tracked_player_action_folds_as_update(tmp_path):
    world = loop.make_world(tmp_path)
    action_path = _action_path()
    commit_file(world, action_path, "旧行动", "seed player action")
    (world / action_path).write_text("新行动", encoding="utf-8")
    narrative_op = ev.FileOp(
        path=rounds.round_relative_path(1, NARRATIVE_FILE), op="create", content="正文"
    )
    folded = effects.with_player_action(world, 1, (narrative_op,))
    assert folded[1] == ev.FileOp(path=action_path, op="update", content="新行动")


def test_creative_edit_input_on_story_node_returns_mode_blocked(layout, tmp_path):
    def responder(messages):
        if is_new_interaction(messages):
            return narrative_response(messages, body="第一轮正文")
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_world(client, layout)
        wid = world["id"]
        path = world_dir(layout, world)
        client.post(
            f"/api/worlds/{wid}/generations",
            json={"trigger": {"type": "player_action", "text": "推开门"}},
        )
        wait_until_idle(client, wid)
        story_node = git.ref_sha_at(path, "main")
        assert story_node is not None
        assert client.post(f"/api/worlds/{wid}/mode", json={"mode": "creative"}).status_code == 200
        response = client.post(
            f"/api/worlds/{wid}/history/edit-input",
            json={"node_sha": story_node, "text": "改写"},
        )
        assert response.status_code == 409
        assert response.json()["details"]["reason"] == "mode_blocked"


def test_edit_input_snapshot_failure_restores_tip_without_leaving_draft(layout, tmp_path):
    def responder(messages):
        if is_new_interaction(messages):
            return narrative_response(messages, body="第一轮正文")
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_world(client, layout)
        wid = world["id"]
        path = world_dir(layout, world)
        client.post(
            f"/api/worlds/{wid}/generations",
            json={"trigger": {"type": "player_action", "text": "推开门"}},
        )
        wait_until_idle(client, wid)
        tip = git.ref_sha_at(path, "main")
        assert tip is not None
        layout.preset_file.parent.mkdir(parents=True, exist_ok=True)
        layout.preset_file.write_text("{ broken", encoding="utf-8")
        response = client.post(
            f"/api/worlds/{wid}/history/edit-input", json={"node_sha": tip, "text": "新行动"}
        )
        assert response.status_code == 422
        assert git.ref_sha_at(path, "main") == tip
        assert git.worktree_changes(path).dirty == ()


def test_mid_round_player_pointer_switch_preserves_old_t_and_uses_new_t(layout, tmp_path):
    calls: list[list[dict]] = []

    def responder(messages):
        calls.append([dict(m) for m in messages])
        return "收到。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_creative_world(client, layout)[0]
        wid = world["id"]
        path = world_dir(layout, world)
        commit_file(
            path,
            "characters/a.md",
            "---\ntype: Character\ntitle: 甲\ndescription: A\n---\n\n甲\n",
            "add a",
        )
        commit_file(
            path,
            "characters/b.md",
            "---\ntype: Character\ntitle: 乙\ndescription: B\n---\n\n乙\n",
            "add b",
        )
        assert (
            client.post(
                f"/api/worlds/{wid}/player", json={"player_entity": "characters/a.md"}
            ).status_code
            == 200
        )
        client.post(f"/api/worlds/{wid}/director/messages", json={"text": "第一问"})
        wait_until_idle(client, wid)

        assert (
            client.post(
                f"/api/worlds/{wid}/player", json={"player_entity": "characters/b.md"}
            ).status_code
            == 200
        )
        client.post(f"/api/worlds/{wid}/director/messages", json={"text": "第二问"})
        wait_until_idle(client, wid)

    second = calls[-1]
    assert "当前玩家角色：characters/a.md" in second[2]["content"]
    assert "当前玩家角色：characters/b.md" in second[-1]["content"]


def test_failed_non_cancelled_terminal_closes_unanswered_calls_as_failed():
    user_id = "u-fail"
    raw = json.dumps(
        {
            "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "read", "arguments": "{}"}},
            ],
        }
    )
    events = (
        ev.user_event(
            interaction_no=1,
            interaction_id="i-fail",
            event_id=user_id,
            round_no=1,
            mode="creative",
            channel=ev.CHANNEL_DIRECTOR,
            kind=ev.KIND_MESSAGE,
            text="读文件",
            player=None,
            player_action=None,
        ),
        ev.model_reply_event(
            interaction_id="i-fail",
            in_reply_to=user_id,
            round_no=1,
            mode="creative",
            step=0,
            raw=raw,
            text="",
            generator={},
            prompt={},
            calls=[{"id": "c1", "name": "read", "arguments": "{}"}],
            event_id="m-fail",
        ),
        ev.failed_event(
            interaction_id="i-fail",
            in_reply_to=user_id,
            round_no=1,
            mode="creative",
            phase="model",
            error={"cause": "server", "message": "boom"},
            seq=2,
        ),
    )
    projected = history.project_interaction(events)
    assert projected[2] == {"role": "tool", "tool_call_id": "c1", "content": "failed"}
    assert '<engine_outcome status="failed">' in projected[3]["content"]


# -- unified prompt ----------------------------------------------------------


async def test_generate_and_chat_share_the_same_system_and_context(tmp_path: Path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = loop.make_world(tmp_path / "a")
    b = loop.make_world(tmp_path / "b")
    calls_a: list = []
    calls_b: list = []

    class Capture(loop.ScriptedClient):
        def __init__(self, replies, sink):
            super().__init__(replies)
            self.sink = sink

        async def complete(self, messages, *, tools=None):
            self.sink.append([dict(m) for m in messages])
            return await super().complete(messages, tools=tools)

    runner_a = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: Capture(["完成。"], calls_a),
        preset_loader=loop.default_preset,
    )
    runner_b = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: Capture(["完成。"], calls_b),
        preset_loader=loop.default_preset,
    )
    await loop.generate(
        runner_a,
        loop.make_context(a),
        trigger={"type": "continue", "text": None},
        mode="creative",
    )
    await _chat(runner_b, loop.make_context(b), 1, "聊聊")

    assert calls_a[0][0] == calls_b[0][0]  # system
    assert calls_a[0][1] == calls_b[0][1]  # context snapshot
    assert "当前模式：创作模式" in calls_a[0][2]["content"]
    assert "当前模式：创作模式" in calls_b[0][2]["content"]
    assert "聊聊" in calls_b[0][2]["content"]
    assert "请决定下一步" not in calls_a[0][2]["content"]
    assert "请回复作者" not in calls_b[0][2]["content"]


# -- player action API -------------------------------------------------------


def test_player_action_api_save_and_clear_draft_without_generating(client, layout):
    world = open_creative_world(client, layout)[0]
    path = world_dir(layout, world)
    wid = world["id"]

    assert client.get(f"/api/worlds/{wid}/player-action").json() == {"text": ""}
    saved = client.put(f"/api/worlds/{wid}/player-action", json={"text": "  今晚去码头  "})
    assert saved.status_code == 200
    assert saved.json() == {"text": "今晚去码头"}
    assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"
    assert client.get(f"/api/worlds/{wid}/player-action").json() == {"text": "今晚去码头"}
    # It is an uncommitted draft: no log, no node, no generation.
    assert not rounds.director_log_path(path, 1).exists()
    assert _action_path() in git.worktree_changes(path).dirty
    assert ls.open_interaction(path) is None

    cleared = client.put(f"/api/worlds/{wid}/player-action", json={"text": "  \n "})
    assert cleared.status_code == 200 and cleared.json() == {"text": ""}
    assert not (path / _action_path()).exists()
    assert client.get(f"/api/worlds/{wid}/player-action").json() == {"text": ""}


def test_player_action_api_is_refused_while_an_interaction_is_open(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, lambda _messages: "聊聊。")) as client:
        world = open_creative_world(client, layout)[0]
        started = client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "先聊"})
        assert started.status_code == 202
        wait_until_idle(client, world["id"])
        # The interaction has ended; start another that waits on a change set.
    with client_for(make_app(layout, tmp_path, narrative_response)) as client:
        started = client.post(
            f"/api/worlds/{world['id']}/director/messages", json={"text": "写正文"}
        )
        assert started.status_code == 202
        pending = wait_until_idle(client, world["id"])["pending_change_set"]
        assert pending is not None
        refused = client.put(f"/api/worlds/{world['id']}/player-action", json={"text": "不能改"})
        assert refused.status_code == 409
        assert refused.json()["details"]["reason"] == "pending"


def test_creative_generations_is_blocked_but_story_input_is_a_draft(client, layout):
    world = open_creative_world(client, layout)[0]
    path = world_dir(layout, world)
    response = client.post(
        f"/api/worlds/{world['id']}/generations",
        json={"trigger": {"type": "player_action", "text": "推开门"}},
    )
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "mode_blocked"
    assert not rounds.director_log_path(path, 1).exists()
    assert not (path / _action_path()).exists()

    saved = client.put(f"/api/worlds/{world['id']}/player-action", json={"text": "推开门"})
    assert saved.status_code == 200
    # Saving the story input does not generate either.
    assert not rounds.director_log_path(path, 1).exists()
    assert run_state(client, world["id"])["busy"] is False


def test_immersive_auto_trigger_writes_the_draft_and_dedupes_t(context_for_calls):
    client, calls, world, path = context_for_calls
    response = client.post(
        f"/api/worlds/{world['id']}/generations",
        json={"trigger": {"type": "player_action", "text": "推开门"}},
    )
    assert response.status_code == 202, response.text
    run = wait_until_idle(client, world["id"])
    assert run["last_failure"] is None
    first = calls[0]
    tail = first[-1]["content"]
    assert tail == "当前模式：沉浸模式\n当前玩家角色：未指定\n玩家行动：推开门"
    assert tail.count("推开门") == 1
    assert "请决定下一步" not in tail and "推进新一轮" not in tail
    assert [m["role"] for m in first[:3]] == ["system", "user", "user"]

    events = ev.read_events(path, 1)
    user = next(e for e in events if ev.event_type(e) == ev.USER)
    assert user["player_action"] == "推开门"
    assert user["player"] is None
    assert isinstance(user["system_snapshot"], str) and isinstance(user["context_snapshot"], str)
    # The narrative change set carried the draft into the same commit.
    assert (path / _action_path()).read_text(encoding="utf-8") == "推开门"
    assert git.worktree_changes(path).dirty == ()
    assert any(
        ev.event_type(e) == ev.APPROVED and _action_path() in [f["path"] for f in e["files"]]
        for e in events
    )


def test_immersive_empty_continue_keeps_existing_draft_as_the_snapshot(context_for_calls):
    client, calls, world, path = context_for_calls
    client.put(f"/api/worlds/{world['id']}/player-action", json={"text": "旧草稿"})
    response = client.post(
        f"/api/worlds/{world['id']}/generations", json={"trigger": {"type": "continue"}}
    )
    assert response.status_code == 202, response.text
    wait_until_idle(client, world["id"])
    tail = calls[0][-1]["content"]
    assert tail == "当前模式：沉浸模式\n当前玩家角色：未指定\n玩家行动：旧草稿"
    user = next(e for e in ev.read_events(path, 1) if ev.event_type(e) == ev.USER)
    assert user["player_action"] == "旧草稿"
    assert user["text"] is None


@pytest.fixture
def context_for_calls(layout, tmp_path):
    """An immersive world whose model writes one narrative then finishes."""
    calls: list[list[dict]] = []

    def responder(messages):
        calls.append([dict(m) for m in messages])
        if is_new_interaction(messages):
            return narrative_response(messages, body="正文")
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_world(client, layout)
        yield client, calls, world, world_dir(layout, world)


# -- player action commit semantics -----------------------------------------


def _draft(world_id: str, client, text: str = "今晚去码头") -> None:
    response = client.put(f"/api/worlds/{world_id}/player-action", json={"text": text})
    assert response.status_code == 200, response.text


def test_workspace_cleanliness_exempts_the_draft(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, lambda _messages: "聊聊。")) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        _draft(world["id"], client)
        assert _action_path() in git.worktree_changes(path).dirty
        assert commit.worktree_has_foreign_changes(path) is False
        # A creative director interaction is admitted despite the draft.
        response = client.post(
            f"/api/worlds/{world['id']}/director/messages", json={"text": "聊聊"}
        )
        assert response.status_code == 202, response.text
        wait_until_idle(client, world["id"])
        # The draft is still there, uncommitted, after a non-narrative interaction.
        assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"
        assert _action_path() in git.worktree_changes(path).dirty
        # An unrelated hand edit is still dirty.
        (path / "manual.txt").write_text("手改", encoding="utf-8")
        assert commit.worktree_has_foreign_changes(path) is True


def test_world_update_change_set_does_not_take_the_draft(layout, tmp_path):
    calls = {"n": 0}

    def responder(messages):
        calls["n"] += 1
        if is_new_interaction(messages):
            return write_call(
                "lore/tide.md",
                "---\ntype: Lore\ntitle: 潮汐\ndescription: 每日两次\n---\n\n海水上涨\n",
            )
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        _draft(world["id"], client)
        pending = start_and_wait(client, world["id"], "/director/messages")
        assert [f["path"] for f in pending["files"]] == ["lore/tide.md"]
        approve = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )
        assert approve.status_code == 202, approve.text
        wait_until_idle(client, world["id"])
        assert (path / "lore" / "tide.md").exists()
        assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"
        assert _action_path() in git.worktree_changes(path).dirty
        records = ev.read_events(path, 1)
        approvals = [e for e in records if ev.event_type(e) == ev.APPROVED]
        assert approvals
        assert all(f["path"] != _action_path() for f in approvals[-1]["files"])


def test_narrative_change_set_folds_the_draft_into_approval_and_commit(layout, tmp_path):
    calls = {"n": 0}

    def responder(messages):
        calls["n"] += 1
        if is_new_interaction(messages):
            return narrative_response(messages, body="第一轮正文")
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        _draft(world["id"], client)
        pending = start_and_wait(client, world["id"], "/director/messages")
        # The engine folded the draft into the change set the author sees.
        assert [f["path"] for f in pending["files"]] == [
            rounds.round_relative_path(1, NARRATIVE_FILE),
            _action_path(),
        ]
        assert pending["files"][1]["op"] == "create"
        assert pending["files"][1]["after"] == "今晚去码头"
        approve = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )
        assert approve.status_code == 202, approve.text
        records = ev.read_events(path, 1)
        approval = next(e for e in records if ev.event_type(e) == ev.APPROVED)
        paths = [f["path"] for f in approval["files"]]
        assert paths == [
            rounds.round_relative_path(1, NARRATIVE_FILE),
            _action_path(),
        ]
        wait_until_idle(client, world["id"])
        assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"
        assert git.worktree_changes(path).dirty == ()
        # The draft is part of the committed node.
        assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"


def test_rejected_narrative_change_set_leaves_the_draft_uncommitted(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        _draft(world["id"], client)
        pending = start_and_wait(client, world["id"], "/director/messages")
        response = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/reject"
        )
        assert response.status_code == 200, response.text
        assert not (path / rounds.round_relative_path(1, NARRATIVE_FILE)).exists()
        assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"
        assert _action_path() in git.worktree_changes(path).dirty
        assert ls.open_interaction(path) is None


def test_hand_edit_of_the_draft_while_pending_makes_approval_stale(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        _draft(world["id"], client)
        pending = start_and_wait(client, world["id"], "/director/messages")
        assert _action_path() in [f["path"] for f in pending["files"]]
        (path / _action_path()).write_text("外部手改", encoding="utf-8")
        response = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )
        assert response.status_code == 409
        assert response.json()["details"]["reason"] == "stale"
        assert _action_path() in response.json()["details"]["paths"]


def test_immersive_failed_generation_keeps_the_draft_uncommitted(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, lambda _messages: "只聊聊。")) as client:
        world = open_world(client, layout)
        path = world_dir(layout, world)
        response = client.post(
            f"/api/worlds/{world['id']}/generations",
            json={"trigger": {"type": "player_action", "text": "推开门"}},
        )
        assert response.status_code == 202, response.text
        state = wait_until_idle(client, world["id"])
        assert state["last_failure"] is not None
        assert state["last_failure"]["cause"] == "narrative_missing"
        assert not (path / rounds.round_relative_path(1, NARRATIVE_FILE)).exists()
        assert (path / _action_path()).read_text(encoding="utf-8") == "推开门"
        assert _action_path() in git.worktree_changes(path).dirty


def test_cancelled_narrative_change_set_leaves_the_draft_uncommitted(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, narrative_response)) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        _draft(world["id"], client)
        pending = start_and_wait(client, world["id"], "/director/messages")
        response = client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
        assert response.status_code == 200, response.text
        assert pending["change_set_id"]
        assert not (path / rounds.round_relative_path(1, NARRATIVE_FILE)).exists()
        assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"
        assert _action_path() in git.worktree_changes(path).dirty
        assert ls.open_interaction(path) is None


def test_model_tools_cannot_write_or_delete_player_action(tmp_path):
    world = loop.make_world(tmp_path)
    read_file = lambda relative: files.read_world_text(world, relative)  # noqa: E731
    effects_map: dict = {}
    label, warnings = files.apply_one(
        effects_map,
        files.FileWrite(path=_action_path(), content="改"),
        narrative_path=rounds.round_relative_path(1, NARRATIVE_FILE),
        read_file=read_file,
    )
    assert label is None and any("only the round narrative" in w for w in warnings)
    label, warnings = files.apply_one(
        effects_map,
        files.FileDelete(path=_action_path()),
        narrative_path=rounds.round_relative_path(1, NARRATIVE_FILE),
        read_file=read_file,
    )
    assert label is None and any("only concept files" in w for w in warnings)

    narrative = rounds.round_relative_path(1, NARRATIVE_FILE)
    action_only = (ev.FileOp(path=_action_path(), op="update", content="改"),)
    assert files.validate_ops(action_only, narrative_path=narrative) is not None
    with_narrative = (
        ev.FileOp(path=narrative, op="create", content="正文"),
        ev.FileOp(path=_action_path(), op="update", content="改"),
    )
    assert files.validate_ops(with_narrative, narrative_path=narrative) is None


# -- review regressions: frozen history/preset, legacy approvals, fidelity ---


def test_resume_uses_frozen_history_config_and_preset_identity(layout, tmp_path):
    calls: list[list[dict]] = []
    state = {"interactions": 0}

    def responder(messages):
        calls.append([dict(m) for m in messages])
        if is_new_interaction(messages):
            state["interactions"] += 1
            if state["interactions"] == 1:
                return "第一次回答。"
            return narrative_response(messages, body="正文")
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_creative_world(client, layout)[0]
        wid = world["id"]
        original = client.get("/api/prompts").json()
        original_hash = preset_hash(default_preset())
        original_id = original["preset"]["preset_id"]

        started = client.post(f"/api/worlds/{wid}/director/messages", json={"text": "先聊"})
        assert started.status_code == 202
        wait_until_idle(client, wid)

        started = client.post(f"/api/worlds/{wid}/director/messages", json={"text": "写正文"})
        assert started.status_code == 202
        pending = wait_until_idle(client, wid)["pending_change_set"]
        assert pending is not None
        initial = calls[1]  # second interaction's opening request

        # Editing the preset while the change set is pending changes neither
        # the round's frozen prefix/T, nor its history configuration/identity.
        edited = json.loads(json.dumps(original["preset"]))
        edited["system"].insert(
            0,
            {"id": "review-new-rule", "name": "编辑后规则", "text": "编辑后规则：新内容"},
        )
        edited["history"]["enabled"] = False
        edited["history"]["budget"] = 1
        assert client.put("/api/prompts", json=edited).status_code == 200

        approved = client.post(f"/api/worlds/{wid}/change-sets/{pending['change_set_id']}/approve")
        assert approved.status_code == 202, approved.text
        wait_until_idle(client, wid)

    resumed = calls[-1]
    assert resumed[:3] == initial[:3]
    assert "编辑后规则" not in resumed[0]["content"]
    # History still uses the round's frozen enabled/budget (it was enabled).
    assert any(
        message["role"] == "assistant" and message["content"] == "第一次回答。"
        for message in resumed
    )
    replies = [
        event
        for event in ev.read_events(world_dir(layout, world), 1)
        if ev.event_type(event) == ev.MODEL_REPLY
    ]
    assert replies[-1]["prompt"]["preset_id"] == original_id
    assert replies[-1]["prompt"]["preset_hash"] == original_hash


def test_round_history_config_is_frozen_on_the_user_event(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, lambda _messages: "聊聊。")) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        original = client.get("/api/prompts").json()
        original_hash = preset_hash(default_preset())
        client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "第一问"})
        wait_until_idle(client, world["id"])
        user = next(event for event in ev.read_events(path, 1) if ev.event_type(event) == ev.USER)
        assert user["history_enabled"] is True
        assert user["history_budget"] is None
        assert user["preset_id"] == original["preset"]["preset_id"]
        assert user["preset_hash"] == original_hash

        edited = json.loads(json.dumps(original["preset"]))
        edited["history"]["enabled"] = False
        edited["history"]["budget"] = 7
        assert client.put("/api/prompts", json=edited).status_code == 200
        client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "第二问"})
        wait_until_idle(client, world["id"])
        users = [event for event in ev.read_events(path, 1) if ev.event_type(event) == ev.USER]
        assert users[-1]["history_enabled"] is True
        assert users[-1]["history_budget"] is None
        assert users[-1]["preset_id"] == original["preset"]["preset_id"]
        assert users[-1]["preset_hash"] == original_hash


async def test_a_new_runner_reopens_with_the_stored_round_snapshots(tmp_path):
    world = loop.make_world(tmp_path)
    live = default_preset()
    edited = default_preset().model_copy(deep=True)
    edited.system.insert(0, PresetNode(name="重启后规则", text="重启后规则：新内容"))
    holder = {"preset": live}
    client1 = loop.ScriptedClient([lambda messages: loop.narrative(messages), "完成。"])
    runner1 = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: client1,
        preset_loader=lambda: holder["preset"],
    )
    ctx = loop.make_context(world)
    await loop.generate(runner1, ctx, trigger={"type": "continue", "text": None})
    pending = ls.pending_change_set(world)
    assert pending is not None
    loop.approve_pending(world, pending)

    holder["preset"] = edited
    client2 = loop.ScriptedClient(["完成。"])
    runner2 = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: client2,
        preset_loader=lambda: holder["preset"],
    )
    runner2.runs.begin("world-1")
    await runner2.resume(
        loop.make_context(world), interaction_id=str(pending.change_set["interaction_id"])
    )
    runner2.runs.end("world-1")

    assert client2.calls[0][:3] == client1.calls[0][:3]
    assert "重启后规则" not in client2.calls[0][0]["content"]


async def test_resume_uses_stored_snapshots_without_loading_the_current_preset(tmp_path):
    world = loop.make_world(tmp_path)
    client1 = loop.ScriptedClient([lambda messages: loop.narrative(messages), "完成。"])
    runner1 = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: client1,
        preset_loader=loop.default_preset,
    )
    ctx = loop.make_context(world)
    await loop.generate(runner1, ctx, trigger={"type": "continue", "text": None})
    pending = ls.pending_change_set(world)
    assert pending is not None
    loop.approve_pending(world, pending)

    def broken_loader():
        raise RuntimeError("the preset file is unreadable")

    client2 = loop.ScriptedClient(["完成。"])
    runner2 = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: client2,
        preset_loader=broken_loader,
    )
    runner2.runs.begin("world-1")
    await runner2.resume(
        loop.make_context(world), interaction_id=str(pending.change_set["interaction_id"])
    )
    runner2.runs.end("world-1")
    assert client2.calls[0][:3] == client1.calls[0][:3]


def test_draft_survives_multiple_change_sets_and_joins_only_the_narrative_one(layout, tmp_path):
    tide = "---\ntype: Lore\ntitle: 潮汐\ndescription: 每日两次\n---\n\n海水上涨\n"
    state = {"interactions": 0}

    def responder(messages):
        if is_new_interaction(messages):
            state["interactions"] += 1
            if state["interactions"] == 1:
                return write_call("lore/tide.md", tide)
            return narrative_response(messages, body="正文")
        applied = sum(
            1
            for message in messages
            if isinstance(message.get("content"), str)
            and message["content"].startswith('<change_set id="')
            and 'status="applied"' in message["content"]
        )
        if applied == 1:
            return narrative_response(messages, body="正文")
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        _draft(world["id"], client)

        first = start_and_wait(client, world["id"], "/director/messages")
        assert [entry["path"] for entry in first["files"]] == ["lore/tide.md"]
        client.post(f"/api/worlds/{world['id']}/change-sets/{first['change_set_id']}/approve")
        second = wait_until_idle(client, world["id"])["pending_change_set"]
        assert second is not None
        assert [entry["path"] for entry in second["files"]] == [
            rounds.round_relative_path(1, NARRATIVE_FILE),
            _action_path(),
        ]
        # After the world-only change set the draft is still an uncommitted draft.
        assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"
        assert _action_path() in git.worktree_changes(path).dirty

        client.post(f"/api/worlds/{world['id']}/change-sets/{second['change_set_id']}/approve")
        run = wait_until_idle(client, world["id"])
        assert run["last_failure"] is None

    assert git.worktree_changes(path).dirty == ()
    assert (path / "lore" / "tide.md").exists()
    assert rounds.narrative_path(path, 1).exists()
    assert (path / _action_path()).read_text(encoding="utf-8") == "今晚去码头"
    approvals = [event for event in ev.read_events(path, 1) if ev.event_type(event) == ev.APPROVED]
    assert [entry["path"] for entry in approvals[0]["files"]] == ["lore/tide.md"]
    assert [entry["path"] for entry in approvals[1]["files"]] == [
        rounds.round_relative_path(1, NARRATIVE_FILE),
        _action_path(),
    ]


def test_history_projection_preserves_raw_tool_call_arguments_and_tool_results():
    args = {"path": "lore/a.md", "content": "很长的内容" * 50}
    raw = json.dumps(
        {
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "write",
                        "arguments": json.dumps(args, ensure_ascii=False),
                    },
                }
            ],
        },
        ensure_ascii=False,
    )
    user_id = "u-raw"
    events = (
        ev.user_event(
            interaction_no=1,
            interaction_id="raw",
            event_id=user_id,
            round_no=1,
            mode="creative",
            channel=ev.CHANNEL_DIRECTOR,
            kind=ev.KIND_MESSAGE,
            text="写文件",
        ),
        ev.model_reply_event(
            interaction_id="raw",
            in_reply_to=user_id,
            round_no=1,
            mode="creative",
            step=0,
            raw=raw,
            text="",
            generator={},
            prompt={},
            event_id="m-raw",
            calls=[{"id": "call-1", "name": "write", "arguments": json.dumps(args)}],
        ),
        ev.tool_result_event(
            interaction_id="raw",
            in_reply_to="m-raw",
            round_no=1,
            step=0,
            call_id="call-1",
            name="write",
            ok=True,
            summary="写入完成",
            content="",
        ),
        ev.assistant_event(
            interaction_id="raw",
            in_reply_to=user_id,
            round_no=1,
            mode="creative",
            text="完成",
            raw="完成",
            event_id="a-raw",
            seq=2,
        ),
    )
    projected = history.project_interaction(events)
    state = LoopState(messages=[])
    messages.replay(events, state)
    assert projected[1:] == state.messages
    assistant = projected[1]
    assert assistant["tool_calls"][0]["function"]["arguments"] == json.dumps(
        args, ensure_ascii=False
    )
    assert projected[2] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": "写入完成",
    }


def test_draft_blocks_history_rollback(layout, tmp_path):
    with client_for(make_app(layout, tmp_path, lambda _messages: "聊聊。")) as client:
        world = open_creative_world(client, layout)[0]
        path = world_dir(layout, world)
        initial = git.ref_sha_at(path, "main")
        assert initial is not None
        commit_file(path, "plot/round-01/narrative.md", "一\n", "round-01: advance")
        _draft(world["id"], client)
        assert _action_path(2) in git.worktree_changes(path).dirty
        response = client.post(
            f"/api/worlds/{world['id']}/history/rollback", json={"node_sha": initial}
        )
        assert response.status_code == 409
        assert response.json()["details"]["reason"] == "workspace_dirty"


def test_new_round_request_is_only_system_context_and_t_with_latest_narrative(layout, tmp_path):
    calls: list[list[dict]] = []
    state = {"interactions": 0}

    def responder(messages):
        calls.append([dict(m) for m in messages])
        if is_new_interaction(messages):
            state["interactions"] += 1
            return narrative_response(messages, body=f"第{state['interactions']}轮正文")
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_creative_world(client, layout)[0]
        wid = world["id"]
        for _text in ("写第一轮", "写第二轮"):
            started = client.post(f"/api/worlds/{wid}/director/messages", json={"text": _text})
            assert started.status_code == 202
            pending = wait_until_idle(client, wid)["pending_change_set"]
            assert pending is not None
            approved = client.post(
                f"/api/worlds/{wid}/change-sets/{pending['change_set_id']}/approve"
            )
            assert approved.status_code == 202, approved.text
            wait_until_idle(client, wid)

        before = len(calls)
        started = client.post(f"/api/worlds/{wid}/director/messages", json={"text": "第三轮聊聊"})
        assert started.status_code == 202
        wait_until_idle(client, wid)

    fresh = calls[before]
    assert [message["role"] for message in fresh] == ["system", "user", "user"]
    assert "第1轮正文" in fresh[1]["content"]
    assert "第2轮正文" in fresh[1]["content"]
    assert fresh[1]["content"].index("第1轮正文") < fresh[1]["content"].index("第2轮正文")
    assert "第三轮聊聊" in fresh[2]["content"]


async def test_runner_respects_history_allow_director_log_snapshot(tmp_path):
    for allow, expected_ok in ((False, False), (True, True)):
        sub = tmp_path / ("allow" if allow else "deny")
        sub.mkdir()
        world = loop.make_world(sub)
        preset = default_preset().model_copy(deep=True)
        preset.history.allow_director_log = allow

        def reply_fn(messages):
            if any(m["role"] == "tool" for m in messages):
                return "完成。"
            return loop.native_reply(
                [("read", {"path": "plot/round-01/director.jsonl"})]
            )

        client = loop.ScriptedClient([reply_fn, "完成。"])
        runner = loop.GenerationRunner(
            loop.WorldLocks(),
            client_factory=lambda profile, c=client: c,
            preset_loader=lambda p=preset: p,
        )
        ctx = loop.make_context(world)
        await loop.generate(runner, ctx, trigger={"type": "continue", "text": None})
        tool_results = [
            e for e in loop.events_of(world) if ev.event_type(e) == ev.TOOL_RESULT
        ]
        assert len(tool_results) == 1
        assert tool_results[0]["ok"] is expected_ok
        if not expected_ok:
            assert tool_results[0]["error"] == "reading director.jsonl is disabled"


async def test_a_round_keeps_the_switch_it_started_with(tmp_path):
    world = loop.make_world(tmp_path)
    preset = default_preset().model_copy(deep=True)
    preset.history.allow_director_log = False
    client = loop.ScriptedClient(
        [
            loop.native_reply([("read", {"path": "plot/round-01/director.jsonl"})]),
            "完成。",
            loop.native_reply([("read", {"path": "plot/round-01/director.jsonl"})]),
            "完成。",
        ]
    )
    runner = loop.GenerationRunner(
        loop.WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=lambda: preset,
    )
    ctx = loop.make_context(world)
    await loop.generate(runner, ctx, trigger={"type": "continue", "text": None})

    # The author turns it on mid-round: the round keeps what it froze.
    preset.history.allow_director_log = True
    await loop.generate(runner, ctx, trigger={"type": "continue", "text": None})

    tool_results = [e for e in loop.events_of(world) if ev.event_type(e) == ev.TOOL_RESULT]
    assert [result["ok"] for result in tool_results] == [False, False]
    assert tool_results[1]["error"] == "reading director.jsonl is disabled"
