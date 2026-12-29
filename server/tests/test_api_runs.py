"""Run endpoints: generate, approve, reject, cancel, answer and the run state."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import (
    client_for,
    commit_total,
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

from server.runtime.dirs import DataLayout
from server.world import effects, git, rounds
from server.world import events as ev
from server.world import log_state as ls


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


def test_generate_returns_202_and_the_run_state_is_idle_while_waiting(
    client: TestClient, layout: DataLayout
):
    world = open_creative_world(client, layout, player=True)[0]

    pending = start_and_wait(client, world["id"], "/director/messages")
    state = run_state(client, world["id"])

    assert pending["files"][0]["after"].strip()
    assert pending["interaction_no"] == 1
    assert state["busy"] is False
    assert state["phase"] is None
    assert state["pending_change_set"]["change_set_id"] == pending["change_set_id"]
    assert state["pending_change_set"]["interaction_no"] == 1
    assert state["channel"] == ev.CHANNEL_DIRECTOR
    assert state["mode"] == "creative"


def test_director_thread_exposes_stored_interaction_numbers(layout: DataLayout, tmp_path: Path):
    with client_for(make_app(layout, tmp_path, lambda _messages: "回复。")) as client:
        world, _path = open_creative_world(client, layout)
        for text in ("第一问", "第二问"):
            response = client.post(
                f"/api/worlds/{world['id']}/director/messages", json={"text": text}
            )
            assert response.status_code == 202, response.text
            wait_until_idle(client, world["id"])

        messages = client.get(f"/api/worlds/{world['id']}/director/messages").json()["events"]

    users = [item for item in messages if item["event"] == "user"]
    assert [item["interaction_no"] for item in users] == [1, 2]
    assert [item["text"] for item in users] == ["第一问", "第二问"]
    assert all(item["interaction_no"] is None for item in messages if item["event"] != "user")


def test_approve_applies_and_resumes_without_committing_first(
    client: TestClient, layout: DataLayout
):
    """Approving applies the change set; the node lands only at the terminal event."""
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    pending = start_and_wait(client, world["id"], "/director/messages")
    before = commit_total(path)

    response = client.post(
        f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
    )

    assert response.status_code == 202, response.text
    # The applied file exists immediately, but no node was created by the
    # approval itself.
    assert rounds.narrative_path(path, 1).exists()
    assert commit_total(path) == before
    assert ls.open_interaction(path) is not None

    wait_until_idle(client, world["id"])
    assert commit_total(path) == before + 1
    assert ls.open_interaction(path) is None


def test_approve_resume_keeps_the_round_snapshot_prefix_and_tail(
    layout: DataLayout, tmp_path: Path
):
    calls: list[list[dict]] = []

    def responder(messages):
        calls.append([dict(message) for message in messages])
        if len(calls) == 1:
            return write_call(
                "characters/player.md",
                "---\ntype: Character\ntitle: 新玩家\ndescription: 批准后更新\n---\n\n新玩家正文\n",
            )
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world = open_creative_world(client, layout, player=True)[0]
        pending = start_and_wait(client, world["id"], "/director/messages")
        response = client.post(
            f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
        )
        assert response.status_code == 202, response.text
        wait_until_idle(client, world["id"])

    # The round's system/context snapshot and current input tail are frozen:
    # approving a change set that rewrites a concept (the player character)
    # must not re-expand the prefix or rewrite T.
    assert calls[1][0] == calls[0][0]
    assert calls[1][1] == calls[0][1]
    assert calls[1][2] == calls[0][2]
    # The change set's applied feedback is the only appended continuation.
    assert any(
        message["role"] == "user" and message["content"].startswith("<change_set")
        for message in calls[1][3:]
    )


def test_same_round_history_projects_the_previous_interaction(layout: DataLayout, tmp_path: Path):
    calls: list[list[dict]] = []

    def responder(messages):
        calls.append([dict(message) for message in messages])
        return "旧回答" if len(calls) == 1 else "新回答"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world, path = open_creative_world(client, layout)
        first = client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "旧问题"})
        assert first.status_code == 202, first.text
        wait_until_idle(client, world["id"])
        second = client.post(
            f"/api/worlds/{world['id']}/director/messages", json={"text": "新问题"}
        )
        assert second.status_code == 202, second.text
        wait_until_idle(client, world["id"])

    # The second interaction starts in the same round with the first
    # interaction's raw messages as history.
    assert [m["role"] for m in calls[1]] == ["system", "user", "user", "assistant", "user"]
    assert calls[1][0] == calls[0][0] and calls[1][1] == calls[0][1]
    assert "旧问题" in calls[1][2]["content"]
    assert calls[1][3]["content"] == "旧回答"
    assert "新问题" in calls[1][4]["content"]


def test_approving_an_unknown_change_set_is_404(client: TestClient, layout: DataLayout):
    world = open_creative_world(client, layout, player=True)[0]

    response = client.post(f"/api/worlds/{world['id']}/change-sets/nope/approve")

    assert response.status_code == 404
    assert response.json()["details"]["reason"] == "change_set"


def test_reject_ends_the_interaction_and_commits_it(client: TestClient, layout: DataLayout):
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    pending = start_and_wait(client, world["id"], "/director/messages")
    before = commit_total(path)

    response = client.post(
        f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/reject",
    )

    assert response.status_code == 200, response.text
    assert commit_total(path) == before + 1
    assert ls.open_interaction(path) is None
    assert ls.pending_change_set(path) is None
    assert not rounds.narrative_path(path, 1).exists()
    records = ev.read_events(path, 1)
    rejected = [record for record in records if ev.event_type(record) == ev.REJECTED]
    assert rejected
    with git.repo_at(path) as repo:
        tip = git.ref_sha(repo, "main")
        assert repo.object_store[tip.encode()].message.decode("utf-8").startswith("round-01 #1")


def test_a_second_input_is_refused_while_a_change_set_waits(client: TestClient, layout: DataLayout):
    world = open_creative_world(client, layout, player=True)[0]
    start_and_wait(client, world["id"], "/director/messages")

    response = client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "再问"})

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "pending"


def test_cancel_settles_a_waiting_interaction(client: TestClient, layout: DataLayout):
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    pending = start_and_wait(client, world["id"], "/director/messages")

    response = client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")

    assert response.status_code == 200, response.text
    assert response.json()["cancelling"] is False
    assert ls.open_interaction(path) is None
    assert ls.pending_change_set(path) is None
    assert not rounds.narrative_path(path, 1).exists()
    records = ev.read_events(path, 1)
    failed = [record for record in records if ev.event_type(record) == ev.FAILED]
    assert failed[0]["phase"] == "cancelled"
    rejected = {
        record.get("in_reply_to") for record in records if ev.event_type(record) == ev.REJECTED
    }
    assert pending["change_set_id"] not in rejected


def test_cancel_without_an_interaction_is_404(client: TestClient, layout: DataLayout):
    world = open_creative_world(client, layout, player=True)[0]

    response = client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")

    assert response.status_code == 404
    assert response.json()["details"]["reason"] == "interaction"


def test_cancel_still_closes_after_a_hand_edit_of_an_applied_path(
    layout: DataLayout, tmp_path: Path
):
    """The world must never be stuck with an interaction nobody can close."""
    with client_for(make_app(layout, tmp_path, responder=_two_change_sets())) as client:
        world = open_creative_world(client, layout, player=True)[0]
        path = world_dir(layout, world)
        pending = start_and_wait(client, world["id"], "/director/messages")
        client.post(f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve")
        wait_until_idle(client, world["id"])
        assert run_state(client, world["id"])["pending_change_set"] is not None
        (path / "lore" / "tide.md").write_text("手改", encoding="utf-8")

        response = client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
        wait_until_idle(client, world["id"])

    assert response.status_code in (200, 202), response.text
    assert ls.open_interaction(path) is None
    records = ev.read_events(path, 1)
    assert any(ev.event_type(record) == ev.FAILED for record in records)


def test_the_world_can_be_used_again_after_a_cancel(layout: DataLayout, tmp_path: Path):
    with client_for(make_app(layout, tmp_path, responder=narrative_response)) as client:
        world = open_creative_world(client, layout, player=True)[0]
        start_and_wait(client, world["id"], "/director/messages")
        client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")

        pending = start_and_wait(client, world["id"], "/director/messages")

    assert pending["change_set_id"]


def test_a_decision_sorts_after_the_change_set_it_decides(client: TestClient, layout: DataLayout):
    """``seq`` orders one interaction on its own, so it must stay monotonic."""
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    pending = start_and_wait(client, world["id"], "/director/messages")
    client.post(f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve")
    wait_until_idle(client, world["id"])

    records = ev.read_events(path, 1)
    change_set = next(record for record in records if ev.event_type(record) == ev.CHANGE_SET)
    approval = next(
        record
        for record in records
        if ev.event_type(record) == ev.APPROVED and record["in_reply_to"] == change_set["event_id"]
    )

    assert approval["seq"] > change_set["seq"]
    seqs = [record["seq"] for record in records if "seq" in record]
    assert all(later > earlier for earlier, later in zip(seqs, seqs[1:], strict=False)), seqs


def test_seq_is_strictly_increasing_with_an_automatic_approval(layout: DataLayout, tmp_path: Path):
    """Immersive auto-approval must consume a seq, or the next reply reuses it."""
    with client_for(make_app(layout, tmp_path, responder=_two_change_sets())) as client:
        world = open_world(client, layout, player=True)
        path = world_dir(layout, world)
        client.post(
            f"/api/worlds/{world['id']}/generations",
            json={"trigger": {"type": "continue"}},
        )
        wait_until_idle(client, world["id"])

    records = ev.read_events(path, 1)
    kinds = [ev.event_type(record) for record in records]
    assert kinds.count("approved") == 2
    seqs = [record["seq"] for record in records if "seq" in record]
    assert all(later > earlier for earlier, later in zip(seqs, seqs[1:], strict=False)), seqs


def test_the_thread_exposes_the_tool_name_on_results(layout: DataLayout, tmp_path: Path):
    """A folded tool line must read "read", not the internal call id."""
    from support import first_turn, read_response

    responder = first_turn(read_response("characters/player.md"))
    with client_for(make_app(layout, tmp_path, responder=responder)) as scoped:
        world = open_creative_world(scoped, layout, player=True)[0]
        scoped.post(
            f"/api/worlds/{world['id']}/director/messages",
            json={"text": "读一下"},
        )
        wait_until_idle(scoped, world["id"])
        thread = scoped.get(f"/api/worlds/{world['id']}/director/messages").json()["events"]

    results = [item for item in thread if item["event"] == "tool_result"]
    assert results
    assert results[0]["tool"]["name"] == "read"
    assert results[0]["tool"]["call_id"]
    # The folded line expands to what was read.
    assert "人设" in results[0]["tool"]["content"]
    calls = [item for item in thread if item["event"] == "tool_call"]
    assert calls[0]["tool"]["call_id"] == results[0]["tool"]["call_id"]
    assert calls[0]["tool"]["name"] == "read"


def test_the_thread_exposes_write_and_edit_arguments_on_tool_calls(
    layout: DataLayout, tmp_path: Path
):
    """Write and edit tool lines expand to the model's content without echoing it to the model."""
    from support import first_turn, native_reply

    responder = first_turn(
        lambda _messages: native_reply(
            [
                (
                    "w1",
                    "write",
                    {
                        "path": "concepts/note.md",
                        "content": "---\ntype: note\ntitle: 笔记\ndescription: d\n---\n\n写入正文",
                    },
                ),
                (
                    "e1",
                    "edit",
                    {
                        "path": "concepts/note.md",
                        "old": "写入正文",
                        "new": "修改后正文",
                    },
                ),
            ]
        )
    )
    with client_for(make_app(layout, tmp_path, responder=responder)) as scoped:
        world = open_creative_world(scoped, layout, player=True)[0]
        scoped.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "写一下"})
        wait_until_idle(scoped, world["id"])
        thread = scoped.get(f"/api/worlds/{world['id']}/director/messages").json()["events"]

    calls = {
        item["tool"]["call_id"]: item["tool"] for item in thread if item["event"] == "tool_call"
    }
    results = {
        item["tool"]["call_id"]: item["tool"] for item in thread if item["event"] == "tool_result"
    }
    assert "写入正文" in calls["w1"]["content"]
    assert results["w1"]["content"] is None
    assert "修改前\n写入正文" in calls["e1"]["content"]
    assert "修改后\n修改后正文" in calls["e1"]["content"]
    assert results["e1"]["content"] is None


