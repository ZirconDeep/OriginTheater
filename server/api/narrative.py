"""Story endpoint: the effective rounds plus mode and pending summary."""

from __future__ import annotations

import asyncio
import logging
from functools import cache
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request

from server.api.runs import locks_of, runner_of
from server.api.schemas import (
    PlayerActionRequest,
    PlayerActionResponse,
    PluginMedia,
    RoundInputItem,
    RoundNarrativeItem,
    RoundPayload,
    StoryResponse,
    error_responses,
)
from server.api.worlds import layout_of, world_payload
from server.interface import flow
from server.runtime import media as media_library
from server.runtime.dirs import DataLayout
from server.world import files, git, rounds
from server.world import views as vw
from server.world.errors import WorldCorrupt
from server.world.paths import NARRATIVE_FILE

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/worlds/{world_id}/player-action",
    response_model=PlayerActionResponse,
    responses=error_responses(404, 409, 422),
)
async def get_player_action_endpoint(request: Request, world_id: str) -> PlayerActionResponse:
    """The current target round's uncommitted player-action draft."""
    result = await flow.get_player_action(layout_of(request), locks_of(request), world_id)
    return PlayerActionResponse(**result)


@router.put(
    "/worlds/{world_id}/player-action",
    response_model=PlayerActionResponse,
    responses=error_responses(404, 409, 422),
)
async def save_player_action_endpoint(
    request: Request, world_id: str, payload: PlayerActionRequest
) -> PlayerActionResponse:
    """Save or clear the draft; never starts generation or commits."""
    result = await flow.save_player_action(
        layout_of(request),
        runner_of(request),
        locks_of(request),
        world_id,
        text=payload.text,
    )
    return PlayerActionResponse(**result)


@cache
def _first_parent(world_dir: str, node: str) -> str | None:
    """The first parent of a node. Git history is immutable, so remember it."""
    return git.parent_sha_at(Path(world_dir), node)


def media_url(world_id: str, interaction_id: str, filename: str) -> str:
    """Where the browser reads one media file (the name escaped, as URLs need)."""
    return f"/api/media/{world_id}/{interaction_id}/{quote(filename)}"


def _media_of(
    layout: DataLayout | None, world_id: str, interaction_id: str | None, with_media: set[str]
) -> list[PluginMedia]:
    """The media of one interaction, as the story shows it."""
    if layout is None or not interaction_id or interaction_id not in with_media:
        return []
    return [
        PluginMedia(
            url=media_url(world_id, interaction_id, item.filename),
            type=item.content_type or "",
            plugin=item.plugin,
        )
        for item in media_library.list_media(layout, world_id, interaction_id)
    ]


def _plugin_data_of(
    layout: DataLayout | None, world_id: str, interaction_id: str | None, with_media: set[str]
) -> dict[str, dict]:
    """Each plugin's opaque metadata JSON for one interaction."""
    if layout is None or not interaction_id or interaction_id not in with_media:
        return {}
    return media_library.list_meta(layout, world_id, interaction_id)


def read_rounds(
    world_dir: Path,
    nodes: dict[str, str],
    *,
    layout: DataLayout | None = None,
    world_id: str = "",
) -> list[RoundPayload]:
    """Only rounds carrying a narrative are story rounds.

    Narratives are read through the symlink-safe world file helper so a
    crafted narrative path cannot disclose a file outside the world. An
    unreadable or invalid-UTF-8 narrative fails loudly instead of returning an
    empty body.

    Each narrative item names the interaction that wrote it and carries the
    media plugins made for that interaction. The world's media directory is
    listed once; only interactions that have a directory are looked into.
    """
    with_media = (
        media_library.interactions_with_media(layout, world_id)
        if layout is not None and world_id
        else set()
    )
    payloads: list[RoundPayload] = []
    world_key = str(world_dir.resolve())
    for round_no in rounds.narrative_rounds(world_dir):
        relative = rounds.round_relative_path(round_no, NARRATIVE_FILE)
        raw = files.read_world_bytes(world_dir, relative)
        if raw is None:
            raise WorldCorrupt(
                f"Round {round_no} narrative is missing or unreadable: {relative}",
                details={"round": round_no, "path": relative},
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorldCorrupt(
                f"Round {round_no} narrative is not valid UTF-8: {relative}",
                details={"round": round_no, "path": relative},
            ) from exc
        body = rounds.narrative_body(text)
        flow = []
        for entry in vw.round_story_flow(world_dir, round_no, nodes=nodes):
            node = entry.get("node")
            parent = _first_parent(world_key, node) if isinstance(node, str) and node else None
            if entry["part"] == "input":
                flow.append(
                    RoundInputItem(
                        event_id=str(entry["event_id"]),
                        interaction_id=str(entry["interaction_id"]),
                        channel=str(entry["channel"]),
                        kind=str(entry["kind"]),
                        text=entry["text"],
                        status=entry.get("status"),
                        node=node,
                        parent=parent,
                    )
                )
            else:
                interaction = entry.get("interaction_id")
                flow.append(
                    RoundNarrativeItem(
                        node=node,
                        parent=parent,
                        interaction_id=interaction,
                        media=_media_of(layout, world_id, interaction, with_media),
                        plugin_data=_plugin_data_of(layout, world_id, interaction, with_media),
                    )
                )
        # Hand-written narrative.md rounds have no APPROVED event in the log;
        # keep a bare narrative item so StoryRound still renders round.narrative.
        if not any(item.part == "narrative" for item in flow):
            flow.append(RoundNarrativeItem())
        payloads.append(
            RoundPayload(
                number=round_no,
                flow=flow,
                narrative=body,
            )
        )
    return payloads


@router.get(
    "/worlds/{world_id}/story",
    response_model=StoryResponse,
    responses=error_responses(404, 409, 422),
)
async def story_endpoint(request: Request, world_id: str) -> StoryResponse:
    data = await flow.story(layout_of(request), locks_of(request), world_id)
    opened = data["opened"]
    round_payloads = await asyncio.to_thread(
        read_rounds,
        opened.path,
        data["nodes"],
        layout=layout_of(request),
        world_id=world_id,
    )
    return StoryResponse(
        world=world_payload(
            opened.identity,
            opened.dir_name,
            opened.path,
            line=opened.line,
            tip=opened.tip,
            rounds_count=len(round_payloads),
        ),
        mode=data["mode"],
        rounds=round_payloads,
    )
