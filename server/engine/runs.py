"""The in-memory side of a run: one handle per interaction, one task each.

A handle is what the cancel endpoint flips and what ``GET …/run`` reports; the
registry owns the generating set, the live handles and the tracked tasks. The
cancel race is shared with the model call and the plugin calls, so it lives
here next to the signal it watches.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable

logger = logging.getLogger(__name__)

# How long a cancelled task gets to end before it is left behind. A plugin that
# swallows the cancellation must not hold the interaction, and with it the
# world's lock, for good.
CANCEL_GRACE = 5.0


class RunHandle:
    """The in-memory handle the cancel endpoint and ``GET …/run`` need.

    Besides the cancel signal it carries the transient output the page polls
    for: the model text and reasoning of the reply in flight, whether a change
    set is being prepared, and the tools of the current model call.
    """

    def __init__(self, interaction_id: str, channel: str) -> None:
        self.interaction_id = interaction_id
        self.channel = channel
        self.cancel_event = asyncio.Event()
        self.phase = "thinking"
        self.step = 0
        self.cancelling = False
        self.text = ""
        self.reasoning = ""
        self.preparing = False
        self.tools: list[dict] = []

    def live_state(self) -> dict:
        """A snapshot of the in-flight output; tools are copied, not shared."""
        return {
            "interaction_id": self.interaction_id,
            "step": self.step,
            "text": self.text,
            "reasoning": self.reasoning,
            "preparing": self.preparing,
            "tools": [dict(tool) for tool in self.tools],
        }

    def start_tool(
        self,
        *,
        call_id: str,
        step: int,
        name: str,
        path: str | None,
        summary: str | None = None,
    ) -> None:
        """Add a tool of the current model call before it runs."""
        self.tools.append(
            {
                "call_id": call_id,
                "step": step,
                "name": name,
                "path": path,
                "summary": summary,
                "ok": True,
                "done": False,
            }
        )

    def complete_tool(
        self,
        *,
        call_id: str,
        step: int,
        ok: bool,
        summary: str | None,
    ) -> None:
        """Mark the running tool of the current model call finished."""
        for tool in reversed(self.tools):
            if tool["call_id"] == call_id and tool["step"] == step:
                tool.update(ok=ok, summary=summary, done=True)
                return


class RunRegistry:
    """Owns the generating set, the live handles and the tracked tasks."""

    def __init__(self) -> None:
        self._active_worlds: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._handles: dict[str, RunHandle] = {}
        # Cancels that arrived before the task registered its handle. Sticky:
        # the task picks them up on its first line instead of losing them.
        self._pending_cancel: set[str] = set()

    def track(self, task: asyncio.Task) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def spawn(self, world_id: str, coroutine) -> None:
        """Claim the world and schedule the task from under the world lock."""
        self.begin(world_id)
        try:
            self.track(asyncio.create_task(coroutine))
        except BaseException:
            self.end(world_id)
            raise

    def is_generating(self, world_id: str) -> bool:
        return world_id in self._active_worlds

    def has_active_runs(self) -> bool:
        return bool(self._active_worlds)

    def begin(self, world_id: str) -> None:
        """Claim the world; the API layer calls this under the world lock."""
        self._active_worlds.add(world_id)

    def end(self, world_id: str) -> None:
        self._active_worlds.discard(world_id)
        self._handles.pop(world_id, None)
        self._pending_cancel.discard(world_id)

    def run_state(self, world_id: str) -> dict:
        """The in-memory half of ``GET …/run``.

        A world counts as busy from the moment it is claimed, which is before
        the task body registers its handle; otherwise a poller can see "idle"
        in the window between ``spawn`` and the first line of ``_run``.
        """
        handle = self._handles.get(world_id)
        cancelling = world_id in self._pending_cancel or bool(handle and handle.cancelling)
        if handle is None:
            return {
                "busy": world_id in self._active_worlds,
                "cancelling": cancelling,
                "phase": None,
                "step": 0,
                "live": None,
            }
        return {
            "busy": True,
            "cancelling": cancelling,
            "phase": handle.phase,
            "step": handle.step,
            "live": handle.live_state(),
        }

    def request_cancel(self, world_id: str) -> bool:
        """Ask the interaction to stop at its next safe point.

        Returns False only when there is nothing to cancel. A request that
        arrives before the task registers its handle is remembered and applied
        when it does, so the endpoint never reports a cancel that is dropped.
        """
        handle = self._handles.get(world_id)
        if handle is not None:
            handle.cancelling = True
            handle.cancel_event.set()
            return True
        if world_id in self._active_worlds:
            self._pending_cancel.add(world_id)
            return True
        return False

    def register(self, world_id: str, handle: RunHandle) -> None:
        """Register the task's handle, absorbing a cancel that arrived first."""
        if self.take_pending_cancel(world_id):
            handle.cancelling = True
            handle.cancel_event.set()
        self._handles[world_id] = handle

    def take_pending_cancel(self, world_id: str) -> bool:
        """Take the sticky cancel for a world, if one arrived before its handle."""
        pending = world_id in self._pending_cancel
        self._pending_cancel.discard(world_id)
        return pending


async def race_cancel(handle: RunHandle, awaitable: Awaitable[object]) -> tuple[object, bool]:
    """Await something while watching the cancel signal.

    Returns ``(value, cancelled)``. When the signal wins, the awaited task
    is cancelled and given one grace window to stop (``settle``).
    """
    task = asyncio.ensure_future(awaitable)
    waiter = asyncio.create_task(handle.cancel_event.wait())
    abandoned = False
    try:
        done, _pending = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            return task_value(task), handle.cancel_event.is_set()
        abandoned = not await settle(task)
        if abandoned:
            task.add_done_callback(_log_abandoned)
        elif task.done() and not task.cancelled():
            task.exception()  # consume to avoid asyncio's "never retrieved" log
        return None, True
    finally:
        waiter.cancel()
        with contextlib.suppress(BaseException):
            await waiter
        if not task.done() and not abandoned:
            await settle(task)


def _log_abandoned(done: asyncio.Future) -> None:
    if done.cancelled():
        return
    err = done.exception()
    if err is not None:
        logger.warning("An abandoned cancelled task ended with %s", type(err).__name__)


def task_value(task: asyncio.Future) -> object:
    if task.cancelled():
        raise RuntimeError("the awaited task was cancelled from inside")
    return task.result()


async def settle(task: asyncio.Future) -> bool:
    """Cancel a task once and wait one grace window for it to end."""
    task.cancel()
    done, _pending = await asyncio.wait({task}, timeout=CANCEL_GRACE)
    if done:
        return True
    logger.warning("A cancelled task did not stop within %s s; leaving it behind", CANCEL_GRACE)
    return False
