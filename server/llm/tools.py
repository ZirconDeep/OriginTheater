"""Native tool calls: the schema set and the call-to-plan mapping.

The loop speaks only the OpenAI-compatible ``tools`` / ``tool_calls``
protocol: the five tools (``read`` / ``list`` / ``write`` / ``edit`` /
``delete``) are declared as JSON schemas, and the model's calls are mapped
to typed operations the engine executes. Paths are normalized here because
models commonly write ``/`` for the world root and may use backslashes; the
world layer still owns the containment rules.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class WriteOp:
    path: str
    content: str
    call_id: str


@dataclass(frozen=True)
class EditOp:
    path: str
    old: str
    new: str
    call_id: str


@dataclass(frozen=True)
class DeleteOp:
    path: str
    call_id: str


@dataclass(frozen=True)
class ReadOp:
    path: str
    call_id: str
    # The line window the model asked for: first line (from 1) and how many.
    offset: int = 1
    limit: int | None = None
    # Where to start inside the first line, and the character cap for the page.
    char_offset: int = 0
    max_chars: int | None = None


@dataclass(frozen=True)
class ListOp:
    path: str
    call_id: str
    depth: int | None = None


ModelOp = WriteOp | EditOp | DeleteOp


@dataclass(frozen=True)
class NativeCall:
    """One structured tool call returned by an OpenAI-compatible endpoint."""

    call_id: str
    name: str
    arguments: dict[str, object]


@dataclass(frozen=True)
class CallFailure:
    """A native call that produced no operation; the model gets this reason."""

    call_id: str
    name: str
    reason: str


@dataclass(frozen=True)
class ParsedPlan:
    """What one reply asks for; every call lands in exactly one group."""

    ops: tuple[ModelOp, ...] = ()
    reads: tuple[ReadOp, ...] = ()
    lists: tuple[ListOp, ...] = ()
    failures: tuple[CallFailure, ...] = ()


_PATH_SCHEMA = {
    "type": "string",
    "description": '世界内相对路径（根目录写 "."）；读取世界外文件时写作者已授权的绝对路径',
}

_LINE_WINDOW_SCHEMA = {
    "offset": {
        "type": "integer",
        "minimum": 1,
        "description": "从第几行开始读；省略时从第 1 行读",
    },
    "limit": {"type": "integer", "minimum": 1, "description": "最多读多少行；省略时读到字符上限"},
}

_READ_DESCRIPTION = (
    "读取世界里的一个文件：按行分页返回，每页默认最多 8000 字符（可用 max_chars 按需调大，"
    "含页尾提示）；没读完时结果末尾写明下一页的 offset 和 char_offset，照给出的参数继续读。"
    "超长的一行不会丢弃后半截，而是保持 offset 指向该行、用 char_offset 续读本行。"
)

TOOL_DEFS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "read",
            "description": _READ_DESCRIPTION,
            "parameters": {
                "type": "object",
                "properties": {
                    "path": _PATH_SCHEMA,
                    "offset": _LINE_WINDOW_SCHEMA["offset"],
                    "limit": _LINE_WINDOW_SCHEMA["limit"],
                    "char_offset": {
                        "type": "integer",
                        "minimum": 0,
                        "description": (
                            "从起始行第几个字符开始读（0 起，按 Unicode 字符计）；省略时为行首"
                        ),
                    },
                    "max_chars": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "本页最多返回多少字符（含页尾提示）；省略时 8000",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list",
            "description": (
                "以 2 空格缩进树形结构列出目录（子目录以 / 结尾）；默认不限层数，"
                "世界根下默认折叠 plot/（显示直接子项数），显式传 depth 可限制展开深度。"
                "Markdown 与 YAML 文件会尽力附带元信息"
                "（如标题、类型、标签、别名、entity、status、简介）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": _PATH_SCHEMA,
                    "depth": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "最多展开多少层（1 表示只列当前层）；省略时不限层数",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write",
            "description": "用完整内容创建或整体覆盖一个文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": _PATH_SCHEMA,
                    "content": {"type": "string", "description": "完整文件内容"},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit",
            "description": "把文件中恰好出现一次的旧文本替换为新文本。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": _PATH_SCHEMA,
                    "old": {"type": "string", "description": "文件中恰好出现一次的旧文本"},
                    "new": {"type": "string", "description": "替换后的文本"},
                },
                "required": ["path", "old", "new"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete",
            "description": (
                "删除世界内任意已存在的一个非保留文件"
                "（含概念文件、其他文本文件、非文本文件与子目录 index.md）；"
                "plot/ 下文件、根 index.md 与 world.json 不可删除。"
            ),
            "parameters": {
                "type": "object",
                "properties": {"path": _PATH_SCHEMA},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
]


class _CallError(ValueError):
    """The call is unusable; the message is shown back to the model."""


def normalize_path(value: str) -> str:
    """Turn a model-written path into the form the engine uses.

    ``/`` and ``.`` both mean the world root; leading ``./``, trailing slashes
    and backslashes are normalized away. An absolute path (a granted external
    file) keeps its separators normalized but is otherwise left alone.
    Containment (``..``, drive letters, hidden segments) is still decided by
    the world layer.
    """
    path = value.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    path = path.rstrip("/")
    if re.fullmatch(r"[A-Za-z]:", path):
        # ``D:/`` is the drive root; stripping the slash would make it
        # drive-relative and lose its meaning.
        return f"{path}/"
    if path in ("", "."):
        return "."
    return path


def _string_arg(arguments: dict[str, object], key: str, *, allow_empty: bool = False) -> str:
    value = arguments.get(key)
    if not isinstance(value, str):
        raise _CallError(f"missing or non-string {key!r}")
    if not allow_empty and not value.strip():
        raise _CallError(f"{key!r} must not be empty")
    return value


def _int_arg(
    arguments: dict[str, object],
    key: str,
    *,
    minimum: int = 1,
) -> int:
    """An optional integer argument."""
    value = arguments.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise _CallError(f"{key!r} must be an integer of at least {minimum}")
    return value


def _path_arg(arguments: dict[str, object]) -> str:
    path = normalize_path(_string_arg(arguments, "path"))
    if path != "." and ".." in path.split("/"):
        raise _CallError("path must stay inside the world")
    return path


def plan_from_calls(calls: Sequence[NativeCall]) -> ParsedPlan:
    """Map native calls to the plan the loop executes.

    Unusable calls are not fatal: each becomes a ``CallFailure`` so the engine
    can answer the model with ``ok=false`` instead of ending the interaction.
    """
    ops: list[WriteOp | EditOp | DeleteOp] = []
    reads: list[ReadOp] = []
    lists: list[ListOp] = []
    failures: list[CallFailure] = []
    for call in calls:
        try:
            if call.name == "read":
                reads.append(
                    ReadOp(
                        _path_arg(call.arguments),
                        call.call_id,
                        offset=_int_arg(call.arguments, "offset")
                        if "offset" in call.arguments
                        else 1,
                        limit=_int_arg(call.arguments, "limit")
                        if "limit" in call.arguments
                        else None,
                        char_offset=_int_arg(call.arguments, "char_offset", minimum=0)
                        if "char_offset" in call.arguments
                        else 0,
                        max_chars=_int_arg(call.arguments, "max_chars")
                        if "max_chars" in call.arguments
                        else None,
                    )
                )
            elif call.name == "list":
                lists.append(
                    ListOp(
                        _path_arg(call.arguments),
                        call.call_id,
                        depth=_int_arg(call.arguments, "depth")
                        if "depth" in call.arguments
                        else None,
                    )
                )
            elif call.name == "write":
                ops.append(
                    WriteOp(
                        _path_arg(call.arguments),
                        _string_arg(call.arguments, "content", allow_empty=True),
                        call.call_id,
                    )
                )
            elif call.name == "edit":
                ops.append(
                    EditOp(
                        _path_arg(call.arguments),
                        _string_arg(call.arguments, "old", allow_empty=True),
                        _string_arg(call.arguments, "new", allow_empty=True),
                        call.call_id,
                    )
                )
            elif call.name == "delete":
                ops.append(DeleteOp(_path_arg(call.arguments), call.call_id))
            else:
                raise _CallError(f"unknown tool {call.name!r}")
        except _CallError as exc:
            failures.append(CallFailure(call.call_id, call.name, str(exc)))
    return ParsedPlan(
        ops=tuple(ops),
        reads=tuple(reads),
        lists=tuple(lists),
        failures=tuple(failures),
    )
