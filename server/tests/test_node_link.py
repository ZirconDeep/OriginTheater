"""The commit-message link from an interaction to its node."""

from __future__ import annotations

from pathlib import Path

import pytest

from server.runtime.dirs import DataLayout
from server.world import attribution as att
from server.world import effects, git, node_link, rounds
from server.world import events as ev
from server.world.skeleton import create_world, world_dir_name

INTERACTION = "a" * 32


@pytest.fixture
def world(tmp_path: Path) -> Path:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    identity = create_world(layout, "雾港")
    return layout.worlds / world_dir_name("雾港", identity.id)


def user_event(interaction_id: str = INTERACTION, event_id: str = "u" * 32) -> dict:
    return ev.user_event(
        interaction_no=1,
        interaction_id=interaction_id,
        event_id=event_id,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )


def commit_user(world: Path, interaction_id: str = INTERACTION) -> str:
    effects.stage_records(world, line="main", round_no=1, records=(user_event(interaction_id),))
    terminal = ev.rejected_event(
        interaction_id=interaction_id,
        change_set_id="d" * 32,
        round_no=1,
    )
    return effects.finalize_interaction(
        world,
        line="main",
        round_no=1,
        records=(terminal,),
        applied=(),
        require=None,
    )


def test_message_round_trips_through_the_final_trailer_only():
    message = node_link.message("round-01: advance", INTERACTION)
    assert message == f"round-01: advance\n\nInteraction-Id: {INTERACTION}"
    assert node_link.interaction_id_of(message + "\n") == INTERACTION


def test_subject_is_round_ordinal_and_user_input_only():
    assert node_link.subject(2, 3, "  帮我把\n酒馆老板\t加进来 ") == (
        "round-02 #3 · 帮我把 酒馆老板 加进来"
    )
    assert node_link.subject(2, 3, None) == "round-02 #3"
    assert node_link.subject(2, 3, " \n\t ") == "round-02 #3"
    text = "一" * 24
    assert node_link.subject(1, 1, text) == f"round-01 #1 · {text}"
    assert node_link.subject(1, 1, text + "二") == f"round-01 #1 · {text}…"
    assert node_link.subject(1, 1, "😀" * 25) == f"round-01 #1 · {'😀' * 24}…"
    assert node_link.subject(1, 1, "a\x00b") == "round-01 #1 · a b"
    with pytest.raises(ValueError):
        node_link.subject(1, None, "旧输入")  # type: ignore[arg-type]


def test_parser_rejects_everything_but_one_final_trailer_line():
    assert node_link.interaction_id_of("round-01: advance") is None
    assert node_link.interaction_id_of("mention\nInteraction-Id: " + INTERACTION) is None
    assert (
        node_link.interaction_id_of(
            "round-01: advance\n\nInteraction-Id: " + INTERACTION + "\nsecond line"
        )
        is None
    )
    assert (
        node_link.interaction_id_of("round-01: advance\n\nInteraction-Id: " + INTERACTION.upper())
        is None
    )
    assert node_link.interaction_id_of("round-01: advance\n\nInteraction-Id: not-an-id") is None
    assert (
        node_link.interaction_id_of(
            f"round-01: advance\n\nNote: something\nInteraction-Id: {INTERACTION}"
        )
        is None
    )


def test_message_rejects_bad_ids_and_blank_subjects():
    with pytest.raises(ValueError):
        node_link.message("round-01: advance", "a" * 31)
    with pytest.raises(ValueError):
        node_link.message("round-01: advance", INTERACTION.upper())
    with pytest.raises(ValueError):
        node_link.message(" \n ", INTERACTION)


def test_records_must_share_one_valid_interaction_id():
    record = {"interaction_id": INTERACTION}
    assert node_link.id_of_records([record, dict(record)]) == INTERACTION
    with pytest.raises(ValueError):
        node_link.id_of_records([])
    with pytest.raises(ValueError):
        node_link.id_of_records([{"event": "user"}])
    with pytest.raises(ValueError):
        node_link.id_of_records([record, {"interaction_id": "b" * 32}])


def test_manual_commits_without_a_valid_trailer_are_not_mapped(world: Path):
    assert att.interaction_nodes(world) == {}
    (world / "notes.md").write_text("手工", encoding="utf-8")
    git.commit_paths(world, message="手工提交", paths=["notes.md"])
    invalid = node_link.message("round-01: advance", INTERACTION).replace(INTERACTION, "not-an-id")
    (world / "notes.md").write_text("手工二", encoding="utf-8")
    git.commit_paths(world, message=invalid, paths=["notes.md"])
    assert att.interaction_nodes(world) == {}


def test_duplicate_interaction_ids_cancel_each_other_including_when_cached(world: Path):
    first = commit_user(world)
    assert att.interaction_nodes(world) == {INTERACTION: first}
    (world / "notes.md").write_text("另一个同名交互", encoding="utf-8")
    git.commit_paths(
        world,
        message=node_link.message("round-01: reject", INTERACTION),
        paths=["notes.md"],
    )
    assert att.interaction_nodes(world) == {}


def test_mapped_result_is_a_copy_and_survives_a_committed_log_rewrite(world: Path):
    sha = commit_user(world)
    mapping = att.interaction_nodes(world)
    mapping.clear()
    assert att.interaction_nodes(world) == {INTERACTION: sha}

    log = rounds.director_log_path(world, 1)
    log.write_text(log.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    git.commit_paths(world, message="手工改写日志", paths=["plot/round-01/director.jsonl"])
    assert att.interaction_nodes(world) == {INTERACTION: sha}


def test_same_line_reset_rebuilds_the_link_cache(world: Path):
    base = commit_user(world)
    other = commit_user(world, "b" * 32)
    assert set(att.interaction_nodes(world)) == {INTERACTION, "b" * 32}
    assert other != base

    git.checkout_line(world, "main", base)
    after = commit_user(world, "c" * 32)

    assert att.interaction_nodes(world) == {INTERACTION: base, "c" * 32: after}


def test_uncommitted_interaction_has_no_node(world: Path):
    effects.stage_records(world, line="main", round_no=1, records=(user_event(),))
    assert att.interaction_nodes(world) == {}
