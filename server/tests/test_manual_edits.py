"""Manual creative edits and external working-tree change management."""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import (
    client_for,
    commit_total,
    make_app,
    open_creative_world,
    open_world,
    run_state,
    start_and_wait,
    wait_until_idle,
    world_dir,
    write_credentials,
)

from server.engine import history as eng_history
from server.llm.preset import HistoryNode
from server.runtime.dirs import DataLayout
from server.world import attribution as att
from server.world import events as ev
from server.world import files as world_files
from server.world import git, node_link, rounds
from server.world import log_state as ls
from server.world import manual as world_manual


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    value = DataLayout(root=tmp_path / "data")
    value.ensure()
    write_credentials(value)
    return value


@pytest.fixture
def client(layout: DataLayout, tmp_path: Path):
    with client_for(make_app(layout, tmp_path, lambda _messages: "收到。")) as c:
        yield c


def _seed_completed_round(path: Path, round_no: int = 1, text: str = "第一轮正文。") -> None:
    rel = rounds.round_relative_path(round_no, "narrative.md")
    full = path / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(text, encoding="utf-8")
    git.commit_paths(path, message=f"seed round {round_no}", paths=[rel])


def test_in_app_edit_gates_interactions_and_commits_out_of_round(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    before_commits = commit_total(path)

    # Save a creative file with incomplete frontmatter: non-blocking warning allowed.
    saved = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "lore/harbor.md", "content": "未完成的设定草稿"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["warning"] is not None

    # Run state reports the uncommitted manual change and signature.
    state = run_state(client, world["id"])
    assert state["manual_changes_count"] == 1
    assert state["manual_changes_sig"]

    # GET /changes returns unified diff and allows committing out-of-round.
    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["in_round"] is False
    assert changes["can_commit"] is True
    assert changes["blocked_reason"] is None
    assert len(changes["files"]) == 1
    assert changes["files"][0]["op"] == "create"
    assert "+未完成的设定草稿" in changes["files"][0]["diff"]

    # Interaction & history gates block while uncommitted manual changes exist.
    blocked = client.post(
        f"/api/worlds/{world['id']}/director/messages", json={"text": "讨论"}
    )
    assert blocked.status_code == 409
    assert blocked.json()["details"]["reason"] == "workspace_dirty"

    # Commit explicitly as an ordinary out-of-round Git node (no Interaction-Id).
    committed = client.post(
        f"/api/worlds/{world['id']}/changes/commit", json={"note": "添加港口草稿"}
    )
    assert committed.status_code == 200, committed.text
    body = committed.json()
    assert body["in_round"] is False
    assert commit_total(path) == before_commits + 1
    assert not rounds.director_log_path(path, 1).exists()
    with git.repo_at(path) as repo:
        msg = git.commit_at(repo, body["commit"]).message.decode("utf-8")
    assert msg.startswith("manual: 添加港口草稿")
    assert node_link.interaction_id_of(msg) is None

    # Now run state is clean and director messages proceed again.
    clean = run_state(client, world["id"])
    assert clean["manual_changes_count"] == 0
    assert clean["manual_changes_sig"] == ""
    ok = client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "继续"})
    assert ok.status_code == 202, ok.text
    wait_until_idle(client, world["id"])


