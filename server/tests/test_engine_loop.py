"""The generation loop: turns, tools, change sets and terminals."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path

import pytest
from support import as_reply, native_reply

from server.engine import runs
from server.engine.generation import GenerationRunner
from server.engine.interaction import GenerationContext
from server.engine.locks import WorldLocks
from server.llm import prompts, tools
from server.llm.client import ModelError, ModelReply, StreamDelta
from server.llm.preset import default_preset
from server.llm.profile import ModelProfile
from server.world import commit, effects, files, git, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world.paths import NARRATIVE_FILE

CONCEPT = "---\ntype: Character\ntitle: 康\ndescription: 守门人\n---\n\n身体\n"
LORE = "---\ntype: Lore\ntitle: 潮汐\ndescription: 每日两次\n---\n\n海水上涨\n"


class ScriptedClient:
    """A fake model that pops one scripted reply per call.

    A scripted item is a ``ModelReply``, plain text, a list of
    ``(name, arguments)`` tool calls, a callable producing any of these from
    the messages, or an exception to raise. Unfixed call ids are fresh for
    every reply, the way a provider issues them.
    """

    def __init__(self, replies) -> None:
        self._replies = list(replies)
        self.calls: list[list[dict]] = []
        self.tool_payloads: list[list[dict] | None] = []

    async def complete(
        self, messages: list[dict], *, tools: list[dict] | None = None
    ) -> ModelReply:
        self.calls.append([dict(message) for message in messages])
        self.tool_payloads.append(tools)
        if not self._replies:
            raise AssertionError("the loop called the model more times than scripted")
        reply = self._replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            reply = reply(messages)
        return as_reply(reply)


class BlockingClient:
    """A fake model whose first call blocks until it is released or cancelled."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.released = asyncio.Event()
        self.cancelled = False

    async def complete(
        self, messages: list[dict], *, tools: list[dict] | None = None
    ) -> ModelReply:
        self.started.set()
        try:
            await asyncio.wait_for(self.released.wait(), timeout=10)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return ModelReply.from_text("迟到的回复")


class PartialStreamClient:
    """A streaming fake: emits text, then blocks until cancelled."""

    def __init__(self, text: str = "已经显示的正文") -> None:
        self.text = text
        self.started = asyncio.Event()
        self.cancelled = False

    async def complete(
        self, messages: list[dict], *, tools: list[dict] | None = None
    ) -> ModelReply:
        raise AssertionError("a streaming client must use stream()")

    async def stream(self, messages: list[dict], *, tools: list[dict] | None = None):
        self.started.set()
        yield StreamDelta(kind="text", text=self.text)
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        yield StreamDelta(kind="done", reply=ModelReply.from_text(self.text))


