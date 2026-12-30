"""Write plot rounds: one directory per round with narrative and director log."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from pathlib import Path

from server.runtime.fs import write_bytes_atomic
from server.world.paths import (
    NARRATIVE_FILE,
    PLAYER_ACTION_FILE,
    PLOT_DIR,
    ROUND_DIR_PATTERN,
    director_log_path,
    narrative_path,
    player_action_path,
    plot_dir,
    round_dir,
    round_dir_name,
)

logger = logging.getLogger(__name__)


def round_numbers(world_dir: Path) -> list[int]:
    plot = plot_dir(world_dir)
    if not plot.is_dir():
        return []
    numbers = [
        int(match.group(1))
        for child in plot.iterdir()
        if child.is_dir() and (match := ROUND_DIR_PATTERN.match(child.name))
    ]
    return sorted(numbers)


def narrative_rounds(world_dir: Path) -> list[int]:
    """Rounds that carry a narrative file, in ascending order.

    A round directory without ``narrative.md`` holds only interaction records
    (rejected, failed, or still waiting for a decision), so it is not yet a
    story round.
    """
    return [
        round_no
        for round_no in round_numbers(world_dir)
        if narrative_path(world_dir, round_no).is_file()
    ]


def target_round_number(world_dir: Path) -> int:
    """The round a new advance targets: the next number after the last story round."""
    rounds = narrative_rounds(world_dir)
    return rounds[-1] + 1 if rounds else 1


def append_records(world_dir: Path, round_no: int, records: Sequence[dict]) -> None:
    """Append director records to a round log, creating the round directory.

    The existing prefix is preserved byte for byte: ``director.jsonl`` is the
    append-only record of what the director did in that round.
    """
    directory = round_dir(world_dir, round_no)
    directory.mkdir(parents=True, exist_ok=True)
    path = director_log_path(world_dir, round_no)
    existing = path.read_bytes() if path.is_file() else b""
    if existing and not existing.endswith(b"\n"):
        existing += b"\n"
    appended = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode(
        "utf-8"
    )
    write_bytes_atomic(path, existing + appended)
    logger.debug("Appended %d record(s) to %s", len(records), path.name)


def round_relative_dir(round_no: int) -> str:
    return f"{PLOT_DIR}/{round_dir_name(round_no)}"


def round_relative_path(round_no: int, filename: str) -> str:
    return f"{round_relative_dir(round_no)}/{filename}"


def narrative_relative_path(round_no: int) -> str:
    return round_relative_path(round_no, NARRATIVE_FILE)


def player_action_relative_path(round_no: int) -> str:
    return round_relative_path(round_no, PLAYER_ACTION_FILE)


def narrative_body(text: str) -> str:
    """The prose of a narrative file without its frontmatter block."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        return normalized
    end = normalized.find("\n---\n", 4)
    if end == -1:
        return normalized
    return normalized[end + 5 :].lstrip("\n")


def read_player_action(world_dir: Path, round_no: int) -> str:
    """The current draft text of a round's player action ('' when absent)."""
    from server.world import files

    return files.read_world_text(world_dir, player_action_relative_path(round_no)) or ""


def write_player_action(world_dir: Path, round_no: int, text: str) -> str:
    """Write or remove the uncommitted player-action draft; returns its text."""
    cleaned = text.strip()
    from server.world import files

    relative = player_action_relative_path(round_no)
    if files.path_uses_alias(world_dir, relative) or not files.resolved_inside_without_hidden(
        world_dir, relative
    ):
        raise ValueError("player-action path uses an alias or leaves the world")
    target = player_action_path(world_dir, round_no)
    if target.exists() and not target.is_file():
        raise ValueError("player-action target is not a regular file")
    if not cleaned:
        if target.exists():
            target.unlink()
        return ""
    target.parent.mkdir(parents=True, exist_ok=True)
    write_bytes_atomic(target, cleaned.encode("utf-8"))
    return cleaned
