"""Prompt preset endpoints: read, save and expand-preview.

The preset file is global runtime state like credentials: these routes never
take a world lock, never write a world repository and never create a node.
Reads are lenient — a missing file returns the built-in default (so the
editor has something to show) and a damaged file returns a diagnosis. The
preview expands the stored preset against a chosen world's current workspace
state; it is read-only by construction and assembles through
``server.engine.sources`` — the same composition point the live loop uses —
so it renders exactly what a real interaction would send (modulo the trigger
text, which belongs to the interaction).
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from server.api.schemas import error_responses
from server.api.worlds import layout_of
from server.engine import history, sources
from server.errors import InvalidRequest, NotFound
from server.llm import prompt_tree
from server.llm.preset import PromptPreset, default_preset, preset_hash, preset_uses_variable
from server.runtime import modes as runtime_modes
from server.runtime import presets as store
from server.world import loader, rounds

logger = logging.getLogger(__name__)

router = APIRouter()

_INSPECTION_ERRORS = {
    "missing": "尚未创建提示词预设。",
    "unreadable": "无法读取预设文件，请检查文件权限后重试。",
    "invalid_json": "预设文件不是合法的 JSON，可在下方重新编辑并保存。",
    "unsupported_version": "预设文件版本不受支持，请重新编辑并保存以修复。",
    "invalid_fields": "预设文件字段不合法，可在下方重新编辑并保存。",
}


class PromptDiagnosticModel(BaseModel):
    node_id: str
    variable: str
    reason: str


class PromptNodeStatModel(BaseModel):
    node_id: str
    name: str
    chars: int
    text: str = ""
    truncated: bool = False


class PromptPresetResponse(BaseModel):
    valid: bool
    error: str | None = None
    preset: PromptPreset | None = None
    tool_rules_text: str = ""


class PromptPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    world_id: str | None = None
    include_node: str | None = None
    """Preview one node's subtree instead of the whole preset (node id)."""
    include_group: str | None = None
    """Preview one region ("system"/"context"/"history") instead of the whole preset."""


class PromptPreviewResponse(BaseModel):
    messages: list[dict]
    diagnostics: list[PromptDiagnosticModel]
    node_stats: list[PromptNodeStatModel]
    system_chars: int
    context_chars: int
    system_warning: bool
    context_warning: bool
    preset_id: str
    preset_hash: str
    # Optional history diagnostics (extra fields; existing fields unchanged).
    history_included: int = 0
    history_evicted: int = 0
    history_completed: int = 0
    history_chars: int = 0
    history_enabled: bool = True
    history_available: bool = True


def _inspection_error(inspection: store.PresetInspection) -> str:
    error = _INSPECTION_ERRORS.get(inspection.reason or "", "预设文件不可用。")
    if inspection.reason == "invalid_fields" and inspection.fields:
        joined = ", ".join(inspection.fields)
        return f"预设文件字段不合法（{joined}），可在下方重新编辑并保存。"
    return error


@router.get("/prompts", response_model=PromptPresetResponse)
async def get_prompts(request: Request) -> PromptPresetResponse:
    """The stored preset; the built-in default when missing or damaged.

    A missing file never writes to disk here (the editor seeds on first
    save, the generation path on first read). A damaged file also returns
    the built-in default as the ``preset`` — with ``valid=false`` and the
    diagnosis — so the editor offers the default content to repair with
    instead of an empty tree.
    """
    inspection = store.inspect_preset(layout_of(request))
    rules_text = prompt_tree.tool_rules_text()
    if inspection.preset is None:
        if inspection.usable:
            # A fresh data root: the default view, not an error state.
            return PromptPresetResponse(
                valid=True, preset=default_preset(), tool_rules_text=rules_text
            )
        error = _inspection_error(inspection)
        # Damaged: still return the built-in default as the preset so the
        # editor repairs on top of the default content, not an empty tree.
        return PromptPresetResponse(
            valid=False, error=error, preset=default_preset(), tool_rules_text=rules_text
        )
    return PromptPresetResponse(valid=True, preset=inspection.preset, tool_rules_text=rules_text)


