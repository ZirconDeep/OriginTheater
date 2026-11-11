"""Model-list discovery parsing and response limits."""

from __future__ import annotations

import httpx

from server.llm.client import (
    MAX_MODEL_RESPONSE_BYTES,
    discover_models,
    parse_model_ids,
)


def test_parse_openai_data_ids_sorts_and_deduplicates():
    payload = {
        "data": [
            {"id": "b-model"},
            {"id": "a-model"},
            {"id": "a-model"},
            {"name": "c-model"},
            {"model": "d-model"},
            {"id": 3},
            {"id": "  "},
            "e-model",
        ]
    }

    assert parse_model_ids(payload) == [
        "a-model",
        "b-model",
    ]


def test_parse_rejects_non_standard_shapes():
    assert parse_model_ids({"models": [{"name": "z"}, {"id": "y"}]}) is None
    assert parse_model_ids(["z", {"id": "y"}, {"name": "x"}]) is None
    assert parse_model_ids({"data": []}) == []
    assert parse_model_ids({}) is None
    assert parse_model_ids({"data": "nope"}) is None
    assert parse_model_ids("nope") is None


def test_parse_drops_overlong_ids():
    keep = "m" * 512
    drop = "m" * 513

    assert parse_model_ids({"data": [{"id": keep}, {"id": drop}]}) == [keep]


def test_parse_keeps_a_large_but_valid_list():
    ids = [f"model-{index:04d}" for index in range(1200)]

    parsed = parse_model_ids({"data": [{"id": model} for model in ids]})

    assert parsed is not None
    assert len(parsed) == 1200


async def test_discover_models_reports_protocol_for_an_unusable_body():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    result = await discover_models(
        "http://model.example/v1",
        "",
        transport=httpx.MockTransport(handler),
    )

    assert result.ok is False
    assert result.cause == "protocol"
    assert result.models == ()


async def test_discover_models_rejects_oversized_bodies_before_parsing():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (MAX_MODEL_RESPONSE_BYTES + 1))

    result = await discover_models(
        "http://model.example/v1",
        "",
        transport=httpx.MockTransport(handler),
    )

    assert result.ok is False
    assert result.cause == "protocol"
    assert result.models == ()
