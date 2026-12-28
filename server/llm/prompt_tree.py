"""The preset expander: render the static prompt regions and the input tail.

``expand`` renders the two preset-owned prefix regions: the static ``system``
rules (plus the engine-owned tool tail) and, when non-empty, the ``context``
world-snapshot data message. History and the current input tail ``T`` are
engine-owned and assembled by :mod:`server.engine.assembly`; the tail renderer
lives here so live assembly, resume replay and history projection share one
byte-identical implementation.

Bad variables are silently dropped (never placeholders, never a failed
request); missing data sources render their empty-state text instead.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from server.llm import prompts
from server.llm.preset import TOOL_RULES_KIND, VARIABLE_RE, PresetNode, PromptPreset

logger = logging.getLogger(__name__)

PATH_PREFIX = "path:"
FORBIDDEN_PREFIXES = ("plot/", ".git/", "world.json")
EMPTY_CONCEPTS = "（世界尚无已沉淀的概念。）"
EMPTY_NARRATIVE = prompts.EMPTY_NARRATIVE
EMPTY_CONVERSATION = prompts.EMPTY_CONVERSATION
UNSET_PLAYER_LABEL = "未指定"
EMPTY_PLAYER = UNSET_PLAYER_LABEL

MODE_LABELS = {"creative": "创作模式", "immersive": "沉浸模式"}

# Character threshold of the system-message preview warning (PT-D11); advisory only.
SYSTEM_WARN_CHARS = 32000


_POSITIVE_INT_RE = re.compile(r"^[1-9]\d*$")


@dataclass(frozen=True)
class DataSource:
    """The runtime snapshot the variables resolve against."""

    world_name: str = ""
    round_no: int = 1
    narrative_path: str = ""
    plot_rounds: tuple[prompts.PlotRound, ...] = ()
    player: prompts.ConceptEntry | None = None
    player_id: str | None = None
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
    truncated: bool = False


@dataclass
class Expansion:
    """The rendered prefix: system message plus the optional context message."""

    messages: list[dict]
    diagnostics: list[Diagnostic] = field(default_factory=list)
    node_stats: list[NodeStats] = field(default_factory=list)
    system_chars: int = 0
    context_chars: int = 0
    system_warning: bool = False
    context_warning: bool = False
    system_content: str = ""
    context_content: str = ""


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


def _read_world_text(source: DataSource, relative: str) -> str | None:
    if source.read_file is None:
        return None
    return source.read_file(relative)


def _player_text(source: DataSource) -> str:
    """The runtime player identifier only — never the character's body text."""
    player_id = source.player_id.strip() if source.player_id else ""
    if player_id:
        return player_id
    if source.player is None:
        return EMPTY_PLAYER
    return source.player.path or source.player.entity or ""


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


def _parse_plot_recent_limit(variable_ref: str) -> tuple[int | None, str | None]:
    """Parse ``plot.recent`` or ``plot.recent:N``; ``(None, None)`` for other vars."""
    if variable_ref == "plot.recent":
        return prompts.DEFAULT_RECENT_PLOT_ROUNDS, None
    if variable_ref.startswith("plot.recent:"):
        arg = variable_ref[len("plot.recent:") :].strip()
        if _POSITIVE_INT_RE.fullmatch(arg):
            return int(arg), None
        return None, "invalid_argument"
    return None, None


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
        text = _read_world_text(source, normalized)
        if text is None:
            return None, "path_not_found"
        return text, None
    if variable_ref == "player":
        return _player_text(source), None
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


def _truncate(text: str, budget: int) -> str:
    return prompts.truncate(text, budget)