def test_in_round_manual_edit_preserves_prefix_and_projects_into_history(
    layout: DataLayout, tmp_path: Path
):
    captured: list[list[dict]] = []

    def responder(messages):
        captured.append(list(messages))
        return "已看到你的修改。"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world, path = open_creative_world(client, layout)

        # Start first interaction of round 1 to freeze the round prefix.
        first = client.post(
            f"/api/worlds/{world['id']}/director/messages", json={"text": "开场"}
        )
        assert first.status_code == 202, first.text
        wait_until_idle(client, world["id"])
        first_system = captured[0][0]["content"]
        first_context = [m["content"] for m in captured[0] if m["role"] == "user"][0]

        # Edit a creative file externally during round 1.
        lore = path / "lore" / "tide.md"
        lore.parent.mkdir(parents=True, exist_ok=True)
        lore.write_text(
            "---\ntype: Lore\ntitle: 潮汐\ndescription: 潮水规律\n---\n涨潮。",
            encoding="utf-8",
        )

        changes = client.get(f"/api/worlds/{world['id']}/changes").json()
        assert changes["in_round"] is True
        assert changes["round"] == 1
        assert changes["can_commit"] is True

        # Commit in-round manual edit.
        committed = client.post(
            f"/api/worlds/{world['id']}/changes/commit", json={"note": "补充潮汐"}
        )
        assert committed.status_code == 200, committed.text
        manual_sha = committed.json()["commit"]
        assert committed.json()["in_round"] is True

        # It is linked as a manual_edit event, never as an editable user input.
        assert manual_sha not in att.input_nodes(path)
        events = [event for _idx, event in ev.round_events_cached(path, 1)]
        manual_events = [event for event in events if ev.event_type(event) == ev.MANUAL_EDIT]
        assert len(manual_events) == 1
        assert manual_events[0]["note"] == "补充潮汐"

        # Director thread exposes the manual_edit with diff and node sha.
        thread = client.get(f"/api/worlds/{world['id']}/director/messages").json()["events"]
        thread_manual = [item for item in thread if item["event"] == "manual_edit"]
        assert len(thread_manual) == 1
        assert thread_manual[0]["node"] == manual_sha
        assert thread_manual[0]["text"] == "补充潮汐"
        assert "+涨潮。" in thread_manual[0]["files"][0]["diff"]

        # Next interaction in the same round keeps frozen prefix and gets <manual_edit> in history.
        second = client.post(
            f"/api/worlds/{world['id']}/director/messages", json={"text": "接着聊"}
        )
        assert second.status_code == 202, second.text
        wait_until_idle(client, world["id"])
        assert captured[1][0]["content"] == first_system
        assert captured[1][1]["content"] == first_context
        manual_msgs = [
            msg["content"]
            for msg in captured[1]
            if msg["role"] == "user" and "<manual_edit>" in msg["content"]
        ]
        assert len(manual_msgs) == 1
        assert "补充潮汐" in manual_msgs[0]
        assert "+涨潮。" in manual_msgs[0]

        # Prompt preview includes the manual edit in history count.
        preview = client.post("/api/prompts/preview", json={"world_id": world["id"]})
        assert preview.status_code == 200, preview.text
        assert preview.json()["history_completed"] >= 2

        # Budget eviction handles manual_edit cleanly.
        tiny = eng_history.select_history(
            HistoryNode(id="h1", name="本轮历史", enabled=True, budget=10),
            path,
            round_no=1,
        )
        assert tiny.evicted >= 1

        # Rollback before the manual edit restores both the file and the log.
        parent = git.parent_sha_at(path, manual_sha)
        assert parent is not None
        rolled = client.post(
            f"/api/worlds/{world['id']}/history/rollback", json={"node_sha": parent}
        )
        assert rolled.status_code == 200, rolled.text
        assert not lore.exists()
        assert not any(
            ev.event_type(event) == ev.MANUAL_EDIT
            for _idx, event in ev.round_events_cached(path, 1)
        )


def test_system_files_and_staged_changes_are_rejected_and_discardable(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    _seed_completed_round(path, 1, "旧正文。")

    # In-app write forbids system files and creating/deleting narrative.
    for bad_path, content in (
        ("world.json", "{}"),
        (".env", "SECRET=1"),
        ("plot/round-01/director.jsonl", "{}\n"),
        ("plot/round-02/narrative.md", "禁止新建正文"),
        ("plot/round-01/extra.md", "禁止"),
    ):
        resp = client.put(
            f"/api/worlds/{world['id']}/files", json={"path": bad_path, "content": content}
        )
        assert resp.status_code == 422, (bad_path, resp.text)

    # Deleting root index.md or narrative.md is forbidden.
    for bad_del in ("index.md", "plot/round-01/narrative.md", "world.json"):
        resp = client.request(
            "DELETE", f"/api/worlds/{world['id']}/files", json={"path": bad_del}
        )
        assert resp.status_code == 422, (bad_del, resp.text)

    # Updating an existing completed round narrative is allowed; empty is rejected.
    empty = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "plot/round-01/narrative.md", "content": "   "},
    )
    assert empty.status_code == 422
    ok_narr = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "plot/round-01/narrative.md", "content": "修订后的正文。"},
    )
    assert ok_narr.status_code == 200, ok_narr.text

    # Externally corrupting world.json blocks commit, then per-file discard recovers.
    orig_world_json = (path / "world.json").read_bytes()
    (path / "world.json").write_text("{broken", encoding="utf-8")
    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["can_commit"] is False
    assert changes["blocked_reason"] == "forbidden_changes"

    refused = client.post(f"/api/worlds/{world['id']}/changes/commit", json={})
    assert refused.status_code == 404

    discarded = client.post(
        f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["world.json"]}
    )
    assert discarded.status_code == 200, discarded.text
    assert (path / "world.json").read_bytes() == orig_world_json

    # Now only the narrative edit remains and can be committed cleanly.
    after = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert after["can_commit"] is True
    assert [f["path"] for f in after["files"]] == ["plot/round-01/narrative.md"]

    # Non-UTF-8 binary file externally added blocks commit.
    binary = path / "lore" / "blob.bin"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"\x80\x81\x00\xff")
    bin_changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert bin_changes["can_commit"] is False
    assert bin_changes["blocked_reason"] == "forbidden_changes"
    client.post(f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["lore/blob.bin"]})
    assert not binary.exists()

    # Commit the remaining narrative edit.
    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 200


