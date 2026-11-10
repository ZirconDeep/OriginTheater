"""Cross-change-set path identity and filesystem alias regressions."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from server.runtime.dirs import DataLayout
from server.world import effects, git, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world.events import reader
from server.world.paths import path_key, same_file_path
from server.world.skeleton import create_world, world_dir_name


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    value = DataLayout(root=tmp_path / "data")
    value.ensure()
    return value


@pytest.fixture
def world(layout: DataLayout) -> Path:
    identity = create_world(layout, "雾港")
    return layout.worlds / world_dir_name("雾港", identity.id)


def concept(body: str) -> str:
    return f"---\ntype: Character\ntitle: 康\ndescription: 守门人\n---\n\n{body}\n"


def user_event() -> dict:
    return ev.user_event(
        interaction_no=1,
        interaction_id="1" * 32,
        event_id="u" * 32,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_DIRECTOR,
        kind=ev.KIND_MESSAGE,
        text="补设定",
    )


def test_applied_hashes_preserve_the_original_path_for_disk_reads():
    applied = (ev.FileOp("lore/X.md", "create", "正文"),)

    assert reader.applied_hashes(applied) == {"lore/X.md": ev.text_sha256("正文")}


@pytest.mark.skipif(os.name == "nt", reason="POSIX backslash is a literal filename character")
def test_posix_backslash_path_does_not_alias_a_posix_separator(tmp_path: Path):
    owned = ev.AppOwned(expected_hashes={"lore/X.md": ev.text_sha256("正文")})

    assert path_key("lore\\X.md") == "lore\\X.md"
    assert not same_file_path(tmp_path, "lore\\X.md", "lore/X.md")
    assert not effects.owns_path(tmp_path, "lore\\X.md", owned)


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_applied_net_effect_preserves_case_distinct_paths(world: Path):
    round_dir = rounds.round_dir(world, 1)
    round_dir.mkdir(parents=True, exist_ok=True)
    rounds.append_records(world, 1, (user_event(),))
    for event_id, path, content in (
        ("a" * 32, "lore/X.md", "第一版"),
        ("b" * 32, "lore/x.md", "第二版"),
    ):
        rounds.append_records(
            world,
            1,
            (
                ev.change_set_event(
                    interaction_id="1" * 32,
                    in_reply_to="u" * 32,
                    round_no=1,
                    mode="creative",
                    step=0,
                    files=[{"path": path, "op": "create", "content": content}],
                    before_sha256={path: None},
                    event_id=event_id,
                ),
                ev.approved_event(
                    interaction_id="1" * 32,
                    change_set_id=event_id,
                    round_no=1,
                    step=0,
                    files=[{"path": path, "op": "create"}],
                ),
            ),
        )

    opened = ls.open_interaction(world)
    assert opened is not None
    applied = ls.applied_net_effect(opened.events)

    assert len(applied) == 2
    assert [file.path for file in applied] == ["lore/X.md", "lore/x.md"]
    assert ls.app_owned_paths(world).expected_hashes == {
        "lore/X.md": ev.text_sha256("第一版"),
        "lore/x.md": ev.text_sha256("第二版"),
    }


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_case_variant_delete_is_rejected_before_writing(world: Path):
    target = world / "lore" / "X.md"
    target.parent.mkdir(parents=True)
    target.write_text(concept("保留"), encoding="utf-8")
    git.commit_paths(world, "seed", paths=["lore/X.md"])
    effects.stage_records(world, line="main", round_no=1, records=(user_event(),))

    with pytest.raises(ValueError, match="differs only by case"):
        effects.apply_change_set(
            world,
            line="main",
            round_no=1,
            applied=(ev.FileOp("lore/x.md", "delete", ""),),
        )

    assert target.read_text(encoding="utf-8") == concept("保留")


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_case_aliases_across_change_sets_are_rejected(world: Path):
    effects.stage_records(world, line="main", round_no=1, records=(user_event(),))
    first = effects.apply_change_set(
        world,
        line="main",
        round_no=1,
        applied=(ev.FileOp("lore/X.md", "create", concept("一")),),
    )

    with pytest.raises(ValueError, match="differs only by case"):
        effects.apply_change_set(
            world,
            line="main",
            round_no=1,
            applied=(ev.FileOp("lore/x.md", "update", concept("二")),),
            owned=first,
        )

    assert set(first.expected_hashes) == {"lore/X.md"}
    assert (world / "lore" / "X.md").read_text(encoding="utf-8") == concept("一")
    assert effects.stale_paths(world, first.expected_hashes) == []
