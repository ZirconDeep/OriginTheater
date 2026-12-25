"""The v3 event log: types, derivation and the story/director views."""

from __future__ import annotations

import json
from pathlib import Path

from server.world import attribution as att
from server.world import effects, git, node_link, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world import views as vw
from server.world.events import reader
from server.world.paths import DIRECTOR_LOG_FILE, NARRATIVE_FILE


def make_world(tmp_path: Path) -> Path:
    world = tmp_path / "world"
    world.mkdir()
    (world / "world.json").write_text(
        json.dumps({"schema_version": 1, "id": "w", "name": "雾港", "created_at": "t"}),
        encoding="utf-8",
    )
    (world / "index.md").write_text("# 索引\n", encoding="utf-8")
    git.init_repo(world)
    git.commit_paths(world, message="init: 初始化", line="main")
    return world


def append(world: Path, records: list[dict]) -> None:
    rounds.append_records(world, records[0]["round"], records)


def user(number: int = 1, *, channel: str = ev.CHANNEL_STORY, **kwargs) -> dict:
    base = dict(
        interaction_id="1" * 32,
        event_id="u" * 32,
        round_no=number,
        interaction_no=1,
        mode="creative",
        channel=channel,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    base.update(kwargs)
    return ev.user_event(**base)


def change_set(
    number: int = 1,
    *,
    event_id: str = "a" * 32,
    interaction_id: str = "1" * 32,
    files: list[dict] | None = None,
) -> dict:
    return ev.change_set_event(
        interaction_id=interaction_id,
        in_reply_to="u" * 32,
        event_id=event_id,
        round_no=number,
        mode="creative",
        step=0,
        files=files or [{"path": "lore/a.md", "op": "create", "content": "---\ntype: Lore\n---\n"}],
        before_sha256={},
    )


def test_event_type_accepts_only_current_version_lines():
    assert ev.event_type({"schema_version": 3, "event": "user"}) == "user"
    assert ev.event_type({"schema_version": 2, "event": "proposal"}) is None
    assert ev.event_type({"schema_version": 3, "event": "proposal"}) is None
    assert ev.event_type({"schema_version": "3", "event": "user"}) is None
    assert ev.event_type({"schema_version": True, "event": "user"}) is None


def test_validate_event_requires_the_fields_of_its_type():
    good = user()
    assert ev.validate_event(good) is True

    missing = dict(
        ev.failed_event(
            interaction_id="1" * 32,
            in_reply_to="u" * 32,
            round_no=1,
            mode="creative",
            phase="model",
            error={"cause": "model", "message": "x"},
        )
    )
    missing.pop("phase")
    assert ev.validate_event(missing) is False


def test_interaction_no_is_required_and_validated():
    good = user(interaction_no=2)
    assert ev.validate_event(good) is True
    for bad in (None, 0, -1, True, "2", 1.5):
        candidate = dict(good)
        candidate["interaction_no"] = bad
        assert ev.validate_event(candidate) is False
    old = dict(good)
    old.pop("interaction_no")
    assert ev.validate_event(old) is False


def test_next_interaction_no_uses_the_highest_stored_number_of_the_round(tmp_path: Path):
    world = make_world(tmp_path)
    assert ls.next_interaction_no(world, 1) == 1
    append(world, [user(interaction_id="a" * 32, interaction_no=1)])
    assert ls.next_interaction_no(world, 1) == 2
    append(world, [user(interaction_id="b" * 32, event_id="v" * 32, interaction_no=3)])
    assert ls.next_interaction_no(world, 1) == 4
    assert ls.next_interaction_no(world, 2) == 1


def test_read_events_skips_damaged_lines_and_legacy_rows(tmp_path: Path):
    world = make_world(tmp_path)
    path = rounds.director_log_path(world, 1)
    path.parent.mkdir(parents=True)
    legacy = json.dumps({"schema_version": 2, "event": "proposal"})
    path.write_text(legacy + "\n" + json.dumps(user()) + "\nnot json\n", encoding="utf-8")

    events = ev.read_events(world, 1)

    assert len(events) == 2
    assert ev.event_type(events[0]) is None
    assert ev.event_type(events[1]) == ev.USER


def test_damaged_lines_are_read_the_same_way_by_both_readers(tmp_path: Path):
    """Parsing and the log reader agree on which lines are events."""
    world = make_world(tmp_path)
    path = rounds.director_log_path(world, 1)
    path.parent.mkdir(parents=True)
    first, second = user(), user(event_id="e" * 32)
    saved_as_gbk = json.dumps({"event": "user", "text": "雾港"}, ensure_ascii=False).encode("gbk")
    data = b"\n".join(
        [
            json.dumps(first).encode("utf-8"),
            b"not json",
            saved_as_gbk,
            b"[1, 2]",
            b'"text"',
            b"",
            json.dumps(second).encode("utf-8"),
        ]
    )
    path.write_bytes(data)

    parsed = list(reader.parse_event_lines(data))

    assert [(number, event is None) for number, event in parsed] == [
        (1, False),
        (2, True),
        (3, True),
        (4, True),
        (5, True),
        (7, False),
    ]
    events = ev.read_events(world, 1)
    assert events == [first, second]


def test_open_interaction_needs_a_user_event(tmp_path: Path):
    world = make_world(tmp_path)
    assert ls.open_interaction(world) is None

    append(world, [user()])
    opened = ls.open_interaction(world)

    assert opened is not None
    assert opened.interaction_id == "1" * 32
    assert opened.round_no == 1
    assert opened.channel == ev.CHANNEL_STORY


def test_a_terminal_event_closes_the_interaction(tmp_path: Path):
    world = make_world(tmp_path)
    append(world, [user(), change_set()])
    assert ls.pending_change_set(world) is not None

    append(
        world,
        [
            ev.assistant_event(
                interaction_id="1" * 32,
                in_reply_to="u" * 32,
                round_no=1,
                mode="creative",
                text="完成",
                raw="完成",
            )
        ],
    )

    status = ls.status_snapshot(world)
    assert status.open is None
    assert status.pending_change_set is None


def test_cancelling_closes_a_pending_change_set(tmp_path: Path):
    """A failure after a change set ends it: no invisible pending state."""
    world = make_world(tmp_path)
    append(world, [user()])
    append(world, [change_set()])

    append(
        world,
        [
            ev.failed_event(
                interaction_id="1" * 32,
                in_reply_to="u" * 32,
                round_no=1,
                mode="creative",
                phase="cancelled",
                error={"cause": "cancelled", "message": "stopped"},
            )
        ],
    )

    assert ls.pending_change_set(world) is None
    assert ls.open_interaction(world) is None


def test_applied_net_effect_uses_the_approval_target(tmp_path: Path):
    """An approval names its change set through ``in_reply_to``, not its own id."""
    world = make_world(tmp_path)
    append(world, [user()])
    append(
        world,
        [
            change_set(
                event_id="a" * 32,
                files=[{"path": "lore/a.md", "op": "create", "content": "A"}],
            )
        ],
    )
    append(
        world,
        [
            change_set(
                event_id="b" * 32,
                files=[{"path": "lore/b.md", "op": "create", "content": "B"}],
            )
        ],
    )
    append(
        world,
        [
            ev.approved_event(
                interaction_id="1" * 32,
                change_set_id="a" * 32,
                round_no=1,
                step=0,
                files=[{"path": "lore/a.md", "op": "create"}],
            )
        ],
    )

    opened = ls.open_interaction(world)
    assert opened is not None
    applied = ls.applied_net_effect(opened.events)

    assert [file.path for file in applied] == ["lore/a.md"]
    assert ls.app_owned_paths(world).expected_hashes == {"lore/a.md": ev.text_sha256("A")}


def test_applied_net_effect_lets_a_later_change_set_override(tmp_path: Path):
    world = make_world(tmp_path)
    append(world, [user()])
    append(
        world,
        [
            change_set(
                event_id="a" * 32,
                files=[{"path": "lore/a.md", "op": "create", "content": "第一版"}],
            )
        ],
    )
    append(
        world,
        [
            change_set(
                event_id="b" * 32,
                files=[{"path": "lore/a.md", "op": "update", "content": "第二版"}],
            )
        ],
    )
    for change_set_id in ("a" * 32, "b" * 32):
        append(
            world,
            [
                ev.approved_event(
                    interaction_id="1" * 32,
                    change_set_id=change_set_id,
                    round_no=1,
                    step=0,
                    files=[{"path": "lore/a.md", "op": "update"}],
                )
            ],
        )

    opened = ls.open_interaction(world)
    assert opened is not None
    applied = ls.applied_net_effect(opened.events)

    assert len(applied) == 1
    assert applied[0].content == "第二版"


def test_status_scan_reparses_only_the_round_that_changed(tmp_path: Path):
    """The poll endpoint must not re-parse the whole library every 800 ms."""
    world = make_world(tmp_path)
    for number in range(1, 4):
        append(
            world,
            [
                ev.user_event(
                    interaction_no=1,
                    interaction_id=f"{number:032d}",
                    event_id=f"u{number:031d}",
                    round_no=number,
                    mode="creative",
                    channel=ev.CHANNEL_STORY,
                    kind=ev.KIND_CONTINUE,
                    text=None,
                )
            ],
        )
        append(
            world,
            [
                ev.assistant_event(
                    interaction_id=f"{number:032d}",
                    in_reply_to=f"u{number:031d}",
                    round_no=number,
                    mode="creative",
                    text="done",
                    raw="done",
                )
            ],
        )
    ls.status_snapshot(world)
    calls: list[int] = []
    original = reader.read_events

    def counting(dir_path: Path, number: int):
        calls.append(number)
        return original(dir_path, number)

    reader.read_events = counting
    try:
        ls.status_snapshot(world)
        assert calls == []
        # Appending to the last round re-parses only that round.
        append(
            world,
            [
                ev.user_event(
                    interaction_no=1,
                    interaction_id="9" * 32,
                    event_id="9" * 32,
                    round_no=3,
                    mode="creative",
                    channel=ev.CHANNEL_STORY,
                    kind=ev.KIND_CONTINUE,
                    text="新输入",
                )
            ],
        )
        opened = ls.open_interaction(world)
        assert opened is not None and opened.user["text"] == "新输入"
        assert calls == [3]
    finally:
        reader.read_events = original


def test_the_round_cache_never_serves_stale_events(tmp_path: Path):
    """A rewrite that does not go through the app is still picked up."""
    world = make_world(tmp_path)
    append(world, [user()])
    assert ls.open_interaction(world) is not None

    # Rewrite the log behind the app's back with a terminal event.
    path = rounds.director_log_path(world, 1)
    existing = path.read_text(encoding="utf-8")
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="关闭",
        raw="关闭",
    )
    path.write_text(existing + json.dumps(terminal, ensure_ascii=False) + "\n", encoding="utf-8")

    assert ls.open_interaction(world) is None


