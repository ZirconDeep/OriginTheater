"""The model call: one client, streamed or answered, raced against the cancel signal.

The caller owns the client factory and the tool definitions; the streamed
deltas land on the run handle the page polls, and the race that watches the
cancel signal lives with that handle.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from server.engine.interaction import LoopFailure, LoopState, Request
from server.engine.runs import RunHandle, race_cancel
from server.llm.client import ModelClient, ModelError, ModelReply, StreamDelta
from server.runtime.credentials import ModelProfile


class ChatClient(Protocol):
    async def complete(self, messages: list[dict], *, tools: list[dict]) -> ModelReply: ...

    # Optional: a client without ``stream`` simply takes the non-streaming path.


ClientFactory = Callable[[ModelProfile], ChatClient]


def default_client_factory(profile: ModelProfile) -> ChatClient:
    return ModelClient(profile)


class ModelCaller:
    """Calls the model for one interaction and survives its cancellation."""

    def __init__(self, client_factory: ClientFactory, tool_defs: list[dict]) -> None:
        self._client_factory = client_factory
        self._tool_defs = tool_defs

    async def call(
        self, request: Request, state: LoopState, handle: RunHandle
    ) -> ModelReply | None:
        """One model call, raced against the cancel signal.

        A streaming client is consumed incrementally and its deltas are
        appended to the handle the page polls; the reply it assembles is
        returned only when the stream completed. A cancelled stream returns
        None, and whatever text already reached the browser stays in
        ``state.partial_*``. The race uses ``race_cancel``: the task gets one
        ``CANCEL_GRACE`` window to stop after ``cancel()``; any late answer is
        discarded and any late exception is consumed.
        """
        client = self._client_factory(request.ctx.profile)
        stream = getattr(client, "stream", None)
        if stream is None:
            return await self._call_model_blocking(client, state, handle)
        replies: list[ModelReply] = []

        async def consume() -> None:
            async for delta in stream(state.messages, tools=self._tool_defs):
                self._on_delta(state, handle, delta, replies)

        try:
            _value, cancelled = await race_cancel(handle, consume())
        except ModelError as exc:
            raise LoopFailure(exc.cause, str(exc), "model") from exc
        if cancelled:
            # The stream may have completed between the cancel signal and the
            # cancellation; keep a reply that already arrived in full.
            return replies[-1] if replies else None
        if not replies:
            # A stream that ends without a reply is a protocol failure,
            # never the user's cancellation.
            raise LoopFailure("protocol", "the stream ended without a reply", "model")
        return replies[-1]

    def _on_delta(
        self,
        state: LoopState,
        handle: RunHandle,
        delta: StreamDelta,
        replies: list[ModelReply],
    ) -> None:
        if delta.kind == "text":
            state.partial_text.append(delta.text)
            handle.text += delta.text
        elif delta.kind == "reasoning":
            state.partial_reasoning.append(delta.text)
            handle.reasoning += delta.text
        elif delta.kind == "tool":
            index = delta.tool_index
            if delta.tool_name in ("write", "edit", "delete") and index not in state.preparing:
                state.preparing.add(index)
                handle.preparing = True
        elif delta.kind == "done" and delta.reply is not None:
            replies.append(delta.reply)

    async def _call_model_blocking(
        self, client: ChatClient, state: LoopState, handle: RunHandle
    ) -> ModelReply | None:
        """The non-streaming path: one request, raced against cancel."""
        try:
            reply, _cancelled = await race_cancel(
                handle, client.complete(state.messages, tools=self._tool_defs)
            )
        except ModelError as exc:
            raise LoopFailure(exc.cause, str(exc), "model") from exc
        # Keep a reply that completed before cancellation won; generation.py
        # checks handle.cancel_event before running any tool calls.
        return reply
