"""The change-set write path: apply without committing, then commit the node."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from server.world import commit, effects, git, node_link, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world.errors import WorkspaceInconsistent
from server.world.paths import NARRATIVE_FILE

INDEX = "index.md"
CONCEPT = "---\ntype: Lore\ntitle: 潮汐\ndescription: 每日两次\n---\n\n海水上涨\n"


def make_world(tmp_path: Path) -> Path:
    world = tmp_path / "world"
    world.mkdir()
    (world / "world.json").write_text(
        json.dumps({"schema_version": 1, "id": "w", "name": "雾港", "created_at": "t"}),
        encoding="utf-8",
    )
    (world / INDEX).write_text("# 索引\n", encoding="utf-8")
    git.init_repo(world)
    git.commit_paths(world, message="init: 初始化", line="main")
    return world


def stage_user(
    world: Path,
    *,
    number: int = 1,
    channel: str = ev.CHANNEL_STORY,
    interaction_no: int = 1,
    text: str | None = None,
) -> dict:
    event = ev.user_event(
        interaction_no=interaction_no,
        interaction_id="1" * 32,
        event_id="u" * 32,
        round_no=number,
        mode="creative",
        channel=channel,
        kind=ev.KIND_CONTINUE,
        text=text,
    )
    effects.stage_records(world, line="main", round_no=number, records=(event,))
    return event


def change_set_event(
    world: Path,
    files: list[dict],
    *,
    number: int = 1,
) -> dict:
    before = effects.base_state_hashes(world, [entry["path"] for entry in files])
    event = ev.change_set_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        event_id="a" * 32,
        round_no=number,
        mode="creative",
        step=0,
        files=files,
        before_sha256=before,
    )
    effects.stage_records(world, line="main", round_no=number, records=(event,))
    return event


def ops(files: list[dict]) -> tuple[ev.FileOp, ...]:
    return tuple(
        ev.FileOp(path=entry["path"], op=entry["op"], content=entry["content"]) for entry in files
    )


def test_apply_change_set_writes_without_committing(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    files = [
        {"path": rounds.round_relative_path(1, NARRATIVE_FILE), "op": "create", "content": "正文"},
        {"path": "lore/tide.md", "op": "create", "content": CONCEPT},
    ]
    change_set_event(world, files)

    effects.apply_change_set(world, line="main", round_no=1, applied=ops(files))

    assert (world / "lore/tide.md").read_text(encoding="utf-8") == CONCEPT
    assert (world / rounds.round_relative_path(1, NARRATIVE_FILE)).exists()
    assert git.has_worktree_changes(world) is True


def test_apply_change_set_rejects_a_stale_baseline(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    files = [{"path": "lore/tide.md", "op": "create", "content": CONCEPT}]
    change_set_event(world, files)
    (world / "lore").mkdir()
    (world / "lore" / "tide.md").write_text("手改", encoding="utf-8")

    with pytest.raises(WorkspaceInconsistent):
        effects.apply_change_set(world, line="main", round_no=1, applied=ops(files))


def test_apply_change_set_refuses_a_foreign_dirty_path(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    (world / "lore").mkdir()
    (world / "lore" / "other.md").write_text("手改", encoding="utf-8")
    files = [{"path": "lore/tide.md", "op": "create", "content": CONCEPT}]
    change_set_event(world, files)

    with pytest.raises(WorkspaceInconsistent):
        effects.apply_change_set(world, line="main", round_no=1, applied=ops(files))


def test_worktree_has_foreign_changes_is_false_for_the_apps_own_applied_paths(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    files = [{"path": "lore/tide.md", "op": "create", "content": CONCEPT}]
    change_set_event(world, files)
    owned = effects.apply_change_set(world, line="main", round_no=1, applied=ops(files))
    effects.stage_records(
        world,
        line="main",
        round_no=1,
        records=(
            ev.approved_event(
                interaction_id="1" * 32,
                change_set_id="a" * 32,
                round_no=1,
                step=0,
                files=[{"path": "lore/tide.md", "op": "create"}],
            ),
        ),
        owned=owned,
    )

    assert commit.worktree_has_foreign_changes(world) is False

    (world / "lore" / "tide.md").write_text("手改", encoding="utf-8")
    assert commit.worktree_has_foreign_changes(world) is True


def test_finalize_interaction_commits_events_and_applied_content_as_one_node(tmp_path: Path):
    world = make_world(tmp_path)
    before = commit_total(world)
    stage_user(world)
    narrative = rounds.round_relative_path(1, NARRATIVE_FILE)
    files = [
        {"path": narrative, "op": "create", "content": "正文"},
        {"path": "lore/tide.md", "op": "create", "content": CONCEPT},
    ]
    change_set_event(world, files)
    owned = effects.apply_change_set(world, line="main", round_no=1, applied=ops(files))
    approval = ev.approved_event(
        interaction_id="1" * 32,
        change_set_id="a" * 32,
        round_no=1,
        step=0,
        files=[{"path": entry["path"], "op": entry["op"]} for entry in files],
    )
    effects.stage_records(world, line="main", round_no=1, records=(approval,), owned=owned)
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )

    sha = commit.commit_interaction(
        world,
        commit.Operation(
            round_no=1,
            line="main",
            records=(terminal,),
            applied=ops(files),
            require="narrative",
        ),
    )

    assert commit_total(world) == before + 1
    assert last_subject(world) == node_link.message("round-01 #1", "1" * 32)
    assert git.has_worktree_changes(world) is False
    with git.repo_at(world) as repo:
        assert git.ref_sha(repo, "main") == sha
        changed = git.changed_paths(world, sha)
    assert rounds.round_relative_path(1, "director.jsonl") in changed
    assert "lore/tide.md" in changed
    assert narrative in changed
    assert ls.open_interaction(world) is None


def test_finalize_subject_uses_stored_ordinal_and_user_input(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world, interaction_no=2, text="  第一行\n第二行  ")
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )

    commit.commit_interaction(
        world,
        commit.Operation(
            round_no=1,
            line="main",
            records=(terminal,),
        ),
    )

    assert last_subject(world) == node_link.message("round-01 #2 · 第一行 第二行", "1" * 32)


def test_finalize_interaction_accepts_a_failure_without_accepted_content(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    files = [{"path": "lore/tide.md", "op": "create", "content": CONCEPT}]
    change_set_event(world, files)
    effects.apply_change_set(world, line="main", round_no=1, applied=ops(files))
    terminal = ev.failed_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        phase="cancelled",
        error={"cause": "cancelled", "message": "stopped"},
    )

    sha = commit.commit_interaction(
        world,
        commit.Operation(
            round_no=1,
            line="main",
            records=(terminal,),
            applied=ops(files),
            require=None,
        ),
    )

    assert sha
    assert (world / "lore/tide.md").exists()
    assert last_subject(world).startswith("round-01 #1")
    assert last_subject(world).endswith("\n\nInteraction-Id: " + "1" * 32)


def test_finalize_interaction_requires_the_narrative_for_a_story_round(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    files = [{"path": "lore/tide.md", "op": "create", "content": CONCEPT}]
    change_set_event(world, files)
    effects.apply_change_set(world, line="main", round_no=1, applied=ops(files))
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )

    with pytest.raises(ValueError):
        commit.commit_interaction(
            world,
            commit.Operation(
                round_no=1,
                line="main",
                records=(terminal,),
                applied=ops(files),
                require="narrative",
            ),
        )


def test_finalize_interaction_refuses_a_hand_edit_of_an_applied_path(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    files = [{"path": "lore/tide.md", "op": "create", "content": CONCEPT}]
    change_set_event(world, files)
    effects.apply_change_set(world, line="main", round_no=1, applied=ops(files))
    (world / "lore" / "tide.md").write_text("手改", encoding="utf-8")
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )

    with pytest.raises(WorkspaceInconsistent):
        commit.commit_interaction(
            world,
            commit.Operation(
                round_no=1,
                line="main",
                records=(terminal,),
                applied=ops(files),
                require=None,
            ),
        )


def test_finalize_interaction_keeps_foreign_dirty_paths_out(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    (world / "lore").mkdir()
    (world / "lore" / "hand.md").write_text("手改", encoding="utf-8")
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )

    commit.commit_interaction(
        world,
        commit.Operation(
            round_no=1,
            line="main",
            records=(terminal,),
        ),
    )

    # The hand edit is never swept into the node and stays in the worktree.
    assert (world / "lore" / "hand.md").read_text(encoding="utf-8") == "手改"
    assert "lore/hand.md" in git.worktree_changes(world).untracked


def test_finalize_requires_an_existing_open_interaction(tmp_path: Path):
    world = make_world(tmp_path)
    before = commit_total(world)
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )

    with pytest.raises(ValueError, match="must already have events"):
        commit.commit_interaction(
            world,
            commit.Operation(
                round_no=1,
                line="main",
                records=(terminal,),
            ),
        )

    assert commit_total(world) == before
    assert not (world / "plot" / "round-01" / "director.jsonl").exists()


def test_finalize_refuses_records_without_one_shared_interaction_id(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    before = commit_total(world)
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )
    terminal.pop("interaction_id")

    with pytest.raises(ValueError, match="valid interaction_id"):
        commit.commit_interaction(
            world,
            commit.Operation(
                round_no=1,
                line="main",
                records=(terminal,),
            ),
        )

    assert commit_total(world) == before
    assert ls.open_interaction(world) is not None


def test_a_second_finalize_for_a_closed_interaction_writes_no_second_node(tmp_path: Path):
    world = make_world(tmp_path)
    stage_user(world)
    terminal = ev.assistant_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )
    operation = commit.Operation(
        round_no=1,
        line="main",
        records=(terminal,),
    )
    sha = commit.commit_interaction(world, operation)
    before = commit_total(world)

    with pytest.raises(ValueError, match="already has a terminal event"):
        commit.commit_interaction(world, operation)

    assert commit_total(world) == before
    assert git.ref_sha_at(world, "main") == sha


def commit_total(world: Path) -> int:
    with git.repo_at(world) as repo:
        return sum(1 for _ in repo.get_walker())


def last_subject(world: Path) -> str:
    with git.repo_at(world) as repo:
        tip = git.ref_sha(repo, "main")
        assert tip is not None
        return repo.object_store[tip.encode()].message.decode("utf-8")
