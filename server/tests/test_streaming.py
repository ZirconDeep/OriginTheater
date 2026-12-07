"""The streaming model client, the world revision, live run state and the caches."""

from __future__ import annotations

import asyncio
import json
import types
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.engine.runs import RunHandle
from server.llm.client import ModelClient, ModelError, ModelReply, StreamDelta
from server.llm.profile import ModelProfile
from server.llm.tools import TOOL_DEFS
from server.runtime.dirs import DataLayout
from server.tool_contract import PluginTool
from server.world import effects, revision, rounds, views
from server.world import events as ev
from server.world import log_state as ls


def profile(**overrides) -> ModelProfile:
    values = {
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "stream-test",
        "timeout_seconds": 5.0,
        "max_retries": 0,
    }
    values.update(overrides)
    return ModelProfile(**values)


def sse(events: list[dict | str]) -> bytes:
    lines = []
    for item in events:
        payload = item if isinstance(item, str) else json.dumps(item)
        lines.append(f"data: {payload}\n\n")
    return "".join(lines).encode("utf-8")


def delta(**delta_fields) -> dict:
    return {"choices": [{"delta": delta_fields}]}


async def collect(client: ModelClient) -> list:
    return [
        item async for item in client.stream([{"role": "user", "content": "hi"}], tools=TOOL_DEFS)
    ]


async def test_stream_yields_text_reasoning_and_assembles_calls():
    body = sse(
        [
            delta(role="assistant", content=""),
            delta(content="先"),
            delta(reasoning_content="想一想"),
            delta(content="读一下。"),
            delta(
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_1",
                        "function": {"name": "read", "arguments": '{"path":'},
                    }
                ]
            ),
            delta(
                tool_calls=[
                    {"index": 0, "function": {"arguments": '"a.md"}'}},
                ]
            ),
            delta(tool_calls=[], content=None),
            "[DONE]",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = ModelClient(profile(), transport=httpx.MockTransport(handler))
    deltas = await collect(client)

    assert "".join(d.text for d in deltas if d.kind == "text") == "先读一下。"
    assert "".join(d.text for d in deltas if d.kind == "reasoning") == "想一想"
    done = deltas[-1]
    assert done.kind == "done" and done.reply is not None
    assert done.reply.text == "先读一下。"
    assert done.reply.reasoning == "想一想"
    assert [call.name for call in done.reply.calls] == ["read"]
    assert done.reply.calls[0].arguments == {"path": "a.md"}


async def test_a_stream_rejected_with_400_degrades_to_one_chat_call():
    calls = {"stream": 0, "chat": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if payload.get("stream"):
            calls["stream"] += 1
            return httpx.Response(400, json={"error": "this endpoint does not support streaming"})
        calls["chat"] += 1
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "降级成功"}}]}
        )

    client = ModelClient(profile(), transport=httpx.MockTransport(handler))
    deltas = await collect(client)

    assert calls == {"stream": 1, "chat": 1}
    assert deltas[-1].reply.text == "降级成功"


async def test_a_plain_json_body_is_read_as_a_non_streamed_reply():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "直接返回"}}]},
            headers={"content-type": "application/json"},
        )

    client = ModelClient(profile(), transport=httpx.MockTransport(handler))
    deltas = await collect(client)

    assert [d.kind for d in deltas] == ["done"]
    assert deltas[-1].reply.text == "直接返回"


async def test_a_server_error_before_output_is_retried_and_never_downgraded():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503, text="down")

    client = ModelClient(profile(max_retries=1), transport=httpx.MockTransport(handler))
    with pytest.raises(ModelError):
        await collect(client)

    assert calls["n"] == 2


async def test_a_failure_before_output_is_retried_up_to_the_profile_limit():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500, text="down")

    client = ModelClient(profile(max_retries=2), transport=httpx.MockTransport(handler))
    with pytest.raises(ModelError):
        await collect(client)

    assert calls["n"] == 3