class SwallowingStreamClient:
    """A streaming fake that swallows the first cancellation of its stream."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.swallowed = 0

    async def complete(
        self, messages: list[dict], *, tools: list[dict] | None = None
    ) -> ModelReply:
        raise AssertionError("a streaming client must use stream()")

    async def stream(self, messages: list[dict], *, tools: list[dict] | None = None):
        self.started.set()
        yield StreamDelta(kind="text", text="半截正文")
        while True:
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                self.swallowed += 1
                if self.swallowed > 1:
                    raise


def make_world(tmp_path: Path) -> Path:
    world = tmp_path / "world"
    world.mkdir()
    (world / "world.json").write_text(
        json.dumps({"schema_version": 1, "id": "w", "name": "雾港", "created_at": "t"}),
        encoding="utf-8",
    )
    (world / "index.md").write_text("# 索引\n", encoding="utf-8", newline="\n")
    (world / "characters").mkdir()
    (world / "characters" / "k.md").write_text(CONCEPT, encoding="utf-8", newline="\n")
    git.init_repo(world)
    git.commit_paths(world, message="init: 初始化", line="main")
    return world


def make_context(
    world: Path,
    *,
    player: bool = True,
    grants: tuple[Path, ...] = (),
) -> GenerationContext:
    return GenerationContext(
        world_id="world-1",
        world_dir=world,
        world_name="雾港",
        line="main",
        profile_name="local",
        profile=ModelProfile(
            base_url="http://127.0.0.1:11434/v1",
            model="test-model",
            timeout_seconds=5.0,
            max_retries=0,
        ),
        player=(
            prompts.ConceptEntry("characters/k.md", "Character", "康", "守门人", "身体")
            if player
            else None
        ),
        grants=grants,
    )


def runner_for(replies) -> GenerationRunner:
    # One client for the whole interaction: the factory is called once per
    # model reply, so building a fresh scripted client each time would replay
    # the script from the start forever.
    client = ScriptedClient(replies)
    return GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )


def narrative_path_of(messages: list[dict]) -> str:
    """The narrative path the prompt names for this round."""
    return re.search(r"plot/round-\d+/narrative\.md", messages[0]["content"]).group(0)


def narrative(messages: list[dict], body: str = "正文") -> list[tuple]:
    return [("write", {"path": narrative_path_of(messages), "content": body})]


def write(messages: list[dict], path: str, body: str) -> list[tuple]:
    return [("write", {"path": path, "content": body})]


def read(messages: list[dict], path: str) -> list[tuple]:
    return [("read", {"path": path})]


def events_of(world: Path, number: int = 1) -> list[dict]:
    return ev.read_events(world, number)


def types_of(world: Path, number: int = 1) -> list[str | None]:
    return [ev.event_type(event) for event in events_of(world, number)]


async def generate(runner: GenerationRunner, ctx: GenerationContext, **kwargs) -> None:
    runner.runs.begin(ctx.world_id)
    await runner.start_story_turn(ctx, round_no=1, mode=kwargs.pop("mode", "creative"), **kwargs)


# -- creative loop -------------------------------------------------------


async def test_creative_generation_suspends_on_its_change_set(tmp_path: Path):
    world = make_world(tmp_path)
    runner = runner_for([narrative])

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    assert types_of(world) == ["user", "model_reply", "tool_call", "tool_result", "change_set"]
    pending = ls.pending_change_set(world)
    assert pending is not None
    assert pending.change_set["files"][0]["path"] == rounds.round_relative_path(1, NARRATIVE_FILE)
    # Nothing is committed or applied while the author decides.
    assert not rounds.narrative_path(world, 1).exists()
    assert runner.runs.is_generating("world-1") is False


async def test_immersive_generation_applies_and_commits_one_node(tmp_path: Path):
    world = make_world(tmp_path)
    runner = runner_for([narrative, "完成。"])

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    assert rounds.narrative_path(world, 1).read_text(encoding="utf-8").endswith("正文")
    assert ls.open_interaction(world) is None
    assert ls.pending_change_set(world) is None
    with git.repo_at(world) as repo:
        tip = git.ref_sha(repo, "main")
        assert tip is not None
        subject = repo.object_store[tip.encode()].message.decode("utf-8")
    assert subject.startswith("round-01 #1")


async def test_a_failed_final_commit_logs_and_leaves_interaction_open(tmp_path: Path, monkeypatch):
    """When the final commit fails, no second log-only commit is attempted."""
    world = make_world(tmp_path)
    runner = runner_for([narrative, "完成。"])
    attempts: list[commit.Operation] = []

    def failing(world_dir: Path, operation: commit.Operation) -> str:
        attempts.append(operation)
        raise OSError("disk full")

    monkeypatch.setattr(commit, "commit_interaction", failing)

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    assert len(attempts) == 1
    assert runner.runs.run_state("world-1")["busy"] is False
    assert ls.status_snapshot(world).open is not None
    # What was applied stays in the worktree, and no node claims it.
    assert rounds.narrative_path(world, 1).read_text(encoding="utf-8").endswith("正文")
    assert rounds.round_relative_path(1, NARRATIVE_FILE) in git.worktree_changes(world).dirty


async def test_the_loop_reads_before_writing_and_reads_back(tmp_path: Path):
    world = make_world(tmp_path)
    replies = [
        lambda messages: read(messages, "characters/k.md"),
        lambda messages: write(messages, "characters/k.md", CONCEPT.replace("身体", "旧伤")),
        narrative,
        "完成。",
    ]
    runner = runner_for(replies)

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    types = types_of(world)
    assert types.count("model_reply") == 4
    assert types.count("tool_call") == 3
    assert types.count("change_set") == 2
    assert "旧伤" in (world / "characters" / "k.md").read_text(encoding="utf-8")


async def test_a_read_result_is_fed_back_to_the_model(tmp_path: Path):
    world = make_world(tmp_path)
    replies = [
        lambda messages: read(messages, "characters/k.md"),
        narrative,
        "完成。",
    ]
    runner = runner_for(replies)

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    tool_results = [event for event in events_of(world) if ev.event_type(event) == ev.TOOL_RESULT]
    assert tool_results[0]["ok"] is True
    assert "身体" in tool_results[0]["content"]


async def test_a_granted_external_read_is_served_and_an_ungranted_one_is_refused(
    tmp_path: Path,
):
    world = make_world(tmp_path)
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "ref.md").write_text("外部资料", encoding="utf-8")
    outside = str(notes / "ref.md")
    replies = [
        lambda messages: read(messages, outside),
        "参考完成。",
    ]
    runner = runner_for(replies)

    await generate(
        runner,
        make_context(world, grants=(notes.resolve(),)),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )
    results = [event for event in events_of(world) if ev.event_type(event) == ev.TOOL_RESULT]
    assert results[0]["ok"] is True
    assert results[0]["content"] == "外部资料"
    # A native path arrives normalized, whatever separators the model used.
    assert results[0]["path"] == outside.replace("\\", "/")

    refused_root = tmp_path / "refused"
    refused_root.mkdir()
    refused_world = make_world(refused_root)
    refused = runner_for([lambda messages: read(messages, outside), "读不到。"])
    await generate(
        refused,
        make_context(refused_world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )
    refused_results = [
        event for event in events_of(refused_world) if ev.event_type(event) == ev.TOOL_RESULT
    ]
    assert refused_results[0]["ok"] is False
    assert refused_results[0]["error"] == "outside the world: no external directory is granted yet"


async def test_a_dropped_only_change_set_keeps_the_loop_going(tmp_path: Path):
    world = make_world(tmp_path)
    replies = [
        lambda messages: write(messages, "world.json", "{}"),
        narrative,
        "完成。",
    ]
    runner = runner_for(replies)

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    types = types_of(world)
    assert "change_set" in types
    assert types.count("model_reply") == 3
    # The dropped write still leaves a failed tool result, and the change set
    # only holds the narrative from the second reply.
    failed = [
        event
        for event in events_of(world)
        if ev.event_type(event) == ev.TOOL_RESULT and not event["ok"]
    ]
    assert failed and "world.json" in failed[0]["summary"]


async def test_an_empty_net_effect_never_becomes_a_change_set(tmp_path: Path):
    world = make_world(tmp_path)
    replies = [
        lambda messages: write(messages, "world.json", "{}"),
        narrative,
        "完成。",
    ]
    runner = runner_for(replies)

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    change_sets = [event for event in events_of(world) if ev.event_type(event) == ev.CHANGE_SET]
    assert len(change_sets) == 1
    assert change_sets[0]["files"][0]["path"].endswith("narrative.md")


async def test_the_loop_feeds_its_own_reply_back_to_the_model(tmp_path: Path):
    """Every tool result must answer the assistant reply that asked for it."""
    world = make_world(tmp_path)
    replies = [
        lambda messages: read(messages, "characters/k.md"),
        narrative,
        "完成。",
    ]
    client = ScriptedClient(replies)
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    # The log keeps the result with its content...
    logged = [event for event in events_of(world) if ev.event_type(event) == ev.TOOL_RESULT]
    assert logged[0]["ok"] is True and "身体" in logged[0]["content"]
    # ...and the model sees it as a tool message right after the asking reply.
    second = client.calls[1]
    assert [message["role"] for message in second] == [
        "system",
        "user",
        "user",
        "assistant",
        "tool",
    ]
    assert second[3]["tool_calls"][0]["function"]["name"] == "read"
    assert second[4]["tool_call_id"] == second[3]["tool_calls"][0]["id"]
    assert "身体" in second[4]["content"]


async def test_a_fully_dropped_change_set_is_reported_to_the_model(tmp_path: Path):
    """Refused writes must say why, or the next reply repeats the mistake."""
    world = make_world(tmp_path)
    replies = [
        lambda messages: write(messages, "world.json", "{}"),
        narrative,
        "完成。",
    ]
    client = ScriptedClient(replies)
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    feedback = client.calls[1][-1]
    assert feedback["role"] == "tool"
    assert feedback["tool_call_id"] == client.calls[1][-2]["tool_calls"][0]["id"]
    assert "world.json is program-managed" in feedback["content"]


def approve_pending(world: Path, pending: ls.PendingChangeSet) -> None:
    """Apply a pending change set and stage its approval, like the API does."""
    interaction_id = str(pending.change_set.get("interaction_id") or "")
    effects.apply_and_approve(
        world,
        line="main",
        round_no=pending.round_no,
        change_set=pending.change_set,
        applied=ev.change_set_ops(pending.change_set),
        seq=ls.next_seq(ls.find_interaction(world, interaction_id)),
        auto=False,
    )


async def test_a_resumed_loop_replays_the_dropped_write_feedback(tmp_path: Path):
    """The message the model saw before an approval must come back on resume."""
    world = make_world(tmp_path)
    state = {"step": 0}

    def responder(messages):
        state["step"] += 1
        if state["step"] == 1:
            return write(messages, "world.json", "{}")
        return narrative(messages)

    client = ScriptedClient([responder, responder, responder, responder])
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})
    pending = ls.pending_change_set(world)
    assert pending is not None

    # Approving resumes the loop from the log, without re-running anything.
    approve_pending(world, pending)
    runner.runs.begin("world-1")
    await runner.resume(
        make_context(world), interaction_id=str(pending.change_set["interaction_id"])
    )
    runner.runs.end("world-1")

    resumed = client.calls[-1]
    tool_messages = [message for message in resumed if message["role"] == "tool"]
    assert any("world.json is program-managed" in message["content"] for message in tool_messages)
    assert any(
        "change-set-1" in message["content"] for message in resumed if message["role"] == "user"
    )


async def test_a_resumed_loop_shows_the_same_message_sequence_as_the_live_loop(
    tmp_path: Path,
):
    """D27: the replay's messages are the live loop's messages, exactly.

    A creative loop with two approved change sets must, after the second
    approval, see the very sequence the live loop had built in memory,
    including every ``change-set-N`` result id.
    """
    world = make_world(tmp_path)
    replies = [
        lambda messages: narrative(messages),
        lambda messages: narrative(messages, "正文二"),
        lambda messages: "完成。",
    ]
    client = ScriptedClient(replies)
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    ctx = make_context(world)
    await generate(runner, ctx, trigger={"type": "continue", "text": None})

    first = ls.pending_change_set(world)
    assert first is not None, types_of(world)
    approve_pending(world, first)
    runner.runs.begin("world-1")
    await runner.resume(ctx, interaction_id=str(first.change_set["interaction_id"]))
    runner.runs.end("world-1")
    live = client.calls[-1]

    second = ls.pending_change_set(world)
    assert second is not None, types_of(world)
    approve_pending(world, second)
    runner.runs.begin("world-1")
    await runner.resume(ctx, interaction_id=str(second.change_set["interaction_id"]))
    runner.runs.end("world-1")
    resumed = client.calls[-1]

    # The live opening user message carries the world before the first change
    # set was applied; the resume assembles the world as it is now. That one
    # message legitimately differs - everything after it, the whole
    # interaction history the model must see again, has to match exactly.
    assert resumed[2 : len(live)] == live[2:]
    # Both approvals were replayed; their feedback ids must be 1 and 2.
    ids = [
        line
        for message in resumed
        if message["role"] == "user" and isinstance(message.get("content"), str)
        for line in message["content"].splitlines()
        if line.startswith('<change_set id="')
    ]
    assert ids == [
        '<change_set id="change-set-1" status="applied">',
        '<change_set id="change-set-2" status="applied">',
    ]


async def test_a_story_round_without_a_narrative_fails(tmp_path: Path):
    """Advancing a round without the narrative is a protocol violation."""
    world = make_world(tmp_path)
    runner = runner_for(["写完了。"])

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    events = events_of(world)
    assert types_of(world) == ["user", "model_reply", "failed"]
    assert events[-1]["phase"] == "protocol"
    assert events[-1]["error"]["cause"] == "narrative_missing"


async def test_a_chat_text_reply_ends_the_interaction(tmp_path: Path):
    world = make_world(tmp_path)
    runner = runner_for(["我们聊聊设定吧。"])

    runner.runs.begin("world-1")
    await runner.start_director_turn(make_context(world), round_no=1, user_text="聊聊")

    assert types_of(world) == ["user", "model_reply", "assistant"]
    assert ls.open_interaction(world) is None
    with git.repo_at(world) as repo:
        tip = git.ref_sha(repo, "main")
        subject = repo.object_store[tip.encode()].message.decode("utf-8")
    assert subject.startswith("round-01 #1 · 聊聊")


async def test_chat_interactions_store_increasing_round_numbers(tmp_path: Path):
    world = make_world(tmp_path)
    runner = runner_for(["第一次回答。", "第二次回答。"])
    for text in ("第一问", "第二问"):
        runner.runs.begin("world-1")
        await runner.start_director_turn(make_context(world), round_no=1, user_text=text)

    users = [event for event in events_of(world) if ev.event_type(event) == "user"]
    assert [event["interaction_no"] for event in users] == [1, 2]
    assert [event["text"] for event in users] == ["第一问", "第二问"]
    with git.repo_at(world) as repo:
        tip = git.ref_sha(repo, "main")
        assert tip is not None
        messages = [entry.commit for entry in repo.get_walker()]
    subjects = sorted(commit.message.decode("utf-8").splitlines()[0] for commit in messages)
    assert subjects == ["init: 初始化", "round-01 #1 · 第一问", "round-01 #2 · 第二问"]


async def test_an_applied_blank_narrative_still_fails(tmp_path: Path):
    """An applied change set must not skip the acceptance rule for its target."""
    world = make_world(tmp_path)
    runner = runner_for([lambda messages: narrative(messages, body="   "), "完成。"])

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed
    assert failed[0]["error"]["cause"] == "narrative_missing"
    assert not (world / rounds.round_relative_path(1, NARRATIVE_FILE)).exists()


async def test_a_model_error_records_a_model_failure(tmp_path: Path):
    world = make_world(tmp_path)
    runner = runner_for([ModelError("response", "boom")])

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "model"


class FailingStreamClient:
    """A streaming fake whose stream raises a classified model error."""

    async def complete(
        self, messages: list[dict], *, tools: list[dict] | None = None
    ) -> ModelReply:
        raise AssertionError("a streaming client must use stream()")

    async def stream(self, messages: list[dict], *, tools: list[dict] | None = None):
        raise ModelError("timeout", "model request timed out")
        yield  # pragma: no cover - keeps this an async generator


async def test_a_streaming_model_error_keeps_its_model_phase(tmp_path: Path):
    world = make_world(tmp_path)
    runner = GenerationRunner(
        WorldLocks(),
        client_factory=lambda profile: FailingStreamClient(),
        preset_loader=default_preset,
    )

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "model"
    assert failed[0]["error"]["cause"] == "timeout"


async def test_an_unexpected_error_still_closes_the_interaction(
    tmp_path: Path, monkeypatch, caplog
):
    """A bug anywhere in the loop must not leave an interaction nobody can finish."""
    world = make_world(tmp_path)
    runner = runner_for([lambda messages: read(messages, "characters/k.md"), narrative])

    async def broken_reads(request, state, handle, plan):
        raise RuntimeError("the read table vanished")

    monkeypatch.setattr(runner.tools, "run_reads", broken_reads)
    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    failed = events_of(world)[-1]
    assert ev.event_type(failed) == ev.FAILED
    assert failed["phase"] == "internal"
    assert failed["error"] == {"cause": "internal", "message": "the read table vanished"}
    # The bug is logged with its traceback, never swallowed.
    errors = [record for record in caplog.records if record.levelname == "ERROR"]
    assert [str(record.exc_info[1]) for record in errors] == ["the read table vanished"]
    assert runner.runs.is_generating("world-1") is False
    assert ls.status_snapshot(world).open is None

    # The next input starts as usual instead of being refused as interrupted.
    monkeypatch.undo()
    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    assert ls.pending_change_set(world) is not None


async def test_waiting_for_approval_releases_busy_and_keeps_the_pending_change_set(tmp_path: Path):
    """A suspended interaction is idle: no handle, no live output, one pending change set."""
    world = make_world(tmp_path)
    client = ScriptedClient([narrative])
    runner = GenerationRunner(
        WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=default_preset,
    )

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    state = runner.runs.run_state("world-1")
    assert state["busy"] is False
    assert state["live"] is None
    assert runner.runs.is_generating("world-1") is False
    assert ls.pending_change_set(world) is not None


async def test_a_fully_dropped_change_set_keeps_the_hint_until_the_next_model_call(
    tmp_path: Path, monkeypatch
):
    """No change set will show this reply: its hint stays until the next model call clears it."""

    class PreparingClient:
        def __init__(self) -> None:
            self._replies = [lambda messages: write(messages, "world.json", "{}"), "无法写入。"]

        async def complete(self, messages, *, tools=None):
            raise AssertionError("a streaming client must use stream()")

        async def stream(self, messages, *, tools=None):
            from support import as_reply

            reply = self._replies.pop(0)
            reply = reply(messages) if callable(reply) else reply
            yield StreamDelta(kind="tool", tool_index=0, tool_name="write")
            yield StreamDelta(kind="done", reply=as_reply(reply))

    world = make_world(tmp_path)
    client = PreparingClient()
    runner = GenerationRunner(
        WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=default_preset,
    )

    captured: dict = {}
    original = runner.tools.run_writes

    async def spy(request, state, handle, plan, text):
        result = await original(request, state, handle, plan, text)
        captured.update(runner.runs.run_state("world-1")["live"])
        return result

    monkeypatch.setattr(runner.tools, "run_writes", spy)
    at_call: list[dict | None] = []
    original_call = runner.model.call

    async def call_spy(request, state, handle):
        at_call.append(runner.runs.run_state("world-1")["live"])
        return await original_call(request, state, handle)

    runner.model.call = call_spy
    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    # Every write was refused: the tool line says so, and nothing in the thread
    # covers the reply, so its hint is still live.
    assert captured["preparing"] is True
    assert [(tool["name"], tool["done"], tool["ok"]) for tool in captured["tools"]] == [
        ("write", True, False)
    ]
    assert "change_set" not in types_of(world)
    # The next model call starts clean.
    assert len(at_call) == 2
    assert at_call[1]["preparing"] is False
    assert at_call[1]["text"] == ""
    assert at_call[1]["tools"] == []
    assert runner.runs.run_state("world-1")["live"] is None


async def test_cancelling_a_stream_keeps_the_text_already_shown(tmp_path: Path):
    """The browser saw the deltas; the failed node must carry that text."""
    world = make_world(tmp_path)
    client = PartialStreamClient("半截正文")
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    ctx = make_context(world)
    runner.runs.begin(ctx.world_id)
    task = asyncio.create_task(
        runner.start_story_turn(
            ctx, round_no=1, mode="creative", trigger={"type": "continue", "text": None}
        )
    )
    await client.started.wait()
    await asyncio.sleep(0.01)
    runner.runs.request_cancel(ctx.world_id)
    await task

    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "cancelled"
    assert failed[0]["text"] == "半截正文"
    assert client.cancelled is True
    assert ls.open_interaction(world) is None


async def test_a_stream_that_swallows_the_cancel_is_abandoned_after_one_grace(
    tmp_path: Path, monkeypatch
):
    """The stream gets one bounded cancel grace instead of hanging forever."""
    monkeypatch.setattr(runs, "CANCEL_GRACE", 0.05)
    world = make_world(tmp_path)
    client = SwallowingStreamClient()
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    ctx = make_context(world)
    runner.runs.begin(ctx.world_id)
    task = asyncio.create_task(
        runner.start_story_turn(
            ctx, round_no=1, mode="creative", trigger={"type": "continue", "text": None}
        )
    )
    await client.started.wait()
    await asyncio.sleep(0.01)
    runner.runs.request_cancel(ctx.world_id)
    done, _pending = await asyncio.wait({task}, timeout=5)
    assert task in done, "the interaction did not end within 5 s after the cancel"

    assert client.swallowed == 1
    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "cancelled"
    assert failed[0]["text"] == "半截正文"
    assert ls.open_interaction(world) is None


async def test_a_cancelled_blocked_model_call_settles_the_interaction(tmp_path: Path):
    world = make_world(tmp_path)
    client = BlockingClient()
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    ctx = make_context(world)
    runner.runs.begin(ctx.world_id)
    task = asyncio.create_task(
        runner.start_story_turn(
            ctx, round_no=1, mode="creative", trigger={"type": "continue", "text": None}
        )
    )
    await client.started.wait()

    assert runner.runs.request_cancel(ctx.world_id) is True
    await task

    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "cancelled"
    assert client.cancelled is True
    assert ls.open_interaction(world) is None


async def test_cancelling_keeps_already_applied_content(tmp_path: Path):
    world = make_world(tmp_path)
    replies = [
        narrative,
        BlockingClient,
    ]
    client = ScriptedClient(replies[:1])
    blocking = BlockingClient()

    class Mixed:
        async def complete(self, messages, *, tools=None):
            if not client._replies:
                return await blocking.complete(messages, tools=tools)
            return await client.complete(messages, tools=tools)

    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: Mixed(), preset_loader=default_preset
    )
    ctx = make_context(world)
    runner.runs.begin(ctx.world_id)
    task = asyncio.create_task(
        runner.start_story_turn(
            ctx, round_no=1, mode="immersive", trigger={"type": "continue", "text": None}
        )
    )
    await blocking.started.wait()
    runner.runs.request_cancel(ctx.world_id)
    await task

    assert rounds.narrative_path(world, 1).exists()
    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "cancelled"
    # The applied narrative is committed with the cancelled interaction.
    assert "plot/round-01/narrative.md" not in git.worktree_changes(world).untracked


async def test_cancelling_is_not_dropped_when_it_arrives_with_the_reply(tmp_path: Path):
    """A cancel that races the model reply must still close the interaction.

    The reply is produced and the cancel is requested in the same callback, so
    both futures are ready when the loop looks. Nothing from that reply may be
    applied, and the interaction must end as cancelled.
    """
    world = make_world(tmp_path)
    state = {"sent": False}

    def responder(messages: list[dict]) -> list[tuple] | str:
        if not state["sent"]:
            state["sent"] = True
            return narrative(messages)
        return "完成。"

    class Racing:
        async def complete(self, messages, *, tools=None):
            reply = responder(messages)
            runner.runs.request_cancel("world-1")
            return as_reply(reply)

    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: Racing(), preset_loader=default_preset
    )

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    assert not rounds.narrative_path(world, 1).exists()
    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "cancelled"
    assert ls.open_interaction(world) is None
    assert ls.pending_change_set(world) is None


async def test_cancelling_right_after_spawn_is_not_lost(tmp_path: Path):
    """A cancel that arrives before the task registers its handle sticks."""
    world = make_world(tmp_path)
    client = BlockingClient()
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    ctx = make_context(world)
    runner.runs.begin(ctx.world_id)

    # Claim the world without scheduling the task yet, then cancel.
    assert runner.runs.request_cancel(ctx.world_id) is True
    assert runner.runs.run_state(ctx.world_id)["cancelling"] is True

    await runner.start_story_turn(
        ctx, round_no=1, mode="creative", trigger={"type": "continue", "text": None}
    )

    failed = [event for event in events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "cancelled"
    assert client.started.is_set() is False


async def test_a_concept_write_without_frontmatter_is_dropped_not_staged(tmp_path: Path):
    """An invalid concept is dropped at fold time, so it never reaches a card."""
    world = make_world(tmp_path)
    runner = runner_for(
        [
            lambda messages: write(messages, "lore/bad.md", "no frontmatter"),
            narrative,
            "完成。",
        ]
    )

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    results = [event for event in events_of(world) if ev.event_type(event) == ev.TOOL_RESULT]
    assert any("frontmatter" in str(event.get("error")) for event in results)
    assert not (world / "lore" / "bad.md").exists()
    change_sets = [event for event in events_of(world) if ev.event_type(event) == ev.CHANGE_SET]
    assert len(change_sets) == 1
    assert change_sets[0]["files"][0]["path"].endswith("narrative.md")


async def test_the_loop_has_no_step_budget(tmp_path: Path):
    """A long productive loop is never cut off by a step count."""
    world = make_world(tmp_path)
    reads = [
        (
            lambda messages, i=index: native_reply(
                read(messages, "characters/k.md"), f"第 {i} 次确认"
            )
        )
        for index in range(60)
    ]
    runner = runner_for([*reads, narrative, "完成。"])

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    assert types_of(world).count("model_reply") == 62
    assert rounds.narrative_path(world, 1).exists()


async def test_immersive_mode_keeps_auto_approving_without_a_limit(tmp_path: Path):
    """Immersive mode has no auto-approval ceiling: only the author stops it."""
    world = make_world(tmp_path)
    writes = [
        (lambda messages, i=index: write(messages, f"characters/extra-{i}.md", CONCEPT))
        for index in range(13)
    ]
    runner = runner_for([*writes, narrative, "完成。"])

    await generate(
        runner,
        make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    assert "failed" not in types_of(world)
    assert types_of(world).count("model_reply") == 15
    paths = [world / "characters" / f"extra-{i}.md" for i in range(13)]
    paths.append(rounds.narrative_path(world, 1))
    assert all(path.is_file() for path in paths)
    with git.repo_at(world) as repo:
        tip = git.ref_sha(repo, "main")
        assert tip is not None
        subject = repo.object_store[tip.encode()].message.decode("utf-8")
    assert subject.startswith("round-01 #1")


# -- the tool-call protocol -------------------------------------------------


def tool_message_ids(messages: list[dict]) -> list[str]:
    return [message["tool_call_id"] for message in messages if message["role"] == "tool"]


async def test_the_loop_declares_the_tools_and_replays_native_messages(tmp_path: Path):
    """Tool schemas travel in the request; the replay reproduces every message."""
    world = make_world(tmp_path)
    narrative_path = rounds.round_relative_path(1, NARRATIVE_FILE)
    replies = [
        native_reply([("call_read", "read", {"path": "characters/k.md"})], "先读角色。"),
        native_reply(
            [("call_write", "write", {"path": narrative_path, "content": "正文"})], "写入正文。"
        ),
        "完成。",
    ]
    client = ScriptedClient(replies)
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    assert client.tool_payloads[0] == tools.TOOL_DEFS
    replies_log = [event for event in events_of(world) if ev.event_type(event) == ev.MODEL_REPLY]
    assert replies_log[0]["calls"] == [
        {"id": "call_read", "name": "read", "arguments": {"path": "characters/k.md"}}
    ]
    pending = ls.pending_change_set(world)
    assert pending is not None, types_of(world)

    approve_pending(world, pending)
    runner.runs.begin("world-1")
    await runner.resume(
        make_context(world), interaction_id=str(pending.change_set["interaction_id"])
    )
    runner.runs.end("world-1")

    assert types_of(world)[-1] == "assistant"
    resumed = client.calls[-1]
    assistant = [message for message in resumed if message["role"] == "assistant"]
    assert assistant[0]["tool_calls"][0]["id"] == "call_read"
    tool_messages = [message for message in resumed if message["role"] == "tool"]
    assert [message["tool_call_id"] for message in tool_messages] == ["call_read", "call_write"]
    # The replayed write result carries the same summary the live loop sent.
    write_result = next(
        event
        for event in events_of(world)
        if ev.event_type(event) == ev.TOOL_RESULT and event.get("call_id") == "call_write"
    )
    assert tool_messages[1]["content"] == write_result["summary"]


async def test_unusable_calls_are_answered_without_ending_the_interaction(tmp_path: Path):
    """Unknown tools and bad arguments get ok=false results, then the loop goes on."""
    world = make_world(tmp_path)
    replies = [
        native_reply(
            [
                ("call_bad", "explode", {}),
                ("call_missing", "write", {"path": "lore/a.md"}),
            ]
        ),
        "先不写。",
    ]
    client = ScriptedClient(replies)
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )

    runner.runs.begin("world-1")
    await runner.start_director_turn(make_context(world), round_no=1, user_text="聊聊")

    assert types_of(world) == [
        "user",
        "model_reply",
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "model_reply",
        "assistant",
    ]
    second = client.calls[-1]
    tool_messages = [message for message in second if message["role"] == "tool"]
    assert [message["tool_call_id"] for message in tool_messages] == [
        "call_bad",
        "call_missing",
    ]
    assert "unknown tool" in tool_messages[0]["content"]
    assert "content" in tool_messages[1]["content"]


async def test_a_resumed_loop_rebuilds_a_mixed_reply_exactly(tmp_path: Path):
    """A failed call, reads, a listing, a refused write and an accepted write.

    The request after the approval must carry the very messages the loop had
    built before it suspended, and every tool message must answer one call of
    the reply right before it, exactly once.
    """
    world = make_world(tmp_path)
    (world / "lore").mkdir()
    narrative_path = rounds.round_relative_path(1, NARRATIVE_FILE)
    replies = [
        native_reply(
            [
                ("c_list", "list", {"path": "lore"}),
                ("c_read", "read", {"path": "characters/k.md"}),
                ("c_bad", "explode", {}),
            ],
            "先看看。",
        ),
        native_reply(
            [
                ("c_refused", "write", {"path": "world.json", "content": "{}"}),
                ("c_lore", "write", {"path": "lore/tide.md", "content": LORE}),
                ("c_reread", "read", {"path": "index.md"}),
                ("c_narrative", "write", {"path": narrative_path, "content": "正文"}),
            ]
        ),
        "完成。",
    ]
    client = ScriptedClient(replies)
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    ctx = make_context(world)
    await generate(runner, ctx, trigger={"type": "continue", "text": None})
    live = client.calls[-1]

    pending = ls.pending_change_set(world)
    assert pending is not None, types_of(world)
    # An empty listing says what it did instead of returning nothing...
    listing = next(m for m in live if m["role"] == "tool" and m["tool_call_id"] == "c_list")
    assert listing["content"] == "list lore (0 entries)"

    approve_pending(world, pending)
    runner.runs.begin("world-1")
    await runner.resume(ctx, interaction_id=str(pending.change_set["interaction_id"]))
    runner.runs.end("world-1")

    assert types_of(world)[-1] == "assistant"
    resumed = client.calls[-1]
    # The opening two messages are re-expanded from the world as it is now;
    # everything after them is the interaction history and must match.
    assert resumed[2 : len(live)] == live[2:]
    # The second reply's results only reach the model through the replay.
    refused = next(m for m in resumed if m["role"] == "tool" and m["tool_call_id"] == "c_refused")
    assert "program-managed" in refused["content"]
    # Every reply that asked for tools is followed by exactly one answer
    # per call, and nothing else until the next message.
    for index, message in enumerate(resumed):
        if message["role"] != "assistant" or "tool_calls" not in message:
            continue
        answers = []
        follower = index + 1
        while follower < len(resumed) and resumed[follower]["role"] == "tool":
            answers.append(resumed[follower]["tool_call_id"])
            follower += 1
        assert sorted(answers) == sorted(call["id"] for call in message["tool_calls"])


# -- preset identity (test-definition F group) ----------------------------


async def test_model_reply_records_the_preset_identity_and_stable_hash(tmp_path: Path):
    """F01/F02: preset_id matches the loaded preset; the hash is stable
    across interactions because it hashes content, not identity."""
    from server.llm.preset import default_preset, preset_hash

    world = make_world(tmp_path)
    runner = runner_for([narrative, "完成。"])

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})
    pending = ls.pending_change_set(world)
    approve_pending(world, pending)
    runner.runs.begin("world-1")
    interaction_id = str(pending.change_set["interaction_id"])
    await runner.resume(make_context(world), interaction_id=interaction_id)
    runner.runs.end("world-1")

    again = tmp_path / "again"
    again.mkdir()
    second_world = make_world(again)
    runner2 = runner_for([narrative])
    await generate(runner2, make_context(second_world), trigger={"type": "continue", "text": None})

    replies = [
        event
        for event in events_of(world) + events_of(second_world)
        if ev.event_type(event) == ev.MODEL_REPLY
    ]
    assert replies
    for reply in replies:
        assert isinstance(reply["prompt"]["preset_id"], str) and reply["prompt"]["preset_id"]
        assert reply["prompt"]["preset_hash"] == preset_hash(default_preset())
    hashes = {reply["prompt"]["preset_hash"] for reply in replies}
    assert len(hashes) == 1


async def test_saving_a_preset_mid_interaction_does_not_touch_it(tmp_path: Path):
    """F04: an in-flight interaction keeps its assembled messages; the next
    interaction uses the new preset."""
    from server.llm.preset import PresetNode, default_preset

    world = make_world(tmp_path)
    live = default_preset()
    edited = default_preset().model_copy(deep=True)
    edited.system.insert(0, PresetNode(name="编辑后标记", text="编辑后标记：新内容"))
    holder = {"preset": live}

    client = ScriptedClient(
        [lambda messages: read(messages, "characters/k.md"), narrative, "完成。"]
    )
    runner = GenerationRunner(
        WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=lambda: holder["preset"],
    )

    # The first reply is in flight; swap the loader before its next step.
    original_call = client.complete

    async def swapping_call(messages, *, tools=None):
        holder["preset"] = edited
        return await original_call(messages, tools=tools)

    client.complete = swapping_call
    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    # The interaction started with the live preset: its first two messages
    # never contain the edited marker (messages are assembled once).
    for call in client.calls:
        assert "编辑后标记" not in call[0]["content"]


async def test_a_long_file_is_read_in_pages_the_model_can_continue(tmp_path: Path):
    """Page one ends with where to continue; the log keeps every page whole."""
    world = make_world(tmp_path)
    (world / "lore").mkdir()
    lines = [f"第{i:03d}行 " + "字" * 35 for i in range(1, 301)]
    (world / "lore" / "long.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")

    def second_page(messages: list[dict]) -> list[tuple]:
        first_page = next(m["content"] for m in messages if m["role"] == "tool")
        offset = int(first_page.split("offset=")[1].split(" ")[0])
        return [("call_p2", "read", {"path": "lore/long.md", "offset": offset})]

    client = ScriptedClient(
        [
            native_reply([("call_p1", "read", {"path": "lore/long.md"})], "先读。"),
            second_page,
            "完成。",
        ]
    )
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    runner.runs.begin("world-1")

    await runner.start_director_turn(make_context(world), round_no=1, user_text="聊聊")

    pages = [m["content"] for m in client.calls[-1] if m["role"] == "tool"]
    assert len(pages) == 2
    assert len(pages[0]) <= files.READ_CHAR_LIMIT
    first_lines = pages[0].split("\n")
    assert first_lines[-1].startswith("（共 300 行，已读到第 ")
    shown = len(first_lines) - 1
    assert pages[1] == "\n".join(lines[shown:])
    assert first_lines[:-1] == lines[:shown]
    # The call event records the window the model asked for; the result the page.
    logged = [e for e in events_of(world) if ev.event_type(e) == ev.TOOL_CALL]
    assert [e["args"] for e in logged] == [
        {"path": "lore/long.md"},
        {"path": "lore/long.md", "offset": shown + 1},
    ]
    results = [e for e in events_of(world) if ev.event_type(e) == ev.TOOL_RESULT]
    assert [e["content"] for e in results] == pages
    # A continuation page says in its summary where it started.
    assert results[1]["summary"] == f"read lore/long.md ({len(pages[1])} chars, lines {shown + 1}+)"


async def test_a_read_continues_inside_one_long_line_through_the_loop(tmp_path: Path):
    world = make_world(tmp_path)
    (world / "lore").mkdir()
    body = "甲" * 9000
    (world / "lore" / "log.jsonl").write_text(body, encoding="utf-8", newline="\n")

    def second_page(messages: list[dict]) -> list[tuple]:
        first = messages[-1]["content"]
        match = re.search(r"offset=1, char_offset=(\d+) 继续读本行）$", first)
        assert match is not None
        next_char = int(match.group(1))
        return [
            (
                "call_p2",
                "read",
                {"path": "lore/log.jsonl", "offset": 1, "char_offset": next_char},
            )
        ]

    client = ScriptedClient(
        [
            native_reply(
                [("call_p1", "read", {"path": "lore/log.jsonl", "max_chars": 3000})],
                "先读。",
            ),
            second_page,
            "完成。",
        ]
    )
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    runner.runs.begin("world-1")

    await runner.start_director_turn(make_context(world), round_no=1, user_text="聊聊")

    pages = [m["content"] for m in client.calls[-1] if m["role"] == "tool"]
    assert len(pages) == 2
    assert len(pages[0]) <= 3000
    match = re.search(r"offset=1, char_offset=(\d+) 继续读本行）$", pages[0])
    assert match is not None
    next_char = int(match.group(1))
    assert pages[1] == body[next_char:]
    logged = [e for e in events_of(world) if ev.event_type(e) == ev.TOOL_CALL]
    assert [e["args"] for e in logged] == [
        {"path": "lore/log.jsonl", "max_chars": 3000},
        {"path": "lore/log.jsonl", "char_offset": next_char},
    ]


async def test_tool_messages_follow_original_reply_call_order(tmp_path: Path):
    world = make_world(tmp_path)
    client = ScriptedClient(
        [
            lambda _m: native_reply(
                [
                    (
                        "call_write",
                        "write",
                        {
                            "path": "lore/order.md",
                            "content": "---\ntype: Lore\ntitle: O\ndescription: D\n---\n\nx",
                        },
                    ),
                    ("call_read", "read", {"path": "characters/k.md"}),
                ]
            ),
            "完成。",
        ]
    )
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    await generate(
        runner, make_context(world), trigger={"type": "continue", "text": None}, mode="immersive"
    )

    tool_ids = [m["tool_call_id"] for m in client.calls[-1] if m["role"] == "tool"]
    assert tool_ids == ["call_write", "call_read"]


async def test_illegal_write_path_not_misreported_as_symlink(tmp_path: Path):
    world = make_world(tmp_path)
    runner = runner_for([lambda m: write(m, "../evil.md", "x"), "完成。"])

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    results = [e for e in events_of(world) if ev.event_type(e) == ev.TOOL_RESULT]
    assert results and results[0]["ok"] is False
    assert "symlink" not in str(results[0]["error"])


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
async def test_case_conflict_delete_fails_preflight_before_pending(tmp_path: Path):
    world = make_world(tmp_path)
    (world / "Lore").mkdir()
    (world / "Lore" / "Tide.md").write_text(
        "---\ntype: Lore\ntitle: Tide\ndescription: d\n---\n\nbody\n",
        encoding="utf-8",
        newline="\n",
    )
    git.commit_paths(world, message="seed lore", line="main")
    runner = runner_for(
        [
            lambda _m: native_reply([("call_del", "delete", {"path": "lore/tide.md"})]),
            "完成。",
        ]
    )

    await generate(runner, make_context(world), trigger={"type": "continue", "text": None})

    assert ls.pending_change_set(world) is None
    failed = [e for e in events_of(world) if ev.event_type(e) == ev.FAILED]
    assert failed and "case" in str(failed[-1]["error"]["message"])


async def test_cancelled_write_loop_does_not_stage_ok_true_results(tmp_path: Path):
    world = make_world(tmp_path)
    runner = GenerationRunner(
        WorldLocks(),
        client_factory=lambda profile: ScriptedClient(
            [lambda m: write(m, "lore/a.md", "---\ntype: Lore\ntitle: A\ndescription: d\n---\n\nA")]
        ),
        preset_loader=default_preset,
    )
    real_apply = files.apply_one

    def cancel_after_apply(*args, **kwargs):
        res = real_apply(*args, **kwargs)
        runner.runs.request_cancel("world-1")
        return res

    import server.world.files as files_mod

    orig = files_mod.apply_one
    files_mod.apply_one = cancel_after_apply
    try:
        await generate(runner, make_context(world), trigger={"type": "continue", "text": None})
    finally:
        files_mod.apply_one = orig

    results = [e for e in events_of(world) if ev.event_type(e) == ev.TOOL_RESULT]
    assert results
    assert all(r["ok"] is False and r["error"] == "cancelled" for r in results)
    assert not (world / "lore" / "a.md").exists()


async def test_list_depth_is_logged_and_replayed(tmp_path: Path):
    world = make_world(tmp_path)
    (world / "lore").mkdir()
    (world / "lore" / "tide.md").write_text(LORE, encoding="utf-8")
    git.commit_paths(world, message="seed lore", line="main")
    narrative_path = rounds.round_relative_path(1, NARRATIVE_FILE)
    replies = [
        native_reply([("c_list", "list", {"path": ".", "depth": 1})], "先看顶层。"),
        native_reply([("c_narrative", "write", {"path": narrative_path, "content": "正文"})]),
        "完成。",
    ]
    client = ScriptedClient(replies)
    runner = GenerationRunner(
        WorldLocks(), client_factory=lambda profile: client, preset_loader=default_preset
    )
    ctx = make_context(world)

    await generate(runner, ctx, trigger={"type": "continue", "text": None})
    live = client.calls[-1]
    events = events_of(world)
    call_event = next(e for e in events if ev.event_type(e) == ev.TOOL_CALL)
    result_event = next(e for e in events if ev.event_type(e) == ev.TOOL_RESULT)
    assert call_event["args"] == {"path": ".", "depth": 1}
    assert result_event["summary"].startswith("list . (depth=1, ")

    pending = ls.pending_change_set(world)
    assert pending is not None
    approve_pending(world, pending)
    runner.runs.begin("world-1")
    await runner.resume(ctx, interaction_id=str(pending.change_set["interaction_id"]))
    runner.runs.end("world-1")

    resumed = client.calls[-1]
    assert resumed[2 : len(live)] == live[2:]


async def test_a_non_utf8_file_can_be_deleted_through_the_loop(tmp_path: Path):
    world = make_world(tmp_path)
    (world / "assets").mkdir()
    (world / "assets" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe")
    git.commit_paths(world, message="seed assets", line="main")
    runner = runner_for(
        [
            lambda _m: native_reply([("call_del", "delete", {"path": "assets/pic.png"})]),
            "完成。",
        ]
    )

    await generate(
        runner, make_context(world), trigger={"type": "continue", "text": None}, mode="immersive"
    )

    assert not (world / "assets" / "pic.png").exists()
    results = [e for e in events_of(world) if ev.event_type(e) == ev.TOOL_RESULT]
    assert results and results[0]["ok"] is True


async def test_deleting_a_missing_file_is_dropped_with_the_reason(tmp_path: Path):
    world = make_world(tmp_path)
    runner = runner_for(
        [
            lambda _m: native_reply([("call_del", "delete", {"path": "lore/missing.md"})]),
            "完成。",
        ]
    )

    await generate(
        runner, make_context(world), trigger={"type": "continue", "text": None}, mode="immersive"
    )

    results = [e for e in events_of(world) if ev.event_type(e) == ev.TOOL_RESULT]
    assert results and results[0]["ok"] is False
    assert "file does not exist" in str(results[0]["error"])
    assert "change_set" not in types_of(world)
