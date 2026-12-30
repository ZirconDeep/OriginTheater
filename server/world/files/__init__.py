"""Apply model file operations to a world and validate the result.

Non-reserved paths accept any UTF-8 text format. Markdown files (outside
``plot/``, ``world.json``, ``index.md``, and hidden directories) keep required
frontmatter validation (non-empty ``type``, ``title``, and ``description``).
YAML (``.yaml``/``.yml``) and JSON (``.json``) files validate syntax on write
and edit without requiring a fixed schema; YAML files whose top-level mapping
carries a non-empty string ``type`` are also recognized as concepts (and may
share ``entity`` with Markdown concepts). ``type`` is a free-form string --
``Character``, ``Lore``, and ``Event`` are conventions, not a closed set -- and
an optional ``entity`` groups several files into one logical entity (the file
path is the group id when the field is absent). Metadata is validated but never
rewritten: the model owns the content. Invalid operations are dropped with a
warning; narrative writes must be non-empty.
"""

from __future__ import annotations

from server.world.events import FileOp
from server.world.files.concepts import (
    CHARACTER_TYPE,
    ConceptFile,
    TreeConcept,
    concept_from_content,
    scan_concepts,
    scan_snapshot,
    scan_tree,
)
from server.world.files.ops import (
    Effects,
    FileDelete,
    FileEdit,
    FileOperation,
    FileWrite,
    apply_one,
    to_file_ops,
    validate_concept,
    validate_delete_path,
    validate_file_content,
    validate_ops,
    validate_path,
)
from server.world.files.paths import (
    contained_dir,
    contained_file,
    external_candidate,
    granted_path,
    has_hidden_segment,
    is_alias,
    is_exact_index_path,
    is_index_path,
    is_root_index,
    path_uses_alias,
    prune_empty_parents,
    read_world_bytes,
    read_world_text,
    relative_path_parts,
    resolved_inside_without_hidden,
)
from server.world.files.reads import (
    READ_CHAR_LIMIT,
    ReadToolResult,
    format_list_result,
    format_read_result,
    head_clip,
    read_page,
    tail_clip,
    tool_list,
    tool_read,
)

__all__ = [
    "CHARACTER_TYPE",
    "READ_CHAR_LIMIT",
    "ConceptFile",
    "Effects",
    "FileDelete",
    "FileEdit",
    "FileOp",
    "FileOperation",
    "FileWrite",
    "ReadToolResult",
    "TreeConcept",
    "apply_one",
    "concept_from_content",
    "contained_dir",
    "contained_file",
    "external_candidate",
    "format_list_result",
    "format_read_result",
    "granted_path",
    "has_hidden_segment",
    "head_clip",
    "is_alias",
    "is_exact_index_path",
    "is_index_path",
    "is_root_index",
    "path_uses_alias",
    "prune_empty_parents",
    "read_page",
    "read_world_bytes",
    "read_world_text",
    "relative_path_parts",
    "resolved_inside_without_hidden",
    "scan_concepts",
    "scan_snapshot",
    "scan_tree",
    "tail_clip",
    "to_file_ops",
    "tool_list",
    "tool_read",
    "validate_concept",
    "validate_delete_path",
    "validate_file_content",
    "validate_ops",
    "validate_path",
]
