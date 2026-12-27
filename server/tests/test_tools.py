"""Tool calls: wire parsing and the call-to-plan mapping."""

from __future__ import annotations

import json

import httpx
import pytest

from server.llm import tools
from server.llm.client import ModelClient, ModelError
from server.llm.profile import ModelProfile
from server.llm.tools import NativeCall, WriteOp


def profile(**overrides) -> ModelProfile:
    values = {
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen3.6-35b",
        "timeout_seconds": 5.0,
        "max_retries": 0,
    }
    values.update(overrides)
    return ModelProfile(**values)


def tool_completion(calls: list[tuple[str, str, dict]], content: str | None = None):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": content,
                        "tool_calls": [
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {"name": name, "arguments": json.dumps(args)},
                            }
                            for call_id, name, args in calls
                        ],
                    }
                }
            ]
        },
    )


async def test_client_parses_parallel_tool_calls():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["tools"] == tools.TOOL_DEFS
        assert payload["tool_choice"] == "auto"
        return tool_completion(
            [
                ("call_1", "read", {"path": "characters/k.md"}),
                ("call_2", "list", {"path": "."}),
            ],
            content="先看看世界。",
        )

    client = ModelClient(profile(), transport=httpx.MockTransport(handler))
    reply = await client.complete([{"role": "user", "content": "hi"}], tools=tools.TOOL_DEFS)

    assert reply.text == "先看看世界。"
    assert [call.call_id for call in reply.calls] == ["call_1", "call_2"]
    assert [call.name for call in reply.calls] == ["read", "list"]
    assert reply.calls[0].arguments == {"path": "characters/k.md"}
    # raw keeps the wire shape so the replay can rebuild the assistant message.
    payload = json.loads(reply.wire_content)
    assert payload["tool_calls"][0]["function"]["name"] == "read"


async def test_a_plain_reply_keeps_its_text_verbatim():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "正文"}}]}
        )

    client = ModelClient(profile(), transport=httpx.MockTransport(handler))
    reply = await client.complete([{"role": "user", "content": "hi"}], tools=tools.TOOL_DEFS)

    assert reply.text == "正文"
    assert reply.wire_content == "正文"
    assert reply.calls == ()


@pytest.mark.parametrize(
    "arguments",
    ["not json", "[1, 2]", "42"],
)
async def test_bad_tool_arguments_are_protocol_failures(arguments: str):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "read", "arguments": arguments},
                                }
                            ],
                        }
                    }
                ]
            },
        )

    client = ModelClient(profile(), transport=httpx.MockTransport(handler))
    with pytest.raises(ModelError) as excinfo:
        await client.complete([{"role": "user", "content": "hi"}], tools=tools.TOOL_DEFS)
    assert excinfo.value.cause == "protocol"


def test_each_tool_maps_to_its_operation():
    plan = tools.plan_from_calls(
        [
            NativeCall("c1", "read", {"path": "characters/k.md"}),
            NativeCall("c2", "list", {"path": "."}),
            NativeCall("c3", "write", {"path": "lore/a.md", "content": "---\n"}),
            NativeCall("c4", "edit", {"path": "lore/a.md", "old": "a", "new": "b"}),
            NativeCall("c5", "delete", {"path": "lore/b.md"}),
        ]
    )

    assert plan.reads[0].path == "characters/k.md"
    assert plan.reads[0].call_id == "c1"
    assert plan.lists[0].call_id == "c2"
    assert isinstance(plan.ops[0], WriteOp)
    assert plan.ops[0].call_id == "c3"
    assert plan.ops[1].old == "a"
    assert plan.ops[2].path == "lore/b.md"
    assert plan.failures == ()


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("/", "."),
        ("", "."),
        (".", "."),
        ("./characters/k.md", "characters/k.md"),
        ("characters/", "characters"),
        ("lore\\events\\a.md", "lore/events/a.md"),
    ],
)
def test_paths_are_normalized(raw: str, normalized: str):
    assert tools.normalize_path(raw) == normalized


def test_bad_and_unknown_calls_become_failures():
    plan = tools.plan_from_calls(
        [
            NativeCall("c1", "write", {"path": "lore/a.md"}),
            NativeCall("c2", "explode", {}),
            NativeCall("c3", "read", {"path": "../outside.md"}),
        ]
    )

    assert plan.ops == () and plan.reads == () and plan.lists == ()
    assert [failure.call_id for failure in plan.failures] == ["c1", "c2", "c3"]
    assert [failure.reason for failure in plan.failures] == [
        "missing or non-string 'content'",
        "unknown tool 'explode'",
        "path must stay inside the world",
    ]


