"""Tool calls: the built-ins and the plugin tools a reply asks for.

The executor owns the declared tool list sent to the model, splits a reply's
calls, and answers each one in the log. Writes fold into one change set; a
plugin call is answered with its text and never folds into a change set.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import traceback
from collections.abc import Mapping, Sequence
from pathlib import Path

from server.engine.interaction import LoopFailure, LoopState, Request
from server.engine.messages import result_message
from server.engine.runs import RunHandle, race_cancel
from server.engine.staging import Staging
from server.llm import prompts, tools
from server.tool_contract import PluginTool, PluginToolError, ToolScope
from server.world import effects, files
from server.world import events as ev

logger = logging.getLogger(__name__)

# ``<plugin id>__<action>``: the separator keeps a plugin off the built-ins' names.
PLUGIN_NAME = re.compile(r"[A-Za-z0-9_-]+__[A-Za-z0-9_-]+")


class ToolExecutor:
    """Runs a reply's tools and answers every call in the log."""

    def __init__(
        self,
        staging: Staging,
        plugin_tools: Mapping[str, PluginTool] | None = None,
    ) -> None:
        self._staging = staging
        self._plugin_tools: dict[str, PluginTool] = dict(plugin_tools or {})
        # A bad name would break every model request, since the list is sent
        # each time: refuse it once, here.
        for name, tool in self._plugin_tools.items():
            if tool.name != name or len(name) > 64 or PLUGIN_NAME.fullmatch(name) is None:
                raise ValueError(f"a plugin tool must be named <plugin id>__<action>, got {name!r}")
        # Built once: plugins are enabled or disabled across a restart, never
        # while the process runs, so the declared list cannot change mid-loop.
        self.tool_defs: list[dict] = [
            *tools.TOOL_DEFS,
            *(tool.schema() for tool in self._plugin_tools.values()),
        ]

    def split_calls(
        self, calls: Sequence[tools.NativeCall]
    ) -> tuple[tools.ParsedPlan, list[tools.NativeCall]]:
        """Split a reply's calls into the built-in plan and the plugin calls.

        Plugin calls are split off the reply itself, before the dispatch that
        follows: an unusable call reaches the plan without its arguments, and
        the label of a plugin call is built from them.
        """
        builtin_plan = tools.plan_from_calls(
            [call for call in calls if call.name not in self._plugin_tools]
        )
        plugin_calls = [call for call in calls if call.name in self._plugin_tools]
        return builtin_plan, plugin_calls

    def _tool_event(
        self,
        handle: RunHandle,
        state: LoopState,
        stage: str,
        name: str,
        call_id: str,
        path: str | None,
        *,
        summary: str | None = None,
        ok: bool = True,
    ) -> None:
        """Record one live tool state on the handle the page polls.

        ``path`` is None for a tool that has none (a plugin's). The whole text
        of a result is in the log and the thread; the live line only needs its
        summary and whether it is done.
        """
        if stage == "started":
            handle.start_tool(
                call_id=call_id, step=state.step, name=name, path=path, summary=summary
            )
            return
        handle.complete_tool(call_id=call_id, step=state.step, ok=ok, summary=summary)

    def _tool_events(
        self,
        request: Request,
        state: LoopState,
        *,
        name: str,
        call_id: str,
        args: dict,
        ok: bool,
        summary: str,
        path: str | None = None,
        content: str | None = None,
        error: str | None = None,
    ) -> tuple[dict, dict]:
        """The ``tool_call`` / ``tool_result`` pair one call stages together.

        The six fields every pair shares are written once; a caller only names
        what differs between its tools.
        """
        base = {
            "interaction_id": request.interaction_id,
            "in_reply_to": request.user_event_id,
            "round_no": request.round_no,
            "step": state.step,
            "call_id": call_id,
            "name": name,
        }
        return (
            ev.tool_call_event(**base, args=args),
            ev.tool_result_event(
                **base, ok=ok, summary=summary, path=path, content=content, error=error
            ),
        )

    async def run_failures(
        self, request: Request, state: LoopState, handle: RunHandle, plan: tools.ParsedPlan
    ) -> None:
        """Answer unusable calls so the model can correct them."""
        if not plan.failures:
            return
        events: list[dict] = []
        messages: list[dict] = []
        for failure in plan.failures:
            events.extend(
                self._tool_events(
                    request,
                    state,
                    name=failure.name,
                    call_id=failure.call_id,
                    args={},
                    ok=False,
                    summary=failure.reason,
                    error=failure.reason,
                )
            )
            messages.append(result_message(events[-1]))
        await self._staging.stage_events(request, state, events)
        state.messages.extend(messages)

    async def run_reads(
        self, request: Request, state: LoopState, handle: RunHandle, plan: tools.ParsedPlan
    ) -> None:
        events: list[dict] = []
        messages: list[dict] = []
        for read in plan.reads:
            if handle.cancel_event.is_set():
                break
            self._tool_event(handle, state, "started", "read", read.call_id, read.path)
            content, error = await asyncio.to_thread(
                files.tool_read,
                request.ctx.world_dir,
                read.path,
                request.ctx.grants,
                offset=read.offset,
                limit=read.limit,
                char_offset=read.char_offset,
                max_chars=read.max_chars,
                allow_director_log=state.allow_director_log,
            )
            outcome = files.format_read_result(read.path, content, error, offset=read.offset)
            self._tool_event(
                handle,
                state,
                "completed",
                "read",
                read.call_id,
                read.path,
                summary=outcome.summary,
                ok=outcome.ok,
            )
            events.extend(
                self._tool_events(
                    request,
                    state,
                    name="read",
                    call_id=read.call_id,
                    args=read_args(read),
                    ok=outcome.ok,
                    summary=outcome.summary,
                    path=read.path,
                    content=outcome.content,
                    error=outcome.error,
                )
            )
            messages.append(result_message(events[-1]))
        for listing in plan.lists:
            if handle.cancel_event.is_set():
                break
            self._tool_event(handle, state, "started", "list", listing.call_id, listing.path)
            entries, error = await asyncio.to_thread(
                files.tool_list,
                request.ctx.world_dir,
                listing.path,
                request.ctx.grants,
                depth=listing.depth,
                allow_director_log=state.allow_director_log,
            )
            outcome = files.format_list_result(listing.path, entries, error, depth=listing.depth)
            self._tool_event(
                handle,
                state,
                "completed",
                "list",
                listing.call_id,
                listing.path,
                summary=outcome.summary,
                ok=outcome.ok,
            )
            events.extend(
                self._tool_events(
                    request,
                    state,
                    name="list",
                    call_id=listing.call_id,
                    args=list_args(listing),
                    ok=outcome.ok,
                    summary=outcome.summary,
                    path=listing.path,
                    content=outcome.content,
                    error=outcome.error,
                )
            )
            messages.append(result_message(events[-1]))
        if events:
            await self._staging.stage_events(request, state, events)
            state.messages.extend(messages)

    async def run_plugin_tools(
        self,
        request: Request,
        state: LoopState,
        handle: RunHandle,
        calls: Sequence[tools.NativeCall],
    ) -> bool:
        """Run this reply's plugin calls one after another, each answered in the log.

        Returns True when the interaction was cancelled: the call that was
        running has its failed result recorded, the calls after it never
        started, and the caller finishes the interaction as cancelled. The
        pair of events is staged only once the call is over (answered, failed
        or cancelled): the thread reads a call without a result as a success.
        """
        if not calls:
            return False
        for call in calls:
            if handle.cancel_event.is_set():
                return True
            await self._run_plugin_tool(request, state, handle, call)
        return handle.cancel_event.is_set()

    async def _run_plugin_tool(
        self, request: Request, state: LoopState, handle: RunHandle, call: tools.NativeCall
    ) -> None:
        """Answer one plugin call: its pair of events goes to the log whatever happened."""
        tool = self._plugin_tools[call.name]
        self._tool_event(
            handle,
            state,
            "started",
            call.name,
            call.call_id,
            None,
            summary=args_label(call.arguments),
        )
        scope = ToolScope(
            world_id=request.ctx.world_id,
            world_dir=request.ctx.world_dir,
            interaction_id=request.interaction_id,
            round=request.round_no,
            cancel=handle.cancel_event,
            allow_director_log=state.allow_director_log,
        )
        error: str | None = None
        plugin_output: object = None
        try:
            # Deep-copy arguments so a plugin mutating nested values cannot alter tool_call logs.
            plugin_output, _ = await race_cancel(
                handle, tool.run(copy.deepcopy(call.arguments), scope)
            )
        except PluginToolError as exc:
            # The plugin chose this text for the author: the log keeps it whole.
            error = str(exc) or type(exc).__name__
        except Exception as exc:  # noqa: BLE001 - the message may carry a secret; keep the class only
            error = type(exc).__name__
            logger.warning("Plugin tool %s raised %s at %s", call.name, error, where(exc))
        # However the call ended, the cancel signal decides the rest of the
        # reply: a call that raised on the cancel ends the interaction just
        # like one that answered on it.
        cancelled = handle.cancel_event.is_set()
        text: str | None = None
        if error is None:
            if cancelled and plugin_output is None:
                error = "cancelled"
            elif not isinstance(plugin_output, str):
                error = f"plugin returned {type(plugin_output).__name__}, not text"
            else:
                text = plugin_output
        # The log keeps the whole answer; the model gets its end (``result_message``).
        ok = error is None
        summary = (
            f"{call.name} ({len(text)} chars)"
            if text is not None
            else f"{call.name}: {short_error_label(error)}"
        )
        events = self._tool_events(
            request,
            state,
            name=call.name,
            call_id=call.call_id,
            args=call.arguments,
            ok=ok,
            summary=summary,
            content=text,
            error=error,
        )
        await self._staging.stage_events(request, state, events)
        state.messages.append(result_message(events[-1]))
        self._tool_event(
            handle,
            state,
            "completed",
            call.name,
            call.call_id,
            None,
            summary=summary,
            ok=ok,
        )

    async def run_writes(
        self,
        request: Request,
        state: LoopState,
        handle: RunHandle,
        plan: tools.ParsedPlan,
        explanation_text: str,
    ) -> bool:
        """Fold this reply's writes into one change set.

        Returns True when a change set now waits for the author (creative
        mode); otherwise the reply's tools are complete, including a
        dropped-only change set and the immersive auto-approval.
        ``explanation_text`` is the reply's prose, kept as the change set's
        explanation.
        """
        if not plan.ops:
            return False
        applied_effects: files.Effects = {}
        events: list[dict] = []
        dropped: list[str] = []
        captured_bytes: dict[str, bytes | None] = {}

        def capture_bytes(path: str) -> bytes | None:
            if path not in captured_bytes:
                captured_bytes[path] = files.read_world_bytes(request.ctx.world_dir, path)
            return captured_bytes[path]

        def reader(path: str) -> str | None:
            content_bytes = capture_bytes(path)
            if content_bytes is None:
                return None
            try:
                return content_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return None

        def file_exists(path: str) -> bool:
            return capture_bytes(path) is not None

        def apply_sync(op):
            return files.apply_one(
                applied_effects,
                file_operation(op),
                narrative_path=request.narrative_path,
                read_file=reader,
                file_exists=file_exists,
            )

        def mark_cancelled_results() -> None:
            for item in events:
                if ev.event_type(item) == ev.TOOL_RESULT and item.get("ok"):
                    item["ok"] = False
                    item["error"] = "cancelled"
                    name = str(item.get("name") or "write")
                    path = str(item.get("path") or "")
                    item["summary"] = f"{name} {path}: cancelled" if path else f"{name}: cancelled"

        write_messages: list[dict] = []
        cancelled = False
        for op in plan.ops:
            if handle.cancel_event.is_set():
                cancelled = True
                break
            self._tool_event(handle, state, "started", tool_name_for_op(op), op.call_id, op.path)
            label, warnings = await asyncio.to_thread(apply_sync, op)
            for warning in warnings:
                dropped.append(warning)
            drop_reason = None if label is not None else (warnings[-1] if warnings else None)
            summary = label if label is not None else (drop_reason or f"dropped {op.path}")
            # The path is already on the tool call; a write result only needs
            # its net effect, or the reason it was dropped.
            events.extend(
                self._tool_events(
                    request,
                    state,
                    name=tool_name_for_op(op),
                    call_id=op.call_id,
                    args={"path": op.path},
                    ok=label is not None,
                    summary=summary,
                    path=op.path,
                    error=drop_reason,
                )
            )
            # Defer appending until the loop completes uncancelled so cancelled
            # writes never appear as ok=true in state.messages or the staged log.
            write_messages.append(result_message(events[-1]))
            self._tool_event(
                handle,
                state,
                "completed",
                tool_name_for_op(op),
                op.call_id,
                op.path,
                summary=summary,
                ok=label is not None,
            )

        if cancelled or handle.cancel_event.is_set():
            if events:
                mark_cancelled_results()
                await self._staging.stage_events(request, state, events)
            return True

        def finalize_and_validate():
            folded_ops = files.to_file_ops(applied_effects)
            if not folded_ops:
                return folded_ops, None
            # The engine folds the round's player-action draft into a change
            # set that writes the narrative, so the author sees it on the
            # pending card and approval applies and commits it with the node.
            folded_ops = effects.with_player_action(
                request.ctx.world_dir,
                request.round_no,
                folded_ops,
                already_applied=state.applied,
            )
            owned = ev.AppOwned(
                expected_hashes={p: ev.text_sha256(f.content) for p, f in state.applied.items()}
            )
            try:
                effects.preflight_change_set(
                    request.ctx.world_dir,
                    folded_ops,
                    round_no=request.round_no,
                    owned=owned,
                )
            except ValueError as exc:
                return folded_ops, str(exc)
            return folded_ops, None

        folded, validation_error = await asyncio.to_thread(finalize_and_validate)
        if not folded:
            # Every write was refused; each call already carries its own
            # ok=false result with the reason.
            state.messages.extend(write_messages)
            await self._staging.stage_events(request, state, events)
            return False
        try:
            # One rule for both the loop (before a card exists) and the apply
            # transaction, so a change set that passes one cannot fail the other.
            if validation_error is not None:
                raise LoopFailure("protocol", validation_error)
        except LoopFailure:
            state.messages.extend(write_messages)
            await self._staging.stage_events(request, state, events)
            raise
        if handle.cancel_event.is_set():
            mark_cancelled_results()
            await self._staging.stage_events(request, state, events)
            return True

        def compute_before():
            return {file.path: effects.bytes_sha256(capture_bytes(file.path)) for file in folded}

        before = await asyncio.to_thread(compute_before)
        if handle.cancel_event.is_set():
            mark_cancelled_results()
            await self._staging.stage_events(request, state, events)
            return True
        state.messages.extend(write_messages)
        events.append(
            ev.change_set_event(
                interaction_id=request.interaction_id,
                in_reply_to=_last_event_id(state, request.user_event_id),
                round_no=request.round_no,
                mode=request.mode,
                step=state.step,
                files=[
                    {"path": file.path, "op": file.op, "content": file.content} for file in folded
                ],
                before_sha256=before,
                text=explanation_text.strip() or None,
                warnings=dropped,
            )
        )
        await self._staging.stage_events(request, state, events)
        status = "applied" if request.mode == "immersive" else "pending approval"
        state.messages.append(
            prompts.change_set_message(
                index=state.approved_change_sets + 1,
                status=status,
                paths=[file.path for file in folded],
            )
        )
        if request.mode == "immersive":
            if handle.cancel_event.is_set():
                return True
            await self._staging.apply_pending(request, state, auto=True)
            return False
        handle.phase = "waiting"
        state.phase = "waiting"
        return True


