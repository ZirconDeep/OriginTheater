"""World bundle layout constants and path helpers."""

from __future__ import annotations

import os
import re
from pathlib import Path

WORLD_SCHEMA_VERSION = 1
WORLD_FILE = "world.json"
INDEX_FILE = "index.md"
PLOT_DIR = "plot"
NARRATIVE_FILE = "narrative.md"
PLAYER_ACTION_FILE = "player-action.md"
DIRECTOR_LOG_FILE = "director.jsonl"
LORE_DIR = "lore"
ROUND_DIR_PREFIX = "round-"
ROUND_DIR_PATTERN = re.compile(r"^round-(\d+)$")
DEFAULT_LINE = "main"


def path_key(path: str) -> str:
    """The host filesystem's comparison key for a POSIX world-relative path."""
    key = os.path.normcase(path)
    return key.replace("\\", "/") if os.name == "nt" else key


def existing_path_case(world_dir: Path, relative: str) -> str | None:
    """The existing path's real spelling, or None when any component is absent."""
    current = world_dir
    actual: list[str] = []
    for part in relative.split("/"):
        try:
            children = list(current.iterdir())
        except OSError:
            return None
        match = next((child for child in children if child.name == part), None)
        if match is None:
            match = next(
                (child for child in children if path_key(child.name) == path_key(part)),
                None,
            )
        if match is None:
            return None
        actual.append(match.name)
        current = match
    return "/".join(actual)


def same_file_path(world_dir: Path, left: str, right: str) -> bool:
    """Whether two existing world paths name the same file on this host."""
    if left == right:
        return True
    if os.name != "nt":
        return False
    try:
        return os.path.samefile(world_dir / left, world_dir / right)
    except OSError:
        return False


def round_dir_name(round_no: int) -> str:
    return f"{ROUND_DIR_PREFIX}{round_no:02d}"


def plot_dir(world_dir: Path) -> Path:
    return world_dir / PLOT_DIR


def round_dir(world_dir: Path, round_no: int) -> Path:
    return plot_dir(world_dir) / round_dir_name(round_no)


def narrative_path(world_dir: Path, round_no: int) -> Path:
    return round_dir(world_dir, round_no) / NARRATIVE_FILE


def player_action_path(world_dir: Path, round_no: int) -> Path:
    return round_dir(world_dir, round_no) / PLAYER_ACTION_FILE


def director_log_path(world_dir: Path, round_no: int) -> Path:
    return round_dir(world_dir, round_no) / DIRECTOR_LOG_FILE
