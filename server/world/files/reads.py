"""Read/list tool helpers, line paging, and tail clipping."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from server.world.files.paths import (
    _external_reason,
    _is_alias,
    contained_dir,
    external_candidate,
    granted_path,
    read_world_text,
)

READ_CHAR_LIMIT = 8000


LIST_ENTRY_LIMIT = 200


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
) -> ReadToolResult:
    """Format one ``tool_list`` outcome identically for director and subagent."""
    if error is not None:
        return ReadToolResult(ok=False, summary=f"list {path}: {error}", error=error)
    return ReadToolResult(
        ok=True,
        summary=f"list {path} ({len(entries)} entries)",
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
) -> tuple[str | None, str | None]:
    """A read tool result: one page of lines, or a reason it failed.

    Hidden segments are invisible to the model, so ``.git`` and similar cannot
    be probed. A long file comes back in pages (``read_page``): each is whole
    in the log, and its last line says where to continue, so the model can
    still edit what it saw and read on. An absolute path is only served from
    an author-granted directory; otherwise the reason tells the model the
    author has to grant it.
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


def tool_list(
    world_dir: Path, path: str, roots: Sequence[Path] = ()
) -> tuple[tuple[str, ...], str | None]:
    """One directory level as ``name`` / ``name/`` entries, or a failure reason.

    Only one level is listed: recursion is the model's decision, one call at a
    time. Hidden entries are skipped, and a very large directory is capped with
    an explicit count so the model knows the listing is incomplete. An absolute
    path is only listed when a grant covers it.
    """
    if external_candidate(path) is not None:
        directory = granted_path(roots, path)
        if directory is None:
            return (), _external_reason(roots)
        if not directory.is_dir():
            return (), "directory does not exist"
    else:
        directory = contained_dir(world_dir, path)
        if directory is None:
            return (), "directory does not exist"
    try:
        children = sorted(directory.iterdir(), key=lambda child: child.name)
    except OSError:
        return (), "directory is not readable"
    entries: list[str] = []
    for child in children:
        if child.name.startswith("."):
            continue
        if _is_alias(child):
            continue
        entries.append(f"{child.name}/" if child.is_dir() else child.name)
    if len(entries) > LIST_ENTRY_LIMIT:
        remaining = len(entries) - LIST_ENTRY_LIMIT
        entries = entries[:LIST_ENTRY_LIMIT] + [f"…（还有 {remaining} 项）"]
    return tuple(entries), None