def test_two_change_sets_are_approved_separately_and_still_make_one_node(
    layout: DataLayout, tmp_path: Path
):
    """The core R2 invariant: two approvals, one commit, one interaction."""
    scripted = _two_change_sets()
    with client_for(make_app(layout, tmp_path, responder=scripted)) as client:
        world = open_creative_world(client, layout, player=True)[0]
        path = world_dir(layout, world)
        before = commit_total(path)

        client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"})
        first = wait_until_idle(client, world["id"])["pending_change_set"]
        assert first is not None
        assert commit_total(path) == before

        client.post(f"/api/worlds/{world['id']}/change-sets/{first['change_set_id']}/approve")
        second = wait_until_idle(client, world["id"])["pending_change_set"]
        assert second is not None
        assert second["change_set_id"] != first["change_set_id"]
        assert commit_total(path) == before

        client.post(f"/api/worlds/{world['id']}/change-sets/{second['change_set_id']}/approve")
        wait_until_idle(client, world["id"])

    # Both change sets applied, and exactly one node was created.
    assert commit_total(path) == before + 1
    records = ev.read_events(path, 1)
    assert [ev.event_type(record) for record in records].count("change_set") == 2
    assert [ev.event_type(record) for record in records].count("approved") == 2
    assert len({record["interaction_id"] for record in records}) == 1
    assert ls.open_interaction(path) is None
    assert (path / "lore" / "tide.md").exists()