def test_player_action_draft_is_excluded_from_manual_changes(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    saved = client.put(
        f"/api/worlds/{world['id']}/player-action", json={"text": "去码头看看"}
    )
    assert saved.status_code == 200, saved.text

    # Uncommitted current-round draft is AppOwned and never shows up as manual change.
    state = run_state(client, world["id"])
    assert state["manual_changes_count"] == 0
    assert state["manual_changes_sig"] == ""
    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["files"] == []

    # Editing another creative file and discarding all must keep player-action.md intact.
    note = path / "notes.txt"
    note.write_text("临时笔记", encoding="utf-8")
    assert run_state(client, world["id"])["manual_changes_count"] == 1
    discarded = client.post(f"/api/worlds/{world['id']}/changes/discard", json={})
    assert discarded.status_code == 200
    assert discarded.json()["discarded"] == ["notes.txt"]
    assert not note.exists()
    assert (path / "plot" / "round-01" / "player-action.md").read_text(
        encoding="utf-8"
    ) == "去码头看看"


def test_staged_index_blocks_commit_and_discard(client: TestClient, layout: DataLayout):
    world, path = open_creative_world(client, layout)
    extra = path / "staged.txt"
    extra.write_text("hello", encoding="utf-8")
    with git.repo_at(path) as repo:
        from dulwich import porcelain

        porcelain.add(repo, ["staged.txt"])

    state = run_state(client, world["id"])
    assert state["manual_changes_count"] == 1
    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["staged"] == ["staged.txt"]
    assert changes["can_commit"] is False
    assert changes["blocked_reason"] == "staged"

    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 409
    assert client.post(f"/api/worlds/{world['id']}/changes/discard", json={}).status_code == 409


def test_immersive_generate_is_blocked_until_manual_changes_committed(
    client: TestClient, layout: DataLayout
):
    world = open_world(client, layout)
    path = world_dir(layout, world)
    (path / "lore").mkdir(exist_ok=True)
    (path / "lore" / "a.txt").write_text("外部改动", encoding="utf-8")

    resp = client.post(
        f"/api/worlds/{world['id']}/generations",
        json={"trigger": {"type": "continue", "text": None}},
    )
    assert resp.status_code == 409
    assert resp.json()["details"]["reason"] == "workspace_dirty"

    assert client.post(f"/api/worlds/{world['id']}/changes/discard", json={}).status_code == 200
    assert run_state(client, world["id"])["manual_changes_count"] == 0


def test_in_app_delete_and_read_file(client: TestClient, layout: DataLayout):
    world, _path = open_creative_world(client, layout)
    assert (
        client.put(
            f"/api/worlds/{world['id']}/files",
            json={"path": "lore/sub/note.txt", "content": "内容"},
        ).status_code
        == 200
    )
    read = client.get(f"/api/worlds/{world['id']}/files", params={"path": "lore/sub/note.txt"})
    assert read.status_code == 200
    assert read.json()["content"] == "内容"

    deleted = client.request(
        "DELETE", f"/api/worlds/{world['id']}/files", json={"path": "lore/sub/note.txt"}
    )
    assert deleted.status_code == 200
    missing = client.get(f"/api/worlds/{world['id']}/files", params={"path": "lore/sub/note.txt"})
    assert missing.status_code == 404


def test_symlink_is_forbidden_and_unlinked_without_following(
    client: TestClient, layout: DataLayout, tmp_path: Path
):
    world, path = open_creative_world(client, layout)
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")
    link = path / "leak.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this host")

    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["can_commit"] is False
    assert changes["blocked_reason"] == "forbidden_changes"

    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 409
    assert client.post(
        f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["leak.txt"]}
    ).status_code == 200
    assert not link.exists()
    assert outside.read_text(encoding="utf-8") == "top-secret"


