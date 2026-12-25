"""Terminal: how an interaction ends, and what it commits with it.

A terminal event commits the interaction together with every applied change
set; a failed commit logs the exception and leaves the interaction open for
cancellation or startup settlement. The commit carries the interaction's
``Interaction-Id`` trailer so history views can link it back.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping

from server.engine.interaction import LoopState, Request
from server.engine.locks import WorldLocks
from server.engine.runs import RunHandle
from server.world import commit, effects
from server.world import events as ev

logger = logging.getLogger(__name__)


def acceptance(
    *, channel: str, narrative_path: str, applied: Mapping[str, ev.FileOp]
) -> tuple[str | None, str | None]:
    """The interaction's acceptance rule and the cause when it is violated.

    One function for both call sites: the check before a terminal reply and
    the rule handed to the commit. Returns ``(require, cause)``; ``cause``
    is None when the interaction is acceptable.
    """
    # A story-triggered interaction advances the round and must end with the
    # round's narrative; any interaction whose change set wrote the narrative
    # is held to the same rule. This is an engine acceptance rule, not an
    # entry-specific prompt: both channels share one prompt assembly.
    advancing = channel == ev.CHANNEL_STORY or writes_narrative(applied.values(), narrative_path)
    if not advancing:
        return None, None
    narrative = applied.get(narrative_path)
    if narrative is None or narrative.op == "delete" or not narrative.content.strip():
        return "narrative", "narrative_missing"
    return "narrative", None


def writes_narrative(applied: Iterable[ev.FileOp], narrative_path: str) -> bool:
    """Whether this change set writes the round narrative."""
    return any(file.path == narrative_path for file in applied)


class Terminal:
    """Commits the end of an interaction, or records why it failed."""

    def __init__(self, locks: WorldLocks) -> None:
        self._locks = locks

    async def finish_reply(
        self, request: Request, state: LoopState, handle: RunHandle, reply_text: str
    ) -> None:
        """End the interaction with the closing reply ``reply_text``."""
        require, failure = acceptance(
            channel=request.channel,
            narrative_path=request.narrative_path,
            applied=state.applied,
        )
        if failure is not None:
            await self.finish_failure(
                request, state, handle, cause=failure, message=failure, phase="protocol"
            )
            return
        terminal = ev.assistant_event(
            interaction_id=request.interaction_id,
            in_reply_to=request.user_event_id,
            round_no=request.round_no,
            mode=request.mode,
            text=reply_text.strip(),
            raw=reply_text,
        )
        state.terminal = "finished"
        await self._commit_terminal(
            request,
            state,
            handle,
            terminal,
            require=require,
        )

    async def finish_cancelled(self, request: Request, state: LoopState, handle: RunHandle) -> None:
        """Record a cancellation, keeping whatever is still trustworthy.

        Already applied content is committed with the failed node. If a hand
        edit made the applied paths no longer match, the content is *not*
        claimed by the node: the cancellation is recorded without it and the
        paths stay dirty for the author to resolve.
        """
        stale = await asyncio.to_thread(
            effects.stale_applied, request.ctx.world_dir, state.applied_list
        )
        await self.finish_failure(
            request,
            state,
            handle,
            cause="cancelled",
            message="the interaction was cancelled",
            phase="cancelled",
            claim=not stale,
        )

    async def finish_cancelled_or_failed(
        self,
        request: Request,
        state: LoopState,
        handle: RunHandle,
        *,
        cause: str,
        message: str,
        phase: str,
    ) -> None:
        """A failure detected before the loop starts.

        A cancellation that arrives here is still a cancellation; anything
        else is reported with its own cause. Neither claims applied content,
        because the check that failed was exactly that the content is stale.
        """
        if handle.cancel_event.is_set():
            await self.finish_cancelled(request, state, handle)
            return
        await self.finish_failure(
            request,
            state,
            handle,
            cause=cause,
            message=message,
            phase=phase,
            claim=False,
        )

    async def finish_failure(
        self,
        request: Request,
        state: LoopState,
        handle: RunHandle,
        *,
        cause: str,
        message: str,
        phase: str,
        claim: bool = True,
    ) -> None:
        logger.warning(
            "Interaction %s of round %02d failed: %s - %s",
            request.interaction_id[:8],
            request.round_no,
            cause,
            message,
        )
        terminal = ev.failed_event(
            interaction_id=request.interaction_id,
            in_reply_to=request.user_event_id,
            round_no=request.round_no,
            mode=request.mode,
            phase=phase,
            error={"cause": cause, "message": message},
            text="".join(state.partial_text).strip() or None,
            reasoning="".join(state.partial_reasoning).strip() or None,
        )
        state.terminal = "cancelled" if phase == "cancelled" else "failed"
        await self._commit_terminal(
            request,
            state,
            handle,
            terminal,
            require=None,
            claim=claim,
        )

    async def _commit_terminal(
        self,
        request: Request,
        state: LoopState,
        handle: RunHandle,
        terminal: dict,
        *,
        require: str | None,
        claim: bool = True,
    ) -> None:
        # The terminal event bypasses ``Staging.stage_events`` (it is committed, not staged),
        # so give it its own place in the interaction's ``seq`` order.
        terminal = dict(terminal)
        terminal["seq"] = state.take_seq()
        operation = commit.Operation(
            round_no=request.round_no,
            line=request.ctx.line,
            records=(terminal,),
            applied=state.applied_list,
            require=require,
            claim=claim,
        )
        handle.phase = "finalizing"
        state.phase = "finalizing"
        try:
            async with self._locks.get(request.ctx.world_id):
                await asyncio.to_thread(commit.commit_interaction, request.ctx.world_dir, operation)
        except Exception:  # noqa: BLE001 - leave the interaction open for cancel or startup settle
            logger.exception("Committing the interaction failed for world %s", request.ctx.world_id)
        finally:
            handle.phase = "done"
            state.phase = "done"