def test_a_large_round_is_cached_instead_of_reparsed(tmp_path: Path, monkeypatch):
    """A big log is the expensive one to parse, so it must stay cached."""
    world = make_world(tmp_path)
    path = rounds.director_log_path(world, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "x" * 400
    with path.open("w", encoding="utf-8") as handle:
        for index in range(22000):  # comfortably past the old 8 MB budget
            handle.write(
                json.dumps(
                    {
                        "schema_version": 3,
                        "event": "model_reply",
                        "at": "2026-01-01T00:00:00+00:00",
                        "event_id": f"e{index}",
                        "interaction_id": "1" * 32,
                        "seq": index,
                        "round": 1,
                        "step": 0,
                        "in_reply_to": "u" * 32,
                        "raw": body,
                        "text": body,
                        "generator": {},
                        "prompt": {},
                    }
                )
                + "\n"
            )
    assert path.stat().st_size > 8 * 1024 * 1024

    calls: list[int] = []
    original = reader.read_events

    def counting(world_dir: Path, number: int) -> list[dict]:
        calls.append(number)
        return original(world_dir, number)

    monkeypatch.setattr(reader, "read_events", counting)
    ev.invalidate_round_cache(world, 1)

    for _ in range(3):
        ls.status_snapshot(world)

    assert calls == [1]


def test_input_nodes_map_each_input_to_its_node(tmp_path: Path):
    world = make_world(tmp_path)
    event = user(interaction_id="a" * 32)
    append(world, [event])
    git.commit_paths(
        world,
        message=node_link.message("round-01: advance", event["interaction_id"]),
        line="main",
        paths=["plot/round-01"],
    )

    editable = att.input_nodes(world)

    assert [event["event_id"] for event in editable.values()] == ["u" * 32]


def test_input_nodes_ignore_uncommitted_and_unlinked_inputs(tmp_path: Path):
    world = make_world(tmp_path)
    event = user(interaction_id="a" * 32)
    append(world, [event])
    assert att.input_nodes(world) == {}

    git.commit_paths(world, message="round-01: advance", line="main", paths=["plot/round-01"])

    assert att.input_nodes(world) == {}


def test_input_nodes_skip_the_removed_world_channel(tmp_path: Path):
    """A legacy structured task is not replayable as text, so never editable."""
    world = make_world(tmp_path)
    legacy = user(
        interaction_id="a" * 32,
        event_id="w" * 32,
        channel="world",
        kind="world_update",
        text="补全",
    )
    append(world, [legacy])
    git.commit_paths(
        world,
        message=node_link.message("round-01: advance", legacy["interaction_id"]),
        line="main",
        paths=["plot/round-01"],
    )

    editable = att.input_nodes(world)

    assert editable == {}


def test_two_open_interactions_settle_the_newest_and_report_the_rest(tmp_path: Path):
    """Damage is recovered through the API, never by refusing every request.

    Two open interactions can only come from a hand-edited log or a second
    writer, so the newest is driven and the older ones are reported as
    abandoned work the cancel endpoint closes.
    """
    world = make_world(tmp_path)
    append(world, [user()])
    append(
        world,
        [
            ev.user_event(
                interaction_no=1,
                interaction_id="2" * 32,
                event_id="v" * 32,
                round_no=2,
                mode="creative",
                channel=ev.CHANNEL_STORY,
                kind=ev.KIND_CONTINUE,
                text=None,
            )
        ],
    )

    opened = ls.open_interaction(world)

    assert opened is not None
    assert opened.interaction_id == "2" * 32
    abandoned = ls.abandoned_interactions(world)
    assert [item.interaction_id for item in abandoned] == ["1" * 32]


def test_round_story_flow_mark_the_narrative_where_it_was_written(tmp_path: Path):
    world = make_world(tmp_path)
    narrative = rounds.round_relative_path(1, NARRATIVE_FILE)
    append(world, [user()])
    first = change_set(
        files=[{"path": "lore/a.md", "op": "create", "content": "x"}],
        event_id="a" * 32,
    )
    second = change_set(
        files=[{"path": narrative, "op": "create", "content": "正文"}],
        event_id="b" * 32,
    )
    append(world, [first])
    append(
        world,
        [
            ev.approved_event(
                interaction_id="1" * 32,
                change_set_id="a" * 32,
                round_no=1,
                step=0,
                files=[],
            )
        ],
    )
    append(world, [second])
    append(
        world,
        [
            ev.approved_event(
                interaction_id="1" * 32,
                change_set_id="b" * 32,
                round_no=1,
                step=0,
                files=[{"path": narrative, "op": "create"}],
            )
        ],
    )

    entries = vw.round_story_flow(world, 1)

    assert [entry["part"] for entry in entries] == ["input", "narrative"]
    assert entries[0]["status"] == "approved"
    mapped = vw.round_story_flow(world, 1, nodes={"1" * 32: "node-a"})
    assert [entry.get("node") for entry in mapped] == ["node-a", "node-a"]
    assert vw.round_story_flow(world, 1, nodes={})[0].get("node") is None


def test_round_story_flow_status_reports_the_terminal_state(tmp_path: Path):
    world = make_world(tmp_path)
    append(world, [user()])
    assert vw.round_story_flow(world, 1)[0]["status"] == "running"

    append(world, [change_set()])
    assert vw.round_story_flow(world, 1)[0]["status"] == "pending"

    append(
        world,
        [
            ev.failed_event(
                interaction_id="1" * 32,
                in_reply_to="u" * 32,
                round_no=1,
                mode="creative",
                phase="cancelled",
                error={"cause": "cancelled", "message": "x"},
            )
        ],
    )
    assert vw.round_story_flow(world, 1)[0]["status"] == "cancelled"


def test_app_owned_paths_tracks_net_hashes_of_approved_change_sets(tmp_path: Path):
    world = make_world(tmp_path)
    append(world, [user(), change_set()])

    owned = ls.app_owned_paths(world)

    assert owned.log == rounds.round_relative_path(1, DIRECTOR_LOG_FILE)
    assert owned.expected_hashes == {}

    append(
        world,
        [
            ev.approved_event(
                interaction_id="1" * 32,
                change_set_id="a" * 32,
                round_no=1,
                step=0,
                files=[{"path": "lore/a.md", "op": "create"}],
            )
        ],
    )

    owned = ls.app_owned_paths(world)
    assert owned.expected_hashes == {"lore/a.md": ev.text_sha256("---\ntype: Lore\n---\n")}


def test_app_owned_paths_is_empty_without_an_open_interaction(tmp_path: Path):
    world = make_world(tmp_path)
    append(world, [user(), change_set()])
    append(
        world,
        [
            ev.rejected_event(
                interaction_id="1" * 32,
                change_set_id="a" * 32,
                round_no=1,
            )
        ],
    )

    # A closed world owns no log/applied paths, but the target round's
    # player-action draft stays an app-owned, hash-free exemption.
    assert ls.app_owned_paths(world) == ev.AppOwned(draft="plot/round-01/player-action.md")


def test_director_text_exchanges_only_pair_a_request_with_an_assistant_reply(tmp_path: Path):
    world = make_world(tmp_path)
    append(world, [user(channel=ev.CHANNEL_DIRECTOR, text="讨论一下")])
    append(
        world,
        [
            ev.model_reply_event(
                interaction_id="1" * 32,
                in_reply_to="u" * 32,
                round_no=1,
                mode="creative",
                step=0,
                raw="工具轨迹",
                text="",
                generator={},
                prompt={},
            ),
            ev.assistant_event(
                interaction_id="1" * 32,
                in_reply_to="u" * 32,
                round_no=1,
                mode="creative",
                text="好",
                raw="好",
            ),
        ],
    )

    assert vw.director_text_exchanges(world, [1]) == [("讨论一下", "好")]


def test_a_tool_result_without_a_name_is_still_valid(tmp_path: Path):
    """``name`` is written but not required, so an older row is not dropped."""
    world = make_world(tmp_path)
    append(world, [user()])
    result = ev.tool_result_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        step=0,
        call_id="call-1",
        name="read",
        ok=True,
        summary="read characters/k.md",
    )
    result.pop("name")

    assert ev.validate_event(result) is True


