"""The world data one interaction reads, assembled in one place.

The live request assembly (:mod:`server.engine.assembly`) and the prompt
preview (:mod:`server.api.prompts`) both build their ``DataSource`` through
:func:`data_source`, so the preview renders exactly what a real interaction
would send — modulo the trigger text, which belongs to the interaction. The
helpers it composes are public: the interface layer calls them under the
world lock to freeze an interaction's context, and the preview calls the same
ones against the current workspace.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from server.llm import prompt_tree, prompts
from server.runtime import players as runtime_players
from server.runtime.dirs import DataLayout
from server.world import files, rounds
from server.world import log_state as ls
from server.world import views as vw
from server.world.paths import NARRATIVE_FILE

logger = logging.getLogger(__name__)


def entity_members(
    world_dir: Path,
    entity_id: str,
    *,
    concepts: Sequence[files.ConceptFile] | None = None,
) -> list[files.ConceptFile]:
    """The parsed concept files of one entity, in path order."""
    scanned = files.scan_concepts(world_dir) if concepts is None else concepts
    return sorted(
        (concept for concept in scanned if concept.entity == entity_id),
        key=lambda member: member.path,
    )


def player_character_entry(
    layout: DataLayout,
    world_dir: Path,
    world_id: str,
    *,
    concepts: Sequence[files.ConceptFile] | None = None,
    entity_id: str | None = None,
) -> prompts.ConceptEntry | None:
    """The designated player entity, or None when unset, missing or not a character."""
    if entity_id is None:
        entity_id = runtime_players.get_player(layout, world_id)
    if entity_id is None:
        return None
    members = entity_members(world_dir, entity_id, concepts=concepts)
    character = next((member for member in members if member.type == files.CHARACTER_TYPE), None)
    if character is None:
        logger.warning(
            "Player entity %s for world %s is missing or not a character; treating it as unset",
            entity_id,
            world_id,
        )
        return None
    return prompts.ConceptEntry(
        path=entity_id,
        type=character.type,
        title=character.title,
        description=character.description,
        body="\n\n".join(member.body for member in members),
        entity=entity_id,
    )


def director_thread_rounds(world_dir: Path, status: ls.RunStatus) -> list[int]:
    """Rounds the director thread shows: the last effective round plus the open one."""
    numbers: set[int] = set()
    effective = rounds.narrative_rounds(world_dir)
    if effective:
        numbers.add(effective[-1])
    if status.open is not None:
        numbers.add(status.open.round_no)
    else:
        numbers.add(rounds.target_round_number(world_dir))
    return sorted(numbers)


def legacy_chat_exchanges(world_dir: Path) -> tuple[tuple[str, str], ...]:
    """What a fresh chat interaction would read, as (question, answer) pairs."""
    status = ls.status_snapshot(world_dir)
    return tuple(vw.director_text_exchanges(world_dir, director_thread_rounds(world_dir, status)))


def narrative_target(world_dir: Path) -> tuple[int, str]:
    """The next fresh round's number and its narrative path."""
    round_no = rounds.target_round_number(world_dir)
    return round_no, rounds.round_relative_path(round_no, NARRATIVE_FILE)


def plot_rounds(world_dir: Path) -> tuple[prompts.PlotRound, ...]:
    """Every completed round's player action and narrative body, oldest first.

    Read through the contained helper so a single non-UTF-8 narrative file is
    skipped instead of failing the whole generation.
    """
    result: list[prompts.PlotRound] = []
    for round_no in rounds.narrative_rounds(world_dir):
        relative = rounds.round_relative_path(round_no, NARRATIVE_FILE)
        text = files.read_world_text(world_dir, relative)
        if text is None:
            logger.warning("Narrative is unreadable: %s", relative)
            continue
        result.append(
            prompts.PlotRound(
                round_no=round_no,
                body=rounds.narrative_body(text),
                player_action=rounds.read_player_action(world_dir, round_no),
            )
        )
    return tuple(result)


def concept_entries(world_dir: Path) -> tuple[prompts.ConceptEntry, ...]:
    """Every parsed concept of the world, in scan order."""
    return tuple(
        prompts.ConceptEntry(
            path=concept.path,
            type=concept.type,
            title=concept.title,
            description=concept.description,
            body=concept.body,
            entity=concept.entity,
        )
        for concept in files.scan_concepts(world_dir)
    )


@dataclass(frozen=True)
class InteractionSource:
    """The world facts frozen when one interaction starts."""

    world_name: str
    round_no: int
    narrative_path: str
    player: prompts.ConceptEntry | None
    player_id: str | None
    conversation: tuple[tuple[str, str], ...]


def interaction_source(
    layout: DataLayout,
    world_id: str,
    world_dir: Path,
    *,
    world_name: str,
    include_player: bool = False,
    include_chat_recent: bool = False,
) -> InteractionSource:
    """Freeze the round, player and optional chat projection in one place."""
    round_no, narrative_path = narrative_target(world_dir)
    player_id = runtime_players.get_player(layout, world_id)
    player = (
        player_character_entry(layout, world_dir, world_id, entity_id=player_id)
        if include_player and player_id is not None
        else None
    )
    conversation = legacy_chat_exchanges(world_dir) if include_chat_recent else ()
    return InteractionSource(
        world_name=world_name,
        round_no=round_no,
        narrative_path=narrative_path,
        player=player,
        player_id=player_id,
        conversation=conversation,
    )


def data_source(
    *,
    world_name: str,
    world_dir: Path | None,
    round_no: int,
    narrative_path: str,
    player: prompts.ConceptEntry | None = None,
    player_id: str | None = None,
    conversation: Sequence[tuple[str, str]] | None = None,
    include_concepts: bool = True,
    include_chat_recent: bool = False,
    include_plot_recent: bool = True,
) -> prompt_tree.DataSource:
    """The world half of one request, composed once for the loop and the preview.

    Without a world (the preview's world-less mode) every world-dependent piece
    resolves empty; with one, this reads the same state the live path froze.
    """
    read_file = None
    if world_dir is not None:

        def read_file(relative: str) -> str | None:
            return files.read_world_text(world_dir, relative)

    if conversation is None:
        conversation = (
            legacy_chat_exchanges(world_dir)
            if world_dir is not None and include_chat_recent
            else ()
        )
    return prompt_tree.DataSource(
        world_name=world_name,
        round_no=round_no,
        narrative_path=narrative_path,
        plot_rounds=plot_rounds(world_dir) if world_dir and include_plot_recent else (),
        player=player,
        player_id=player_id,
        concepts=concept_entries(world_dir) if world_dir and include_concepts else (),
        conversation=tuple(conversation),
        read_file=read_file,
    )
