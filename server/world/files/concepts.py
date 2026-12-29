"""OKF concept parsing and world-tree scanning."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import frontmatter
import yaml

from server.world.files.paths import (
    _same_path_key,
    contained_file,
    is_index_path,
    is_root_index,
)
from server.world.paths import PLOT_DIR, WORLD_FILE, path_key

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


def is_markdown_path(path: str) -> bool:
    """Whether ``path`` has a Markdown extension (case-insensitive)."""
    return path.lower().endswith(".md")


def is_yaml_path(path: str) -> bool:
    """Whether ``path`` has a YAML extension (case-insensitive)."""
    return path.lower().endswith((".yaml", ".yml"))


def _parse_post(content: str) -> tuple[dict, str] | None:
    """The (metadata, body) of one frontmatter parse, or None when unparsable."""
    try:
        post = frontmatter.loads(content)
    except Exception:
        return None
    return post.metadata, post.content


def _parse_yaml_document(content: str) -> tuple[object | None, bool]:
    """Parse YAML content; returns ``(data, True)`` or ``(None, False)`` on error."""
    try:
        return yaml.safe_load(content), True
    except (yaml.YAMLError, RecursionError):
        return None, False


def _required_field_reason(metadata: dict) -> str | None:
    for key in _REQUIRED_FIELDS:
        value = metadata.get(key)
        if not isinstance(value, str) or not value.strip():
            return f"frontmatter must define {key}"
    return None


def _clean_text_field(metadata: dict, key: str) -> str | None:
    value = metadata.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _concept_intent(content: str) -> bool:
    """Whether a Markdown file carries a concept frontmatter fence, even a broken one."""
    return content.lstrip().startswith("---")


def _yaml_concept_from_parsed(path: str, content: str, parsed: object | None) -> ConceptFile | None:
    if not isinstance(parsed, dict):
        return None
    concept_type = _clean_text_field(parsed, "type")
    if concept_type is None:
        return None
    title = _clean_text_field(parsed, "title") or Path(path).stem
    description = _clean_text_field(parsed, "description") or ""
    entity_id = _clean_text_field(parsed, "entity") or path
    return ConceptFile(
        path=path,
        type=concept_type,
        title=title,
        description=description,
        body=content.strip(),
        raw=content,
        entity=entity_id,
    )


def concept_from_content(path: str, content: str) -> ConceptFile | None:
    """Parse a concept file; None when it is not a valid concept.

    Identity comes from the parsed metadata alone: the path never decides the
    type. Markdown files require ``type``, ``title``, and ``description`` in
    frontmatter; YAML files (``.yaml``/``.yml``) only require a non-empty
    top-level ``type`` string. ``entity`` groups files into one logical entity
    and defaults to the file path for single-file concepts.
    """
    if is_yaml_path(path):
        parsed, valid = _parse_yaml_document(content)
        return _yaml_concept_from_parsed(path, content, parsed) if valid else None
    if not is_markdown_path(path):
        return None
    parsed = _parse_post(content)
    if parsed is None:
        return None
    metadata, body = parsed
    if _required_field_reason(metadata) is not None:
        return None
    entity_id = _clean_text_field(metadata, "entity") or path
    return ConceptFile(
        path=path,
        type=str(metadata["type"]).strip(),
        title=str(metadata["title"]).strip(),
        description=str(metadata["description"]).strip(),
        body=body.strip(),
        raw=content,
        entity=entity_id,
    )


def _read_text_file(resolved: Path) -> str | None:
    """Read a UTF-8 text file, returning ``None`` for non-text or unreadable files."""
    try:
        data = resolved.read_bytes()
        if b"\x00" in data:
            return None
        return data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _read_concept_files(world_dir: Path) -> list[tuple[str, str | None]]:
    """The (relative path, content or None) of every non-reserved world file, in order.

    The whole world is walked recursively, skipping hidden directories/files,
    the reserved ``plot/`` tree, root ``index.md``, and ``world.json``. Paths
    that leave the world through a symbolic link stay out of the list. Non-text
    or non-UTF-8 files are kept with ``content=None`` so the tree lists them
    without showing binary bytes.
    """
    found: list[tuple[str, str | None]] = []
    for current, dirnames, filenames in os.walk(world_dir, followlinks=False):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if not name.startswith(".") and path_key(name) != path_key(PLOT_DIR)
        )
        relative_name = os.path.relpath(current, world_dir)
        relative_dir = "" if relative_name == "." else Path(relative_name).as_posix()
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            relative = f"{relative_dir}/{name}" if relative_dir else name
            if is_root_index(relative) or _same_path_key(relative, WORLD_FILE):
                continue
            resolved = contained_file(world_dir, relative)
            if resolved is None:
                logger.warning("Skipping file outside the world %s", relative)
                continue
            content = _read_text_file(resolved)
            found.append((relative, content))
    return found


_ScanRow = tuple[str, str | None, ConceptFile | None, dict | None, bool]


def _scan_rows(world_dir: Path) -> list[_ScanRow]:
    rows: list[_ScanRow] = []
    for relative, content in _read_concept_files(world_dir):
        if content is None or is_index_path(relative):
            rows.append((relative, content, None, None, False))
            continue
        if is_yaml_path(relative):
            parsed, valid = _parse_yaml_document(content)
            meta = parsed if valid and isinstance(parsed, dict) else None
            concept = _yaml_concept_from_parsed(relative, content, meta) if valid else None
            rows.append((relative, content, concept, meta, not valid))
            continue
        if is_markdown_path(relative):
            rows.append((relative, content, concept_from_content(relative, content), None, False))
            continue
        rows.append((relative, content, None, None, False))
    return rows


def _index_tree_concept(path: str, content: str) -> TreeConcept:
    parsed = _parse_post(content)
    metadata = parsed[0] if parsed is not None else {}
    return TreeConcept(
        path=path,
        type="Index",
        title=_clean_text_field(metadata, "title"),
        description=_clean_text_field(metadata, "description"),
        raw=content,
        entity=None,
        invalid=False,
    )


def _concepts_from_rows(rows: list[_ScanRow]) -> tuple[ConceptFile, ...]:
    concepts: list[ConceptFile] = []
    for relative, content, concept, _meta, yaml_invalid in rows:
        if content is None or is_index_path(relative):
            continue
        if concept is None:
            if yaml_invalid:
                logger.warning("Skipping concept with invalid YAML %s", relative)
            elif is_markdown_path(relative) and _concept_intent(content):
                logger.warning("Skipping concept with invalid frontmatter %s", relative)
            continue
        concepts.append(concept)
    return tuple(concepts)


def _tree_from_rows(rows: list[_ScanRow]) -> tuple[TreeConcept, ...]:
    concepts: list[TreeConcept] = []
    for relative, content, concept, meta, yaml_invalid in rows:
        if content is None:
            concepts.append(
                TreeConcept(
                    path=relative,
                    type=None,
                    title=None,
                    description=None,
                    raw=None,
                    entity=None,
                    invalid=False,
                )
            )
            continue
        if is_index_path(relative):
            concepts.append(_index_tree_concept(relative, content))
            continue
        if concept is not None:
            title = _clean_text_field(meta, "title") if meta is not None else concept.title
            description = (
                _clean_text_field(meta, "description") if meta is not None else concept.description
            )
            concepts.append(
                TreeConcept(
                    path=concept.path,
                    type=concept.type,
                    title=title,
                    description=description,
                    raw=content,
                    entity=concept.entity,
                    invalid=False,
                )
            )
            continue
        if yaml_invalid or (is_markdown_path(relative) and _concept_intent(content)):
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
                path=relative,
                type=None,
                title=_clean_text_field(meta, "title") if meta is not None else None,
                description=_clean_text_field(meta, "description") if meta is not None else None,
                raw=content,
                entity=None,
                invalid=False,
            )
        )
    return tuple(concepts)


def scan_concepts(world_dir: Path) -> tuple[ConceptFile, ...]:
    """Read every valid concept in path order.

    Files with unreadable frontmatter or YAML are skipped with a warning; the
    world stays usable even when the user hand-edits a file into a broken state.
    """
    return _concepts_from_rows(_scan_rows(world_dir))


@dataclass(frozen=True)
class TreeConcept:
    """A non-reserved world file for the read-only world tree; non-text has ``raw=None``."""

    path: str
    type: str | None
    title: str | None
    description: str | None
    raw: str | None
    entity: str | None
    invalid: bool


def scan_tree(world_dir: Path) -> tuple[TreeConcept, ...]:
    """Every non-reserved file for the world tree, invalid metadata/YAML marked."""
    return _tree_from_rows(_scan_rows(world_dir))


def scan_snapshot(
    world_dir: Path,
) -> tuple[tuple[TreeConcept, ...], tuple[ConceptFile, ...]]:
    """The tree and valid concepts from one read/parse pass."""
    rows = _scan_rows(world_dir)
    return _tree_from_rows(rows), _concepts_from_rows(rows)