async def test_an_unknown_tool_reply_is_answered_and_kept():
    """A malformed tool argument is a protocol error, not a silent drop."""
    body = sse(
        [
            delta(
                tool_calls=[
                    {"index": 0, "id": "c1", "function": {"name": "read", "arguments": "{"}}
                ]
            ),
            "[DONE]",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = ModelClient(profile(), transport=httpx.MockTransport(handler))
    with pytest.raises(ModelError) as caught:
        await collect(client)
    assert caught.value.cause == "protocol"


async def test_a_stream_with_duplicate_call_ids_is_a_protocol_error():
    body = sse(
        [
            delta(
                tool_calls=[
                    {"index": 0, "id": "c1", "function": {"name": "read", "arguments": "{}"}},
                    {"index": 1, "id": "c1", "function": {"name": "read", "arguments": "{}"}},
                ]
            ),
            "[DONE]",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = ModelClient(profile(), transport=httpx.MockTransport(handler))
    with pytest.raises(ModelError) as caught:
        await collect(client)
    assert caught.value.cause == "protocol"


async def test_stream_degrade_to_chat_retries_transient_failures():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        payload = json.loads(request.content)
        if payload.get("stream"):
            return httpx.Response(400, json={"error": "streaming is not supported"})
        if calls == 2:
            return httpx.Response(503, text="busy")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
        )

    client = ModelClient(profile(max_retries=1), transport=httpx.MockTransport(handler))
    deltas = await collect(client)
    assert calls == 3
    assert deltas[-1].reply is not None and deltas[-1].reply.text == "ok"


async def test_stream_rejects_eof_without_done_and_finish_reason_length():
    no_done = sse([delta(content="半截正文")])
    client = ModelClient(
        profile(),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200, content=no_done, headers={"content-type": "text/event-stream"}
            )
        ),
    )
    with pytest.raises(ModelError, match="before \\[DONE\\]") as caught:
        await collect(client)
    assert caught.value.cause == "connection"

    cut_frame = json.dumps({"choices": [{"delta": {"content": "截断"}, "finish_reason": "length"}]})
    cut = sse([cut_frame, "[DONE]"])
    client2 = ModelClient(
        profile(),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200, content=cut, headers={"content-type": "text/event-stream"}
            )
        ),
    )
    with pytest.raises(ModelError, match="finish_reason='length'") as caught2:
        await collect(client2)
    assert caught2.value.cause == "protocol"
    assert caught2.value.retryable is False