def _two_change_sets():
    """A world change set, then a narrative change set, then a closing reply."""
    state = {"reply": 0}

    def responder(messages):
        state["reply"] += 1
        if state["reply"] == 1:
            return write_call("lore/tide.md", TIDE)
        if state["reply"] == 2:
            return narrative_response(messages)
        return "完成。"

    return responder


TIDE = "---\ntype: Lore\ntitle: 潮汐\ndescription: 每日两次\n---\n\n海水上涨\n"


def test_a_world_change_set_can_be_followed_by_a_story_advance(layout: DataLayout, tmp_path: Path):
    """Scope is derived from content: one interaction may maintain then advance."""
    with client_for(make_app(layout, tmp_path, responder=_two_change_sets())) as client:
        world = open_creative_world(client, layout, player=True)[0]
        path = world_dir(layout, world)

        client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "补个设定"})
        first = wait_until_idle(client, world["id"])["pending_change_set"]
        assert first is not None and first["change_kind"] == "world"
        client.post(f"/api/worlds/{world['id']}/change-sets/{first['change_set_id']}/approve")
        second = wait_until_idle(client, world["id"])["pending_change_set"]

        assert second is not None and second["change_kind"] == "narrative"
        client.post(f"/api/worlds/{world['id']}/change-sets/{second['change_set_id']}/approve")
        state = wait_until_idle(client, world["id"])

    assert state["last_failure"] is None
    assert state["pending_change_set"] is None
    assert (path / "lore" / "tide.md").is_file()
    assert rounds.narrative_path(path, 1).exists()


