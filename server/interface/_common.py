"""Shared validation, admission gates, and runtime helpers for interface flows."""

from __future__ import annotations

import asyncio
from pathlib import Path

from server.engine import session
from server.engine.generation import GenerationRunner
from server.engine.interaction import GenerationContext
from server.errors import Conflict, CredentialsUnavailable, InvalidRequest, NotFound
from server.llm import prompts
from server.runtime import grants as runtime_grants
from server.runtime import modes as runtime_modes
from server.runtime.credentials import CredentialsMissing, active_profile
from server.runtime.dirs import DataLayout
from server.world import commit
from server.world import log_state as ls
from server.world.errors import WorldNotFound


def validate_trigger(trigger: dict) -> dict:
    trigger_type = trigger["type"]
    text = trigger.get("text")
    if trigger_type == "continue":
        cleaned = (text or "").strip()
        return {"type": trigger_type, "text": cleaned or None}
    if text is None or not text.strip():
        raise InvalidRequest("player actions need text")
    return {"type": trigger_type, "text": text.strip()}


def inspect(layout: DataLayout, world_id: str):
    try:
        return session.inspect_world(layout, world_id)
    except WorldNotFound as exc:
        raise NotFound("World not found", reason="world") from exc


def credentials(layout: DataLayout):
    try:
        return active_profile(layout)
    except CredentialsMissing as exc:
        raise CredentialsUnavailable(
            "model credentials are not configured", details=str(exc)
        ) from exc


def context(
    layout: DataLayout,
    world_id: str,
    opened,
    profile_name: str,
    profile,
    *,
    player: prompts.ConceptEntry | None = None,
    player_id: str | None = None,
) -> GenerationContext:
    return GenerationContext(
        world_id=world_id,
        world_dir=opened.path,
        world_name=opened.identity.name,
        line=opened.line,
        profile_name=profile_name,
        profile=profile,
        player=player,
        player_id=player_id,
        grants=runtime_grants.roots_for(layout, world_id),
    )


def status_of(world_dir: Path) -> ls.RunStatus:
    return ls.status_snapshot(world_dir)


async def admit(layout: DataLayout, runner: GenerationRunner, world_id: str):
    """The gate every new interaction passes before it may start.

    Reads the world once and returns what the caller needs to route itself:
    the mode and the log state decide between starting an interaction or
    refusing. Not generating is part of the gate, so no caller can forget it.
    """
    opened = await asyncio.to_thread(inspect, layout, world_id)
    if runner.runs.is_generating(world_id):
        raise Conflict("a generation is already running", reason="generating")
    mode = await asyncio.to_thread(runtime_modes.get_mode, layout, world_id)
    status = await asyncio.to_thread(status_of, opened.path)
    return opened, mode, status


async def require_idle(opened, status: ls.RunStatus) -> None:
    """Block on an open interaction, then on a dirty worktree."""
    require_no_open(status)
    await require_clean(opened)


def require_no_open(status: ls.RunStatus) -> None:
    if status.pending_change_set is not None:
        raise Conflict("a change set is waiting for a decision", reason="pending")
    if status.open is not None:
        raise Conflict(
            "an interaction is still open; cancel it before starting another",
            reason="interrupted",
        )


async def require_clean(opened) -> None:
    """Block on a clean worktree; the Git status walk runs off the event loop."""
    if await asyncio.to_thread(commit.worktree_has_foreign_changes, opened.path):
        raise Conflict("the world working tree has uncommitted changes", reason="workspace_dirty")


def next_seq(world_dir: Path, interaction_id: str) -> int:
    """The next ``seq`` for an event of an interaction (keeps ordering sane)."""
    return ls.next_seq(ls.find_interaction(world_dir, interaction_id))
