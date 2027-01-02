"""The generation loop: one interaction, many model turns, one node.

A generation is one user interaction. Its events are appended to the round log
immediately and stay uncommitted; only the terminal event (``assistant`` /
``rejected`` / ``failed``) commits the interaction together with every applied
change set.

The model is driven through OpenAI-compatible native tool calls: each reply
may read or list the world, or submit writes that fold into one change set.
A change set is approved and applied on its own (automatically in immersive
mode), then the loop continues. A reply with no tool call ends the
interaction; a question is just ordinary reply text.

There is no step budget. Cancellation is a cooperative signal checked at safe
points, plus a cancellable model-call task: no write region is ever
interrupted, so a cancelled interaction still commits exactly what it applied.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping

from server.engine.assembly import Assembly, PresetLoader, RoundSnapshot, default_preset_loader
from server.engine.interaction import GenerationContext, LoopFailure, LoopState, Request
from server.engine.locks import WorldLocks
from server.engine.messages import reorder_step_tool_messages
from server.engine.model_call import ClientFactory, ModelCaller, default_client_factory
from server.engine.runs import RunHandle, RunRegistry
from server.engine.staging import Staging
from server.engine.terminal import Terminal
from server.engine.tool_calls import ToolExecutor
from server.llm.client import assistant_message
from server.tool_contract import PluginTool
from server.world import effects, rounds
from server.world import events as ev
from server.world import log_state as ls
from server.world.paths import NARRATIVE_FILE

logger = logging.getLogger(__name__)

#: Sentinel: "read the current draft" differs from an explicit ``None``.
_UNSET = object()


class GenerationRunner:
    """Owns the in-memory run handles and the generation tasks."""

    def __init__(
        self,
        locks: WorldLocks,
        *,
        client_factory: ClientFactory | None = None,
        preset_loader: PresetLoader | None = None,
        plugin_tools: Mapping[str, PluginTool] | None = None,
    ) -> None:
        self.runs = RunRegistry()
        self.assembly = Assembly(preset_loader or default_preset_loader)
        self.staging = Staging(locks, self.assembly)
        self.tools = ToolExecutor(
            self.staging,
            plugin_tools,
        )
        self.terminal = Terminal(locks)
        self.model = ModelCaller(client_factory or default_client_factory, self.tools.tool_defs)

    def has_active_runs(self) -> bool:
        """Whether any world currently has an in-flight generation run."""
        return self.runs.has_active_runs()

    # -- entry points -----------------------------------------------------

    async def start_story_turn(
        self,
        ctx: GenerationContext,
        *,
        round_no: int,
        mode: str,
        trigger: dict,
        player_action: str | None | object = _UNSET,
        snapshot: RoundSnapshot | None = None,
    ) -> str:
        text = _trigger_text(trigger)
        if player_action is _UNSET:
            player_action = await asyncio.to_thread(
                rounds.read_player_action, ctx.world_dir, round_no
            )
        action = player_action or ""
        interaction_id = ev.new_interaction_id()
        request = Request(
            ctx=ctx,
            interaction_id=interaction_id,
            round_no=round_no,
            mode=mode,
            channel=ev.CHANNEL_STORY,
            kind=ev.KIND_PLAYER_ACTION if text else ev.KIND_CONTINUE,
            text=text,
            narrative_path=rounds.round_relative_path(round_no, NARRATIVE_FILE),
            user_event_id=ev.new_event_id(),
            player_id=ctx.player_id,
            player_action=action.strip() or None,
            snapshot=snapshot,
        )
        await self._run(request)
        return interaction_id

    async def start_director_turn(
        self,
        ctx: GenerationContext,
        *,
        round_no: int,
        user_text: str,
        player_action: str | None | object = _UNSET,
        snapshot: RoundSnapshot | None = None,
    ) -> str:
        if player_action is _UNSET:
            player_action = await asyncio.to_thread(
                rounds.read_player_action, ctx.world_dir, round_no
            )
        action = player_action or ""
        interaction_id = ev.new_interaction_id()
        request = Request(
            ctx=ctx,
            interaction_id=interaction_id,
            round_no=round_no,
            mode="creative",
            channel=ev.CHANNEL_DIRECTOR,
            kind=ev.KIND_MESSAGE,
            text=user_text,
            narrative_path=rounds.round_relative_path(round_no, NARRATIVE_FILE),
            user_event_id=ev.new_event_id(),
            player_id=ctx.player_id,
            player_action=action.strip() or None,
            snapshot=snapshot,
        )
        await self._run(request)
        return interaction_id

    async def resume(self, ctx: GenerationContext, *, interaction_id: str) -> None:
        """Rebuild an open interaction from the log and continue the loop."""
        request = await asyncio.to_thread(_resume_request, ctx, interaction_id)
        await self._run(request)

    # -- the loop ---------------------------------------------------------

    async def _run(self, request: Request) -> None:
        handle = RunHandle(request.interaction_id, request.channel)
        self.runs.register(request.ctx.world_id, handle)
        state: LoopState | None = None
        user_staged = request.resume
        try:
            if not request.resume:
                await self.staging.stage_user(request)
                user_staged = True
            state = await asyncio.to_thread(self.assembly.assemble, request)
            await asyncio.to_thread(self.assembly.replay, request, state)
            try:
                await self._loop(request, state, handle)
            except LoopFailure as failure:
                await self.terminal.finish_failure(
                    request,
                    state,
                    handle,
                    cause=failure.cause,
                    message=failure.message,
                    phase=failure.phase,
                )
        except Exception as exc:  # noqa: BLE001 - a task must never crash silently
            logger.exception("Generation failed for world %s", request.ctx.world_id)
            # Only close an interaction that actually wrote its user event; a
            # failure while rendering the initial snapshot has no open log entry.
            if not user_staged:
                return
            if state is None:
                state = LoopState(messages=[])
            await self.terminal.finish_failure(
                request,
                state,
                handle,
                cause="internal",
                message=str(exc),
                phase="internal",
            )
        finally:
            self.runs.end(request.ctx.world_id)

    async def _loop(self, request: Request, state: LoopState, handle: RunHandle) -> None:
        stale = await asyncio.to_thread(
            effects.stale_applied, request.ctx.world_dir, state.applied_list
        )
        if stale:
            await self.terminal.finish_cancelled_or_failed(
                request,
                state,
                handle,
                cause="stale",
                message="the applied change sets no longer match the working tree: "
                + ", ".join(stale),
                phase="stale",
            )
            return
        while True:
            if handle.cancel_event.is_set():
                await self.terminal.finish_cancelled(request, state, handle)
                return
            handle.phase = "thinking"
            state.phase = "thinking"
            # A new model call: its own output replaces the previous step's live
            # text, hint and tool lines. The text stays through this step's tools
            # so prose above a write does not vanish before its change set shows
            # it; the page hides it as soon as the persisted thread covers it.
            handle.step = state.step
            handle.text = ""
            handle.reasoning = ""
            handle.preparing = False
            handle.tools.clear()
            reply = await self.model.call(request, state, handle)
            if reply is None:
                await self.terminal.finish_cancelled(request, state, handle)
                return
            wire_content = reply.wire_content
            plan, plugin_calls = self.tools.split_calls(reply.calls)
            await self.staging.stage_events(
                request,
                state,
                (
                    ev.model_reply_event(
                        interaction_id=request.interaction_id,
                        in_reply_to=request.user_event_id,
                        round_no=request.round_no,
                        mode=request.mode,
                        step=state.step,
                        raw=wire_content,
                        text=reply.text.strip(),
                        generator=self._generator(request),
                        prompt=self._prompt(state),
                        reasoning=reply.reasoning or None,
                        calls=[
                            {
                                "id": call.call_id,
                                "name": call.name,
                                "arguments": call.arguments,
                            }
                            for call in reply.calls
                        ],
                    ),
                ),
            )
            # The model must see its own previous reply, otherwise every tool
            # result looks like it answers nothing and a weak model repeats the
            # same write instead of correcting it.
            state.messages.append(assistant_message(wire_content, reply.calls))
            # A reply that arrived complete just before the cancel is kept: the
            # text the author already saw must not vanish from the transcript.
            if handle.cancel_event.is_set():
                state.partial_text.clear()
                state.partial_reasoning.clear()
                if not reply.calls:
                    # A plain closing reply is filtered from the thread; keep it
                    # on the failed event so the cancellation still shows it.
                    state.partial_text.append(reply.text)
                    state.partial_reasoning.append(reply.reasoning)
                await self.terminal.finish_cancelled(request, state, handle)
                return
            # The live overlay is rebuilt from the persisted thread from here on.
            state.partial_text.clear()
            state.partial_reasoning.clear()
            state.preparing.clear()
            # A reply without a tool call is the closing reply.
            if not reply.calls:
                await self.terminal.finish_reply(request, state, handle, reply.text)
                return
            handle.phase = "tools"
            state.phase = "tools"
            tool_start = len(state.messages)
            call_ids = [call.call_id for call in reply.calls]
            await self.tools.run_failures(request, state, handle, plan)
            await self.tools.run_reads(request, state, handle, plan)
            if handle.cancel_event.is_set():
                reorder_step_tool_messages(state.messages, tool_start, call_ids)
                await self.terminal.finish_cancelled(request, state, handle)
                return
            if await self.tools.run_plugin_tools(request, state, handle, plugin_calls):
                reorder_step_tool_messages(state.messages, tool_start, call_ids)
                await self.terminal.finish_cancelled(request, state, handle)
                return
            waiting = await self.tools.run_writes(request, state, handle, plan, reply.text)
            reorder_step_tool_messages(state.messages, tool_start, call_ids)
            if waiting:
                if handle.cancel_event.is_set():
                    await self.terminal.finish_cancelled(request, state, handle)
                return
            state.step += 1
            handle.step = state.step

    def _generator(self, request: Request) -> dict:
        return {
            "profile": request.ctx.profile_name,
            "model": request.ctx.profile.model,
            "base_url": request.ctx.profile.base_url,
        }

    def _prompt(self, state: LoopState) -> dict:
        return {
            "preset_id": state.preset_id,
            "preset_hash": state.preset_hash,
        }


def _trigger_text(trigger: dict) -> str | None:
    text = trigger.get("text")
    return text.strip() if isinstance(text, str) and text.strip() else None


def _resume_request(ctx: GenerationContext, interaction_id: str) -> Request:
    """Rebuild the immutable request of an open interaction from the log."""
    events = ls.find_interaction(ctx.world_dir, interaction_id)
    user = ev.first_user_of(events)
    if user is None:
        raise ValueError(f"interaction {interaction_id} has no request event")
    channel = str(user.get("channel"))
    kind = str(user.get("kind"))
    round_no = user["round"]
    return Request(
        ctx=ctx,
        interaction_id=interaction_id,
        round_no=round_no,
        mode=user["mode"],
        channel=channel,
        kind=kind,
        text=user["text"],
        narrative_path=rounds.round_relative_path(round_no, NARRATIVE_FILE),
        user_event_id=user["event_id"],
        player_id=user["player"],
        player_action=user["player_action"],
        resume=True,
    )