def test_hidden_external_files_block_commit_but_discard_cleanly(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    obsidian = path / ".obsidian" / "workspace.json"
    obsidian.parent.mkdir(parents=True, exist_ok=True)
    obsidian.write_text("{}", encoding="utf-8")
    ds_store = path / ".DS_Store"
    ds_store.write_text("x", encoding="utf-8")

    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["can_commit"] is False
    assert changes["blocked_reason"] == "forbidden_changes"
    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 409

    # Per-file discard of hidden file succeeds and prunes empty parent directory.
    assert (
        client.post(
            f"/api/worlds/{world['id']}/changes/discard",
            json={"paths": [".obsidian/workspace.json"]},
        ).status_code
        == 200
    )
    assert not obsidian.exists()
    assert not obsidian.parent.exists()

    # Discard all removes remaining hidden file.
    assert client.post(f"/api/worlds/{world['id']}/changes/discard", json={}).status_code == 200
    assert not ds_store.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_case_collision_with_head_is_blocked_and_discard_preserves_tracked_file(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    hero = path / "lore" / "Hero.md"
    hero.parent.mkdir(parents=True, exist_ok=True)
    hero.write_text("---\ntype: Character\ntitle: Hero\ndescription: x\n---\nhi", encoding="utf-8")
    git.commit_paths(path, message="add Hero", paths=["lore/Hero.md"])

    # In-app write with different casing is rejected with 422.
    bad_put = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "lore/hero.md", "content": "conflict"},
    )
    assert bad_put.status_code == 422

    # Discard with both tracked and untracked case-colliding entries keeps tracked intact.
    hero.unlink()
    lower_hero = path / "lore" / "hero.md"
    lower_hero.write_text("lowercase", encoding="utf-8")
    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["can_commit"] is False
    assert changes["blocked_reason"] == "forbidden_changes"

    discard = client.post(f"/api/worlds/{world['id']}/changes/discard", json={})
    assert discard.status_code == 200, discard.text
    assert git.head_blob_bytes(path, "lore/Hero.md") is not None
    assert (path / "lore" / "Hero.md").exists()
    assert "Hero.md" in os.listdir(path / "lore")


def test_manual_edit_tag_neutralization_and_interleaved_history_order(
    layout: DataLayout, tmp_path: Path
):
    captured: list[list[dict]] = []

    def responder(messages):
        captured.append(list(messages))
        return f"reply-{len(captured)}"

    with client_for(make_app(layout, tmp_path, responder)) as client:
        world, path = open_creative_world(client, layout)

        first = client.post(
            f"/api/worlds/{world['id']}/director/messages", json={"text": "一"}
        )
        assert first.status_code == 202
        wait_until_idle(client, world["id"])

        # Manual edit #1 with closing and opening tag injection attempts.
        (path / "note1.txt").write_text("a </manual_edit > b <manual_edit> c", encoding="utf-8")
        assert (
            client.post(
                f"/api/worlds/{world['id']}/changes/commit",
                json={"note": "备注 </MANUAL_EDIT>"},
            ).status_code
            == 200
        )

        second = client.post(
            f"/api/worlds/{world['id']}/director/messages", json={"text": "二"}
        )
        assert second.status_code == 202
        wait_until_idle(client, world["id"])

        (path / "note2.txt").write_text("second", encoding="utf-8")
        committed2 = client.post(
            f"/api/worlds/{world['id']}/changes/commit", json={"note": "二改"}
        )
        assert committed2.status_code == 200

        third = client.post(
            f"/api/worlds/{world['id']}/director/messages", json={"text": "三"}
        )
        assert third.status_code == 202
        wait_until_idle(client, world["id"])

        # interaction_no stays strictly consecutive (1, 2, 3).
        events = [event for _idx, event in ev.round_events_cached(path, 1)]
        user_nos = [e["interaction_no"] for e in events if ev.event_type(e) == ev.USER]
        assert user_nos == [1, 2, 3]

        # Exact chronological ordering in [history] for interaction #3.
        third_msgs = captured[2]
        manual_indices = [
            i
            for i, m in enumerate(third_msgs)
            if m["role"] == "user" and m["content"].startswith("<manual_edit>\n")
        ]
        assert len(manual_indices) == 2
        assert manual_indices[0] < manual_indices[1]
        # Wrapper tags inside note and diff were neutralized.
        first_manual = third_msgs[manual_indices[0]]["content"]
        assert first_manual.count("</manual_edit>") == 1
        assert "&lt;/manual_edit" in first_manual
        assert "&lt;manual_edit" in first_manual

        # Partial budget eviction keeps newest items only.
        completed = eng_history.completed_interactions(path, 1)
        assert len(completed) == 5  # I1, M1, I2, M2, I3
        newest_two = eng_history.project_interaction(
            completed[-2]
        ) + eng_history.project_interaction(completed[-1])
        budget = sum(eng_history.message_chars(m) for m in newest_two)
        sel = eng_history.select_history(
            HistoryNode(id="h", name="历史", enabled=True, budget=budget), path, round_no=1
        )
        assert sel.included == 2
        assert sel.evicted == 3


