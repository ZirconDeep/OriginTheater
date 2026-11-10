"""The streaming model client: SSE parsing, fallbacks, retries and call assembly."""

from __future__ import annotations

import json

import httpx
import pytest

from server.llm.client import ModelClient, ModelError
from server.llm.profile import ModelProfile
from server.llm.tools import TOOL_DEFS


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