def short_error_label(error: str, limit: int = 80) -> str:
    """A failure's text for a one-line label: its first line, cut to fit.

    The label travels with every signal and in the director thread; a plugin's
    whole error text belongs in the log, not in a label.
    """
    line = error.split("\n", 1)[0]
    return line if len(line) <= limit else line[: limit - 1] + "…"


def where(exc: BaseException) -> str:
    """Where an exception was raised: ``file:line:function`` of its last frames.

    Frames only, never the message: it may carry a key.
    """
    frames = traceback.extract_tb(exc.__traceback__)[-3:]
    return " <- ".join(
        f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}" for frame in frames
    )


def args_label(args: Mapping[str, object], limit: int = 80) -> str:
    """A call's arguments on one short line, for a tool that has no path to show."""
    text = json.dumps(args, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def read_args(read: tools.ReadOp) -> dict:
    """What the log records about a read call: the path, and the window if any."""
    args: dict = {"path": read.path}
    if read.offset != 1:
        args["offset"] = read.offset
    if read.limit is not None:
        args["limit"] = read.limit
    if read.char_offset:
        args["char_offset"] = read.char_offset
    if read.max_chars is not None:
        args["max_chars"] = read.max_chars
    return args


def list_args(listing: tools.ListOp) -> dict:
    """What the log records about a list call: the path, and depth if any."""
    args: dict = {"path": listing.path}
    if listing.depth is not None:
        args["depth"] = listing.depth
    return args


def _last_event_id(state: LoopState, fallback: str) -> str:
    """The most recent event id this loop produced, or the request's id.

    AI events reference the event they answer, so a resumed interaction points
    at its own latest step instead of the original request.
    """
    return state.last_event_id or fallback


def tool_name_for_op(op: tools.ModelOp) -> str:
    if isinstance(op, tools.WriteOp):
        return "write"
    if isinstance(op, tools.EditOp):
        return "edit"
    return "delete"


def file_operation(op: tools.ModelOp) -> files.FileOperation:
    if isinstance(op, tools.WriteOp):
        return files.FileWrite(path=op.path, content=op.content)
    if isinstance(op, tools.EditOp):
        return files.FileEdit(path=op.path, old=op.old, new=op.new)
    return files.FileDelete(path=op.path)