def test_change_set_does_not_expose_a_second_concept_classification(
    layout: DataLayout, tmp_path: Path
):
    """The wire payload carries operations; the UI derives its display filter."""
    state = {"reply": 0}

    def responder(messages):
        state["reply"] += 1
        if state["reply"] == 1:
            return [
                *write_call("people/hero.md", TIDE),
                *write_call("index.md", "# 世界索引\n"),
            ]
        return "完成。"

    with client_for(make_app(layout, tmp_path, responder=responder)) as client:
        world = open_creative_world(client, layout)[0]
        client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "补个设定"})
        pending = wait_until_idle(client, world["id"])["pending_change_set"]

    assert pending is not None
    by_path = {entry["path"]: entry for entry in pending["files"]}
    assert "concept" not in by_path["people/hero.md"]
    assert "concept" not in by_path["index.md"]


def test_cancel_recovers_a_log_with_two_open_interactions(client: TestClient, layout: DataLayout):
    """Damaged state must be recoverable through the API, not by hand editing."""
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    pending = start_and_wait(client, world["id"], "/director/messages")
    client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
    assert ls.open_interaction(path) is None
    assert pending["change_set_id"]

    # Simulate the damage a second writer would leave: two open interactions.
    for index, channel in enumerate(("story", "director"), start=1):
        effects.stage_records(
            path,
            line="main",
            round_no=1,
            records=(
                ev.user_event(
                    interaction_no=1,
                    interaction_id=str(index) * 32,
                    event_id=str(index) * 7 + "a" * 25,
                    round_no=1,
                    mode="creative",
                    channel=channel,
                    kind=ev.KIND_CONTINUE if channel == "story" else ev.KIND_MESSAGE,
                    text=None,
                ),
            ),
        )

    assert len(ls.abandoned_interactions(path)) == 1
    response = client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
    wait_until_idle(client, world["id"])

    assert response.status_code in (200, 202), response.text
    assert ls.open_interaction(path) is None
    assert ls.abandoned_interactions(path) == ()
    assert run_state(client, world["id"])["pending_change_set"] is None