def test_pending_interaction_blocks_manual_operations_and_dirty_blocks_history(
    layout: DataLayout, tmp_path: Path
):
    with client_for(make_app(layout, tmp_path)) as client:
        world, path = open_creative_world(client, layout, player=True)
        _pending = start_and_wait(client, world["id"], "/director/messages")

        # Active pending interaction blocks write/delete/commit/discard with 409 pending.
        for resp in (
            client.put(f"/api/worlds/{world['id']}/files", json={"path": "x.txt", "content": "a"}),
            client.request("DELETE", f"/api/worlds/{world['id']}/files", json={"path": "x.txt"}),
            client.post(f"/api/worlds/{world['id']}/changes/commit", json={}),
            client.post(f"/api/worlds/{world['id']}/changes/discard", json={}),
        ):
            assert resp.status_code == 409, resp.text
            assert resp.json()["details"]["reason"] == "pending"

        changes = client.get(f"/api/worlds/{world['id']}/changes").json()
        assert changes["blocked_reason"] == "pending"
        assert changes["can_commit"] is False
        assert run_state(client, world["id"])["manual_changes_count"] == 0

        # Cancel pending, create a committed parent node, then dirty the tree.
        client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
        _seed_completed_round(path, 1, "正文。")
        with git.repo_at(path) as repo:
            tip = git.ref_sha(repo, "main")
            parent = git.parent_sha_at(path, tip)
        (path / "dirty.txt").write_text("dirty", encoding="utf-8")

        # History endpoints return 409 workspace_dirty.
        rollback_resp = client.post(
            f"/api/worlds/{world['id']}/history/rollback", json={"node_sha": parent}
        )
        assert rollback_resp.json()["details"]["reason"] == "workspace_dirty"
        branch_resp = client.post(
            f"/api/worlds/{world['id']}/history/branch",
            json={"node_sha": parent, "name": "alt"},
        )
        assert branch_resp.json()["details"]["reason"] == "workspace_dirty"


