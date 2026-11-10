"""The preset expander: render the preset tree into the first two messages.

``expand`` walks the two fixed groups (system / user) in pre-order, filters by
entry and enable flags, resolves variables, applies the tree-attached budgets
and finally appends the two system-owned sections: the tool-rules tail of
the system message and the input line of the user message. Everything past
these two messages belongs to the engine.

Bad variables are silently dropped (never placeholders, never a failed
request); missing data sources render their empty-state text instead. The
only fatal condition is the player character exceeding its effective budget —
it is never truncated.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from server.llm import prompts
from server.llm.preset import VARIABLE_RE, PresetNode, PromptPreset

logger = logging.getLogger(__name__)

PATH_PREFIX = "path:"
FORBIDDEN_PREFIXES = ("plot/", ".git/", "world.json")
EMPTY_CONCEPTS = "（世界尚无已沉淀的概念。）"
EMPTY_NARRATIVE = "（尚无正文。）"
EMPTY_CONVERSATION = "（尚无对话。）"
EMPTY_PLAYER = "当前未指定玩家角色：按世界设定自行叙述即可。"

# Character threshold of the system-message preview warning (PT-D11); advisory only.
SYSTEM_WARN_CHARS = 32000


class PromptBudgetExceeded(prompts.PromptBudgetExceeded):
    """The player character exceeds its effective budget (never truncated)."""


@dataclass(frozen=True)
class DataSource:
    """The runtime snapshot the variables resolve against."""

    world_name: str = ""
    round_no: int = 1
    narrative_path: str = ""
    narrative: str = ""
    player: prompts.ConceptEntry | None = None
    concepts: tuple[prompts.ConceptEntry, ...] = ()
    conversation: tuple[tuple[str, str], ...] = ()
    read_file: Callable[[str], str | None] | None = None


@dataclass
class Diagnostic:
    node_id: str
    variable: str
    reason: str


@dataclass
class NodeStats:
    node_id: str
    name: str
    chars: int
    text: str = ""


@dataclass
class Expansion:
    messages: list[dict]
    diagnostics: list[Diagnostic] = field(default_factory=list)
    node_stats: list[NodeStats] = field(default_factory=list)
    system_chars: int = 0
    context_chars: int = 0
    system_warning: bool = False
    context_warning: bool = False


def _matches_entry(node: PresetNode, entry: str) -> bool:
    return node.entries == "both" or node.entries == entry


def _normalize_path(raw_path: str) -> str | None:
    """Normalize a path variable reference; None when it cannot be used."""
    value = raw_path.strip().replace("\\", "/")
    if not value:
        return None
    segments = value.split("/")
    if any(part == "" for part in segments):
        return None
    parts = [part for part in segments if part != "."]
    if not parts:
        return None
    return "/".join(parts)


def _path_forbidden(normalized: str) -> bool:
    lowered = normalized.lower()
    if lowered.startswith(FORBIDDEN_PREFIXES):
        return True
    return lowered == "world.json"


def _read_world_file(source: DataSource, relative: str) -> str | None:
    if source.read_file is None:
        return None
    return source.read_file(relative)


def _player_text(source: DataSource) -> str:
    if source.player is None:
        return EMPTY_PLAYER
    return prompts.player_section(source.player)


def _concepts_text(source: DataSource) -> str:
    # Full inventory including the player entity: the user decides whether to
    # combine this variable with {{player}} (known duplication, by ruling).
    if not source.concepts:
        return EMPTY_CONCEPTS
    parts = [prompts.concept_text(concept) for concept in source.concepts]
    return "\n\n".join(parts)


def _chat_recent_text(source: DataSource) -> str:
    # Source packing first (newest-first whole entries), budget applied later
    # as an outer bound only — the packing algorithm itself is preserved.
    if not source.conversation:
        return EMPTY_CONVERSATION
    parts: list[str] = []
    for user, reply in reversed(source.conversation):
        piece = f"作者：{user.strip()}"
        if reply.strip():
            piece += f"\n导演：{reply.strip()}"
        parts.append(piece)
    parts.reverse()
    return "\n\n".join(parts)


def _resolve_variable(variable_ref: str, source: DataSource) -> tuple[str | None, str | None]:
    """Return (text, failure_reason); text None + reason set means bad."""
    if variable_ref.startswith(PATH_PREFIX):
        normalized = _normalize_path(variable_ref[len(PATH_PREFIX) :])
        if normalized is None:
            return None, "invalid_path"
        if ".." in normalized.split("/"):
            return None, "forbidden_path"
        if _path_forbidden(normalized):
            return None, "forbidden_path"
        text = _read_world_file(source, normalized)
        if text is None:
            return None, "path_not_found"
        return text, None
    if variable_ref == "player":
        return _player_text(source), None
    if variable_ref == "plot.recent":
        narrative = source.narrative.strip()
        return narrative if narrative else EMPTY_NARRATIVE, None
    if variable_ref == "concepts":
        return _concepts_text(source), None
    if variable_ref == "chat.recent":
        return _chat_recent_text(source), None
    if variable_ref.startswith("summary."):
        return None, "not_implemented"
    if variable_ref == "world.name":
        return (source.world_name, None) if source.world_name else (None, "no_data")
    if variable_ref == "round.number":
        return f"{source.round_no:02d}", None
    if variable_ref == "round.narrative_path":
        return (source.narrative_path, None) if source.narrative_path else (None, "no_data")
    return None, "unknown_variable"


def _truncate_preserving_player(source: DataSource, text: str, budget: int) -> str:
    """Truncate ``text`` to ``budget`` while refusing to cut the player section."""
    if len(text) <= budget:
        return text
    if source.player is not None:
        section = prompts.player_section(source.player)
        if section in text:
            candidate = _truncate(text, budget)
            if section not in candidate:
                raise PromptBudgetExceeded("the current player character exceeds the prompt budget")
            return candidate
    return _truncate(text, budget)


def _truncate(text: str, budget: int) -> str:
    return prompts.truncate(text, budget)


def _render_node(
    node: PresetNode,
    entry: str,
    source: DataSource,
    diagnostics: list[Diagnostic],
    stats: list[NodeStats],
    inherited_budget: int | None = None,
    used: int = 0,
) -> str:
    """Render one subtree; pre-order, groups produce no text of their own.

    ``inherited_budget`` is the tighter of the ancestors' budgets and the
    total budget; ``used`` counts output already produced by earlier siblings
    inside the same bound, so packing sources (chat.recent) load within what
    actually remains and their "newest first, whole entries" algorithm
    survives outer bounds.
    """
    if not node.enabled:
        return ""
    if not _matches_entry(node, entry):
        return ""
    effective = inherited_budget
    if effective is not None:
        effective = max(effective - used, 0)
    if node.text is None:
        if effective is None:
            local_budget = node.budget
        elif node.budget is None:
            local_budget = effective
        else:
            local_budget = min(node.budget, effective)
        child_used = 0
        parts: list[str] = []
        for child in node.children or []:
            part = _render_node(child, entry, source, diagnostics, stats, local_budget, child_used)
            if part:
                child_used += len(part) + 2  # the join separator
                parts.append(part)
        rendered = "\n\n".join(part for part in parts if part)
        if node.budget is not None and len(rendered) > node.budget:
            # The player is never truncated: fail if cutting would clip it.
            rendered = _truncate_preserving_player(source, rendered, node.budget)
        stats.append(NodeStats(node.id, node.name, len(rendered), rendered))
        return rendered
    if effective is None:
        leaf_budget = node.budget
    elif node.budget is None:
        leaf_budget = effective
    else:
        leaf_budget = min(node.budget, effective)
    text = _resolve_text(node, entry, source, diagnostics, leaf_budget)
    if node.budget is not None and len(text) > node.budget:
        # A leaf fails whenever cutting would clip the player section.
        text = _truncate_preserving_player(source, text, node.budget)
    stats.append(NodeStats(node.id, node.name, len(text), text))
    return text


def _resolve_text(
    node: PresetNode,
    entry: str,
    source: DataSource,
    diagnostics: list[Diagnostic],
    budget: int | None = None,
) -> str:
    """Resolve the node text; ``budget`` feeds sources that pack (chat.recent).

    Packing sources keep their own "newest first, whole entries" algorithm —
    the budget only bounds how much they load (PT-D5).
    """
    template = node.text or ""
    resolved_parts: list[str] = []
    chat_slot: int | None = None
    cursor = 0
    for match in VARIABLE_RE.finditer(template):
        if match.start() > cursor:
            resolved_parts.append(template[cursor : match.start()])
        cursor = match.end()
        variable_ref = match.group(1) + (match.group(2) or "")
        if variable_ref == "chat.recent":
            if chat_slot is not None:
                raise ValueError("a node may reference {{chat.recent}} at most once")
            chat_slot = len(resolved_parts)
            resolved_parts.append("")
            continue
        text, reason = _resolve_variable(variable_ref, source)
        if reason is not None:
            diagnostics.append(Diagnostic(node.id, match.group(0), reason))
            continue
        resolved_parts.append(text or "")
    if cursor < len(template):
        resolved_parts.append(template[cursor:])
    if chat_slot is not None:
        if not source.conversation or budget is None:
            resolved_parts[chat_slot] = _chat_recent_text(source)
        else:
            available = max(budget - sum(len(part) for part in resolved_parts), 0)
            resolved_parts[chat_slot] = prompts.conversation_section(source.conversation, available)
    return "".join(resolved_parts)


def _tool_tail() -> str:
    """The system-owned tool-rules tail of the system message."""
    return (
        prompts.TOOL_RULES + "\n\n输出方式：需要行动时直接调用提供的工具，不要用文字模拟工具调用。"
    )


def _input_line(entry: str, source: DataSource, trigger: dict | None, user_text: str) -> str:
    parts = [f"世界：{source.world_name}"]
    if entry == "chat":
        parts.append(f"作者：{user_text.strip()}")
        parts.append(
            "请回复作者：需要查看或修改世界时才调用工具（可先写说明）；"
            "想向作者确认时直接写在文字里；否则直接输出文字。"
        )
    else:
        parts.append(f"推进新一轮（第 {source.round_no:02d} 轮）。")
        if trigger:
            parts.append(prompts.trigger_line(trigger))
        parts.append(
            "请决定下一步：需要查看或修改世界就调用工具；修改会作为一组变更集提交批准；"
            "本轮没有任何工具调用时交互结束。"
        )
    return "\n\n".join(parts)


def expand(
    preset: PromptPreset,
    *,
    entry: str,
    source: DataSource,
    trigger: dict | None = None,
    user_text: str = "",
) -> Expansion:
    """Expand the preset into the first two messages of a request."""
    diagnostics: list[Diagnostic] = []
    stats: list[NodeStats] = []

    system_parts = [_render_node(node, entry, source, diagnostics, stats) for node in preset.system]
    system_nodes_text = "\n\n".join(part for part in system_parts if part)
    system_content = system_nodes_text + "\n\n" + _tool_tail()

    user_parts: list[str] = []
    user_used = 0
    for node in preset.user:
        part = _render_node(node, entry, source, diagnostics, stats, preset.total_budget, user_used)
        if part:
            user_used += len(part) + 2
            user_parts.append(part)
    user_body = "\n\n".join(part for part in user_parts if part)
    total_truncated = False
    if preset.total_budget is not None and len(user_body) > preset.total_budget:
        # The player is never truncated: fail if cutting would clip it.
        user_body = _truncate_preserving_player(source, user_body, preset.total_budget)
        total_truncated = True
    user_content = user_body + "\n\n" + _input_line(entry, source, trigger, user_text)

    if diagnostics:
        # The request path stays silent; the preview endpoint surfaces these.
        logger.debug(
            "Preset expansion dropped %d variable(s): %s",
            len(diagnostics),
            ", ".join(f"{d.variable}({d.reason})" for d in diagnostics),
        )

    return Expansion(
        messages=[
            {"role": "system", "content": system_content},
            {"role": "user", "content": user_content},
        ],
        diagnostics=diagnostics,
        node_stats=stats,
        system_chars=len(system_content),
        context_chars=len(user_body),
        system_warning=len(system_content) > SYSTEM_WARN_CHARS,
        # A total-budget cut is itself the "configuration is off" signal.
        context_warning=total_truncated,
    )
