"""Create a world bundle atomically: build in tmp, then rename into worlds/."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import unicodedata

from server.runtime.dirs import DataLayout
from server.runtime.fs import write_text_atomic
from server.world import git
from server.world.errors import InvalidWorldName, WorldCorrupt, WorldNameConflict
from server.world.paths import INDEX_FILE
from server.world.world_file import (
    WorldIdentity,
    new_identity,
    read_world_identity,
    write_world_identity,
)

logger = logging.getLogger(__name__)

MAX_NAME_LENGTH = 80
MAX_SLUG_LENGTH = 40
FALLBACK_SLUG = "world"

_create_lock = threading.Lock()


def validate_world_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name:
        raise InvalidWorldName("World name must not be empty")
    if len(name) > MAX_NAME_LENGTH:
        raise InvalidWorldName(f"World name must be at most {MAX_NAME_LENGTH} characters")
    return name


def canonical_name(name: str) -> str:
    """Case-folded, compatibility-normalized form used for duplicate detection."""
    return unicodedata.normalize("NFKC", name).casefold()


def slugify(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name)
    parts: list[str] = []
    for char in normalized:
        if char.isalnum():
            parts.append(char.lower())
        elif char.isspace() or char in "-_":
            parts.append("-")
    slug = re.sub(r"-+", "-", "".join(parts)).strip("-")
    return slug[:MAX_SLUG_LENGTH] or FALLBACK_SLUG


def world_dir_name(name: str, world_id: str) -> str:
    return f"{slugify(name)}-{world_id[:8]}"


def render_index(identity: WorldIdentity) -> str:
    title = json.dumps(identity.name, ensure_ascii=False)
    return (
        "---\n"
        "type: Index\n"
        f"title: {title}\n"
        "---\n\n"
        f"# {identity.name}\n\n"
        "世界导航。M0 阶段为静态骨架，剧情轮与概念链接在后续阶段生成。\n\n"
        "## Plot\n\n剧情轮记录。\n\n"
        "## Characters\n\n玩家角色与 NPC。\n\n"
        "## Lore\n\n世界设定。\n"
    )


def existing_names(layout: DataLayout) -> set[str]:
    names: set[str] = set()
    if not layout.worlds.is_dir():
        return names
    for child in layout.worlds.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        try:
            names.add(canonical_name(read_world_identity(child).name))
        except WorldCorrupt:
            continue
    return names


def create_world(layout: DataLayout, name: str) -> WorldIdentity:
    cleaned = validate_world_name(name)
    with _create_lock:
        if canonical_name(cleaned) in existing_names(layout):
            raise WorldNameConflict(f"A world named {cleaned!r} already exists")

        identity = new_identity(cleaned)
        staging = layout.tmp / f"staging-{identity.id}"
        final = layout.worlds / world_dir_name(cleaned, identity.id)
        try:
            staging.mkdir(parents=True)
            write_world_identity(staging, identity)
            write_text_atomic(staging / INDEX_FILE, render_index(identity))
            git.init_repo(staging)
            git.commit_paths(
                staging,
                message=f'init: create world "{cleaned}"\n\n创建世界「{cleaned}」',
            )
            if final.exists():
                raise WorldNameConflict(f"World directory already exists: {final.name}")
            os.replace(staging, final)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    logger.debug("Created world %s at %s", identity.id, final.name)
    return identity