def test_player_action_rules_tracked_delete_deleted_world_json_and_diff_clip(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    _seed_completed_round(path, 1, "第一轮正文。")

    # Completed round player-action.md is editable; uncompleted round 2 is rejected.
    assert (
        client.put(
            f"/api/worlds/{world['id']}/files",
            json={"path": "plot/round-01/player-action.md", "content": "旧轮行动"},
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/worlds/{world['id']}/files",
            json={"path": "plot/round-02/player-action.md", "content": "未来轮"},
        ).status_code
        == 422
    )
    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 200

    # Parent segment occupied by a regular file returns 422 (not 500).
    client.put(f"/api/worlds/{world['id']}/files", json={"path": "plain.txt", "content": "x"})
    assert (
        client.put(
            f"/api/worlds/{world['id']}/files",
            json={"path": "plain.txt/child.txt", "content": "y"},
        ).status_code
        == 422
    )
    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 200

    # Deleting a tracked file commits cleanly and removes it from HEAD.
    deleted = client.request(
        "DELETE", f"/api/worlds/{world['id']}/files", json={"path": "plain.txt"}
    )
    assert deleted.status_code == 200
    del_changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert del_changes["files"][0]["op"] == "delete"
    assert "-x" in del_changes["files"][0]["diff"]
    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 200
    assert not git.head_has_path(path, "plain.txt")

    # Externally deleting world.json can still be inspected and recovered via discard.
    orig_world_json = (path / "world.json").read_bytes()
    (path / "world.json").unlink()
    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["can_commit"] is False
    assert changes["blocked_reason"] == "forbidden_changes"
    assert (
        client.post(
            f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["world.json"]}
        ).status_code
        == 200
    )
    assert (path / "world.json").read_bytes() == orig_world_json

    # Large in-round manual_edit diff keeps its unified diff header when clipped for display.
    started = client.post(
        f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"}
    )
    assert started.status_code == 202
    wait_until_idle(client, world["id"])
    big = "\n".join(f"line-{i:04d} " + ("x" * 20) for i in range(400))
    (path / "big.txt").write_text(big, encoding="utf-8")
    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 200
    thread = client.get(f"/api/worlds/{world['id']}/director/messages").json()["events"]
    manual = next(item for item in thread if item["event"] == "manual_edit")
    diff = manual["files"][0]["diff"]
    assert diff.startswith("--- /dev/null\n+++ b/big.txt\n@@ ")
    assert diff.endswith("…（后续差异已省略）")


def test_empty_commit_and_discard_validation(client: TestClient, layout: DataLayout):
    world, _path = open_creative_world(client, layout)
    assert client.post(f"/api/worlds/{world['id']}/changes/commit", json={}).status_code == 422
    assert (
        client.post(f"/api/worlds/{world['id']}/changes/discard", json={"paths": []}).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["nope.txt"]}
        ).status_code
        == 422
    )
    # Deleting untracked file inside nested dirs prunes empty parents.
    client.put(
        f"/api/worlds/{world['id']}/files", json={"path": "deep/a/b.txt", "content": "hi"}
    )
    client.request("DELETE", f"/api/worlds/{world['id']}/files", json={"path": "deep/a/b.txt"})
    assert not (world_dir(layout, world) / "deep").exists()


def test_corrupt_unrelated_world_does_not_break_head_recovery(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    broken = layout.worlds / "broken-unrelated"
    (broken / ".git").mkdir(parents=True, exist_ok=True)
    orig = (path / "world.json").read_bytes()
    (path / "world.json").write_text("{bad", encoding="utf-8")

    changes = client.get(f"/api/worlds/{world['id']}/changes")
    assert changes.status_code == 200
    assert changes.json()["blocked_reason"] == "forbidden_changes"
    assert (
        client.post(
            f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["world.json"]}
        ).status_code
        == 200
    )
    assert (path / "world.json").read_bytes() == orig


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_case_only_rename_and_per_file_discard_restore_canonical_head_file(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    original = "---\ntype: Character\ntitle: Hero\ndescription: x\n---\nhi"
    hero = path / "lore" / "Hero.md"
    hero.parent.mkdir(parents=True, exist_ok=True)
    hero.write_text(original, encoding="utf-8")
    git.commit_paths(path, message="add Hero", paths=["lore/Hero.md"])

    # 1. Case-only rename without changing bytes (two-step rename for NTFS).
    tmp = path / "lore" / "Hero.tmp"
    lower = path / "lore" / "hero.md"
    hero.rename(tmp)
    tmp.rename(lower)

    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["can_commit"] is False
    assert changes["blocked_reason"] == "forbidden_changes"

    discard = client.post(
        f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["lore/hero.md"]}
    )
    assert discard.status_code == 200, discard.text
    assert (path / "lore" / "Hero.md").exists()
    assert "Hero.md" in os.listdir(path / "lore")
    assert (path / "lore" / "Hero.md").read_text(encoding="utf-8") == original

    # 2. Modified content + per-file discard of mis-cased path also restores canonical HEAD file.
    hero.unlink()
    lower.write_text("changed-lowercase", encoding="utf-8")
    discard2 = client.post(
        f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["lore/hero.md"]}
    )
    assert discard2.status_code == 200, discard2.text
    assert (path / "lore" / "Hero.md").exists()
    assert "Hero.md" in os.listdir(path / "lore")
    assert (path / "lore" / "Hero.md").read_text(encoding="utf-8") == original