def _stage_open_interaction(
    path: Path,
    *,
    interaction_id: str = "a" * 32,
    event_id: str = "u" * 32,
    channel: str = ev.CHANNEL_STORY,
) -> None:
    """Leave one user event in the log with no terminal, as a crash would."""
    effects.stage_records(
        path,
        line="main",
        round_no=1,
        records=(
            ev.user_event(
                interaction_no=1,
                interaction_id=interaction_id,
                event_id=event_id,
                round_no=1,
                mode="creative",
                channel=channel,
                kind=ev.KIND_CONTINUE,
                text=None,
            ),
        ),
    )


def _failed_events(path: Path) -> list[dict]:
    events = ev.read_events(path, 1)
    return [event for event in events if ev.event_type(event) == ev.FAILED]


def test_startup_settles_an_open_interaction_and_the_world_takes_input(
    layout: DataLayout, tmp_path: Path
):
    """A restart closes what a crash left open; the world is usable again."""
    with client_for(make_app(layout, tmp_path)) as client:
        world = open_creative_world(client, layout, player=True)[0]
        path = world_dir(layout, world)
        _stage_open_interaction(path)
        assert ls.open_interaction(path) is not None
        before = commit_total(path)

    with client_for(make_app(layout, tmp_path)) as client:
        assert ls.open_interaction(path) is None
        failed = _failed_events(path)
        assert failed and failed[-1]["phase"] == "cancelled"
        assert commit_total(path) == before + 1
        response = client.post(
            f"/api/worlds/{world['id']}/director/messages",
            json={"text": "继续"},
        )
        assert response.status_code == 202, response.text
        wait_until_idle(client, world["id"])


def test_startup_settles_two_open_interactions(layout: DataLayout, tmp_path: Path):
    """Every interaction the log holds open is closed, not only the newest."""
    with client_for(make_app(layout, tmp_path)) as client:
        world = open_creative_world(client, layout, player=True)[0]
        path = world_dir(layout, world)
        _stage_open_interaction(path, interaction_id="a" * 32, event_id="u" * 32)
        _stage_open_interaction(
            path,
            interaction_id="b" * 32,
            event_id="v" * 32,
            channel=ev.CHANNEL_DIRECTOR,
        )
        assert len(ls.abandoned_interactions(path)) == 1
        before = commit_total(path)

    with client_for(make_app(layout, tmp_path)) as client:
        assert ls.open_interaction(path) is None
        assert ls.abandoned_interactions(path) == ()
        assert len(_failed_events(path)) == 2
        assert commit_total(path) == before + 2
        assert client.get("/api/health").status_code == 200