def test_next_seq_is_one_past_the_highest_seq():
    events = [{"seq": 0}, {"seq": 7}, {"seq": 3}, {}]

    assert ls.next_seq(events) == 8
    assert ls.next_seq([]) == 1


def test_effects_helpers_are_shared_with_the_read_layer():
    """The read layer's hash helper and the effects module agree."""
    assert ev.text_sha256(None) is None
    assert ev.text_sha256("x") == effects.bytes_sha256(b"x")


def test_open_from_skips_incomplete_and_terminal_groups_and_chooses_newest():
    closed_user = user(interaction_id="a" * 32, event_id="a" * 32)
    closed = ev.assistant_event(
        interaction_id="a" * 32,
        in_reply_to="a" * 32,
        round_no=1,
        mode="creative",
        text="done",
        raw="done",
    )
    older = user(
        interaction_id="b" * 32,
        event_id="b" * 32,
        at="2026-01-01T00:00:00+00:00",
    )
    newer = user(
        interaction_id="c" * 32,
        event_id="c" * 32,
        at="2026-01-02T00:00:00+00:00",
    )
    grouped = {
        "a" * 32: [(1, closed_user), (1, closed)],
        "no-user": [(1, {"schema_version": 3, "event": "change_set", "event_id": "x"})],
        "b" * 32: [(1, older)],
        "c" * 32: [(1, newer)],
    }

    opened = ls._open_from(grouped)

    assert opened is not None
    assert opened.interaction_id == "c" * 32
    assert opened.events == (newer,)