def _render_node(
    node: PresetNode,
    source: DataSource,
    diagnostics: list[Diagnostic],
    stats: list[NodeStats],
    inherited_budget: int | None = None,
    used: int = 0,
    *,
    bound_by_total: bool = False,
    total_hit: list[bool] | None = None,
) -> str:
    """Render one subtree; pre-order, groups produce no text of their own.

    ``inherited_budget`` is the tighter of the ancestors' budgets and the
    total budget; ``used`` counts output already produced by earlier siblings
    inside the same bound, so packing sources (chat.recent, plot.recent) load
    within what actually remains and their "newest first, whole entries"
    algorithm survives outer bounds.
    """
    if not node.enabled:
        return ""
    effective = inherited_budget
    if effective is not None:
        effective = max(effective - used, 0)
    if node.kind == TOOL_RULES_KIND:
        text = tool_rules_text()
        stats.append(NodeStats(node.id, node.name, len(text), text, truncated=False))
        return text
    if node.text is None:
        if effective is None:
            local_budget = node.budget
            child_bound_by_total = False
        elif node.budget is None:
            local_budget = effective
            child_bound_by_total = bound_by_total
        else:
            local_budget = min(node.budget, effective)
            child_bound_by_total = bound_by_total and effective < node.budget
        child_used = 0
        parts: list[str] = []
        for child in node.children or []:
            part = _render_node(
                child,
                source,
                diagnostics,
                stats,
                local_budget,
                child_used,
                bound_by_total=child_bound_by_total,
                total_hit=total_hit,
            )
            if part:
                child_used += len(part) + 2  # the join separator
                parts.append(part)
        rendered = "\n\n".join(part for part in parts if part)
        truncated = False
        if node.budget is not None and len(rendered) > node.budget:
            rendered = _truncate(rendered, node.budget)
            truncated = True
        stats.append(NodeStats(node.id, node.name, len(rendered), rendered, truncated=truncated))
        return rendered
    if effective is None:
        leaf_budget = node.budget
        leaf_bound_by_total = False
    elif node.budget is None:
        leaf_budget = effective
        leaf_bound_by_total = bound_by_total
    else:
        leaf_budget = min(node.budget, effective)
        leaf_bound_by_total = bound_by_total and effective < node.budget
    text, truncated = _resolve_text(node, source, diagnostics, leaf_budget)
    if truncated and leaf_bound_by_total and total_hit is not None:
        total_hit[0] = True
    if node.budget is not None and len(text) > node.budget:
        text = _truncate(text, node.budget)
        truncated = True
    stats.append(NodeStats(node.id, node.name, len(text), text, truncated=truncated))
    return text


def _resolve_text(
    node: PresetNode,
    source: DataSource,
    diagnostics: list[Diagnostic],
    budget: int | None = None,
) -> tuple[str, bool]:
    """Resolve the node text; returns ``(text, truncated_by_source_budget)``.

    Packing sources keep their own "newest first, whole entries" algorithm —
    the budget only bounds how much they load (PT-D5).
    """
    template = node.text or ""
    resolved_parts: list[str] = []
    plot_slot: int | None = None
    plot_limit = prompts.DEFAULT_RECENT_PLOT_ROUNDS
    chat_slot: int | None = None
    truncated = False
    cursor = 0
    for match in VARIABLE_RE.finditer(template):
        if match.start() > cursor:
            resolved_parts.append(template[cursor : match.start()])
        cursor = match.end()
        variable_ref = match.group(1) + (match.group(2) or "")
        limit, limit_error = _parse_plot_recent_limit(variable_ref)
        if limit_error is not None:
            diagnostics.append(Diagnostic(node.id, match.group(0), limit_error))
            continue
        if limit is not None:
            if plot_slot is not None:
                raise ValueError("a node may reference {{plot.recent}} at most once")
            plot_slot = len(resolved_parts)
            plot_limit = limit
            resolved_parts.append("")
            continue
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
    def slot_budget(slot: int) -> int:
        if budget is None:
            return 0
        fixed = [part for index, part in enumerate(resolved_parts) if index != slot and part]
        return max(budget - sum(map(len, fixed)), 0)

    if plot_slot is not None:
        if budget is None:
            packed_plot, plot_truncated = prompts.plot_recent_section(
                source.plot_rounds, max_rounds=plot_limit, budget=None
            )
        else:
            available = slot_budget(plot_slot)
            packed_plot, plot_truncated = prompts.plot_recent_section(
                source.plot_rounds, max_rounds=plot_limit, budget=available
            )
        resolved_parts[plot_slot] = packed_plot
        truncated = truncated or plot_truncated
    if chat_slot is not None:
        full_chat = _chat_recent_text(source)
        if budget is None:
            resolved_parts[chat_slot] = full_chat
        else:
            available = slot_budget(chat_slot)
            packed = prompts.conversation_section(source.conversation, available)
            resolved_parts[chat_slot] = packed
            truncated = truncated or (packed != full_chat)
    return "".join(resolved_parts), truncated


def tool_rules_text() -> str:
    """The engine-owned tool rules and output instructions text."""
    return (
        prompts.TOOL_RULES + "\n\n输出方式：需要行动时直接调用提供的工具，不要用文字模拟工具调用。"
    )


def _tool_tail() -> str:
    """Backward-compatible alias for :func:`tool_rules_text`."""
    return tool_rules_text()