def test_discard_untracked_alias_targeting_git_preserves_git_config(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    git_config = path / ".git" / "config"
    orig_config = git_config.read_bytes()

    alias = path / "git_link"
    created_paths: list[str] = []
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(alias), str(path / ".git")],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            pytest.skip(f"cannot create directory junction: {proc.stderr.strip()}")
        created_paths.append("git_link")
    else:
        try:
            alias.symlink_to(path / ".git" / "config")
        except OSError as exc:
            pytest.skip(f"cannot create symlink: {exc}")
        created_paths.append("git_link")

    # Ensure discard_paths safely removes the alias without touching .git/config.
    git.discard_paths(path, created_paths)
    assert not os.path.lexists(alias)
    assert git_config.read_bytes() == orig_config

    # Recreate file symlink if permitted and verify API list + discard flow.
    file_alias = path / "git_cfg_link.txt"
    try:
        file_alias.symlink_to(git_config)
    except OSError:
        return
    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    assert changes["can_commit"] is False
    assert changes["blocked_reason"] == "forbidden_changes"
    resp = client.post(
        f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["git_cfg_link.txt"]}
    )
    assert resp.status_code == 200, resp.text
    assert not os.path.lexists(file_alias)
    assert git_config.read_bytes() == orig_config


def test_write_bytes_atomic_fails_fast_on_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from server.runtime import fs as runtime_fs

    target = tmp_path / "index.md"
    target.write_text("original", encoding="utf-8")
    calls = 0

    def denied(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise PermissionError("Access denied")

    monkeypatch.setattr(runtime_fs.os, "open", denied)
    with pytest.raises(PermissionError):
        runtime_fs.write_bytes_atomic(target, b"updated")
    assert calls == 1
    assert target.read_text(encoding="utf-8") == "original"


def test_draft_round_follows_the_workspace_when_no_interaction_is_open(
    client: TestClient, layout: DataLayout
):
    world, path = open_creative_world(client, layout)
    _seed_completed_round(path, 1, "第一轮正文。")

    # An externally created, untracked round-02 narrative moves the target round.
    external = path / rounds.round_relative_path(2, "narrative.md")
    external.parent.mkdir(parents=True, exist_ok=True)
    external.write_text("外部新建的第二轮正文。", encoding="utf-8")

    round_no = rounds.target_round_number(path)
    assert round_no == 3
    draft = rounds.round_relative_path(round_no, "player-action.md")
    draft_file = path / draft
    draft_file.parent.mkdir(parents=True, exist_ok=True)
    draft_file.write_text("去码头看看", encoding="utf-8")

    assert ls.app_owned_paths(path).draft == "plot/round-03/player-action.md"
    snapshot = world_manual.inspect_changes(path)
    assert draft not in [item.path for item in snapshot.files]
    assert all(item.reason != "只能修改已完成轮次的 player-action.md" for item in snapshot.files)


def test_in_app_save_checks_the_base_state_hash(client: TestClient, layout: DataLayout):
    world, path = open_creative_world(client, layout)
    note = path / "lore" / "note.md"
    created = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "lore/note.md", "content": "第一版", "before_sha256": None},
    )
    assert created.status_code == 200, created.text

    read = client.get(f"/api/worlds/{world['id']}/files", params={"path": "lore/note.md"})
    assert read.status_code == 200
    sha256 = read.json()["sha256"]
    assert sha256 == hashlib.sha256(note.read_bytes()).hexdigest()

    # The unchanged base state lets the save through.
    saved = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "lore/note.md", "content": "第二版", "before_sha256": sha256},
    )
    assert saved.status_code == 200, saved.text
    assert note.read_text(encoding="utf-8") == "第二版"

    # An external edit between load and save is reported, never overwritten.
    note.write_text("外部修改", encoding="utf-8")
    stale = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "lore/note.md", "content": "第三版", "before_sha256": sha256},
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["details"]["reason"] == "stale"
    assert note.read_text(encoding="utf-8") == "外部修改"

    # An external delete is stale too, and the save must not recreate the file.
    current = client.get(f"/api/worlds/{world['id']}/files", params={"path": "lore/note.md"})
    current_sha = current.json()["sha256"]
    note.unlink()
    gone = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "lore/note.md", "content": "第四版", "before_sha256": current_sha},
    )
    assert gone.status_code == 409, gone.text
    assert gone.json()["details"]["reason"] == "stale"
    assert not note.exists()

    # No base state means an unconditional overwrite.
    overwrite = client.put(
        f"/api/worlds/{world['id']}/files",
        json={"path": "lore/note.md", "content": "覆盖写入", "before_sha256": None},
    )
    assert overwrite.status_code == 200, overwrite.text
    assert note.read_text(encoding="utf-8") == "覆盖写入"


