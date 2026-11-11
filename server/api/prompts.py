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
from pydantic import BaseModel

from server.api.schemas import error_responses
from server.api.worlds import layout_of
from server.engine import sources
from server.errors import InvalidRequest, NotFound
from server.llm import prompt_tree
from server.llm.preset import PromptPreset, default_preset, preset_hash
from server.runtime import presets as store
from server.world import loader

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


class PromptPresetResponse(BaseModel):
    valid: bool
    error: str | None = None
    preset: PromptPreset | None = None


class PromptPreviewRequest(BaseModel):
    world_id: str | None = None
    entry: str = "advance"
    include_node: str | None = None
    """Preview one node's subtree instead of the whole preset (node id)."""
    include_group: str | None = None
    """Preview a single group ("system"/"user") instead of the whole preset."""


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
    if inspection.preset is None:
        if inspection.usable:
            # A fresh data root: the default view, not an error state.
            return PromptPresetResponse(valid=True, preset=default_preset())
        error = _inspection_error(inspection)
        # Damaged: still return the built-in default as the preset so the
        # editor repairs on top of the default content, not an empty tree.
        return PromptPresetResponse(valid=False, error=error, preset=default_preset())
    return PromptPresetResponse(valid=True, preset=inspection.preset)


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
    return PromptPresetResponse(valid=True, preset=saved)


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

    if payload.entry not in ("advance", "chat"):
        raise InvalidRequest(f"entry must be 'advance' or 'chat', got {payload.entry!r}")
    entry = payload.entry
    world_dir = None
    frozen = None
    if payload.world_id:
        info = loader.load_world(layout, payload.world_id)
        world_dir = info.path
        frozen = sources.interaction_source(
            layout,
            payload.world_id,
            info.path,
            world_name=info.identity.name,
            entry=entry,
        )

    if payload.include_group is not None and payload.include_group not in ("system", "user"):
        raise InvalidRequest(
            f"include_group must be 'system' or 'user', got {payload.include_group!r}"
        )
    effective = preset
    if payload.include_group in ("system", "user"):
        other = "user" if payload.include_group == "system" else "system"
        effective = preset.model_copy(update={other: []})
    elif payload.include_node:
        # Per-node preview: keep only the chosen subtree, in its own group, so
        # the expansion renders exactly what that node contributes.
        for group in ("system", "user"):
            found = prompt_tree_find(getattr(preset, group), payload.include_node)
            if found is not None:
                update = {g: ([found] if g == group else []) for g in ("system", "user")}
                effective = preset.model_copy(update=update)
                break
        else:
            raise InvalidRequest(f"node {payload.include_node} is not part of the stored preset")

    expansion = prompt_tree.expand(
        effective,
        entry=entry,
        source=sources.data_source(
            world_name=frozen.world_name if frozen else "",
            world_dir=world_dir,
            round_no=frozen.round_no if frozen else 1,
            narrative_path=frozen.narrative_path if frozen else "",
            player=frozen.player if frozen else None,
            conversation=frozen.conversation if frozen else (),
        ),
        trigger={"type": "continue", "text": None},
        user_text="（预览）作者消息示例",
    )
    return preset, expansion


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
        preset, expansion = await asyncio.to_thread(_expand_preview, layout, payload)
    except prompt_tree.PromptBudgetExceeded as exc:
        raise InvalidRequest(str(exc)) from None
    except loader.WorldNotFound:
        raise NotFound(
            f"world {payload.world_id} does not exist", reason="world_not_found"
        ) from None
    return PromptPreviewResponse(
        messages=expansion.messages,
        diagnostics=[PromptDiagnosticModel(**vars(d)) for d in expansion.diagnostics],
        node_stats=[
            PromptNodeStatModel(
                node_id=s.node_id,
                name=s.name,
                chars=s.chars,
                # Inline texts only matter for the per-node view; the whole
                # preset already carries them inside the messages.
                text=s.text if payload.include_node else "",
            )
            for s in expansion.node_stats
        ],
        system_chars=expansion.system_chars,
        context_chars=expansion.context_chars,
        system_warning=expansion.system_warning,
        context_warning=expansion.context_warning,
        preset_id=preset.preset_id,
        preset_hash=preset_hash(preset),
    )
