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
) -> prompts.ConceptEntry | None:
    """The designated player entity, or None when unset, missing or not a character."""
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
    contents = [member.raw for member in members]
    if len(members) == 1:
        combined_markdown = contents[0]
    else:
        combined_markdown = "\n\n".join(
            f"### {member.path}（{member.type}）— {member.title}\n{content.strip()}"
            for member, content in zip(members, contents, strict=True)
        )
    return prompts.ConceptEntry(
        path=entity_id,
        type=character.type,
        title=character.title,
        description=character.description,
        body="\n\n".join(member.body for member in members),
        combined_markdown=combined_markdown,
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


def latest_narrative(world_dir: Path) -> str:
    """The previous round's narrative, or empty when it is unreadable.

    Read through the contained helper so a non-UTF-8 file degrades to "no prior
    narrative" instead of failing the whole generation.
    """
    numbers = rounds.narrative_rounds(world_dir)
    if not numbers:
        return ""
    relative = rounds.round_relative_path(numbers[-1], NARRATIVE_FILE)
    text = files.read_world_text(world_dir, relative)
    if text is None:
        logger.warning("Previous narrative is unreadable: %s", relative)
        return ""
    return rounds.narrative_body(text)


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
    conversation: tuple[tuple[str, str], ...]


def interaction_source(
    layout: DataLayout,
    world_id: str,
    world_dir: Path,
    *,
    world_name: str,
    entry: str,
) -> InteractionSource:
    """Freeze the round, player and optional chat projection in one place."""
    round_no, narrative_path = narrative_target(world_dir)
    return InteractionSource(
        world_name=world_name,
        round_no=round_no,
        narrative_path=narrative_path,
        player=player_character_entry(layout, world_dir, world_id),
        conversation=legacy_chat_exchanges(world_dir) if entry == "chat" else (),
    )


def data_source(
    *,
    world_name: str,
    world_dir: Path | None,
    round_no: int,
    narrative_path: str,
    player: prompts.ConceptEntry | None = None,
    conversation: Sequence[tuple[str, str]] = (),
) -> prompt_tree.DataSource:
    """The world half of one request, composed once for the loop and the preview.

    Without a world (the preview's world-less mode) every world-dependent piece
    resolves empty; with one, this reads the same state the live path froze.
    """
    read_file = None
    if world_dir is not None:

        def read_file(relative: str) -> str | None:
            return files.read_world_text(world_dir, relative)

    return prompt_tree.DataSource(
        world_name=world_name,
        round_no=round_no,
        narrative_path=narrative_path,
        narrative=latest_narrative(world_dir) if world_dir else "",
        player=player,
        concepts=concept_entries(world_dir) if world_dir else (),
        conversation=tuple(conversation),
        read_file=read_file,
    )