def test_trailing_newline_only_change_still_produces_a_diff(client: TestClient, layout: DataLayout):
    added = world_manual.unified_diff_text("lore/a.md", "第一行\n尾行", "第一行\n尾行\n")
    assert added.splitlines() == [
        "--- a/lore/a.md",
        "+++ b/lore/a.md",
        "@@ -2,1 +2,1 @@",
        "-尾行",
        "\\ No newline at end of file",
        "+尾行",
    ]
    removed = world_manual.unified_diff_text("lore/a.md", "第一行\n尾行\n", "第一行\n尾行")
    assert removed.splitlines() == [
        "--- a/lore/a.md",
        "+++ b/lore/a.md",
        "@@ -2,1 +2,1 @@",
        "-尾行",
        "+尾行",
        "\\ No newline at end of file",
    ]

    world, path = open_creative_world(client, layout)
    tracked = path / "lore" / "trail.md"
    tracked.parent.mkdir(parents=True, exist_ok=True)
    tracked.write_text("第一行\n尾行\n", encoding="utf-8")
    git.commit_paths(path, message="add trail", paths=["lore/trail.md"])
    tracked.write_text("第一行\n尾行", encoding="utf-8")

    changes = client.get(f"/api/worlds/{world['id']}/changes").json()
    item = next(entry for entry in changes["files"] if entry["path"] == "lore/trail.md")
    assert item["allowed"] is True
    assert "\\ No newline at end of file" in item["diff"]


def test_manual_edit_history_clips_a_long_diff(monkeypatch: pytest.MonkeyPatch):
    big_diff = "--- /dev/null\n+++ b/big.txt\n@@ -0,0 +1,400 @@\n" + "\n".join(
        "+" + "x" * 40 for _ in range(400)
    )
    assert len(big_diff) > world_files.READ_CHAR_LIMIT
    event = ev.manual_edit_event(
        interaction_id="a" * 32,
        round_no=1,
        files=[{"path": "big.txt", "op": "create", "diff": big_diff}],
    )

    clipped = eng_history.manual_edit_message(event)
    monkeypatch.setattr(world_files, "head_clip", lambda text: text)
    full = eng_history.manual_edit_message(event)

    assert eng_history.message_chars(clipped) < eng_history.message_chars(full)
    assert "--- /dev/null\n+++ b/big.txt\n@@ " in clipped["content"]
    assert clipped["content"].endswith("…（后续差异已省略）\n</manual_edit>")


@pytest.mark.skipif(os.name == "nt", reason="POSIX file names may contain ':'")
def test_colon_paths_are_restorable_on_posix(client: TestClient, layout: DataLayout):
    world, path = open_creative_world(client, layout)
    note = path / "notes" / "10:30.md"

    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("外部笔记", encoding="utf-8")
    single = client.post(
        f"/api/worlds/{world['id']}/changes/discard", json={"paths": ["notes/10:30.md"]}
    )
    assert single.status_code == 200, single.text
    assert not note.exists()

    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("外部笔记", encoding="utf-8")
    everything = client.post(f"/api/worlds/{world['id']}/changes/discard", json={})
    assert everything.status_code == 200, everything.text
    assert not note.exists()
    assert run_state(client, world["id"])["manual_changes_count"] == 0


def test_discard_still_refuses_unsafe_paths(client: TestClient, layout: DataLayout):
    _world, path = open_creative_world(client, layout)
    before = sorted(entry.name for entry in path.iterdir())
    for unsafe in ("../x", "/etc/passwd", "a\\b", ".git/config", "notes//x.md"):
        with pytest.raises(ValueError):
            git.discard_paths(path, [unsafe])
    assert sorted(entry.name for entry in path.iterdir()) == before
    assert (path / ".git" / "config").is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_discard_refuses_drive_relative_paths_on_windows(client: TestClient, layout: DataLayout):
    _world, path = open_creative_world(client, layout)
    with pytest.raises(ValueError):
        git.discard_paths(path, ["C:foo"])