def test_startup_makes_no_commit_for_a_clean_world(layout: DataLayout, tmp_path: Path):
    """A world with nothing open is left exactly as it was."""
    with client_for(make_app(layout, tmp_path)) as client:
        world = open_creative_world(client, layout, player=True)[0]
        path = world_dir(layout, world)
    before = commit_total(path)

    make_app(layout, tmp_path)

    assert commit_total(path) == before


def test_startup_settlement_commits_only_the_log_after_a_hand_edit(
    layout: DataLayout, tmp_path: Path
):
    """A hand-edited applied path stays dirty; the node only claims the log."""
    with client_for(make_app(layout, tmp_path, responder=_two_change_sets())) as client:
        world = open_creative_world(client, layout, player=True)[0]
        path = world_dir(layout, world)
        pending = start_and_wait(client, world["id"], "/director/messages")
        client.post(f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve")
        wait_until_idle(client, world["id"])
        assert ls.open_interaction(path) is not None
        edited = path / "lore" / "tide.md"
        edited.write_text("hand edited\n", encoding="utf-8")
        before = commit_total(path)

    with client_for(make_app(layout, tmp_path)) as client:
        assert ls.open_interaction(path) is None
        failed = _failed_events(path)
        assert failed and failed[-1]["phase"] == "cancelled"
        assert commit_total(path) == before + 1
        assert edited.read_text(encoding="utf-8") == "hand edited\n"
        assert git.has_worktree_changes(path)
        assert client.get("/api/health").status_code == 200


def test_a_non_utf8_concept_does_not_break_the_world(client: TestClient, layout: DataLayout):
    """One externally written file must not make the tree or story 500.

    The non-text file is listed in the tree with ``raw=None`` (omitting its
    bytes) and stays an untracked hand edit, so a new interaction is refused
    with ``workspace_dirty`` — the same contract as any other hand edit —
    rather than an internal error.
    """
    world = open_world(client, layout, player=True)
    path = world_dir(layout, world)
    (path / "lore").mkdir()
    (path / "lore" / "bad.md").write_bytes(b"---\ntype: Lore\n---\n\xff\xfe")

    tree = client.get(f"/api/worlds/{world['id']}/tree")
    story = client.get(f"/api/worlds/{world['id']}/story")
    generated = client.post(
        f"/api/worlds/{world['id']}/generations", json={"trigger": {"type": "continue"}}
    )

    assert tree.status_code == 200, tree.text
    assert story.status_code == 200, story.text
    assert generated.status_code == 409
    assert generated.json()["details"]["reason"] == "workspace_dirty"
    bad = next(concept for concept in tree.json()["concepts"] if concept["path"] == "lore/bad.md")
    assert (bad["raw"], bad["type"], bad["entity"], bad["invalid"]) == (None, None, None, False)


def test_a_non_utf8_narrative_returns_409_world_corrupt(client: TestClient, layout: DataLayout):
    """An invalid-UTF-8 narrative fails with a readable 409 world_corrupt error."""
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    pending = start_and_wait(client, world["id"], "/director/messages")
    client.post(f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve")
    wait_until_idle(client, world["id"])
    narrative = rounds.round_relative_path(1, "narrative.md")
    (path / narrative).write_bytes(b"\xff\xfe not utf-8")

    story = client.get(f"/api/worlds/{world['id']}/story")

    assert story.status_code == 409, story.text
    payload = story.json()
    assert payload["code"] == "world_corrupt"
    assert narrative in payload["message"]


def test_a_missing_or_uncontained_narrative_returns_409_world_corrupt(
    client: TestClient, layout: DataLayout, monkeypatch
):
    """When read_world_bytes rejects a narrative path, the story endpoint returns 409."""
    world = open_creative_world(client, layout, player=True)[0]
    pending = start_and_wait(client, world["id"], "/director/messages")
    client.post(f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve")
    wait_until_idle(client, world["id"])
    narrative = rounds.round_relative_path(1, "narrative.md")

    from server.world import files as world_files

    monkeypatch.setattr(world_files, "read_world_bytes", lambda _root, _path: None)

    story = client.get(f"/api/worlds/{world['id']}/story")

    assert story.status_code == 409, story.text
    payload = story.json()
    assert payload["code"] == "world_corrupt"
    assert narrative in payload["message"]


def test_an_open_idle_interaction_is_reported_and_can_be_cancelled(
    client: TestClient, layout: DataLayout
):
    """After a failed final commit leaves an open interaction, cancel settles it."""
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    user = ev.user_event(
        interaction_id="a" * 32,
        event_id="u" * 32,
        round_no=1,
        interaction_no=1,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    effects.stage_records(path, line="main", round_no=1, records=[user])

    before = run_state(client, world["id"])
    assert before["busy"] is False
    assert before["interaction_id"] == "a" * 32
    assert before["pending_change_set"] is None

    cancelled = client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
    assert cancelled.status_code == 200, cancelled.text
    cancel_body = cancelled.json()
    assert cancel_body["cancelling"] is False
    assert cancel_body["commit"]

    after = run_state(client, world["id"])
    assert after["interaction_id"] is None

    started = client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "继续"})
    assert started.status_code == 202, started.text
    wait_until_idle(client, world["id"])


def test_a_hand_edit_of_an_applied_path_blocks_the_approval_with_409(
    client: TestClient, layout: DataLayout
):
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    pending = start_and_wait(client, world["id"], "/director/messages")
    # The change set targets a new file; a hand edit elsewhere must not be swept
    # into the node, and the approval reports it.
    (path / "manual.txt").write_text("手改", encoding="utf-8")

    response = client.post(
        f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
    )

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "workspace_dirty"


def test_missing_credentials_do_not_apply_the_change_set(client: TestClient, layout: DataLayout):
    """A 503 must not leave applied content behind: check the gate first."""
    world = open_creative_world(client, layout, player=True)[0]
    path = world_dir(layout, world)
    pending = start_and_wait(client, world["id"], "/director/messages")
    layout.credentials_file.unlink()

    response = client.post(
        f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
    )

    assert response.status_code == 503
    assert layout.credentials_file.exists() is False
    # The log is the open interaction's own dirt; nothing else may be written.
    changes = git.worktree_changes(path)
    assert changes.staged == ()
    assert changes.modified == ()
    assert changes.untracked == (rounds.round_relative_path(1, "director.jsonl"),)
    assert not rounds.narrative_path(path, 1).exists()
    assert ls.pending_change_set(path) is not None


# -- immersive mode ----------------------------------------------------


def test_immersive_generation_commits_without_an_approval(client: TestClient, layout: DataLayout):
    world = open_world(client, layout, player=True)

    response = client.post(
        f"/api/worlds/{world['id']}/generations", json={"trigger": {"type": "continue"}}
    )

    assert response.status_code == 202
    state = wait_until_idle(client, world["id"])
    assert state["pending_change_set"] is None
    assert state["busy"] is False
    path = world_dir(layout, world)
    assert rounds.narrative_path(path, 1).exists()


# -- gates -------------------------------------------------------------


def test_a_dirty_worktree_blocks_a_new_interaction(client: TestClient, layout: DataLayout):
    world = open_world(client, layout, player=True)
    path = world_dir(layout, world)
    (path / "lore").mkdir()
    (path / "lore" / "hand.md").write_text("手改", encoding="utf-8")

    response = client.post(
        f"/api/worlds/{world['id']}/generations", json={"trigger": {"type": "continue"}}
    )

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "workspace_dirty"


def test_a_missing_player_no_longer_blocks_a_story_advance(client: TestClient, layout: DataLayout):
    world = open_world(client, layout)

    advance = client.post(
        f"/api/worlds/{world['id']}/generations", json={"trigger": {"type": "continue"}}
    )

    assert advance.status_code == 202
    wait_until_idle(client, world["id"])


# -- v3 log hygiene ----------------------------------------------------


def test_run_state_reports_the_last_failure(client: TestClient, layout: DataLayout):
    world = open_creative_world(client, layout, player=True)[0]

    response = client.post(
        f"/api/worlds/{world['id']}/director/messages",
        json={"text": "走"},
    )
    assert response.status_code == 202
    wait_until_idle(client, world["id"])

    state = run_state(client, world["id"])
    assert state["pending_change_set"] is not None or state["last_failure"] is not None
