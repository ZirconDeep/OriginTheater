"""OKF concept parsing and world-tree scanning."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import frontmatter

from server.world.files.paths import contained_file, is_index_path, is_root_index
from server.world.paths import PLOT_DIR, path_key

logger = logging.getLogger(__name__)


CHARACTER_TYPE = "Character"


_REQUIRED_FIELDS = ("type", "title", "description")


@dataclass(frozen=True)
class ConceptFile:
    """A concept as read back from the world for generation context."""

    path: str
    type: str
    title: str
    description: str
    body: str
    raw: str
    entity: str


def _parse_post(content: str) -> tuple[dict, str] | None:
    """The (metadata, body) of one frontmatter parse, or None when unparsable."""
    try:
        post = frontmatter.loads(content)
    except Exception:
        return None
    return post.metadata, post.content


def _required_field_reason(metadata: dict) -> str | None:
    for key in _REQUIRED_FIELDS:
        value = metadata.get(key)
        if not isinstance(value, str) or not value.strip():
            return f"frontmatter must define {key}"
    return None


def _concept_intent(content: str) -> bool:
    """Whether a file carries a concept frontmatter fence, even a broken one."""
    return content.lstrip().startswith("---")


def concept_from_content(path: str, content: str) -> ConceptFile | None:
    """Parse a concept file; None when it is not a valid concept.

    Identity comes from the parsed frontmatter alone: the path never decides
    the type. ``entity`` groups files into one logical entity and defaults to
    the file path for single-file concepts.
    """
    parsed = _parse_post(content)
    if parsed is None:
        return None
    metadata, body = parsed
    if _required_field_reason(metadata) is not None:
        return None
    entity = metadata.get("entity")
    entity_id = entity.strip() if isinstance(entity, str) and entity.strip() else path
    return ConceptFile(
        path=path,
        type=str(metadata["type"]).strip(),
        title=str(metadata["title"]).strip(),
        description=str(metadata["description"]).strip(),
        body=body.strip(),
        raw=content,
        entity=entity_id,
    )


def _read_concept_files(world_dir: Path) -> list[tuple[str, str]]:
    """The (relative path, content) of every readable candidate file, in order.

    The whole world is walked recursively, skipping hidden directories and the
    reserved ``plot/`` tree. Paths that leave the world through a symbolic
    link and unreadable files stay out of the list; frontmatter is left to the
    caller.
    """
    found: list[tuple[str, str]] = []
    for current, dirnames, filenames in os.walk(world_dir, followlinks=False):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if not name.startswith(".") and path_key(name) != path_key(PLOT_DIR)
        )
        relative_name = os.path.relpath(current, world_dir)
        relative_dir = "" if relative_name == "." else Path(relative_name).as_posix()
        for name in sorted(filenames):
            if name.startswith(".") or not path_key(name).endswith(".md"):
                continue
            relative = f"{relative_dir}/{name}" if relative_dir else name
            if is_root_index(relative):
                continue
            resolved = contained_file(world_dir, relative)
            if resolved is None:
                logger.warning("Skipping file outside the world %s", relative)
                continue
            try:
                content = resolved.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                logger.warning("Skipping unreadable file %s: %s", relative, exc)
                continue
            found.append((relative, content))
    return found


def _scan_rows(world_dir: Path) -> list[tuple[str, str, ConceptFile | None]]:
    return [
        (
            relative,
            content,
            None if is_index_path(relative) else concept_from_content(relative, content),
        )
        for relative, content in _read_concept_files(world_dir)
    ]


def _index_tree_concept(path: str, content: str) -> TreeConcept:
    parsed = _parse_post(content)
    metadata = parsed[0] if parsed is not None else {}
    raw_title = metadata.get("title")
    raw_desc = metadata.get("description")
    title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else None
    description = raw_desc.strip() if isinstance(raw_desc, str) and raw_desc.strip() else None
    return TreeConcept(
        path=path,
        type="Index",
        title=title,
        description=description,
        raw=content,
        entity=None,
        invalid=False,
    )


def _concepts_from_rows(
    rows: list[tuple[str, str, ConceptFile | None]],
) -> tuple[ConceptFile, ...]:
    concepts: list[ConceptFile] = []
    for relative, content, concept in rows:
        if is_index_path(relative):
            continue
        if concept is None:
            if _concept_intent(content):
                logger.warning("Skipping concept with invalid frontmatter %s", relative)
            continue
        concepts.append(concept)
    return tuple(concepts)


def _tree_from_rows(
    rows: list[tuple[str, str, ConceptFile | None]],
) -> tuple[TreeConcept, ...]:
    concepts: list[TreeConcept] = []
    for relative, content, concept in rows:
        if is_index_path(relative):
            concepts.append(_index_tree_concept(relative, content))
            continue
        if concept is None:
            if not _concept_intent(content):
                continue
            concepts.append(
                TreeConcept(
                    path=relative,
                    type=None,
                    title=None,
                    description=None,
                    raw=content,
                    entity=None,
                    invalid=True,
                )
            )
            continue
        concepts.append(
            TreeConcept(
                path=concept.path,
                type=concept.type,
                title=concept.title,
                description=concept.description,
                raw=content,
                entity=concept.entity,
                invalid=False,
            )
        )
    return tuple(concepts)


def scan_concepts(world_dir: Path) -> tuple[ConceptFile, ...]:
    """Read every valid concept in path order.

    Files with unreadable frontmatter are skipped with a warning; the world
    stays usable even when the user hand-edits a concept into a broken state.
    """
    return _concepts_from_rows(_scan_rows(world_dir))


@dataclass(frozen=True)
class TreeConcept:
    """A concept as listed for the read-only world tree; invalid ones included."""

    path: str
    type: str | None
    title: str | None
    description: str | None
    raw: str
    entity: str | None
    invalid: bool


def scan_tree(world_dir: Path) -> tuple[TreeConcept, ...]:
    """Every candidate file for the world tree, invalid frontmatter marked."""
    return _tree_from_rows(_scan_rows(world_dir))


def scan_snapshot(
    world_dir: Path,
) -> tuple[tuple[TreeConcept, ...], tuple[ConceptFile, ...]]:
    """The tree and valid concepts from one read/parse pass."""
    rows = _scan_rows(world_dir)
    return _tree_from_rows(rows), _concepts_from_rows(rows)