async def test_stream_retries_empty_stream_once():
    calls = 0

    def handler(_r: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = sse(["[DONE]"]) if calls == 1 else sse([delta(content="ok"), "[DONE]"])
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = ModelClient(profile(max_retries=1), transport=httpx.MockTransport(handler))
    deltas = await collect(client)
    assert calls == 2
    assert deltas[-1].reply is not None and deltas[-1].reply.text == "ok"


def test_revision_is_an_epoch_and_a_per_world_counter(tmp_path: Path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    epoch, count = revision.current(first).split(":")
    assert count == "0"
    assert int(epoch, 16) >= 0
    assert revision.current(second).split(":")[0] == epoch
    assert revision.current(second).split(":")[1] == "0"

    revision.bump(first)
    assert revision.current(first) == f"{epoch}:1"
    assert revision.current(second).split(":")[1] == "0"
    revision.bump(first)
    assert revision.current(first) == f"{epoch}:2"


def test_the_revision_changes_on_each_kind_of_write(tmp_path: Path):
    """Every app write the page shows advances the world's revision."""
    from fastapi.testclient import TestClient
    from support import commit_file, make_app, open_world, run_state, world_dir

    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()

    def register(host):
        async def act(ctx):
            return host.ActionResult(text="完成")

        host.action("go", handler=act, button=host.Button(label="Go"))

    plugin = types.ModuleType("fake_bump")
    plugin.register = register
    narrative_path = rounds.round_relative_path(1, "narrative.md")

    with TestClient(make_app(layout, tmp_path, plugins=[plugin])) as client:
        world = open_world(client, layout)
        world_id = world["id"]
        path = world_dir(layout, world)

        def rev() -> str:
            return run_state(client, world_id)["rev"]

        assert rev() == revision.current(path)

        start = rev()
        assert client.post(f"/api/worlds/{world_id}/mode", json={"mode": "creative"}).is_success
        after_mode = rev()
        assert after_mode != start
        # Switching to the mode the world already has changes nothing.
        assert client.post(f"/api/worlds/{world_id}/mode", json={"mode": "creative"}).is_success
        assert rev() == after_mode

        before = rev()
        assert client.post(
            f"/api/worlds/{world_id}/player", json={"player_entity": None}
        ).is_success
        assert rev() != before

        first = commit_file(path, narrative_path, "一", "round-01: one")
        commit_file(path, narrative_path, "二", "round-01: two")

        before = rev()
        rolled = client.post(f"/api/worlds/{world_id}/history/rollback", json={"node_sha": first})
        assert rolled.status_code == 200, rolled.text
        assert rev() != before

        before = rev()
        cleaned = client.post(f"/api/worlds/{world_id}/history/gc")
        assert cleaned.status_code == 200, cleaned.text
        assert rev() != before

        interaction = "1" * 32
        user = ev.user_event(
            interaction_no=1,
            interaction_id=interaction,
            event_id="u" * 32,
            round_no=1,
            mode="creative",
            channel=ev.CHANNEL_STORY,
            kind=ev.KIND_CONTINUE,
            text=None,
        )
        before = rev()
        effects.stage_records(path, line="main", round_no=1, records=(user,))
        assert rev() != before

        applied = (ev.FileOp(path=narrative_path, op="write", content="新正文\n"),)
        before = rev()
        effects.apply_change_set(path, line="main", round_no=1, applied=applied)
        assert rev() != before

        terminal = ev.assistant_event(
            interaction_id=interaction,
            in_reply_to="u" * 32,
            round_no=1,
            mode="creative",
            text="完成",
            raw="完成",
        )
        before = rev()
        effects.finalize_interaction(
            path,
            line="main",
            round_no=1,
            records=(terminal,),
            applied=applied,
            require=None,
        )
        assert rev() != before

        before = rev()
        acted = client.post(
            "/api/plugins/bump/actions/go",
            json={"world_id": world_id, "round": 1, "arguments": {}},
        )
        assert acted.status_code == 200, acted.text
        assert rev() != before


def test_the_sse_channel_is_gone(tmp_path: Path):
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    app = create_app(layout=layout, web_dist=tmp_path / "missing", mount_web=False)
    assert not hasattr(app.state, "run_events")
    with TestClient(app) as client:
        response = client.get("/api/worlds/nope/runs/stream")
    assert response.status_code == 404


def test_the_run_endpoint_carries_the_revision_and_live_state(tmp_path: Path):
    from support import make_app, open_world, run_state, world_dir

    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    with TestClient(make_app(layout, tmp_path)) as client:
        world = open_world(client, layout)
        world_id = world["id"]
        path = world_dir(layout, world)
        empty = run_state(client, world_id)
        assert empty["rev"] == revision.current(path)
        assert empty["live"] is None

        handle = RunHandle("i" * 32, "story")
        handle.step = 3
        handle.text = "半截"
        handle.reasoning = "想一想"
        handle.preparing = True
        handle.start_tool(call_id="c1", step=3, name="read", path="index.md", summary="先读一读")
        handle.complete_tool(call_id="c1", step=3, ok=True, summary="read index.md")
        runner = client.app.state.generation
        runner.runs.begin(world_id)
        runner.runs.register(world_id, handle)
        try:
            live = run_state(client, world_id)
        finally:
            runner.runs.end(world_id)

    assert live["busy"] is True
    assert live["rev"] == empty["rev"]
    assert live["live"] == {
        "interaction_id": "i" * 32,
        "step": 3,
        "text": "半截",
        "reasoning": "想一想",
        "preparing": True,
        "tools": [
            {
                "call_id": "c1",
                "step": 3,
                "name": "read",
                "path": "index.md",
                "summary": "read index.md",
                "ok": True,
                "done": True,
            }
        ],
    }


class GatedReplyStream:
    """A streaming fake that pauses after its first deltas until released."""

    def __init__(self, reply: ModelReply, *, text: str = "正在写", preparing: bool = False) -> None:
        self.reply = reply
        self.text = text
        self.preparing = preparing
        self.yielded = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def complete(self, messages: list[dict], *, tools: list[dict] | None = None):
        raise AssertionError("a streaming client must use stream()")

    async def stream(self, messages: list[dict], *, tools: list[dict] | None = None):
        self.calls += 1
        if self.calls > 1:
            yield StreamDelta(kind="done", reply=ModelReply.from_text("完成。"))
            return
        yield StreamDelta(kind="text", text=self.text)
        if self.preparing:
            yield StreamDelta(kind="tool", tool_index=0, tool_name="write")
        self.yielded.set()
        await self.release.wait()
        yield StreamDelta(kind="done", reply=self.reply)


class GatedPluginTool:
    """A plugin tool whose two calls each wait for the test, then answer."""

    name = "fake__gated"
    description = "Waits for the test, then answers."
    parameters = {"type": "object", "properties": {}}

    def __init__(self) -> None:
        self.started = [asyncio.Event(), asyncio.Event()]
        self.release = [asyncio.Event(), asyncio.Event()]
        self.calls = 0

    async def run(self, args: dict, scope) -> str:
        index = self.calls
        self.calls += 1
        self.started[index].set()
        await self.release[index].wait()
        return f"第{index + 1}个结果"

    def tool(self) -> PluginTool:
        return PluginTool(
            name=self.name, description=self.description, parameters=self.parameters, run=self.run
        )


async def test_live_text_outlives_the_tool_phase_and_tools_go_from_running_to_done(
    tmp_path: Path,
):
    import test_engine_loop as loop
    from support import native_reply

    world = loop.make_world(tmp_path)
    fake = GatedPluginTool()
    reply = native_reply(
        [("first", fake.name, {}), ("second", fake.name, {})],
        "准备中。",
    )
    client = GatedReplyStream(reply, preparing=True)
    runner = GenerationRunner(
        WorldLocks(),
        client_factory=lambda profile: client,
        preset_loader=loop.default_preset,
        plugin_tools={fake.name: fake.tool()},
    )
    ctx = loop.make_context(world)
    runner.runs.begin(ctx.world_id)
    at_call: list[dict | None] = []
    original_call = runner.model.call

    async def spy(request, state, handle):
        at_call.append(runner.runs.run_state(ctx.world_id)["live"])
        return await original_call(request, state, handle)

    runner.model.call = spy
    task = asyncio.create_task(
        runner.start_director_turn(ctx, round_no=1, conversation=(), user_text="聊聊")
    )

    await asyncio.wait_for(client.yielded.wait(), timeout=5)
    live = runner.runs.run_state(ctx.world_id)["live"]
    assert live is not None
    assert live["text"] == "正在写"
    assert live["preparing"] is True
    assert live["tools"] == []

    client.release.set()
    await asyncio.wait_for(fake.started[0].wait(), timeout=5)
    live = runner.runs.run_state(ctx.world_id)["live"]
    assert live is not None
    # The reply is staged, but the handle keeps its text and hint through this
    # step's tools; the page hides them once the persisted thread covers them.
    assert live["text"] == "正在写"
    assert live["preparing"] is True
    assert [
        (tool["call_id"], tool["name"], tool["step"], tool["done"]) for tool in live["tools"]
    ] == [("first", fake.name, 0, False)]

    fake.release[0].set()
    await asyncio.wait_for(fake.started[1].wait(), timeout=5)
    live = runner.runs.run_state(ctx.world_id)["live"]
    assert live is not None
    tools = {tool["call_id"]: tool for tool in live["tools"]}
    assert tools["first"]["done"] is True
    assert tools["first"]["ok"] is True
    assert tools["first"]["summary"] == f"{fake.name} (5 chars)"
    assert tools["second"]["done"] is False

    fake.release[1].set()
    await asyncio.wait_for(task, timeout=5)
    # The next model call starts with a clean live state.
    assert len(at_call) == 2
    assert at_call[1]["text"] == ""
    assert at_call[1]["reasoning"] == ""
    assert at_call[1]["preparing"] is False
    assert at_call[1]["tools"] == []
    end = runner.runs.run_state(ctx.world_id)
    assert end["busy"] is False
    assert end["live"] is None
    assert loop.types_of(world)[-1] == "assistant"


def test_status_snapshot_hits_the_cache_and_misses_after_a_stage(tmp_path: Path):
    import test_engine_loop as loop

    world = loop.make_world(tmp_path)
    before = ls.status_snapshot(world)
    assert before.open is None
    # Unchanged logs return the same shared snapshot, not a second scan.
    assert ls.status_snapshot(world) is before

    interaction = "1" * 32
    user = ev.user_event(
        interaction_no=1,
        interaction_id=interaction,
        event_id="u" * 32,
        round_no=1,
        mode="creative",
        channel=ev.CHANNEL_STORY,
        kind=ev.KIND_CONTINUE,
        text=None,
    )
    effects.stage_records(world, line="main", round_no=1, records=(user,))

    after = ls.status_snapshot(world)
    assert after is not before
    assert after.open is not None
    assert after.open.interaction_id == interaction
    assert ls.status_snapshot(world) is after


def test_read_rounds_events_returns_the_same_order_through_the_parse_cache(tmp_path: Path):
    import test_engine_loop as loop

    world = loop.make_world(tmp_path)

    def user(interaction: str, event_id: str, number: int, no: int) -> dict:
        return ev.user_event(
            interaction_no=no,
            interaction_id=interaction * 32,
            event_id=event_id * 32,
            round_no=number,
            mode="creative",
            channel=ev.CHANNEL_STORY,
            kind=ev.KIND_CONTINUE,
            text=None,
        )

    effects.stage_records(
        world,
        line="main",
        round_no=1,
        records=(user("a", "u", 1, 1), user("c", "v", 1, 2)),
    )
    effects.stage_records(world, line="main", round_no=2, records=(user("b", "w", 2, 1),))
    log = world / rounds.round_relative_path(1, "director.jsonl")
    log.write_bytes(log.read_bytes() + b'{"schema_version": 2, "event": "user"}\n' + b"not json\n")
    ev.invalidate_round_cache(world, 1)

    expected: list[tuple[int, int, dict]] = []
    for number in (1, 2):
        for index, event in enumerate(ev.read_events(world, number)):
            if ev.event_type(event) is None or not ev.validate_event(event):
                continue
            expected.append((number, index, event))

    # The first read warms the per-round parse cache; the second must agree.
    assert views.read_rounds_events(world, [2, 1]) == expected
    assert views.read_rounds_events(world, [2, 1]) == expected