@router.put(
    "/prompts",
    response_model=PromptPresetResponse,
    responses=error_responses(422),
)
async def put_prompts(request: Request, payload: PromptPreset) -> PromptPresetResponse:
    try:
        saved = await asyncio.to_thread(store.save_preset, layout_of(request), payload)
    except store.PresetInvalid as exc:
        raise InvalidRequest(
            "Preset could not be saved",
            details={"fields": [{"field": name, "message": "invalid"} for name in exc.fields]},
        ) from None
    return PromptPresetResponse(
        valid=True, preset=saved, tool_rules_text=prompt_tree.tool_rules_text()
    )


def prompt_tree_find(nodes, node_id):
    """Locate a node (and its subtree) inside a preset group."""

    for node in nodes:
        if node.id == node_id:
            return node
        found = prompt_tree_find(node.children or [], node_id)
        if found is not None:
            return found
    return None


def _expand_preview(layout, payload: PromptPreviewRequest):
    """The blocking half of the preview; runs on a worker thread."""
    inspection = store.inspect_preset(layout)
    if not inspection.usable:
        raise InvalidRequest(_inspection_error(inspection))
    preset = inspection.preset if inspection.preset is not None else default_preset()

    world_dir = None
    frozen = None
    mode = "creative"
    player_id = None
    player_action = None
    history_available = False
    if payload.world_id:
        info = loader.load_world(layout, payload.world_id)
        world_dir = info.path
        frozen = sources.interaction_source(
            layout,
            payload.world_id,
            info.path,
            world_name=info.identity.name,
            include_player=False,
            include_chat_recent=False,
        )
        mode = runtime_modes.get_mode(layout, payload.world_id)
        player_id = frozen.player_id
        player_action = rounds.read_player_action(world_dir, frozen.round_no)
        history_available = True

    groups = ("system", "context", "history")
    if payload.include_group is not None and payload.include_group not in groups:
        raise InvalidRequest(
            f"include_group must be one of {groups}, got {payload.include_group!r}"
        )

    source = sources.data_source(
        world_name=frozen.world_name if frozen else "",
        world_dir=world_dir,
        round_no=frozen.round_no if frozen else 1,
        narrative_path=frozen.narrative_path if frozen else "",
        player=frozen.player if frozen else None,
        player_id=player_id,
        include_concepts=preset_uses_variable(preset, "concepts"),
        include_chat_recent=preset_uses_variable(preset, "chat.recent"),
        include_plot_recent=preset_uses_variable(preset, "plot.recent"),
    )

    needs_history = (
        payload.include_group == "history"
        or payload.include_node == preset.history.id
        or (payload.include_group is None and not payload.include_node)
    )
    selection = (
        history.select_history(
            preset.history,
            world_dir,
            round_no=frozen.round_no if frozen else None,
            exclude_interaction_id=None,
        )
        if needs_history
        else history.HistorySelection(enabled=preset.history.enabled, budget=preset.history.budget)
    )

    messages: list[dict] = []
    diagnostics: list[prompt_tree.Diagnostic] = []
    stats: list[prompt_tree.NodeStats] = []
    system_chars = 0
    context_chars = 0
    system_warning = False
    context_warning = False

    def _system(node_list) -> None:
        nonlocal system_chars, system_warning
        body, diags, node_stats, _ = prompt_tree.render_nodes(node_list, source)
        diagnostics.extend(diags)
        stats.extend(node_stats)
        include_tool_tail = not prompt_tree.has_rendered_tool_rules(node_list, node_stats)
        content = prompt_tree.system_message(body, include_tool_tail=include_tool_tail)["content"]
        messages.append({"role": "system", "content": content})
        system_chars = len(content)
        system_warning = len(content) > prompt_tree.SYSTEM_WARN_CHARS

    def _context(node_list) -> None:
        nonlocal context_chars, context_warning
        body, diags, node_stats, truncated = prompt_tree.render_nodes(
            node_list, source, total_budget=preset.total_budget
        )
        diagnostics.extend(diags)
        stats.extend(node_stats)
        context_chars = len(body)
        context_warning = truncated
        message = prompt_tree.context_message(body)
        if message is not None:
            messages.append(message)

    def _history() -> None:
        if preset.history.enabled:
            messages.extend(selection.messages)
            stats.append(
                prompt_tree.NodeStats(
                    preset.history.id,
                    preset.history.name,
                    selection.chars,
                    "",
                    truncated=selection.evicted > 0,
                )
            )

    if payload.include_group == "system":
        _system(preset.system)
    elif payload.include_group == "context":
        _context(preset.context)
    elif payload.include_group == "history":
        _history()
    elif payload.include_node:
        # Per-node preview: render inside its real parent group so sibling
        # usage, ancestor budgets, and disabled parents match live assembly.
        found = None
        group = None
        for name in ("system", "context"):
            found = prompt_tree_find(getattr(preset, name), payload.include_node)
            if found is not None:
                group = name
                break
        if group == "system" and found is not None:
            subtree_ids = set(found.iter_ids())
            _body, diags, node_stats, _ = prompt_tree.render_nodes(preset.system, source)
            diagnostics.extend(d for d in diags if d.node_id in subtree_ids)
            stats.extend(s for s in node_stats if s.node_id in subtree_ids)
            target_stat = next((s for s in stats if s.node_id == found.id), None)
            if target_stat is not None:
                if target_stat.text:
                    messages.append({"role": "system", "content": target_stat.text})
                system_chars = len(target_stat.text)
                system_warning = system_chars > prompt_tree.SYSTEM_WARN_CHARS
        elif group == "context" and found is not None:
            subtree_ids = set(found.iter_ids())
            _body, diags, node_stats, _ = prompt_tree.render_nodes(
                preset.context, source, total_budget=preset.total_budget
            )
            diagnostics.extend(d for d in diags if d.node_id in subtree_ids)
            stats.extend(s for s in node_stats if s.node_id in subtree_ids)
            target_stat = next((s for s in stats if s.node_id == found.id), None)
            if target_stat is not None:
                message = prompt_tree.context_message(target_stat.text)
                if message is not None:
                    messages.append(message)
                context_chars = len(target_stat.text)
                context_warning = target_stat.truncated
        elif payload.include_node == preset.history.id:
            _history()
        else:
            raise InvalidRequest(f"node {payload.include_node} is not part of the stored preset")
    else:
        _system(preset.system)
        _context(preset.context)
        _history()
        # The current input tail placeholder, built by the same renderer the
        # live request uses; match immersive single-action semantics too.
        if mode == "immersive":
            if player_action and player_action.strip():
                tail_action, tail_text = player_action, player_action
            else:
                tail_action, tail_text = "（预览）玩家行动示例", None
        else:
            tail_action, tail_text = player_action, "（预览）作者消息示例"
        messages.append(
            prompt_tree.input_message(
                mode=mode,
                player_id=player_id,
                player_action=tail_action,
                text=tail_text,
            )
        )

    return (
        preset,
        messages,
        diagnostics,
        stats,
        system_chars,
        context_chars,
        system_warning,
        context_warning,
        selection,
        history_available,
    )


