"""OpenAI-compatible chat client.

The client transports the assistant reply: verbatim text, optional reasoning,
plus any native tool calls, which the loop maps to operations in
:mod:`server.llm.tools`. ``complete`` returns one complete reply; ``stream``
yields incremental deltas and finishes with the same ``ModelReply``. Failures
carry a stable ``cause`` (auth / rate_limit / timeout / connection / server /
protocol / response) so upper layers can classify and retry without ever
touching credentials.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

import httpx

from server.llm.profile import ModelProfile
from server.llm.tools import NativeCall

logger = logging.getLogger(__name__)

ErrorCause = Literal[
    "auth",
    "rate_limit",
    "timeout",
    "connection",
    "server",
    "protocol",
    "response",
]

RETRYABLE_CAUSES = frozenset({"rate_limit", "timeout", "connection", "server"})

MAX_MODEL_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_MODEL_ERROR_BYTES = 64 * 1024
MAX_MODEL_ID_LENGTH = 512
#: Capability phrases in a 4xx error body that mark it as a rejection of the
#: tools request itself. They are phrases on purpose: a message about the
#: *shape* of a tool call ("invalid tool_call_id") is a bug on our side and
#: must stay a plain rejected request instead of blaming the model.
_TOOLS_REJECTION = re.compile(
    r"(?ix)"
    r"(?:\bdoes\s+not|\bnot|\bis\s+not|\bare\s+not)\s+support\w*"
    r"|\bunsupported\b"
    r"|\bnot\s+(?:enabled|allowed|permitted|available|compatible|implemented)\b"
    r"|\b(?:unknown|unrecognized|unexpected)\s+(?:request\s+)?"
    r"(?:parameter|argument|field|property)s?\b"
    r"|\b(?:extra|additional)\s+(?:inputs?|fields?|propert(?:y|ies))\s+(?:are\s+)?"
    r"not\s+(?:permitted|allowed)\b"
)
#: ... and the body must also name the tools parameter or tool calling.
_TOOLS_MENTION = re.compile(r"(?i)\btools?\b|\b(?:tool|function)\s+calls?\b|\bfunction\s+calling\b")

#: A 4xx body that blames the streaming request itself: that is the one signal
#: that downgrading to a non-streaming call can fix.
_STREAM_REJECTION = re.compile(r"(?i)\bstream(?:ing)?\b")


class _DegradeToComplete(Exception):
    """The endpoint refuses streaming; retry once as a plain completion."""


class ModelError(RuntimeError):
    """A model call failed with a stable, log-safe classification."""

    def __init__(self, cause: ErrorCause, message: str, *, retryable: bool | None = None) -> None:
        super().__init__(message)
        self.cause = cause
        self._retryable = retryable

    @property
    def retryable(self) -> bool:
        if self._retryable is not None:
            return self._retryable
        return self.cause in RETRYABLE_CAUSES


@dataclass(frozen=True)
class StreamDelta:
    """One incremental piece of an assistant reply.

    ``text`` and ``reasoning`` are appended verbatim; ``tool`` deltas carry the
    provider's argument fragment for one call index. The final ``done`` delta
    carries the assembled :class:`ModelReply`, so a caller never reads mutable
    state off the client.
    """

    # Delta kind within a streamed reply (distinct from user-input kind).
    kind: Literal["text", "reasoning", "tool", "done"]
    text: str = ""
    tool_index: int | None = None
    tool_id: str | None = None
    tool_name: str | None = None
    arguments_delta: str = ""
    reply: ModelReply | None = None


@dataclass(frozen=True)
class ModelReply:
    """One assistant reply: verbatim text, prose, and any native tool calls.

    ``wire_content`` is what the loop stores in the ``model_reply`` event: the
    verbatim text of a plain reply, or canonical JSON of the assistant message
    (content + tool_calls) when the reply made calls.
    """

    wire_content: str
    text: str
    calls: tuple[NativeCall, ...] = ()
    reasoning: str = ""

    @classmethod
    def from_text(cls, text: str) -> ModelReply:
        return cls(wire_content=text, text=text)


def assistant_message(wire_content: str, calls: Sequence[NativeCall]) -> dict:
    """The assistant message a reply goes back into the next request as.

    ``wire_content`` is the verbatim text of a plain reply, or the canonical
    JSON of the assistant message (content + tool_calls) when the reply made
    calls. The client is the one that writes that form, so it is also the one
    that reads it back: the engine's loop, its replay and a plugin's own session
    all get the same message.
    """
    if not calls:
        return {"role": "assistant", "content": wire_content}
    payload = json.loads(wire_content)
    return {
        "role": "assistant",
        "content": payload.get("content"),
        "tool_calls": payload["tool_calls"],
    }


@dataclass(frozen=True)
class ProbeResult:
    """The outcome of a settings-page probe (never raises).

    ``probe_models`` uses only the connectivity fields. ``discover_models``
    additionally fills ``models`` and treats an unusable body as a protocol
    failure.
    """

    ok: bool
    latency_ms: float
    status: int | None = None
    cause: ErrorCause | None = None
    message: str | None = None
    models: tuple[str, ...] = ()


def error_for_status(status_code: int, error_text: str = "") -> ModelError:
    """Classify an HTTP status the same way for generation and probes.

    ``error_text`` is the endpoint's own error message when the body carried
    one. A 4xx that blames the tools request is reported as such: a model
    without native tool calling cannot drive the loop, and "rejected the
    request" alone does not say why. The endpoint's wording is classified,
    never echoed, so an error body cannot leak into a record.
    """
    if status_code in (401, 403):
        return ModelError("auth", f"model endpoint rejected the credentials ({status_code})")
    if status_code == 429:
        return ModelError("rate_limit", f"model endpoint rate limited the request ({status_code})")
    if status_code == 408:
        return ModelError("timeout", f"model endpoint timed out the request ({status_code})")
    if status_code >= 500:
        return ModelError("server", f"model endpoint failed ({status_code})")
    if _TOOLS_MENTION.search(error_text) and _TOOLS_REJECTION.search(error_text):
        return ModelError(
            "response",
            f"model endpoint rejected the tools request ({status_code}): "
            "the model or server does not support native tool calling",
        )
    return ModelError("response", f"model endpoint rejected the request ({status_code})")


def _error_text_bytes(raw: bytes) -> str:
    """The endpoint's own error message, bounded; empty when there is none.

    Reads the common body shapes: OpenAI's nested ``error.message``, a flat
    ``message``, a bare ``error`` string and FastAPI-style ``detail``.
    """
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    for candidate in (
        error.get("message") if isinstance(error, dict) else None,
        error,
        payload.get("message"),
        payload.get("detail"),
    ):
        if isinstance(candidate, str):
            return candidate[:2000]
    return ""


async def _read_bounded(response: httpx.Response, limit: int) -> bytes | None:
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def _request_models(
    base_url: str,
    api_key: str,
    *,
    timeout: float,
    transport: httpx.AsyncBaseTransport | None,
) -> tuple[bytes | None, ProbeResult]:
    """Perform streamed ``GET {base_url}/models`` and classify transport failures."""
    url = f"{base_url.rstrip('/')}/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    started = perf_counter()
    try:
        async with (
            httpx.AsyncClient(transport=transport) as client,
            client.stream("GET", url, headers=headers, timeout=httpx.Timeout(timeout)) as response,
        ):
            status = response.status_code
            raw = (
                await _read_bounded(response, MAX_MODEL_RESPONSE_BYTES)
                if 200 <= status < 300
                else None
            )
    except httpx.InvalidURL:
        return None, ProbeResult(
            ok=False,
            latency_ms=(perf_counter() - started) * 1000,
            cause="connection",
            message="model endpoint URL is invalid",
        )
    except httpx.TimeoutException:
        return None, ProbeResult(
            ok=False,
            latency_ms=(perf_counter() - started) * 1000,
            cause="timeout",
            message="model request timed out",
        )
    except httpx.TransportError:
        return None, ProbeResult(
            ok=False,
            latency_ms=(perf_counter() - started) * 1000,
            cause="connection",
            message="model endpoint is unreachable",
        )
    latency_ms = (perf_counter() - started) * 1000
    if not (200 <= status < 300):
        if status >= 400:
            error = error_for_status(status)
            cause = error.cause
            message = str(error)
        else:
            cause = "response"
            message = f"model endpoint returned unexpected redirect ({status})"
        return None, ProbeResult(
            ok=False,
            latency_ms=latency_ms,
            status=status,
            cause=cause,
            message=message,
        )
    if raw is None:
        return None, ProbeResult(
            ok=False,
            latency_ms=latency_ms,
            status=status,
            cause="protocol",
            message="model list response was too large",
        )
    return raw, ProbeResult(ok=True, latency_ms=latency_ms, status=status)


async def probe_models(
    base_url: str,
    api_key: str,
    *,
    timeout: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ProbeResult:
    """Probe ``GET {base_url}/models`` without raising.

    Any HTTP success means the endpoint is reachable and the key was accepted;
    the body is not inspected. Failures reuse the generation error causes so
    the interface can offer the same Chinese hints for both paths.
    """
    _, result = await _request_models(base_url, api_key, timeout=timeout, transport=transport)
    return result


def parse_model_ids(payload: object) -> list[str] | None:
    """Parse standard OpenAI ``{"data": [{"id": str}, ...]}`` responses.

    ``None`` means the body was JSON but did not match the standard shape; an
    empty ``data`` list is valid.
    """
    if not isinstance(payload, dict):
        return None
    model_objects = payload.get("data")
    if not isinstance(model_objects, list):
        return None
    ids: list[str] = []
    seen: set[str] = set()
    for model_object in model_objects:
        if not isinstance(model_object, dict):
            continue
        raw = model_object.get("id")
        if not isinstance(raw, str):
            continue
        value = raw.strip()
        if not value or len(value) > MAX_MODEL_ID_LENGTH or value in seen:
            continue
        seen.add(value)
        ids.append(value)
    ids.sort(key=lambda model: (model.casefold(), model))
    return ids


async def discover_models(
    base_url: str,
    api_key: str,
    *,
    timeout: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ProbeResult:
    """Fetch and parse ``GET {base_url}/models`` without raising.

    Unlike :func:`probe_models`, a 2xx response with an unusable body is a
    ``protocol`` failure: the caller asked for model ids, not just reachability.
    """
    raw, result = await _request_models(base_url, api_key, timeout=timeout, transport=transport)
    if raw is None:
        return result
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError:
        return ProbeResult(
            ok=False,
            latency_ms=result.latency_ms,
            status=result.status,
            cause="protocol",
            message="model list response was not valid JSON",
        )
    models = parse_model_ids(payload)
    if models is None:
        return ProbeResult(
            ok=False,
            latency_ms=result.latency_ms,
            status=result.status,
            cause="protocol",
            message="model list response contained no model list",
        )
    logger.debug("Discovered %d model id(s)", len(models))
    return ProbeResult(
        ok=True,
        latency_ms=result.latency_ms,
        status=result.status,
        models=tuple(models),
    )


class ModelClient:
    """Async streaming and non-streaming client for one model profile."""

    def __init__(
        self,
        profile: ModelProfile,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_backoff: float = 0.5,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._profile = profile
        self._transport = transport
        self._retry_backoff = retry_backoff
        self._client = client

    async def complete(self, messages: list[dict], *, tools: list[dict]) -> ModelReply:
        """Return the assistant reply, retrying only retryable failures.

        ``tools`` is sent as given, so the model can call the tools natively.
        A shared client (when injected) keeps connections pooled across
        generations; otherwise one client is opened per call.
        """
        timeout = httpx.Timeout(self._profile.timeout_seconds)
        if self._client is not None:
            return await self._complete_with_retries(self._client, messages, timeout, tools)
        async with httpx.AsyncClient(transport=self._transport) as client:
            return await self._complete_with_retries(client, messages, timeout, tools)

    async def stream(
        self, messages: list[dict], *, tools: list[dict]
    ) -> AsyncIterator[StreamDelta]:
        """Yield incremental deltas, ending with a ``done`` delta carrying the reply.

        Retries only before the first delta: once the caller has seen output a
        retry would duplicate it in the transcript. A 4xx that blames the
        streaming request, or a 2xx JSON body instead of an event stream, is
        downgraded once to the plain completion path.
        """
        timeout = httpx.Timeout(self._profile.timeout_seconds)
        if self._client is not None:
            async for delta in self._stream_with_retries(self._client, messages, timeout, tools):
                yield delta
            return
        async with httpx.AsyncClient(transport=self._transport) as client:
            async for delta in self._stream_with_retries(client, messages, timeout, tools):
                yield delta

    async def _stream_with_retries(
        self,
        client: httpx.AsyncClient,
        messages: list[dict],
        timeout: httpx.Timeout,
        tools: list[dict],
    ) -> AsyncIterator[StreamDelta]:
        attempt = 0
        while True:
            produced = False
            try:
                async for delta in self._stream_once(client, messages, timeout, tools):
                    if delta.kind != "done":
                        produced = True
                    yield delta
                return
            except _DegradeToComplete:
                reply = await self._complete_with_retries(client, messages, timeout, tools)
                yield StreamDelta(kind="done", reply=reply)
                return
            except ModelError as exc:
                if produced or not exc.retryable or attempt >= self._profile.max_retries:
                    raise
                attempt += 1
                logger.warning(
                    "Retrying streamed model request after %s failure (attempt %s/%s)",
                    exc.cause,
                    attempt,
                    self._profile.max_retries,
                )
                if self._retry_backoff:
                    await asyncio.sleep(self._retry_backoff * (2 ** (attempt - 1)))

    async def _stream_once(
        self,
        client: httpx.AsyncClient,
        messages: list[dict],
        timeout: httpx.Timeout,
        tools: list[dict],
    ) -> AsyncIterator[StreamDelta]:
        url = f"{self._profile.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        api_key = self._profile.api_key.get_secret_value()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": self._profile.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "stream": True,
        }
        try:
            async with client.stream(
                "POST", url, json=payload, headers=headers, timeout=timeout
            ) as response:
                if response.status_code >= 400:
                    raw_err = await _read_bounded(response, MAX_MODEL_ERROR_BYTES)
                    body = raw_err.decode("utf-8", "replace") if raw_err is not None else ""
                    if (
                        400 <= response.status_code < 500
                        and response.status_code not in (401, 403, 408, 429)
                        and _STREAM_REJECTION.search(body)
                    ):
                        raise _DegradeToComplete()
                    raise error_for_status(response.status_code, body)
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    raw_body = await _read_bounded(response, MAX_MODEL_RESPONSE_BYTES)
                    if raw_body is None:
                        raise ModelError("protocol", "model response exceeded size limit")
                    try:
                        parsed = json.loads(raw_body.decode("utf-8"))
                    except ValueError:
                        raise ModelError("protocol", "model response was not valid JSON") from None
                    yield StreamDelta(kind="done", reply=self._reply(parsed))
                    return
                content: list[str] = []
                reasoning: list[str] = []
                calls: dict[int, dict[str, str]] = {}
                saw_done = False
                finish_reason: str | None = None
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    event_data = line[5:].strip()
                    if event_data == "[DONE]":
                        saw_done = True
                        break
                    try:
                        sse_payload = json.loads(event_data)
                    except ValueError:
                        raise ModelError("protocol", "stream delta was not valid JSON") from None
                    choice = _first_choice(sse_payload)
                    if choice is None:
                        continue
                    reason = choice.get("finish_reason")
                    if isinstance(reason, str) and reason:
                        finish_reason = reason
                    delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                    text = delta.get("content")
                    if isinstance(text, str) and text:
                        content.append(text)
                        yield StreamDelta(kind="text", text=text)
                    thought = _reasoning_text(delta)
                    if thought:
                        reasoning.append(thought)
                        yield StreamDelta(kind="reasoning", text=thought)
                    for frame in delta.get("tool_calls") or []:
                        index = frame.get("index", 0)
                        if index is None:
                            index = 0
                        slot = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                        if isinstance(frame.get("id"), str) and frame["id"]:
                            slot["id"] = frame["id"]
                        function = frame.get("function")
                        if isinstance(function, dict):
                            if isinstance(function.get("name"), str):
                                slot["name"] += function["name"]
                            fragment = function.get("arguments")
                            if isinstance(fragment, str):
                                slot["arguments"] += fragment
                        yield StreamDelta(
                            kind="tool",
                            tool_index=index,
                            tool_id=slot["id"] or None,
                            tool_name=slot["name"] or None,
                            arguments_delta=(
                                function.get("arguments")
                                if isinstance(function, dict)
                                and isinstance(function.get("arguments"), str)
                                else ""
                            ),
                        )
        except httpx.InvalidURL:
            raise ModelError("connection", "model endpoint URL is invalid") from None
        except httpx.TimeoutException:
            raise ModelError("timeout", "model request timed out") from None
        except httpx.TransportError:
            raise ModelError("connection", "model endpoint is unreachable") from None
        if not saw_done:
            raise ModelError("connection", "stream ended before [DONE]")
        if finish_reason in ("length", "content_filter"):
            raise ModelError(
                "protocol",
                f"model stream ended with finish_reason={finish_reason!r}",
                retryable=False,
            )
        answer = "".join(content)
        thoughts = "".join(reasoning)
        if calls:
            wire = [
                {
                    "id": slot["id"],
                    "type": "function",
                    "function": {"name": slot["name"], "arguments": slot["arguments"]},
                }
                for _index, slot in sorted(calls.items())
            ]
            native = _unique_calls(wire)
            wire_content = json.dumps(
                {"content": answer or None, "tool_calls": wire}, ensure_ascii=False
            )
            yield StreamDelta(
                kind="done",
                reply=ModelReply(
                    wire_content=wire_content, text=answer, calls=native, reasoning=thoughts
                ),
            )
            return
        if not answer.strip():
            raise ModelError("protocol", "model response contained no text", retryable=True)
        yield StreamDelta(
            kind="done",
            reply=ModelReply(wire_content=answer, text=answer, reasoning=thoughts),
        )

    async def _complete_with_retries(
        self,
        client: httpx.AsyncClient,
        messages: list[dict],
        timeout: httpx.Timeout,
        tools: list[dict],
    ) -> ModelReply:
        attempt = 0
        while True:
            try:
                return await self._complete_once(client, messages, timeout, tools)
            except ModelError as exc:
                if not exc.retryable or attempt >= self._profile.max_retries:
                    raise
                attempt += 1
                logger.warning(
                    "Retrying model request after %s failure (attempt %s/%s)",
                    exc.cause,
                    attempt,
                    self._profile.max_retries,
                )
                if self._retry_backoff:
                    await asyncio.sleep(self._retry_backoff * (2 ** (attempt - 1)))

    async def _complete_once(
        self,
        client: httpx.AsyncClient,
        messages: list[dict],
        timeout: httpx.Timeout,
        tools: list[dict],
    ) -> ModelReply:
        url = f"{self._profile.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        api_key = self._profile.api_key.get_secret_value()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": self._profile.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "stream": False,
        }
        try:
            async with client.stream(
                "POST", url, json=payload, headers=headers, timeout=timeout
            ) as response:
                if response.status_code >= 400:
                    raw_err = await _read_bounded(response, MAX_MODEL_ERROR_BYTES)
                    err_text = _error_text_bytes(raw_err) if raw_err is not None else ""
                    raise error_for_status(response.status_code, err_text)
                raw_body = await _read_bounded(response, MAX_MODEL_RESPONSE_BYTES)
        except httpx.InvalidURL:
            raise ModelError("connection", "model endpoint URL is invalid") from None
        except httpx.TimeoutException:
            raise ModelError("timeout", "model request timed out") from None
        except httpx.TransportError:
            raise ModelError("connection", "model endpoint is unreachable") from None
        if raw_body is None:
            raise ModelError("protocol", "model response exceeded size limit")
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except ValueError:
            raise ModelError("protocol", "model response was not valid JSON") from None
        return self._reply(body)

    @staticmethod
    def _reply(body: object) -> ModelReply:
        choices = body.get("choices") if isinstance(body, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ModelError("protocol", "model response contained no choices")
        choice = choices[0]
        finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None
        if finish_reason in ("length", "content_filter"):
            raise ModelError(
                "protocol",
                f"model response ended with finish_reason={finish_reason!r}",
                retryable=False,
            )
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            raise ModelError("protocol", "model response contained no message")
        content = message.get("content")
        reasoning = _reasoning_text(message)
        tool_calls = message.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            calls = _unique_calls(tool_calls)
            wire_content = json.dumps(
                {
                    "content": content if isinstance(content, str) else None,
                    "tool_calls": tool_calls,
                },
                ensure_ascii=False,
            )
            logger.debug("Model returned %d tool call(s)", len(calls))
            return ModelReply(
                wire_content=wire_content,
                text=content if isinstance(content, str) else "",
                calls=calls,
                reasoning=reasoning,
            )
        if not isinstance(content, str) or not content.strip():
            raise ModelError("protocol", "model response contained no text")
        logger.debug("Model returned %d character(s)", len(content))
        return ModelReply(wire_content=content, text=content, reasoning=reasoning)


def _first_choice(sse_payload: object) -> dict | None:
    """The first streamed choice of one SSE frame, or None."""
    choices = sse_payload.get("choices") if isinstance(sse_payload, dict) else None
    if not isinstance(choices, list) or not choices:
        return None
    choice = choices[0]
    return choice if isinstance(choice, dict) else None


def _reasoning_text(message: dict) -> str:
    """The reasoning field of one message/delta, under either provider name."""
    for key in ("reasoning_content", "reasoning"):
        value = message.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _unique_calls(wire_calls: list) -> tuple[NativeCall, ...]:
    """Validate wire calls and refuse duplicate ids within one reply."""
    calls = tuple(_native_call(wire_call) for wire_call in wire_calls)
    ids = [call.call_id for call in calls]
    if len(set(ids)) != len(ids):
        raise ModelError("protocol", "model repeated a tool call id")
    return calls


def _native_call(wire_call: object) -> NativeCall:
    """Validate one wire tool call; malformed calls are protocol failures."""
    if not isinstance(wire_call, dict):
        raise ModelError("protocol", "model tool call was not an object")
    call_id = wire_call.get("id")
    if not isinstance(call_id, str) or not call_id:
        raise ModelError("protocol", "model tool call had no id")
    function = wire_call.get("function")
    if not isinstance(function, dict):
        raise ModelError("protocol", "model tool call had no function")
    name = function.get("name")
    if not isinstance(name, str) or not name:
        raise ModelError("protocol", "model tool call had no name")
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            parsed = json.loads(arguments)
        except ValueError:
            raise ModelError("protocol", "model tool call arguments were not valid JSON") from None
    elif isinstance(arguments, dict):
        parsed = arguments
    else:
        raise ModelError("protocol", "model tool call arguments were not an object")
    if not isinstance(parsed, dict):
        raise ModelError("protocol", "model tool call arguments were not an object")
    return NativeCall(call_id=call_id, name=name, arguments=parsed)
