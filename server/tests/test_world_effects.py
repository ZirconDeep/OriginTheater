"""The change-set write path: apply, verify, and commit one interaction.

These cover the transactional properties the loop relies on: a failed apply or
commit leaves the world untouched, a hand edit is never swept into a node, and
the baseline hashes detect a change made after the change set was produced.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dulwich import porcelain

from server.runtime.dirs import DataLayout
from server.world import effects, files, git, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world.errors import EffectFailed, WorkspaceInconsistent
from server.world.paths import director_log_path
from server.world.skeleton import create_world, world_dir_name

ATTEMPT = "a" * 32
NARRATIVE = "plot/round-01/narrative.md"
CONCEPT = "characters/k.md"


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


def ops(*entries: tuple[str, str, str]) -> tuple[ev.FileOp, ...]:
    return tuple(ev.FileOp(path=path, op=op, content=content) for path, op, content in entries)


def commit_count(world: Path) -> int:
    with git.repo_at(world) as repo:
        return sum(1 for _ in repo.get_walker())


def active_line(world: Path) -> str | None:
    with git.repo_at(world) as repo:
        return git.active_line(repo)


def tip(world: Path) -> str | None:
    return git.ref_sha_at(world, "main")


def stage_user(world: Path, *, number: int = 1, channel: str = ev.CHANNEL_STORY) -> dict:
    event = ev.user_event(
        interaction_no=1,
        interaction_id="1" * 32,
        event_id="u" * 32,
        round_no=number,
        mode="creative",
        channel=channel,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    effects.stage_records(world, line="main", round_no=1, records=(event,))
    return event


def approve(
    world: Path,
    applied: tuple[ev.FileOp, ...],
) -> None:
    approval = ev.approved_event(
        interaction_id="1" * 32,
        change_set_id=ATTEMPT,
        round_no=1,
        step=0,
        files=[{"path": file.path, "op": file.op} for file in applied],
    )
    owned = effects.apply_change_set(world, line="main", round_no=1, applied=applied)
    effects.stage_records(world, line="main", round_no=1, records=(approval,), owned=owned)


def finalize(
    world: Path,
    applied: tuple[ev.FileOp, ...] = (),
    *,
    require: str | None = None,
    kind: str = "reply",
    interaction_id: str = "1" * 32,
) -> str:
    terminal = ev.assistant_event(
        interaction_id=interaction_id,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        text="完成",
        raw="完成",
    )
    return effects.finalize_interaction(
        world,
        line="main",
        round_no=1,
        records=(terminal,),
        applied=applied,
        require=require,
    )


def test_apply_change_set_writes_without_committing(world: Path):
    before = commit_count(world)
    stage_user(world)
    applied = ops((NARRATIVE, "create", "正文\n"), (CONCEPT, "create", concept("身体")))

    effects.apply_change_set(world, line="main", round_no=1, applied=applied)

    assert (world / NARRATIVE).read_text(encoding="utf-8") == "正文\n"
    assert "身体" in (world / CONCEPT).read_text(encoding="utf-8")
    assert commit_count(world) == before
    assert tip(world) is not None


def test_finalize_interaction_commits_the_applied_content_and_records(world: Path):
    before = commit_count(world)
    stage_user(world)
    applied = ops((NARRATIVE, "create", "正文\n"))
    approve(world, applied)

    sha = finalize(world, applied, require="narrative")

    assert commit_count(world) == before + 1
    assert tip(world) == sha
    types = [ev.event_type(event) for event in ev.read_events(world, 1)]
    assert types == ["user", "approved", "assistant"]
    assert git.has_worktree_changes(world) is False


def test_finalize_interaction_keeps_prior_records(world: Path):
    stage_user(world, channel=ev.CHANNEL_STORY)
    first = finalize(world, kind="reply")

    effects.stage_records(
        world,
        line="main",
        round_no=1,
        records=(
            ev.user_event(
                interaction_no=1,
                interaction_id="2" * 32,
                event_id="v" * 32,
                round_no=1,
                mode="creative",
                channel=ev.CHANNEL_DIRECTOR,
                kind=ev.KIND_MESSAGE,
                text="再聊",
            ),
        ),
    )
    second = finalize(world, kind="reply", interaction_id="2" * 32)

    assert first != second
    events = ev.read_events(world, 1)
    assert [ev.event_type(event) for event in events] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert events[0]["event_id"] == "u" * 32
    assert events[2]["event_id"] == "v" * 32


def test_finalize_interaction_tolerates_unrelated_dirty_files(world: Path):
    (world / "manual.txt").write_text("hand edit", encoding="utf-8")
    stage_user(world)

    finalize(world)

    assert (world / "manual.txt").read_text(encoding="utf-8") == "hand edit"
    assert git.worktree_changes(world).dirty == ("manual.txt",)


def test_finalize_interaction_keeps_a_hand_edit_under_the_round_out_of_the_node(
    world: Path,
):
    """A foreign file in the round directory is left alone, not swept in.

    The node claims exactly the log plus the applied paths; using the whole
    round directory as a commit path would either absorb this file or make the
    commit impossible.
    """
    hand_edit = world / "plot" / "round-01" / "hand.md"
    hand_edit.parent.mkdir(parents=True)
    hand_edit.write_text("hand edit", encoding="utf-8")
    stage_user(world)

    sha = finalize(world)

    assert "plot/round-01/hand.md" not in git.changed_paths(world, sha)
    assert "plot/round-01/director.jsonl" in git.changed_paths(world, sha)
    assert hand_edit.read_text(encoding="utf-8") == "hand edit"
    assert "plot/round-01/hand.md" in git.worktree_changes(world).untracked


def test_finalize_interaction_refuses_staged_changes(world: Path):
    stage_user(world)
    (world / "manual.txt").write_text("staged", encoding="utf-8")
    with git.repo_at(world) as repo:
        porcelain.add(repo, ["manual.txt"])
    before = commit_count(world)

    with pytest.raises(WorkspaceInconsistent, match="staged changes"):
        finalize(world)

    assert commit_count(world) == before


def test_a_failed_terminal_commit_keeps_applied_content_for_recovery(world: Path, monkeypatch):
    """The applied content is not applied-and-rolled-back.

    A change set was already approved and applied before the terminal commit;
    if that commit fails, the content stays on disk (the author can retry or
    cancel) but the line and the log are unchanged.
    """
    base = tip(world)
    stage_user(world)

    def failing_commit(path: Path, message: str, line: str = "main", paths=None) -> str:
        raise OSError("boom")

    applied = ops((NARRATIVE, "create", "正文\n"))
    effects.apply_change_set(world, line="main", round_no=1, applied=applied)
    monkeypatch.setattr(effects.git, "commit_paths", failing_commit)

    with pytest.raises(OSError):
        finalize(world, applied, require="narrative")

    assert (world / NARRATIVE).read_text(encoding="utf-8") == "正文\n"
    assert tip(world) == base
    assert commit_count(world) == 1
    assert [ev.event_type(event) for event in ev.read_events(world, 1)] == ["user"]


def test_finalize_interaction_wraps_a_failed_file_write_as_an_effect_failure(
    world: Path, monkeypatch
):
    stage_user(world)

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(effects, "write_text_atomic", broken)

    with pytest.raises(EffectFailed):
        effects.apply_change_set(
            world,
            line="main",
            round_no=1,
            applied=ops((CONCEPT, "create", concept("x"))),
        )

    assert not (world / CONCEPT).exists()


def test_finalize_interaction_restores_head_after_failure(world: Path, monkeypatch):
    with git.repo_at(world) as repo:
        main_tip = git.ref_sha(repo, "main")
        repo.refs[b"refs/heads/other"] = main_tip.encode()
    stage_user(world)

    def switch_then_fail(path: Path, message: str, line: str = "main", paths=None) -> str:
        git.set_head(path, "other")
        raise OSError("boom")

    monkeypatch.setattr(effects.git, "commit_paths", switch_then_fail)

    with pytest.raises(OSError):
        finalize(world)

    assert active_line(world) == "main"


def test_apply_change_set_rejects_an_invalid_concept_before_writing(world: Path):
    before = commit_count(world)

    with pytest.raises(ValueError, match="invalid content"):
        effects.apply_change_set(
            world,
            line="main",
            round_no=1,
            applied=ops((NARRATIVE, "create", "正文"), (CONCEPT, "create", "no frontmatter")),
        )

    assert not (world / NARRATIVE).exists()
    assert commit_count(world) == before


def test_apply_change_set_refuses_a_symlinked_target(world: Path):
    (world / "characters").mkdir()
    link = world / CONCEPT
    try:
        link.symlink_to(Path("..") / "index.md")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    git.commit_paths(world, "link", paths=[CONCEPT])

    with pytest.raises(ValueError, match="symbolic link"):
        effects.apply_change_set(
            world,
            line="main",
            round_no=1,
            applied=ops((CONCEPT, "update", concept("x"))),
        )


def test_a_change_set_without_a_narrative_applies(world: Path):
    (world / "characters").mkdir()
    (world / CONCEPT).write_text(concept("v1"), encoding="utf-8")
    git.commit_paths(world, "seed", paths=[CONCEPT])
    before = commit_count(world)
    stage_user(world)
    applied = ops((CONCEPT, "delete", ""))

    effects.apply_change_set(world, line="main", round_no=1, applied=applied)

    assert not (world / CONCEPT).exists()
    assert commit_count(world) == before


@pytest.mark.parametrize("path", [NARRATIVE, "index.md", "world.json"])
def test_a_change_set_rejects_forbidden_deletes(world: Path, path: str):
    before = commit_count(world)

    with pytest.raises(ValueError):
        effects.apply_change_set(
            world,
            line="main",
            round_no=1,
            applied=ops((path, "delete", "")),
        )

    assert commit_count(world) == before


def test_base_state_hashes_and_stale_paths(world: Path):
    (world / "characters").mkdir()
    concept_path = world / CONCEPT
    concept_path.write_bytes(concept("v1").encode("utf-8"))

    before = effects.base_state_hashes(world, [CONCEPT, "characters/missing.md"])

    assert before == {
        CONCEPT: effects.bytes_sha256(concept("v1").encode("utf-8")),
        "characters/missing.md": None,
    }
    assert effects.stale_paths(world, {CONCEPT: before[CONCEPT]}) == []

    concept_path.write_bytes(concept("v2").encode("utf-8"))

    assert effects.stale_paths(world, {CONCEPT: before[CONCEPT]}) == [CONCEPT]


def test_stale_paths_treats_a_missing_path_as_expected_absent(world: Path):
    assert effects.stale_paths(world, {"lore/new.md": None}) == []

    (world / "lore").mkdir()
    (world / "lore" / "new.md").write_text("x", encoding="utf-8")

    assert effects.stale_paths(world, {"lore/new.md": None}) == ["lore/new.md"]


def test_base_state_hashes_propagate_read_failures(world: Path, monkeypatch):
    def broken(_world_dir: Path, _path: str) -> bytes | None:
        raise OSError("sharing violation")

    monkeypatch.setattr(effects.files, "read_world_bytes", broken)

    with pytest.raises(OSError):
        effects.base_state_hashes(world, [CONCEPT])


def test_settling_without_claiming_content_commits_only_the_log(world: Path, monkeypatch):
    """A drop settle must never sweep a hand edit into the node.

    This is the cancellation-of-a-stale-workspace path: the applied content no
    longer matches, so the node records the cancellation but claims nothing.
    """
    stage_user(world)
    applied = ops((NARRATIVE, "create", "正文\n"))
    approve(world, applied)
    # The author edits the applied file and leaves an unrelated note in the
    # same round directory.
    (world / NARRATIVE).write_text("作者手改\n", encoding="utf-8")
    (world / "plot" / "round-01" / "notes.md").write_text("手写笔记\n", encoding="utf-8")
    terminal = ev.failed_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        phase="cancelled",
        error={"cause": "cancelled", "message": "x"},
    )

    sha = effects.finalize_interaction(
        world,
        line="main",
        round_no=1,
        records=(terminal,),
        applied=(),
        require=None,
        verify_applied=False,
    )

    changed = git.changed_paths(world, sha)
    assert changed == ["plot/round-01/director.jsonl"]
    assert (world / NARRATIVE).read_text(encoding="utf-8") == "作者手改\n"
    assert (world / "plot" / "round-01" / "notes.md").exists()
    assert ls.open_interaction(world) is None


def test_settling_without_claiming_content_rejects_a_non_empty_applied(world: Path):
    stage_user(world)

    with pytest.raises(ValueError, match="requires applied"):
        effects.finalize_interaction(
            world,
            line="main",
            round_no=1,
            records=(rejected_terminal(),),
            applied=ops((NARRATIVE, "create", "正文\n")),
            require=None,
            verify_applied=False,
        )


def rejected_terminal() -> dict:
    return ev.failed_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        round_no=1,
        mode="creative",
        phase="cancelled",
        error={"cause": "cancelled", "message": "x"},
    )


def test_a_cancelled_node_contains_the_applied_content(world: Path):
    """Claiming the content is what makes it survive a cancellation."""
    stage_user(world)
    applied = ops((NARRATIVE, "create", "正文\n"))
    approve(world, applied)

    sha = effects.finalize_interaction(
        world,
        line="main",
        round_no=1,
        records=(rejected_terminal(),),
        applied=applied,
        require=None,
    )

    assert NARRATIVE in git.changed_paths(world, sha)
    assert (world / NARRATIVE).read_text(encoding="utf-8") == "正文\n"
    assert git.has_worktree_changes(world) is False


def test_settling_does_not_depend_on_a_foreign_file_in_the_round(world: Path):
    """A foreign file under the round directory must not block closing.

    Cancellation claims the log plus the applied paths; using the whole round
    directory would let any unrelated hand edit there block the world forever.
    """
    stage_user(world)
    applied = ops((NARRATIVE, "create", "正文\n"))
    approve(world, applied)
    (world / "plot" / "round-01" / "notes.md").write_text("手写笔记\n", encoding="utf-8")

    sha = finalize(world, applied, require="narrative")

    changed = git.changed_paths(world, sha)
    assert "plot/round-01/notes.md" not in changed
    assert NARRATIVE in changed
    assert (world / "plot" / "round-01" / "notes.md").exists()
    assert ls.open_interaction(world) is None


def test_a_write_cannot_resolve_into_a_hidden_directory(world: Path):
    """A Windows short name reaching ``.git`` is refused at write time."""
    if (world / "GIT~1").resolve() != (world / ".git").resolve():
        pytest.skip("host filesystem does not alias GIT~1 to .git")
    stage_user(world)

    with pytest.raises(EffectFailed) as caught:
        effects.apply_change_set(
            world,
            line="main",
            round_no=1,
            applied=ops(("GIT~1/aliased.md", "create", concept("x"))),
        )

    assert "hidden directory" in str(caught.value.details)
    assert not (world / ".git" / "aliased.md").exists()


@pytest.mark.parametrize(
    "path",
    [
        "lore./x.md",
        "lore/x.",
        "lore/CON.md",
        "lore:stream.md",
        "lore//x.md",
        "../escape.md",
        ".git/config",
    ],
)
def test_a_path_alias_is_rejected_by_the_validator(path: str):
    """Windows strips trailing dots, so a recorded alias would not name the file."""
    assert files.validate_path(path, narrative_path=NARRATIVE) is not None
    assert files.validate_delete_path(path) is not None


def test_a_round_directory_is_created_when_staging_the_first_event(world: Path):
    assert rounds.round_dir(world, 4).exists() is False

    history_event = ev.user_event(
        interaction_no=1,
        interaction_id="1" * 32,
        event_id="u" * 32,
        round_no=4,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    effects.stage_records(world, line="main", round_no=4, records=(history_event,))

    assert rounds.round_dir(world, 4).is_dir()
    assert director_log_path(world, 4).is_file()


def test_new_repositories_pin_autocrlf_off(tmp_path: Path):
    """Workspace bytes are the fact source; a global autocrlf must not smudge."""
    git.init_repo(tmp_path / "w")

    with git.repo_at(tmp_path / "w") as repo:
        stack = repo.get_config_stack()
        assert stack.get(b"core", b"autocrlf") == b"false"


def test_apply_and_approve_rolls_back_files_when_log_append_fails(world: Path, monkeypatch):
    stage_user(world)
    target = world / CONCEPT
    assert not target.exists()
    applied = ops((CONCEPT, "write", concept("临时")))
    cs = ev.change_set_event(
        interaction_id="1" * 32,
        in_reply_to="u" * 32,
        event_id=ATTEMPT,
        round_no=1,
        mode="creative",
        step=0,
        text="写角色",
        before_sha256={CONCEPT: None},
        files=[{"path": CONCEPT, "op": "write", "content": concept("临时"), "before_sha256": None}],
    )

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(rounds, "append_records", boom)
    with pytest.raises(EffectFailed):
        effects.apply_and_approve(
            world,
            line="main",
            round_no=1,
            change_set=cs,
            applied=applied,
            seq=2,
            auto=False,
        )

    assert not target.exists()
    assert ls.pending_change_set(world) is None


def test_ignored_commit_raises(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    git.init_repo(world)
    (world / ".gitignore").write_text("ignored.md\n", encoding="utf-8", newline="\n")
    (world / "ignored.md").write_text("skip\n", encoding="utf-8", newline="\n")
    git.commit_paths(world, "init ignore", line="main", paths=[".gitignore"])
    with pytest.raises(git.WorkspaceInconsistent, match="ignored"):
        git.commit_paths(world, "try ignored", line="main", paths=["ignored.md"])


def test_preflight_rejects_a_delete_target_that_is_a_directory(world: Path):
    (world / "characters").mkdir()

    with pytest.raises(ValueError, match="not a regular file"):
        effects.preflight_change_set(
            world,
            ops(("characters", "delete", "")),
            round_no=1,
            owned=ls.app_owned_paths(world),
        )


def test_preflight_skips_a_delete_target_that_does_not_exist(world: Path):
    effects.preflight_change_set(
        world,
        ops(("characters/missing.md", "delete", "")),
        round_no=1,
        owned=ls.app_owned_paths(world),
    )

    assert not (world / "characters" / "missing.md").exists()