def has_rendered_tool_rules(nodes: Sequence[PresetNode], stats: Sequence[NodeStats]) -> bool:
    """Whether an active ``tool_rules`` node in ``nodes`` was rendered into ``stats``."""
    rendered_ids = {stat.node_id for stat in stats}

    def walk(items: Sequence[PresetNode]) -> bool:
        for node in items:
            if node.kind == TOOL_RULES_KIND and node.id in rendered_ids:
                return True
            if walk(node.children or []):
                return True
        return False

    return walk(nodes)


def system_message(body: str, *, include_tool_tail: bool = True) -> dict:
    """The system message: rendered static rules plus tool rules if not placed inline."""
    if not include_tool_tail:
        return {"role": "system", "content": body}
    tail = tool_rules_text()
    content = f"{body}\n\n{tail}" if body else tail
    return {"role": "system", "content": content}


def context_message(body: str) -> dict | None:
    """The world-snapshot data message, or None when it renders empty."""
    if not body:
        return None
    return {"role": "user", "content": body}


def render_nodes(
    nodes: Sequence[PresetNode],
    source: DataSource,
    *,
    total_budget: int | None = None,
) -> tuple[str, list[Diagnostic], list[NodeStats], bool]:
    """Render a node list; returns (body, diagnostics, stats, total_truncated)."""
    diagnostics: list[Diagnostic] = []
    stats: list[NodeStats] = []
    parts: list[str] = []
    used = 0
    total_hit = [False]
    for node in nodes:
        part = _render_node(
            node,
            source,
            diagnostics,
            stats,
            total_budget,
            used,
            bound_by_total=total_budget is not None,
            total_hit=total_hit,
        )
        if part:
            used += len(part) + 2
            parts.append(part)
    body = "\n\n".join(parts)
    truncated = total_hit[0]
    if total_budget is not None and len(body) > total_budget:
        body = _truncate(body, total_budget)
        truncated = True
    return body, diagnostics, stats, truncated


def expand(preset: PromptPreset, *, source: DataSource) -> Expansion:
    """Expand the preset into the static prefix: system + optional context."""
    system_rules_text, diagnostics, stats, _ = render_nodes(preset.system, source)
    include_tool_tail = not has_rendered_tool_rules(preset.system, stats)
    system_content = system_message(system_rules_text, include_tool_tail=include_tool_tail)[
        "content"
    ]
    context_content, context_diags, context_stats, context_truncated = render_nodes(
        preset.context, source, total_budget=preset.total_budget
    )
    diagnostics.extend(context_diags)
    stats.extend(context_stats)

    messages: list[dict] = [{"role": "system", "content": system_content}]
    context = context_message(context_content)
    if context is not None:
        messages.append(context)

    if diagnostics:
        # The request path stays silent; the preview endpoint surfaces these.
        logger.debug(
            "Preset expansion dropped %d variable(s): %s",
            len(diagnostics),
            ", ".join(f"{d.variable}({d.reason})" for d in diagnostics),
        )

    return Expansion(
        messages=messages,
        diagnostics=diagnostics,
        node_stats=stats,
        system_chars=len(system_content),
        context_chars=len(context_content),
        system_warning=len(system_content) > SYSTEM_WARN_CHARS,
        # A total-budget cut is itself the "configuration is off" signal.
        context_warning=context_truncated,
        system_content=system_content,
        context_content=context_content,
    )


def mode_label(mode: str) -> str:
    return MODE_LABELS[mode]


def input_content(
    *,
    mode: str,
    player_id: str | None = None,
    player_action: str | None = None,
    text: str | None = None,
) -> str:
    """The dynamic current input tail ``T``: facts only, no instructions.

    Order: current mode value, current player identifier (or 未指定), the
    player action when non-empty, and the current interaction input when
    non-empty and not identical to the player action (an immersive auto
    trigger writes its text as the draft, so it appears once as 玩家行动).
    """
    lines = [f"当前模式：{mode_label(mode)}"]
    player = player_id.strip() if player_id else ""
    lines.append(f"当前玩家角色：{player or UNSET_PLAYER_LABEL}")
    action = player_action.strip() if player_action else ""
    if action:
        lines.append(f"玩家行动：{action}")
    input_text = text.strip() if text else ""
    if input_text and input_text != action:
        lines.append(input_text)
    return "\n".join(lines)


def input_message(
    *,
    mode: str,
    player_id: str | None = None,
    player_action: str | None = None,
    text: str | None = None,
) -> dict:
    """The current input tail as a user message (one renderer for all paths)."""
    return {
        "role": "user",
        "content": input_content(
            mode=mode, player_id=player_id, player_action=player_action, text=text
        ),
    }
