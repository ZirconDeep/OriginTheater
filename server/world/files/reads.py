"""Read/list tool helpers, line paging, and tail clipping."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import frontmatter

from server.world.files.concepts import _parse_yaml_document, is_markdown_path, is_yaml_path
from server.world.files.paths import (
    _external_reason,
    _is_alias,
    _same_path_key,
    contained_dir,
    contained_file,
    external_candidate,
    granted_path,
    is_director_log_path,
    read_world_text,
)
from server.world.paths import DIRECTOR_LOG_FILE, PLOT_DIR

READ_CHAR_LIMIT = 8000

_LIST_SEP_RE = re.compile(r"[,，、]")


def tail_clip(text: str) -> str:
    """A plugin's text for the model: over the limit, its end with a note in front.

    Reports end with their point. The whole text stays in the log; this is
    only what goes to the model and the browser.
    """
    if len(text) <= READ_CHAR_LIMIT:
        return text
    dropped = len(text) - READ_CHAR_LIMIT
    for _ in range(3):
        prefix = f"（开头省略了 {dropped} 字符，无法再读取；以下是结尾）\n"
        keep = max(READ_CHAR_LIMIT - len(prefix), 0)
        new_dropped = len(text) - keep
        if new_dropped == dropped:
            return prefix + (text[-keep:] if keep else "")
        dropped = new_dropped
    prefix = f"（开头省略了 {dropped} 字符，无法再读取；以下是结尾）\n"
    keep = max(READ_CHAR_LIMIT - len(prefix), 0)
    return prefix + (text[-keep:] if keep else "")


def head_clip(text: str, limit: int = READ_CHAR_LIMIT) -> str:
    """A unified diff for the model or the browser: over the limit, its head.

    The cut lands on a line boundary so the file and hunk headers stay intact;
    the whole diff stays in the log.
    """
    if len(text) <= limit:
        return text
    cut = text.rfind("\n", 0, limit)
    head = text[:cut] if cut > 0 else text[:limit]
    return f"{head}\n…（后续差异已省略）"


def _split_lines(text: str) -> list[str]:
    """The text's lines, each with its own newline, split on ``\\n`` alone.

    ``str.splitlines`` would also break on form feeds and similar characters
    that a file may hold inside a line; the page must be the file's own text.
    """
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def _page_limit(max_chars: int | None) -> int:
    if max_chars is None:
        return READ_CHAR_LIMIT
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        raise ValueError("max_chars must be an integer of at least 1")
    return max_chars


def _take_lines(
    lines: list[str],
    start: int,
    end: int,
    char_offset: int,
    cap: int,
) -> tuple[str, int, int]:
    """Take at most ``cap`` characters from the line window.

    Returns the taken text and the next (line index, character offset). A
    single line is only split when it cannot fit in an empty page; ordinary
    lines still end at a line boundary.
    """
    parts: list[str] = []
    remaining = cap
    index = start
    pos = char_offset
    while index < end and remaining > 0:
        fragment = lines[index][pos:]
        if len(fragment) <= remaining:
            parts.append(fragment)
            remaining -= len(fragment)
            index += 1
            pos = 0
            continue
        if not parts:
            # Only a line that cannot fit in an empty page is split. Ordinary
            # lines keep the old behavior of ending the page at a line break.
            parts.append(fragment[:remaining])
            pos += remaining
            remaining = 0
        break
    return "".join(parts), index, pos


def _continuation_note(lines: list[str], next_index: int, next_pos: int) -> str:
    if next_pos:
        line_no = next_index + 1
        return (
            f"（共 {len(lines)} 行，第 {line_no} 行共 {len(lines[next_index])} 字符；"
            f"用 offset={line_no}, char_offset={next_pos} 继续读本行）"
        )
    return f"（共 {len(lines)} 行，已读到第 {next_index} 行；用 offset={next_index + 1} 继续读）"


def read_page(
    text: str,
    *,
    offset: int = 1,
    limit: int | None = None,
    char_offset: int = 0,
    max_chars: int | None = None,
) -> str:
    """Lines ``offset`` up to ``offset + limit`` of a text, kept under the limit.

    A page is the text as it was read, endings included, so the model can edit
    exactly what it read. It ends at a line boundary and, when lines remain
    after it, with a note saying where to continue. A single line that does
    not fit is continued by ``char_offset`` instead of being discarded.
    Raises ``ValueError`` for a window that does not exist or a page limit
    that cannot hold a continuation note.
    """
    lines = _split_lines(text)
    if offset < 1:
        raise ValueError("offset must be at least 1")
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1")
    if char_offset < 0:
        raise ValueError("char_offset must be at least 0")
    page_limit = _page_limit(max_chars)
    if offset > len(lines):
        if not lines and offset == 1:
            if char_offset:
                raise ValueError(
                    f"line 1 has 0 characters; char_offset {char_offset} is past its end"
                )
            return ""
        raise ValueError(f"the file has {len(lines)} lines; offset {offset} is past the end")
    first = lines[offset - 1]
    if char_offset >= len(first):
        raise ValueError(
            f"line {offset} has {len(first)} characters; char_offset {char_offset} is past its end"
        )
    start = offset - 1
    end = len(lines) if limit is None else min(len(lines), start + limit)
    content_cap = page_limit
    while True:
        content, next_index, next_pos = _take_lines(lines, start, end, char_offset, content_cap)
        if next_index >= len(lines):
            return content
        note = _continuation_note(lines, next_index, next_pos)
        separator = "" if content.endswith("\n") else "\n"
        page = content + separator + note
        if len(page) <= page_limit:
            return page
        content_cap = page_limit - len(separator) - len(note)
        if content_cap < 1:
            raise ValueError(
                f"max_chars must be at least {len(separator) + len(note) + 1} "
                "to hold a page with its continuation note"
            )


@dataclass(frozen=True)
class ReadToolResult:
    """Shared outcome shape for read/list across the director loop and plugins."""

    ok: bool
    summary: str
    content: str | None = None
    error: str | None = None

    def model_text(self) -> str:
        """The text returned to a model (summary stands in for an empty success)."""
        if not self.ok:
            return self.error or self.summary
        return self.content if self.content else self.summary


def format_read_result(
    path: str,
    content: str | None,
    error: str | None,
    *,
    offset: int = 1,
) -> ReadToolResult:
    """Format one ``tool_read`` outcome identically for director and subagent."""
    if content is None:
        return ReadToolResult(ok=False, summary=f"read {path}: {error}", error=error)
    window = f", lines {offset}+" if offset != 1 else ""
    return ReadToolResult(
        ok=True,
        summary=f"read {path} ({len(content)} chars{window})",
        content=content,
    )


def format_list_result(
    path: str,
    entries: Sequence[str],
    error: str | None,
    *,
    depth: int | None = None,
) -> ReadToolResult:
    """Format one ``tool_list`` outcome identically for director and subagent."""
    if error is not None:
        return ReadToolResult(ok=False, summary=f"list {path}: {error}", error=error)
    depth_label = f"depth={depth}, " if depth is not None else ""
    return ReadToolResult(
        ok=True,
        summary=f"list {path} ({depth_label}{len(entries)} entries)",
        content="\n".join(entries),
    )


def tool_read(
    world_dir: Path,
    path: str,
    roots: Sequence[Path] = (),
    *,
    offset: int = 1,
    limit: int | None = None,
    char_offset: int = 0,
    max_chars: int | None = None,
    allow_director_log: bool = False,
) -> tuple[str | None, str | None]:
    """A read tool result: one page of lines, or a reason it failed.

    Hidden segments are invisible to the model, so ``.git`` and similar cannot
    be probed. A long file comes back in pages (``read_page``): each is whole
    in the log, and its last line says where to continue, so the model can
    still edit what it saw and read on. An absolute path is only served from
    an author-granted directory; otherwise the reason tells the model the
    author has to grant it. Round ``director.jsonl`` logs are rejected unless
    ``allow_director_log`` is enabled.
    """
    if external_candidate(path) is not None:
        resolved = granted_path(roots, path)
        if resolved is None:
            return None, _external_reason(roots)
        try:
            content = resolved.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None, "file does not exist"
        except OSError:
            return None, "file is not readable"
        except UnicodeDecodeError:
            return None, "file is not readable"
    else:
        if not allow_director_log:
            resolved = contained_file(world_dir, path)
            if resolved is not None and is_director_log_path(
                resolved.relative_to(world_dir.resolve()).as_posix()
            ):
                return None, "reading director.jsonl is disabled"
        content = read_world_text(world_dir, path)
        if content is None:
            return None, "file does not exist"
    try:
        return (
            read_page(
                content,
                offset=offset,
                limit=limit,
                char_offset=char_offset,
                max_chars=max_chars,
            ),
            None,
        )
    except ValueError as exc:
        return None, str(exc)


def _validate_depth(depth: int | None) -> int | None:
    if depth is None:
        return None
    if isinstance(depth, bool) or not isinstance(depth, int) or depth < 1:
        raise ValueError("depth must be an integer of at least 1")
    return depth


def _is_hidden_director_log(child: Path, *, plot_root: Path | None) -> bool:
    return (
        plot_root is not None
        and not child.is_dir()
        and _same_path_key(child.name, DIRECTOR_LOG_FILE)
        and child.parent.is_relative_to(plot_root)
    )


def _list_children(directory: Path, *, plot_root: Path | None = None) -> list[Path]:
    raw_children = sorted(directory.iterdir(), key=lambda child: child.name)
    return [
        child
        for child in raw_children
        if not child.name.startswith(".")
        and not _is_alias(child)
        and not _is_hidden_director_log(child, plot_root=plot_root)
    ]


def _count_children(directory: Path, *, plot_root: Path | None = None) -> int:
    return sum(
        1
        for child in directory.iterdir()
        if not child.name.startswith(".")
        and not _is_alias(child)
        and not _is_hidden_director_log(child, plot_root=plot_root)
    )


def _extract_frontmatter(path: Path) -> dict[str, object] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    text = text.removeprefix("\ufeff")
    if not text.startswith("---"):
        return None
    try:
        post = frontmatter.loads(text)
    except Exception:
        return None
    return post.metadata if isinstance(post.metadata, dict) else None


def _truncate_meta(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _clean_scalar(value: object, *, limit: int, strip_hash: bool = False) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    cleaned = " ".join(str(value).split())
    if strip_hash:
        cleaned = cleaned.lstrip("#").strip()
    if not cleaned:
        return None
    return _truncate_meta(cleaned, limit)


def _clean_str_list(
    values: Sequence[object],
    *,
    max_items: int,
    item_limit: int,
    strip_hash: bool = False,
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if isinstance(value, (list, tuple)):
            raw_items: Sequence[object] = value
        elif isinstance(value, str):
            raw_items = _LIST_SEP_RE.split(value)
        else:
            raw_items = (value,)
        for raw in raw_items:
            cleaned = _clean_scalar(raw, limit=item_limit, strip_hash=strip_hash)
            if cleaned is None or cleaned in seen:
                continue
            seen.add(cleaned)
            result.append(cleaned)
            if len(result) >= max_items:
                return result
    return result


def _format_markdown_meta(metadata: dict[str, object]) -> str:
    lowered: dict[str, object] = {}
    tag_values: list[object] = []
    alias_values: list[object] = []
    for key, value in metadata.items():
        if not isinstance(key, str):
            continue
        lower = key.lower()
        lowered.setdefault(lower, value)
        if lower in ("tags", "tag"):
            tag_values.append(value)
        elif lower in ("aliases", "alias"):
            alias_values.append(value)

    title = _clean_scalar(lowered.get("title"), limit=60)
    concept_type = _clean_scalar(lowered.get("type"), limit=30)
    tags = _clean_str_list(tag_values, max_items=6, item_limit=24, strip_hash=True)
    aliases = _clean_str_list(alias_values, max_items=5, item_limit=24)
    entity = _clean_scalar(lowered.get("entity"), limit=32)
    status = _clean_scalar(lowered.get("status"), limit=24)
    description = _clean_scalar(lowered.get("description"), limit=48)
    if description is None:
        description = _clean_scalar(lowered.get("summary"), limit=48)

    head_parts: list[str] = []
    if title:
        head_parts.append(title)
    if concept_type:
        head_parts.append(f"[{concept_type}]")
    if tags:
        head_parts.append(" ".join(f"#{tag}" for tag in tags))
    parens: list[str] = []
    if aliases:
        parens.append(f"别名: {', '.join(aliases)}")
    if entity:
        parens.append(f"entity: {entity}")
    if status:
        parens.append(f"status: {status}")
    if parens:
        head_parts.append(f"({'; '.join(parens)})")
    if description:
        head_parts.append(f"· {description}" if head_parts else description)
    return " ".join(head_parts)


def _extract_yaml_meta(path: Path) -> dict[str, object] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    parsed, valid = _parse_yaml_document(text)
    return parsed if valid and isinstance(parsed, dict) else None


def _format_file_entry(path: Path) -> str:
    if is_markdown_path(path.name):
        metadata = _extract_frontmatter(path)
    elif is_yaml_path(path.name):
        metadata = _extract_yaml_meta(path)
    else:
        return path.name
    if not metadata:
        return path.name
    meta = _format_markdown_meta(metadata)
    return f"{path.name} — {meta}" if meta else path.name


def _should_expand_dir(
    name: str, *, depth: int, max_depth: int | None, collapse_plot: bool
) -> bool:
    if max_depth is not None and depth >= max_depth:
        return False
    return not (collapse_plot and depth == 1 and _same_path_key(name, PLOT_DIR))


def _append_tree(
    directory: Path,
    lines: list[str],
    *,
    depth: int,
    max_depth: int | None,
    collapse_plot: bool,
    indent: str = "",
    plot_root: Path | None = None,
) -> None:
    for child in _list_children(directory, plot_root=plot_root):
        if not child.is_dir():
            lines.append(f"{indent}{_format_file_entry(child)}")
            continue
        if _should_expand_dir(
            child.name, depth=depth, max_depth=max_depth, collapse_plot=collapse_plot
        ):
            lines.append(f"{indent}{child.name}/")
            _append_tree(
                child,
                lines,
                depth=depth + 1,
                max_depth=max_depth,
                collapse_plot=collapse_plot,
                indent=indent + "  ",
                plot_root=plot_root,
            )
            continue
        count = _count_children(child, plot_root=plot_root)
        if count > 0:
            lines.append(f"{indent}{child.name}/（{count} 项）")
        else:
            lines.append(f"{indent}{child.name}/")


def tool_list(
    world_dir: Path,
    path: str,
    roots: Sequence[Path] = (),
    *,
    depth: int | None = None,
    allow_director_log: bool = False,
) -> tuple[tuple[str, ...], str | None]:
    """A directory tree as 2-space-indented entries, or a failure reason.

    By default recursion has no depth cap (``depth=None``); pass a positive
    ``depth`` (e.g. ``1``) to stop earlier. Listing the world root collapses
    top-level ``plot/`` to its entry count so rounds do not drown concept
    directories. There is no entry count limit, and Markdown and YAML files
    include best-effort metadata. Hidden entries, aliases, and (unless
    ``allow_director_log`` is enabled) round ``director.jsonl`` logs are
    skipped. An absolute path is only listed when a grant covers it.
    """
    try:
        max_depth = _validate_depth(depth)
    except ValueError as exc:
        return (), str(exc)

    is_external = external_candidate(path) is not None
    if is_external:
        directory = granted_path(roots, path)
        if directory is None:
            return (), _external_reason(roots)
        if not directory.is_dir():
            return (), "directory does not exist"
    else:
        directory = contained_dir(world_dir, path)
        if directory is None:
            return (), "directory does not exist"

    plot_root = (
        world_dir.resolve() / PLOT_DIR if (not is_external and not allow_director_log) else None
    )
    try:
        collapse_plot = (not is_external) and (directory == world_dir.resolve())
        lines: list[str] = []
        _append_tree(
            directory,
            lines,
            depth=1,
            max_depth=max_depth,
            collapse_plot=collapse_plot,
            plot_root=plot_root,
        )
    except OSError:
        return (), "directory is not readable"
    return tuple(lines), None