def test_a_read_call_takes_an_optional_line_window():
    plan = tools.plan_from_calls(
        [
            NativeCall("c1", "read", {"path": "lore.md"}),
            NativeCall("c2", "read", {"path": "lore.md", "offset": 11, "limit": 5}),
            NativeCall(
                "c3",
                "read",
                {"path": "lore.md", "offset": 4, "char_offset": 20, "max_chars": 12000},
            ),
        ]
    )

    assert [
        (read.path, read.offset, read.limit, read.char_offset, read.max_chars)
        for read in plan.reads
    ] == [
        ("lore.md", 1, None, 0, None),
        ("lore.md", 11, 5, 0, None),
        ("lore.md", 4, None, 20, 12000),
    ]
    assert plan.failures == ()


@pytest.mark.parametrize(
    "args",
    [
        {"path": "lore.md", "offset": 0},
        {"path": "lore.md", "offset": 1.5},
        {"path": "lore.md", "offset": "ten"},
        {"path": "lore.md", "limit": -1},
        {"path": "lore.md", "offset": "²"},  # a digit to Python, not a number
        {"path": "lore.md", "offset": True},
    ],
)
def test_a_bad_line_window_is_a_bad_call(args: dict):
    plan = tools.plan_from_calls([NativeCall("c1", "read", args)])

    assert plan.reads == ()
    assert [failure.reason for failure in plan.failures] == [
        f"'{'offset' if 'offset' in args else 'limit'}' must be an integer of at least 1"
    ]


def test_a_line_window_rejects_floats_and_digit_strings():
    """Only strict integers are accepted for line windows."""
    plan = tools.plan_from_calls(
        [
            NativeCall("c1", "read", {"path": "lore.md", "offset": 2.0}),
            NativeCall("c2", "read", {"path": "lore.md", "limit": "5"}),
        ]
    )

    assert plan.reads == ()
    assert [failure.reason for failure in plan.failures] == [
        "'offset' must be an integer of at least 1",
        "'limit' must be an integer of at least 1",
    ]


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        (
            {"path": "lore.md", "char_offset": -1},
            "'char_offset' must be an integer of at least 0",
        ),
        (
            {"path": "lore.md", "char_offset": 1.5},
            "'char_offset' must be an integer of at least 0",
        ),
        (
            {"path": "lore.md", "char_offset": True},
            "'char_offset' must be an integer of at least 0",
        ),
        (
            {"path": "lore.md", "max_chars": 0},
            "'max_chars' must be an integer of at least 1",
        ),
    ],
)
def test_a_bad_read_window_is_a_bad_call(args: dict, reason: str):
    plan = tools.plan_from_calls([NativeCall("c1", "read", args)])

    assert plan.reads == ()
    assert [failure.reason for failure in plan.failures] == [reason]


def test_the_read_tool_declares_its_line_window():
    read = tools.TOOL_DEFS[0]["function"]

    assert read["name"] == "read"
    assert set(read["parameters"]["properties"]) == {
        "path",
        "offset",
        "limit",
        "char_offset",
        "max_chars",
    }
    assert read["parameters"]["required"] == ["path"]
    assert "offset" in read["description"]
    assert "char_offset" in read["description"]
    assert "maximum" not in read["parameters"]["properties"]["max_chars"]


def test_a_list_call_takes_an_optional_depth():
    plan = tools.plan_from_calls(
        [
            NativeCall("c1", "list", {"path": "."}),
            NativeCall("c2", "list", {"path": "lore", "depth": 2}),
        ]
    )

    assert [(item.path, item.depth) for item in plan.lists] == [(".", None), ("lore", 2)]
    assert plan.failures == ()


@pytest.mark.parametrize("depth", [0, -1, 1.5, "2", True])
def test_a_bad_list_depth_is_a_bad_call(depth: object):
    plan = tools.plan_from_calls([NativeCall("c1", "list", {"path": ".", "depth": depth})])

    assert plan.lists == ()
    assert [failure.reason for failure in plan.failures] == [
        "'depth' must be an integer of at least 1"
    ]


def test_the_list_tool_declares_optional_depth():
    listing = next(
        item["function"] for item in tools.TOOL_DEFS if item["function"]["name"] == "list"
    )

    assert set(listing["parameters"]["properties"]) == {"path", "depth"}
    assert listing["parameters"]["required"] == ["path"]
    assert listing["parameters"]["properties"]["depth"]["minimum"] == 1