@router.post(
    "/prompts/preview",
    response_model=PromptPreviewResponse,
    responses=error_responses(404, 422),
)
async def preview_prompts(request: Request, payload: PromptPreviewRequest) -> PromptPreviewResponse:
    """Expand the stored preset against a world's current workspace.

    Read-only: no world lock, no writes, no node. With no world chosen the
    world-dependent variables resolve as unresolved diagnostics. A player
    exceeding its effective budget surfaces as the same failure the
    generation path would raise, mapped to a 422 with the familiar message.
    """
    layout = layout_of(request)
    try:
        result = await asyncio.to_thread(_expand_preview, layout, payload)
    except loader.WorldNotFound:
        raise NotFound(
            f"world {payload.world_id} does not exist", reason="world_not_found"
        ) from None
    (
        preset,
        messages,
        diagnostics,
        stats,
        system_chars,
        context_chars,
        system_warning,
        context_warning,
        selection,
        history_available,
    ) = result
    return PromptPreviewResponse(
        messages=messages,
        diagnostics=[PromptDiagnosticModel(**vars(d)) for d in diagnostics],
        node_stats=[
            PromptNodeStatModel(
                node_id=s.node_id,
                name=s.name,
                chars=s.chars,
                # Inline texts only matter for the per-node view; the whole
                # preset already carries them inside the messages.
                text=s.text if payload.include_node else "",
                truncated=s.truncated,
            )
            for s in stats
        ],
        system_chars=system_chars,
        context_chars=context_chars,
        system_warning=system_warning,
        context_warning=context_warning,
        preset_id=preset.preset_id,
        preset_hash=preset_hash(preset),
        history_included=selection.included,
        history_evicted=selection.evicted,
        history_completed=selection.completed,
        history_chars=selection.chars,
        history_enabled=preset.history.enabled,
        history_available=history_available,
    )
