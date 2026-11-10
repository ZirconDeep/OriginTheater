"""Apply model file operations to a world and validate the result.

Concepts are identified by parsing, not by path: any readable Markdown file
outside the reserved paths (``plot/``, ``world.json``, ``index.md``, hidden
directories) whose frontmatter carries a non-empty ``type``, ``title`` and
``description`` is a concept. ``type`` is a free-form string -- ``Character``,
``Lore`` and ``Event`` are conventions, not a closed set -- and an optional
``entity`` groups several files into one logical entity (matching values
belong together; the file path is the group id when the field is absent).
Concept frontmatter is validated but never rewritten: the model owns the
content. Invalid operations are dropped with a warning; narrative writes must
be non-empty.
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
    validate_ops,
    validate_path,
)
from server.world.files.paths import (
    contained_dir,
    contained_file,
    external_candidate,
    granted_path,
    is_exact_index_path,
    is_index_path,
    is_root_index,
    path_uses_alias,
    read_world_bytes,
    read_world_text,
    relative_path_parts,
)
from server.world.files.reads import (
    LIST_ENTRY_LIMIT,
    READ_CHAR_LIMIT,
    ReadToolResult,
    format_list_result,
    format_read_result,
    read_page,
    tail_clip,
    tool_list,
    tool_read,
)

__all__ = [
    "CHARACTER_TYPE",
    "LIST_ENTRY_LIMIT",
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
    "is_exact_index_path",
    "is_index_path",
    "is_root_index",
    "path_uses_alias",
    "read_page",
    "read_world_bytes",
    "read_world_text",
    "relative_path_parts",
    "scan_concepts",
    "scan_snapshot",
    "scan_tree",
    "tail_clip",
    "to_file_ops",
    "tool_list",
    "tool_read",
    "validate_concept",
    "validate_delete_path",
    "validate_ops",
    "validate_path",
]