def test_approved_change_sets_match_the_approval_target_not_its_own_id():
    change = change_set(interaction_id="i" * 32, event_id="c" * 32)
    approval = ev.approved_event(
        interaction_id="i" * 32,
        change_set_id="c" * 32,
        round_no=1,
        step=0,
        files=[{"path": "lore/a.md", "op": "create"}],
        event_id="d" * 32,
    )
    other = ev.approved_event(
        interaction_id="i" * 32,
        change_set_id="e" * 32,
        round_no=1,
        step=0,
        files=[{"path": "lore/a.md", "op": "create"}],
        event_id="f" * 32,
    )

    assert ls.approved_change_sets([change]) == []
    assert ls.approved_change_sets([approval, change]) == [change]
    assert ls.approved_change_sets([other, change]) == []


def test_interaction_status_covers_every_terminal_and_pending_branch():
    def event(name, **fields):
        return {"schema_version": 3, "event": name, **fields}

    change = event("change_set", event_id="c" * 32, in_reply_to="u" * 32)
    approved = event("approved", event_id="a" * 32, in_reply_to="c" * 32)
    rejected = event("rejected", event_id="r" * 32, in_reply_to="c" * 32)
    assistant = event("assistant", event_id="s" * 32)
    cancelled = event("failed", event_id="f" * 32, phase="cancelled")
    failed = event("failed", event_id="g" * 32, phase="model")

    assert vw._interaction_status([]) == "running"
    assert vw._interaction_status([change]) == "pending"
    assert vw._interaction_status([change, approved]) == "approved"
    assert vw._interaction_status([assistant]) == "replied"
    assert vw._interaction_status([rejected]) == "rejected"
    assert vw._interaction_status([cancelled]) == "cancelled"
    assert vw._interaction_status([failed]) == "failed"
    assert vw._interaction_status([change, rejected]) == "rejected"


def test_event_read_and_cache_propagate_non_missing_oserror(tmp_path: Path, monkeypatch):
    import pytest

    world = make_world(tmp_path)
    append(world, [user()])
    path = rounds.director_log_path(world, 1)
    ev.invalidate_round_cache(world, 1)

    orig_read_bytes = Path.read_bytes

    def fail_read(self: Path) -> bytes:
        if self == path:
            raise PermissionError("denied")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fail_read)
    with pytest.raises(PermissionError, match="denied"):
        ev.read_events(world, 1)

    orig_stat = Path.stat

    def fail_stat(self: Path, *args, **kwargs):
        if self == path:
            raise PermissionError("stat denied")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fail_stat)
    with pytest.raises(PermissionError, match="stat denied"):
        ev.round_events_cached(world, 1)
