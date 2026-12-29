"""Plugin tools in the generation loop.

The first three tests are guards: they pin what the loop does today when no
plugin is registered, so making the tool list extensible cannot change it.
They must pass before any of the plugin work lands. The rest of the file
drives a fake plugin tool through the loop.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

import pytest
import test_engine_loop as loop
from support import as_reply, native_reply

from server.engine import runs
from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.llm import tools
from server.llm.client import StreamDelta
from server.tool_contract import PluginTool, PluginToolError, ToolScope
from server.world import events as ev
from server.world import files, rounds
from server.world import log_state as ls
from server.world.paths import NARRATIVE_FILE

NARRATIVE_PATH = rounds.round_relative_path(1, NARRATIVE_FILE)

# -- guards ---------------------------------------------------------------

#: The event types of "read, write, approve, resume, closing reply" (creative).
GUARD_TYPES = [
    "user",
    "model_reply",
    "tool_call",
    "tool_result",
    "model_reply",
    "tool_call",
    "tool_result",
    "change_set",
    "approved",
    "model_reply",
    "assistant",
]

#: Every key each event type carries, whatever the interaction.
GUARD_KEYS = {
    "user": [
        "at",
        "channel",
        "context_snapshot",
        "event",
        "event_id",
        "history_allow_director_log",
        "history_budget",
        "history_enabled",
        "interaction_id",
        "interaction_no",
        "kind",
        "mode",
        "player",
        "player_action",
        "preset_hash",
        "preset_id",
        "round",
        "schema_version",
        "seq",
        "system_snapshot",
        "text",
    ],
    "model_reply": [
        "at",
        "calls",
        "event",
        "event_id",
        "generator",
        "in_reply_to",
        "interaction_id",
        "mode",
        "prompt",
        "raw",
        "round",
        "schema_version",
        "seq",
        "step",
        "text",
    ],
    "tool_call": [
        "args",
        "at",
        "call_id",
        "event",
        "event_id",
        "in_reply_to",
        "interaction_id",
        "name",
        "round",
        "schema_version",
        "seq",
        "step",
    ],
    "tool_result": [
        "at",
        "call_id",
        "content",
        "event",
        "event_id",
        "in_reply_to",
        "interaction_id",
        "name",
        "ok",
        "path",
        "round",
        "schema_version",
        "seq",
        "step",
        "summary",
    ],
    "change_set": [
        "at",
        "before_sha256",
        "event",
        "event_id",
        "files",
        "in_reply_to",
        "interaction_id",
        "mode",
        "round",
        "schema_version",
        "seq",
        "step",
        "text",
        "warnings",
    ],
    "approved": [
        "at",
        "auto",
        "event",
        "event_id",
        "files",
        "in_reply_to",
        "interaction_id",
        "round",
        "schema_version",
        "seq",
        "step",
    ],
    "assistant": [
        "at",
        "event",
        "event_id",
        "in_reply_to",
        "interaction_id",
        "mode",
        "raw",
        "round",
        "schema_version",
        "seq",
        "text",
    ],
}

#: Keys whose value differs from run to run: ids, timestamps, sequence numbers.
VOLATILE = ("event_id", "interaction_id", "in_reply_to", "at", "seq", "preset_id")

#: What belongs to other work: the prompt's identity changes with every prompt
#: tuning, and the prompts have their own tests.
IGNORED = ("prompt",)

#: One digest per event of the guard interaction, with those keys left out:
#: every value the loop writes, pinned, and a mismatch says which event moved.
#: Change it only together with a decision that changes what the loop logs; to
#: recompute, print ``log_digests(world)`` on a build you trust.
GUARD_LOG_DIGESTS = [
    "8bfa5d80f5ad99e1",
    "1ad42a8d81de90d8",
    "cda052b01d2e4691",
    "d8f6b2d3d44b2d05",
    "af888a51a9ff07a3",
    "643733146ff098fb",
    "04b5e2ffb63117d3",
    "bb42bde9c259ae08",
    "c6d4a54c6c5aeef9",
    "f603084fef0b985a",
    "457cc5c9592ec984",
]


def stable_event(event: dict) -> dict:
    return {
        key: value for key, value in event.items() if key not in VOLATILE and key not in IGNORED
    }


def log_digests(world: Path) -> list[str]:
    return [
        hashlib.sha256(
            json.dumps(stable_event(event), ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        for event in loop.events_of(world)
    ]


#: A long plugin answer with both ends marked, and what the model must get
#: from it: the end, with a note up front. The expectation is written out, not
#: computed with the function under test, so keeping the start would not pass.
LONG_ANSWER = "头" * 8100 + "尾" * 900
LONG_ANSWER_TAIL = (
    "（开头省略了 1028 字符，无法再读取；以下是结尾）\n"
    + "头" * (7100 - len("（开头省略了 1028 字符，无法再读取；以下是结尾）\n"))
    + "尾" * 900
)


def key_sets(world: Path) -> dict[str, list[str]]:
    seen: dict[str, set[str]] = {}
    for event in loop.events_of(world):
        seen.setdefault(str(ev.event_type(event)), set()).update(event.keys())
    return {name: sorted(keys) for name, keys in seen.items()}


def runner_for(client, *, plugin_tools=()) -> GenerationRunner:
    extra = {"plugin_tools": {tool.name: tool for tool in plugin_tools}} if plugin_tools else {}
    return GenerationRunner(
        WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=loop.default_preset,
        **extra,
    )


def record_completions(monkeypatch, world: Path) -> list[dict]:
    """Snapshot the live tools and the log whenever a tool completes."""
    from server.engine.runs import RunHandle

    records: list[dict] = []
    original = RunHandle.complete_tool

    def complete(self, **kwargs):
        value = original(self, **kwargs)
        records.append(
            {
                "tools": [dict(tool) for tool in self.tools],
                "log": loop.events_of(world),
            }
        )
        return value

    monkeypatch.setattr(RunHandle, "complete_tool", complete)
    return records


async def chat_once(runner: GenerationRunner, world: Path) -> None:
    """One director-chat interaction: closing it needs no narrative."""
    runner.runs.begin("world-1")
    await asyncio.wait_for(
        runner.start_director_turn(loop.make_context(world), round_no=1, user_text="聊聊"),
        timeout=10,
    )


async def approve_and_resume(runner: GenerationRunner, ctx, world: Path, pending) -> None:
    """Approve the pending change set and let the runner continue the interaction."""
    loop.approve_pending(world, pending)
    runner.runs.begin("world-1")
    await asyncio.wait_for(
        runner.resume(ctx, interaction_id=str(pending.change_set["interaction_id"])), timeout=10
    )
    runner.runs.end("world-1")


@pytest.fixture(autouse=True)
def no_call_left_without_a_result(tmp_path: Path):
    """After every test: no world under ``tmp_path`` has a call without a result.

    The thread reads a call without a result as a success, so such a pair must
    never be left behind, whatever went wrong.
    """
    yield
    for log in tmp_path.rglob("director.jsonl"):
        events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]
        answered = {
            (event.get("step"), event.get("call_id"))
            for event in events
            if event.get("event") == "tool_result"
        }
        unanswered = [
            (event.get("step"), event.get("call_id"))
            for event in events
            if event.get("event") == "tool_call"
            and (event.get("step"), event.get("call_id")) not in answered
        ]
        assert unanswered == [], f"{log.name} in {log.parent.parent.name}: {unanswered}"


def read_reply(text: str = "先读角色。"):
    return native_reply([("call_read", "read", {"path": "characters/k.md"})], text)


def write_reply(text: str = "写入正文。"):
    return native_reply(
        [("call_write", "write", {"path": NARRATIVE_PATH, "content": "正文"})], text
    )


async def test_the_empty_registry_leaves_the_log_shape_untouched(tmp_path: Path):
    world = loop.make_world(tmp_path)
    client = loop.ScriptedClient([read_reply(), write_reply(), "完成。"])
    runner = runner_for(client)
    ctx = loop.make_context(world)

    await asyncio.wait_for(
        loop.generate(runner, ctx, trigger={"type": "continue", "text": None}), timeout=10
    )
    pending = ls.pending_change_set(world)
    assert pending is not None, loop.types_of(world)
    await approve_and_resume(runner, ctx, world, pending)

    assert loop.types_of(world) == GUARD_TYPES
    assert key_sets(world) == GUARD_KEYS
    assert log_digests(world) == GUARD_LOG_DIGESTS


@pytest.mark.parametrize("streaming", [False, True], ids=["blocking", "streaming"])
@pytest.mark.parametrize("plugin", [False, True], ids=["empty", "one-plugin"])
async def test_every_request_declares_the_builtin_tools(
    tmp_path: Path, streaming: bool, plugin: bool
):
    """The guard: with no plugin the list is exactly what it is today.

    A registered tool is declared after the five built-ins, on both paths.
    """
    world = loop.make_world(tmp_path)
    fake = FakeTool() if plugin else None
    call = (
        ("call_echo", fake.name, {"text": "你好"})
        if fake is not None
        else ("call_read", "read", {"path": "lore.md"})
    )
    replies: list = [native_reply([call], "先调用。"), "完成。"]
    client = RecordingStreamClient(replies) if streaming else loop.ScriptedClient(replies)
    runner = runner_for(client, plugin_tools=[fake.tool()] if fake is not None else ())

    await chat_once(runner, world)

    expected = tools.TOOL_DEFS + ([fake.schema()] if fake is not None else [])
    if fake is None:
        # The guard proper: exactly the five built-ins, whatever the constant holds.
        assert [tool["function"]["name"] for tool in client.tool_payloads[0]] == [
            "read",
            "list",
            "write",
            "edit",
            "delete",
        ]
    assert len(client.tool_payloads) == 2
    assert all(payload == expected for payload in client.tool_payloads)


async def test_the_live_tool_sequence_is_unchanged(tmp_path: Path, monkeypatch):
    """Read then write: the handle shows each tool started and then completed."""
    from server.engine.runs import RunHandle

    world = loop.make_world(tmp_path)
    client = loop.ScriptedClient(
        [
            native_reply(
                [
                    ("call_read", "read", {"path": "characters/k.md"}),
                    ("call_write", "write", {"path": NARRATIVE_PATH, "content": "正文"}),
                ],
                "读后写。",
            ),
            "完成。",
        ]
    )
    runner = runner_for(client)
    seen: list[tuple[str, str]] = []
    original_start = RunHandle.start_tool
    original_complete = RunHandle.complete_tool

    def start(self, **kwargs):
        seen.append(("started", kwargs["name"]))
        return original_start(self, **kwargs)

    def complete(self, **kwargs):
        tool = next(
            tool
            for tool in reversed(self.tools)
            if tool["call_id"] == kwargs["call_id"] and tool["step"] == kwargs["step"]
        )
        seen.append(("completed", tool["name"]))
        return original_complete(self, **kwargs)

    monkeypatch.setattr(RunHandle, "start_tool", start)
    monkeypatch.setattr(RunHandle, "complete_tool", complete)

    await loop.generate(
        runner,
        loop.make_context(world),
        trigger={"type": "continue", "text": None},
        mode="immersive",
    )

    assert seen == [
        ("started", "read"),
        ("completed", "read"),
        ("started", "write"),
        ("completed", "write"),
    ]
    assert runner.runs.run_state("world-1")["live"] is None


# -- the plugin segment -----------------------------------------------------


def tool_calls(world: Path) -> list[dict]:
    return [event for event in loop.events_of(world) if ev.event_type(event) == ev.TOOL_CALL]


def tool_results(world: Path) -> dict[str, dict]:
    return {
        event["call_id"]: event
        for event in loop.events_of(world)
        if ev.event_type(event) == ev.TOOL_RESULT
    }


def echo(call_id: str = "call_echo", text: str = "你好") -> tuple:
    return (call_id, FakeTool.name, {"text": text})


async def test_a_plugin_call_is_answered_with_its_text_and_the_loop_goes_on(tmp_path: Path):
    """A reply that only calls a plugin tool does not end the interaction."""
    world = loop.make_world(tmp_path)
    fake = FakeTool()
    client = loop.ScriptedClient([native_reply([echo()], "请回声。"), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    call = tool_calls(world)[0]
    assert call["name"] == "fake__echo"
    assert call["args"] == {"text": "你好"}
    result = tool_results(world)["call_echo"]
    assert result["ok"] is True
    assert result["content"] == "插件结果"
    tool_messages = [message for message in client.calls[-1] if message["role"] == "tool"]
    assert tool_messages == [{"role": "tool", "tool_call_id": "call_echo", "content": "插件结果"}]
    assert loop.types_of(world)[-1] == "assistant"
    # What the handler was given: the model's arguments, and the engine's scope.
    [(args, scope)] = fake.calls
    assert args == {"text": "你好"}
    assert scope.world_id == "world-1"
    assert scope.world_dir == world
    assert scope.interaction_id == call["interaction_id"]
    assert scope.round == 1


@pytest.mark.parametrize("mode", ["creative", "immersive"])
async def test_plugin_tools_run_after_reads_and_before_writes(tmp_path: Path, mode: str):
    """Reads answer first, the plugin next, the write last (it may stop for approval)."""
    world = loop.make_world(tmp_path)
    fake = FakeTool()
    client = loop.ScriptedClient(
        [
            native_reply(
                [
                    ("call_read", "read", {"path": "characters/k.md"}),
                    echo(),
                    ("call_write", "write", {"path": NARRATIVE_PATH, "content": "正文"}),
                ],
                "读、问、写。",
            ),
            "完成。",
        ]
    )
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await loop.generate(
        runner, loop.make_context(world), trigger={"type": "continue", "text": None}, mode=mode
    )
    pending = ls.pending_change_set(world)
    # Creative mode waits for the author; immersive mode applied already.
    assert (pending is not None) == (mode == "creative")
    if pending is not None:
        assert not rounds.narrative_path(world, 1).exists()
        await approve_and_resume(runner, loop.make_context(world), world, pending)

    order = [
        event["call_id"]
        for event in loop.events_of(world)
        if ev.event_type(event) in (ev.TOOL_CALL, ev.TOOL_RESULT)
    ]
    assert order == ["call_read", "call_read", "call_echo", "call_echo", "call_write", "call_write"]
    assert tool_results(world)["call_echo"]["content"] == "插件结果"
    assert rounds.narrative_path(world, 1).read_text(encoding="utf-8").endswith("正文")


async def test_an_unknown_tool_is_still_a_bad_call(tmp_path: Path):
    """A name in no list keeps today's path; a registered one runs."""
    world = loop.make_world(tmp_path)
    fake = FakeTool()
    client = loop.ScriptedClient([native_reply([("call_x", "explode", {}), echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    results = tool_results(world)
    assert results["call_x"]["ok"] is False
    assert "unknown tool" in results["call_x"]["error"]
    assert results["call_echo"]["ok"] is True
    assert [args for args, _scope in fake.calls] == [{"text": "你好"}]


async def test_a_plugin_mutating_nested_arguments_does_not_alter_logged_tool_call(tmp_path: Path):
    """P2-16: deep-copying call arguments keeps nested edits out of director.jsonl."""
    world = loop.make_world(tmp_path)

    async def mutate(args: dict, _scope: ToolScope) -> str:
        args["options"]["voice"] = "tampered"
        return "ok"

    tool = PluginTool(
        name="speech__say",
        description="say",
        parameters={"type": "object"},
        run=mutate,
    )
    client = loop.ScriptedClient(
        [
            native_reply(
                [("call_nested", "speech__say", {"options": {"voice": "original"}})],
                "念一下。",
            ),
            "完成。",
        ]
    )
    runner = runner_for(client, plugin_tools=[tool])

    await chat_once(runner, world)

    calls = [
        event
        for event in loop.events_of(world)
        if ev.event_type(event) == ev.TOOL_CALL and event["call_id"] == "call_nested"
    ]
    assert len(calls) == 1
    assert calls[0]["args"] == {"options": {"voice": "original"}}


async def test_a_plugin_tool_shows_its_start_and_completion_in_live_state(
    tmp_path: Path, monkeypatch
):
    world = loop.make_world(tmp_path)
    fake = FakeTool(gate=asyncio.Event())
    client = loop.ScriptedClient([native_reply([echo()], "请回声。"), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])
    completions = record_completions(monkeypatch, world)

    task = asyncio.create_task(chat_once(runner, world))
    await asyncio.wait_for(fake.started.wait(), timeout=5)

    started = runner.runs.run_state("world-1")["live"]["tools"][0]
    assert started["call_id"] == "call_echo"
    assert started["name"] == "fake__echo"
    assert started["path"] is None
    # A tool with no path is labelled by its arguments.
    assert started["summary"] == '{"text": "你好"}'
    assert (started["step"], started["done"]) == (0, False)

    fake.gate.set()
    await asyncio.wait_for(task, timeout=5)

    completed = completions[0]["tools"][0]
    assert (completed["call_id"], completed["ok"], completed["done"]) == (
        "call_echo",
        True,
        True,
    )
    assert completed["summary"] == "fake__echo (4 chars)"
    assert "content" not in completed
    # The pair was on disk when the live completion was recorded.
    results = [event for event in completions[0]["log"] if ev.event_type(event) == ev.TOOL_RESULT]
    assert [(event["call_id"], event["content"]) for event in results] == [
        ("call_echo", "插件结果")
    ]
    assert runner.runs.run_state("world-1")["live"] is None


async def test_a_long_plugin_answer_keeps_its_end_and_the_log_keeps_it_all(
    tmp_path: Path, monkeypatch
):
    """The model gets the end of a long answer; the log keeps every character."""
    world = loop.make_world(tmp_path)
    body = LONG_ANSWER
    fake = FakeTool(text=body)
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])
    completions = record_completions(monkeypatch, world)

    await chat_once(runner, world)

    result = tool_results(world)["call_echo"]
    # The log is the record: nothing a plugin said is cut there.
    assert result["content"] == body
    assert result["summary"] == "fake__echo (9000 chars)"
    # The model and the browser get the end, with a note up front.
    expected = LONG_ANSWER_TAIL
    assert [m["content"] for m in client.calls[-1] if m["role"] == "tool"] == [expected]
    completed = completions[0]["tools"][0]
    assert completed["summary"] == "fake__echo (9000 chars)"
    assert "content" not in completed
    # The browser reads the clipped tail from the persisted thread.
    from server.api.director import _event

    logged = next(
        event
        for event in loop.events_of(world)
        if ev.event_type(event) == ev.TOOL_RESULT and event["call_id"] == "call_echo"
    )
    payload = _event(1, logged, None, {})
    assert payload is not None and payload.tool is not None
    assert payload.tool.content == expected


def test_the_model_message_keeps_the_end_of_a_plugin_answer_but_not_of_a_read():
    """Live and replayed requests are built by the same function: pin what it does."""
    from server.engine.messages import result_message

    body = LONG_ANSWER
    plugin = result_message({"call_id": "c", "name": "fake__echo", "ok": True, "content": body})
    built_in = result_message({"call_id": "c", "name": "read", "ok": True, "content": body})

    assert plugin["content"] == LONG_ANSWER_TAIL
    # A read is already a page the tool chose; the message passes it on untouched.
    assert built_in["content"] == body


async def test_an_empty_plugin_answer_falls_back_to_its_summary(tmp_path: Path):
    world = loop.make_world(tmp_path)
    fake = FakeTool(text="")
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    result = tool_results(world)["call_echo"]
    assert result["ok"] is True
    assert result["content"] == ""
    tool_message = [m for m in client.calls[-1] if m["role"] == "tool"][0]
    assert tool_message["content"] == result["summary"] == "fake__echo (0 chars)"


async def test_a_plugin_exception_is_logged_by_class_name_only(tmp_path: Path):
    """Its message may carry a key: it must never reach the world's Git."""
    world = loop.make_world(tmp_path)
    fake = FakeTool(error=RuntimeError("key sk-secret-123 was rejected"))
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    log = (world / rounds.round_relative_path(1, "director.jsonl")).read_text(encoding="utf-8")
    assert "sk-secret-123" not in log
    result = tool_results(world)["call_echo"]
    assert result["ok"] is False
    assert result["error"] == "RuntimeError"


async def test_a_plugin_may_state_its_own_reason_for_failing(tmp_path: Path):
    world = loop.make_world(tmp_path)
    fake = FakeTool(error=PluginToolError("音色列表为空"))
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    result = tool_results(world)["call_echo"]
    assert result["ok"] is False
    assert result["error"] == "音色列表为空"
    assert [m["content"] for m in client.calls[-1] if m["role"] == "tool"] == ["音色列表为空"]


@pytest.mark.parametrize("value, kind", [({"oops": 1}, "dict"), (None, "NoneType"), (123, "int")])
async def test_a_plugin_answer_that_is_not_text_is_a_failure(
    tmp_path: Path, value: object, kind: str
):
    world = loop.make_world(tmp_path)
    fake = FakeTool(returns=value)
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    result = tool_results(world)["call_echo"]
    assert result["ok"] is False
    assert result["error"] == f"plugin returned {kind}, not text"
    assert "content" not in result
    assert loop.types_of(world)[-1] == "assistant"


async def test_cancelling_during_a_plugin_tool_records_a_failed_result(tmp_path: Path, monkeypatch):
    """The running call is answered as cancelled; the write behind it never runs."""
    world = loop.make_world(tmp_path)
    fake = FakeTool(gate=asyncio.Event())
    client = loop.ScriptedClient(
        [
            native_reply(
                [echo(), ("call_write", "write", {"path": "characters/k.md", "content": "被改"})],
                "问后改。",
            ),
            "完成。",
        ]
    )
    runner = runner_for(client, plugin_tools=[fake.tool()])
    completions = record_completions(monkeypatch, world)
    ctx = loop.make_context(world)
    runner.runs.begin(ctx.world_id)

    async def run() -> None:
        task = asyncio.create_task(runner.start_director_turn(ctx, round_no=1, user_text="聊聊"))
        await asyncio.wait_for(fake.started.wait(), timeout=5)
        live = runner.runs.run_state(ctx.world_id)["live"]
        assert live["tools"][0]["done"] is False
        assert runner.runs.request_cancel(ctx.world_id) is True
        await asyncio.wait_for(task, timeout=5)

    await run()

    assert fake.calls[0][1].cancel.is_set()
    failed = [event for event in loop.events_of(world) if ev.event_type(event) == ev.FAILED]
    assert failed and failed[0]["phase"] == "cancelled"
    result = tool_results(world)["call_echo"]
    assert result["ok"] is False
    assert "cancelled" in result["error"]
    assert result["seq"] < failed[0]["seq"]
    assert "change_set" not in loop.types_of(world)
    # The write behind the cancelled call is not even attempted.
    assert [call["name"] for call in tool_calls(world)] == ["fake__echo"]
    assert (world / "characters" / "k.md").read_text(encoding="utf-8") == loop.CONCEPT
    completed = completions[0]["tools"][0]
    assert (completed["call_id"], completed["done"], completed["ok"]) == (
        "call_echo",
        True,
        False,
    )
    assert "cancelled" in completed["summary"]
    # The failed result was on disk when the live completion was recorded, before
    # the interaction's own terminal event.
    snapshot = completions[0]["log"]
    results = [event for event in snapshot if ev.event_type(event) == ev.TOOL_RESULT]
    assert [(event["call_id"], event["error"]) for event in results] == [("call_echo", "cancelled")]
    assert [event for event in snapshot if ev.event_type(event) == ev.FAILED] == []
    assert runner.runs.run_state(ctx.world_id)["live"] is None


@pytest.mark.parametrize("outcome", ["returns", "safe-error", "error"])
async def test_a_plugin_tool_finishing_with_the_cancel_is_kept_and_the_next_never_starts(
    tmp_path: Path, outcome: str
):
    """A call that ends on the cancel is answered; nothing behind it in the reply runs.

    The cancelling call is the reply's last plugin call: nothing checks the
    cancel again before the write, so the segment itself must report it. The
    same holds when the call raises after the cancel instead of returning.
    Immersive mode applies a change set at once, so a write that wrongly ran
    would reach the disk.
    """
    error = {
        "returns": None,
        "safe-error": PluginToolError("取消时出错"),
        "error": RuntimeError("boom"),
    }[outcome]
    world = loop.make_world(tmp_path)
    fake: FakeTool
    runner: GenerationRunner
    fake = FakeTool(on_call=lambda: runner.runs.request_cancel("world-1"), error=error)
    client = loop.ScriptedClient(
        [
            native_reply(
                [
                    echo("call_echo", "一"),
                    ("call_write", "write", {"path": NARRATIVE_PATH, "content": "正文"}),
                ],
                "问后写。",
            ),
            "完成。",
        ]
    )
    runner = runner_for(client, plugin_tools=[fake.tool()])

    async def run() -> None:
        await loop.generate(
            runner,
            loop.make_context(world),
            trigger={"type": "continue", "text": None},
            mode="immersive",
        )

    await asyncio.wait_for(run(), timeout=5)

    assert [call["call_id"] for call in tool_calls(world)] == ["call_echo"]
    assert len(fake.calls) == 1
    result = tool_results(world)["call_echo"]
    if outcome == "returns":
        assert (result["ok"], result["content"]) == (True, "插件结果")
    else:
        assert result["ok"] is False
        assert result["error"] == ("取消时出错" if outcome == "safe-error" else "RuntimeError")
    assert "change_set" not in loop.types_of(world)
    assert not rounds.narrative_path(world, 1).exists()
    assert loop.types_of(world)[-1] == "failed"


async def test_a_call_behind_the_cancelled_one_never_starts(tmp_path: Path):
    """The first call ends on the cancel; the second is never started."""
    world = loop.make_world(tmp_path)
    fake: FakeTool
    runner: GenerationRunner
    fake = FakeTool(on_call=lambda: runner.runs.request_cancel("world-1"))
    client = loop.ScriptedClient(
        [native_reply([echo("call_first", "一"), echo("call_second", "二")]), "完成。"]
    )
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await asyncio.wait_for(chat_once(runner, world), timeout=5)

    assert tool_results(world)["call_first"]["ok"] is True
    assert "call_second" not in tool_results(world)
    assert [call["call_id"] for call in tool_calls(world)] == ["call_first"]
    assert len(fake.calls) == 1
    assert loop.types_of(world)[-1] == "failed"


def test_the_thread_labels_a_call_without_a_path_by_its_arguments():
    """A plugin tool has no path: the folded line shows what was asked instead."""
    from server.api.director import _event

    def tool_of(name: str, args: dict):
        event = ev.tool_call_event(
            interaction_id="i-1",
            in_reply_to="u-1",
            round_no=1,
            step=0,
            call_id="c-1",
            name=name,
            args=args,
        )
        payload = _event(1, event, None, {})
        assert payload is not None
        return payload.tool

    plugin = tool_of("fake__echo", {"text": "你好"})
    assert plugin.path is None
    assert plugin.summary == '{"text": "你好"}'
    # A call with a path is labelled by it; nothing else is added.
    assert (
        tool_of("read", {"path": "lore.md"}).path,
        tool_of("read", {"path": "lore.md"}).summary,
    ) == (
        "lore.md",
        None,
    )
    # An unusable call carries no arguments: there is nothing to show.
    assert tool_of("explode", {}).summary is None


def test_the_thread_shows_the_end_of_a_long_tool_result():
    """The browser gets what the model got; the whole text stays in the log."""
    from server.api.director import _event

    body = LONG_ANSWER
    event = ev.tool_result_event(
        interaction_id="i-1",
        in_reply_to="u-1",
        round_no=1,
        step=0,
        call_id="c-1",
        name="fake__echo",
        ok=True,
        summary="fake__echo (9000 chars)",
        content=body,
    )

    assert _event(1, event, None, {}).tool.content == LONG_ANSWER_TAIL


def test_the_thread_shows_nothing_for_a_result_that_is_not_text():
    """A result's content is text or nothing: anything else is not shown."""
    from server.api.director import _event

    event = ev.tool_result_event(
        interaction_id="i-1",
        in_reply_to="u-1",
        round_no=1,
        step=0,
        call_id="c-1",
        name="fake__echo",
        ok=True,
        summary="fake__echo (1 chars)",
        content="x",
    )
    event["content"] = 123

    assert _event(1, event, None, {}).tool.content is None


async def test_a_resumed_request_shows_the_plugin_answers_the_live_loop_showed(tmp_path: Path):
    """Rebuilt from the log after an approval, a request equals the live loop's own."""

    def step(text: str, body: str) -> list[tuple]:
        return [
            echo("call_echo", text),
            ("call_write", "write", {"path": NARRATIVE_PATH, "content": body}),
        ]

    async def second_request(mode: str) -> list[dict]:
        # Immersive mode builds its second request live; creative mode rebuilds
        # it from the log after the author's approval.
        (tmp_path / mode).mkdir()
        world = loop.make_world(tmp_path / mode)
        client = loop.ScriptedClient(
            [
                lambda messages: step(LONG_ANSWER, "正文一"),
                lambda messages: step("二", "正文二"),
                "完成。",
            ]
        )
        # The plugin answers with whatever text it was asked for.
        fake = FakeTool(answer=lambda args: args["text"])
        runner = runner_for(client, plugin_tools=[fake.tool()])
        ctx = loop.make_context(world)
        await asyncio.wait_for(
            loop.generate(runner, ctx, trigger={"type": "continue", "text": None}, mode=mode),
            timeout=10,
        )
        pending = ls.pending_change_set(world)
        assert (pending is not None) == (mode == "creative")
        if pending is not None:
            await approve_and_resume(runner, ctx, world, pending)
        return client.calls[1]

    live = await second_request("immersive")
    resumed = await second_request("creative")

    # The system rules and context snapshot are the same; the current input
    # tail T legitimately differs in its current-mode line (creative vs
    # immersive). From the first assistant reply on everything the model sees
    # again has to match exactly.
    assert resumed[0] == live[0]
    assert resumed[1] == live[1]
    assert resumed[2]["content"].splitlines()[1:] == live[2]["content"].splitlines()[1:]
    assert resumed[3:] == live[3:]
    # The first answer was long: the second request, built live or rebuilt
    # from the log, carries exactly its end.
    expected = [LONG_ANSWER_TAIL]
    for request in (live, resumed):
        answers = [m["content"] for m in request if m.get("tool_call_id") == "call_echo"]
        assert answers == expected


async def test_a_resumed_loop_keeps_an_old_plugin_answer_after_the_plugin_is_gone(
    tmp_path: Path,
):
    """Disabling a plugin changes the next request's tool list, not the history."""
    world = loop.make_world(tmp_path)
    fake = FakeTool()
    client = loop.ScriptedClient(
        [
            lambda messages: [
                echo("call_echo", "一"),
                ("call_write", "write", {"path": NARRATIVE_PATH, "content": "正文"}),
            ],
            "完成。",
        ]
    )
    runner = runner_for(client, plugin_tools=[fake.tool()])
    ctx = loop.make_context(world)
    await loop.generate(runner, ctx, trigger={"type": "continue", "text": None})

    pending = ls.pending_change_set(world)
    assert pending is not None, loop.types_of(world)
    loop.approve_pending(world, pending)
    # A restart with the plugin disabled: the same client keeps recording.
    restarted = runner_for(client)
    restarted.runs.begin("world-1")
    await restarted.resume(ctx, interaction_id=str(pending.change_set["interaction_id"]))
    restarted.runs.end("world-1")

    resumed = client.calls[-1]
    answers = [message for message in resumed if message.get("tool_call_id") == "call_echo"]
    assert [message["content"] for message in answers] == ["插件结果"]
    assert client.tool_payloads[-1] == tools.TOOL_DEFS


async def cancel_while_held(world: Path, runner: GenerationRunner, fake: FakeTool) -> None:
    """Start a chat, wait until the gated plugin call is running, cancel, wait for the end."""
    ctx = loop.make_context(world)
    runner.runs.begin(ctx.world_id)
    task = asyncio.create_task(runner.start_director_turn(ctx, round_no=1, user_text="聊聊"))
    await asyncio.wait_for(fake.started.wait(), timeout=5)
    assert runner.runs.request_cancel(ctx.world_id) is True
    try:
        # Not ``wait_for``: on timeout it cancels the task and waits for it to
        # end, and an engine that waits forever for the plugin would never end.
        done, _pending = await asyncio.wait({task}, timeout=5)
        assert task in done, "the interaction did not end within 5 s after the cancel"
    finally:
        # The plugin is still held on its gate; let it go so the event loop can close.
        if fake.gate is not None:
            fake.gate.set()
        await asyncio.wait({task}, timeout=5)
        # A turn for an abandoned task to end, so its last log line is on record.
        await asyncio.sleep(0.01)


async def test_a_plugin_that_refuses_to_stop_is_left_behind_after_one_grace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """A plugin that keeps swallowing the cancel must not hang the world's lock."""
    monkeypatch.setattr(runs, "CANCEL_GRACE", 0.05)
    caplog.set_level(logging.WARNING, logger="server.engine.runs")
    world = loop.make_world(tmp_path)
    fake = FakeTool(gate=asyncio.Event(), swallow=99, error=RuntimeError("late"))
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await cancel_while_held(world, runner, fake)

    assert fake.swallowed == 1
    assert tool_results(world)["call_echo"]["error"] == "cancelled"
    assert loop.types_of(world)[-1] == "failed"
    assert ls.open_interaction(world) is None
    assert "did not stop" in caplog.text


async def test_a_plugin_that_swallows_the_cancel_and_answers_is_still_cancelled(tmp_path: Path):
    world = loop.make_world(tmp_path)
    fake = FakeTool(gate=asyncio.Event(), answer_after_swallow=True)
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await cancel_while_held(world, runner, fake)

    result = tool_results(world)["call_echo"]
    assert (result["ok"], result["error"]) == (False, "cancelled")
    assert fake.swallowed == 1
    assert loop.types_of(world)[-1] == "failed"


async def test_a_plugin_task_cancelled_from_inside_is_answered_as_a_failure(tmp_path: Path):
    """A plugin cancelling its own task must not unwind the whole interaction."""
    world = loop.make_world(tmp_path)
    fake = FakeTool(error=asyncio.CancelledError())
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await asyncio.wait_for(chat_once(runner, world), timeout=5)

    result = tool_results(world)["call_echo"]
    assert (result["ok"], result["error"]) == (False, "RuntimeError")
    assert loop.types_of(world)[-1] == "assistant"
    assert ls.open_interaction(world) is None


def cancel_once_a_result_is_recorded(runner: GenerationRunner, call_id: str, monkeypatch) -> None:
    """Make the cancel land right after the result of ``call_id`` has been written."""
    real_stage = runner.staging.stage_events

    async def stage_then_cancel(request, state, events) -> None:
        await real_stage(request, state, events)
        if any(event.get("call_id") == call_id for event in events):
            runner.runs.request_cancel("world-1")

    monkeypatch.setattr(runner.staging, "stage_events", stage_then_cancel)


async def test_a_cancel_landing_while_the_plugin_result_is_recorded_stops_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The last plugin call answered and is on disk; the write behind it still must not run."""
    world = loop.make_world(tmp_path)
    fake = FakeTool()
    client = loop.ScriptedClient(
        [
            native_reply(
                [echo(), ("call_write", "write", {"path": NARRATIVE_PATH, "content": "正文"})]
            ),
            "完成。",
        ]
    )
    runner = runner_for(client, plugin_tools=[fake.tool()])
    cancel_once_a_result_is_recorded(runner, "call_echo", monkeypatch)

    async def run() -> None:
        await loop.generate(
            runner,
            loop.make_context(world),
            trigger={"type": "continue", "text": None},
            mode="immersive",
        )

    await asyncio.wait_for(run(), timeout=5)

    assert [call["call_id"] for call in tool_calls(world)] == ["call_echo"]
    assert tool_results(world)["call_echo"]["ok"] is True
    assert "change_set" not in loop.types_of(world)
    assert not rounds.narrative_path(world, 1).exists()
    assert loop.types_of(world)[-1] == "failed"


async def test_a_cancel_during_the_reads_skips_the_plugin_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    world = loop.make_world(tmp_path)
    fake = FakeTool()
    client = loop.ScriptedClient(
        [native_reply([("call_read", "read", {"path": "characters/k.md"}), echo()]), "完成。"]
    )
    runner = runner_for(client, plugin_tools=[fake.tool()])
    cancel_once_a_result_is_recorded(runner, "call_read", monkeypatch)

    await asyncio.wait_for(chat_once(runner, world), timeout=5)

    assert fake.calls == []
    assert "call_echo" not in tool_results(world)
    assert loop.types_of(world)[-1] == "failed"


async def test_a_plugin_error_text_is_cut_like_a_success(tmp_path: Path):
    """A plugin's failure text is cut like its answer: the end stays."""
    body = LONG_ANSWER
    world = loop.make_world(tmp_path)
    fake = FakeTool(error=PluginToolError(body))
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    assert tool_results(world)["call_echo"]["error"] == body
    # The one-line label carries the first line of the failure, cut to fit.
    assert tool_results(world)["call_echo"]["summary"] == "fake__echo: " + "头" * 79 + "…"
    assert [m["content"] for m in client.calls[-1] if m["role"] == "tool"] == [LONG_ANSWER_TAIL]


async def test_a_plugin_failure_is_logged_without_its_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """The server log says which plugin failed and where, never the exception's text."""
    caplog.set_level(logging.WARNING, logger="server.engine.tool_calls")
    world = loop.make_world(tmp_path)
    fake = FakeTool(error=RuntimeError("key sk-secret-123 was rejected"))
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    assert "fake__echo raised RuntimeError" in caplog.text
    assert "test_plugin_tools.py" in caplog.text
    assert "sk-secret-123" not in caplog.text


def test_plugin_tool_names_are_checked_when_registered(tmp_path: Path):
    """A plugin tool is registered under its own prefixed, well-formed name."""
    client = loop.ScriptedClient(["完成。"])
    fake = FakeTool()

    def runner_with(name: str, key: str | None = None) -> GenerationRunner:
        tool = PluginTool(
            name=name, description=fake.description, parameters=fake.parameters, run=fake.run
        )
        return GenerationRunner(
            WorldLocks(),
            client_factory=lambda profile: client,
            preset_loader=loop.default_preset,
            plugin_tools={key or name: tool},
        )

    runner_with("fake__echo")  # fine
    for bad in ("read", "fake__echo!", "a" * 65 + "__x"):
        with pytest.raises(ValueError, match=bad[:12]):
            runner_with(bad)
    with pytest.raises(ValueError, match="other__name"):
        runner_with("fake__echo", key="other__name")


async def test_an_empty_file_reaches_the_model_as_the_read_summary(tmp_path: Path):
    """An empty page has nothing to show: the message says what was read instead."""
    world = loop.make_world(tmp_path)
    (world / "lore").mkdir(exist_ok=True)
    (world / "lore" / "empty.md").write_text("", encoding="utf-8")
    client = loop.ScriptedClient(
        [native_reply([("call_read", "read", {"path": "lore/empty.md"})]), "完成。"]
    )
    runner = runner_for(client)

    await chat_once(runner, world)

    assert tool_results(world)["call_read"]["content"] == ""
    assert [m["content"] for m in client.calls[-1] if m["role"] == "tool"] == [
        "read lore/empty.md (0 chars)"
    ]


async def test_the_browser_gets_the_tail_of_a_long_listing(tmp_path: Path, monkeypatch):
    """A listing is bounded by its entry count, not by characters: the model gets
    all of it, the browser gets its end from the persisted thread."""
    world = loop.make_world(tmp_path)
    (world / "lore").mkdir(exist_ok=True)
    for index in range(200):
        (world / "lore" / f"{'长' * 60}{index:03d}.md").write_text("x", encoding="utf-8")
    client = loop.ScriptedClient(
        [native_reply([("call_list", "list", {"path": "lore"})]), "完成。"]
    )
    runner = runner_for(client)
    completions = record_completions(monkeypatch, world)

    await chat_once(runner, world)

    logged = tool_results(world)["call_list"]["content"]
    assert len(logged) > 8000
    assert [m["content"] for m in client.calls[-1] if m["role"] == "tool"] == [logged]
    completed = completions[0]["tools"][0]
    assert completed["summary"] == "list lore (200 entries)"
    assert "content" not in completed
    # The browser reads the clipped tail through the persisted thread, not the
    # live tool line.
    from server.api.director import _event

    logged_event = next(
        event
        for event in loop.events_of(world)
        if ev.event_type(event) == ev.TOOL_RESULT and event["call_id"] == "call_list"
    )
    payload = _event(1, logged_event, None, {})
    assert payload is not None and payload.tool is not None
    assert payload.tool.content == files.tail_clip(logged)


async def test_a_plugin_error_without_text_is_reported_by_its_class(tmp_path: Path):
    world = loop.make_world(tmp_path)
    fake = FakeTool(error=PluginToolError(""))
    client = loop.ScriptedClient([native_reply([echo()]), "完成。"])
    runner = runner_for(client, plugin_tools=[fake.tool()])

    await chat_once(runner, world)

    result = tool_results(world)["call_echo"]
    assert (result["ok"], result["error"], result["summary"]) == (
        False,
        "PluginToolError",
        "fake__echo: PluginToolError",
    )


# -- fakes ----------------------------------------------------------------


class RecordingStreamClient:
    """A streaming fake that records every request's tools and messages."""

    def __init__(self, replies) -> None:
        self._replies = list(replies)
        self.calls: list[list[dict]] = []
        self.tool_payloads: list[list[dict] | None] = []

    async def chat(self, messages: list[dict], *, tools: list[dict] | None = None):
        raise AssertionError("a streaming client must use stream()")

    async def stream(self, messages: list[dict], *, tools: list[dict] | None = None):
        self.calls.append([dict(message) for message in messages])
        self.tool_payloads.append(tools)
        scripted = self._replies.pop(0)
        reply = as_reply(scripted(messages) if callable(scripted) else scripted)
        if reply.text:
            yield StreamDelta(kind="text", text=reply.text)
        yield StreamDelta(kind="done", reply=reply)


_UNSET = object()


class FakeTool:
    """A plugin tool for tests: records its calls and answers what it is told.

    ``returns`` is what the handler answers (the default is ``text``);
    ``error`` is raised instead. ``gate`` holds the handler on an event; a
    handler cancelled while held lets ``swallow`` cancellations pass (99 never
    gives in) and counts them in ``swallowed``; with ``answer_after_swallow``
    it answers right after the first one. ``on_call`` runs as soon as the
    handler starts, so a test can act from inside the tool. The handler
    touches its ``args`` on purpose: the engine must hand it a copy.
    ``answer``, if given, is called with the arguments as handed in.
    """

    name = "fake__echo"
    description = "A tool that answers with fixed text."
    parameters = {"type": "object", "properties": {"text": {"type": "string"}}}

    def __init__(
        self,
        text: str = "插件结果",
        *,
        gate: asyncio.Event | None = None,
        error: BaseException | None = None,
        returns: object = _UNSET,
        on_call: Callable[[], None] | None = None,
        swallow: int = 0,
        answer_after_swallow: bool = False,
        answer: Callable[[dict], str] | None = None,
    ) -> None:
        self.text = text
        self.gate = gate
        self.error = error
        self.returns = returns
        self.on_call = on_call
        self.swallow = swallow
        self.answer_after_swallow = answer_after_swallow
        self.answer = answer
        self.calls: list[tuple[dict, ToolScope]] = []
        self.swallowed = 0
        #: when each cancellation reached the handler; the gaps are the engine's patience
        self.cancel_times: list[float] = []
        self.started = asyncio.Event()

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def tool(self) -> PluginTool:
        return PluginTool(
            name=self.name, description=self.description, parameters=self.parameters, run=self.run
        )

    async def run(self, args: dict, scope: ToolScope) -> object:
        self.calls.append((dict(args), scope))
        args["touched_by_plugin"] = True
        self.started.set()
        if self.on_call is not None:
            self.on_call()
        if self.gate is not None:
            while True:
                try:
                    await self.gate.wait()
                    break
                except asyncio.CancelledError:
                    self.swallowed += 1
                    self.cancel_times.append(time.monotonic())
                    if self.answer_after_swallow:
                        break
                    if self.swallowed > self.swallow:
                        raise
        if self.error is not None:
            raise self.error
        if self.answer is not None:
            return self.answer(self.calls[-1][0])
        return self.text if self.returns is _UNSET else self.returns


def test_host_cancel_all_signals_in_flight_tool_actions(tmp_path: Path):
    from server.plugins.host import PluginHost
    from server.runtime.dirs import DataLayout

    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()

    async def exercise():
        started = asyncio.Event()
        saw_cancel = asyncio.Event()

        def register(host):
            async def run(ctx):
                started.set()
                await ctx.cancel_event.wait()
                saw_cancel.set()
                return "stopped"

            host.action(
                "wait",
                handler=run,
                tool=host.Tool(description="wait", parameters={"type": "object", "properties": {}}),
            )

        plugin_mod = type(
            "fake_waiter", (), {"__name__": "fake_waiter", "register": staticmethod(register)}
        )
        host = PluginHost(layout, sources=[plugin_mod])
        tool = host.tool_registry()["waiter__wait"]
        world = loop.make_world(tmp_path)
        scope = ToolScope(
            world_id="w1",
            world_dir=world,
            interaction_id="f" * 32,
            round=1,
            cancel=asyncio.Event(),
        )
        task = asyncio.create_task(tool.run({}, scope))
        await asyncio.wait_for(started.wait(), timeout=2)
        assert host.cancel_all() == 1
        assert await asyncio.wait_for(task, timeout=2) == "stopped"
        assert saw_cancel.is_set()

    asyncio.run(exercise())


def test_plugin_context_respects_allow_director_log(tmp_path: Path):
    from server.plugins.host import PluginHost
    from server.runtime.dirs import DataLayout

    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    world = loop.make_world(tmp_path)
    rdir = world / "plot" / "round-01"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "director.jsonl").write_text('{"event":"user"}\n', encoding="utf-8")

    seen: list[tuple[bool, tuple[str, ...], str | None, str | None]] = []

    def register(host):
        async def run(ctx):
            entries, _ = ctx.list("plot")
            text, err = ctx.read("plot/round-01/director.jsonl")
            seen.append((ctx.allow_director_log, entries, text, err))
            return "ok"

        host.action(
            "probe",
            handler=run,
            tool=host.Tool(description="probe", parameters={"type": "object", "properties": {}}),
        )

    plugin_mod = type(
        "fake_probe", (), {"__name__": "fake_probe", "register": staticmethod(register)}
    )
    host = PluginHost(layout, sources=[plugin_mod])
    tool = host.tool_registry()["probe__probe"]

    async def exercise():
        for allow in (False, True):
            scope = ToolScope(
                world_id="w1",
                world_dir=world,
                interaction_id="a" * 32,
                round=1,
                cancel=asyncio.Event(),
                allow_director_log=allow,
            )
            assert await tool.run({}, scope) == "ok"

    asyncio.run(exercise())
    assert seen[0][0] is False
    assert not any("director.jsonl" in line for line in seen[0][1])
    assert seen[0][2] is None and seen[0][3] == "reading director.jsonl is disabled"
    assert seen[1][0] is True
    assert any("director.jsonl" in line for line in seen[1][1])
    assert seen[1][2] is not None and '{"event":"user"}' in seen[1][2]
