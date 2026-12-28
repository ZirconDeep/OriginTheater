"""Prompt preset document model, built-in content and stable fingerprint.

This module is storage-agnostic. ``runtime.presets`` owns the JSON file
lifecycle; the llm layer owns what a preset means and how it is rendered.

Schema v2 splits the prompt into three stable regions: ``system`` (static
rules), ``context`` (world snapshot data, formerly ``user``) and a single
engine-owned ``history`` node.  Entry filtering (``entries``) is gone: there is
one director generation entry, and the current mode is a dynamic value in the
current input tail.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from server.llm import prompts

PRESET_SCHEMA_VERSION = 2
DEFAULT_TOTAL_BUDGET: int | None = None
DEFAULT_HISTORY_BUDGET: int | None = None
DEFAULT_ALLOW_DIRECTOR_LOG: bool = False
DEFAULT_HISTORY_NAME = "本轮历史"
TOOL_RULES_KIND = "tool_rules"
DEFAULT_TOOL_RULES_NAME = "工具规则"
VARIABLE_RE = re.compile(r"\{\{\s*([a-zA-Z][\w.]*)\s*(:[^{}]*)?\s*\}\}")


def _new_id() -> str:
    return str(uuid.uuid4())


class PresetNode(BaseModel):
    """One node of the preset tree.

    ``text`` is None for group nodes and the node text for leaves. A group
    may carry an empty children list: it simply renders nothing until nodes
    are dragged in, which keeps mid-edit saves possible. A ``tool_rules``
    node represents the engine-owned tool rules inside ``system``: its
    position can be changed, while its content, enabled state and budget
    remain locked to the engine.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=_new_id, min_length=1)
    name: str = Field(min_length=1)
    kind: Literal["node", "tool_rules"] = "node"
    enabled: bool = True
    text: str | None = None
    children: list[PresetNode] | None = None
    budget: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _validate_shape(self) -> PresetNode:
        if self.kind == TOOL_RULES_KIND:
            if self.text is None:
                raise ValueError("tool_rules node must be a leaf, not a group")
            if self.text != "":
                raise ValueError("tool_rules node text must be empty")
            if self.children is not None:
                raise ValueError("tool_rules node must not have children")
            if not self.enabled:
                raise ValueError("tool_rules node must remain enabled")
            if self.budget is not None:
                raise ValueError("tool_rules node must not set a budget")
            return self
        if self.text is None:
            if self.children is None:
                self.children = []
        elif self.children:
            raise ValueError("a leaf node must not have children")
        elif (
            sum(
                1
                for match in VARIABLE_RE.finditer(self.text)
                if match.group(1) + (match.group(2) or "") == "chat.recent"
            )
            > 1
        ):
            raise ValueError("a node may reference {{chat.recent}} at most once")
        elif (
            sum(1 for match in VARIABLE_RE.finditer(self.text) if match.group(1) == "plot.recent")
            > 1
        ):
            raise ValueError("a node may reference {{plot.recent}} at most once")
        return self

    def iter_ids(self):
        yield self.id
        for child in self.children or []:
            yield from child.iter_ids()

    def contains_tool_rules(self) -> bool:
        if self.kind == TOOL_RULES_KIND:
            return True
        return any(child.contains_tool_rules() for child in self.children or [])


class HistoryNode(BaseModel):
    """The single engine-owned history block of the preset.

    It has no template and no children: the engine projects completed
    interactions of the current round from the event log. ``budget`` is a
    character budget over the compact JSON serialisation of each message
    (``None`` = unlimited); the ephemeral eviction note is not counted.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=_new_id, min_length=1)
    name: str = Field(default=DEFAULT_HISTORY_NAME, min_length=1)
    enabled: bool = True
    budget: int | None = Field(default=DEFAULT_HISTORY_BUDGET, gt=0)
    allow_director_log: bool = DEFAULT_ALLOW_DIRECTOR_LOG

    def iter_ids(self):
        yield self.id


class PromptPreset(BaseModel):
    """The whole preset document."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[2] = PRESET_SCHEMA_VERSION
    preset_id: str = Field(default_factory=_new_id, min_length=1)
    total_budget: int | None = Field(default=DEFAULT_TOTAL_BUDGET, gt=0)
    system: list[PresetNode] = Field(default_factory=list)
    context: list[PresetNode] = Field(default_factory=list)
    history: HistoryNode = Field(default_factory=HistoryNode)

    @model_validator(mode="after")
    def _validate_ids(self) -> PromptPreset:
        seen: set[str] = set()
        for node in (*self.system, *self.context, self.history):
            for node_id in node.iter_ids():
                if node_id in seen:
                    raise ValueError(f"duplicate node id {node_id!r}")
                seen.add(node_id)

        def count_tool_rules(nodes: list[PresetNode]) -> int:
            total = 0
            for node in nodes:
                if node.kind == TOOL_RULES_KIND:
                    total += 1
                total += count_tool_rules(node.children or [])
            return total

        def check_budgeted_ancestors(nodes: list[PresetNode]) -> None:
            for node in nodes:
                if node.text is None and node.budget is not None and node.contains_tool_rules():
                    raise ValueError("a group containing tool_rules must not set a budget")
                check_budgeted_ancestors(node.children or [])

        if count_tool_rules(self.context) > 0:
            raise ValueError("tool_rules node is only allowed in system")
        if count_tool_rules(self.system) > 1:
            raise ValueError("system may contain at most one tool_rules node")
        check_budgeted_ancestors(self.system)
        return self


def _build_default_preset() -> PromptPreset:
    def node(name: str, text: str) -> PresetNode:
        return PresetNode(name=name, text=text)

    system = [
        node(
            "导演人格",
            "你是这个世界的叙事导演，负责推进剧情并维护世界状态。\n\n"
            "你可以分多轮完成一次工作：先查看世界，再修改，再核对。",
        ),
        node(
            "导演规则",
            "导演规则：\n"
            "- 讨论、回答与建议是默认回复方式：直接输出文字，不改变世界；"
            "当前模式规则要求推进剧情时除外。\n"
            "- 创作模式讨论中想向作者确认细节时直接写在文字里，作者回复后继续；"
            "进入推进剧情撰写正文时，正文是给玩家阅读的叙事文本，使用与用户输入一致的语言，"
            "不解释、不点评，缺信息时自行决定并写进正文。\n"
            "- 维护世界状态（补全/修复/整理/合并/删除概念）时，变更集只改世界状态、不含正文；"
            "删除概念用 delete；合并概念时先写目标概念、再删除来源概念；"
            "概念增删或目录调整时同步更新对应层级的 index.md。\n"
            "- 世界状态只沉淀重要、长期有效的事实（角色、设定、事件）；"
            "普通对白与临时细节只留在正文。\n"
            "- 正文固定写入 {{round.narrative_path}}；不得改动 world.json。\n"
            "- 已有概念优先用 edit 局部修改；新概念或整体重写用 write；"
            "不要改动未列出的文件。\n"
            "- 世界快照是轮初资料，当前世界文件以实时 read 与工具结果为准。",
        ),
        node(
            "模式规则",
            "模式规则：\n"
            "- 创作模式：只有作者明确要求推进剧情或维护世界状态时才调用写入工具。"
            "方案在作者批准后才会生效；当前没有待审批变更集时，提交一组变更集等待批准，"
            "提交前可以先写说明文字；批准后可以继续修改。"
            "推进剧情的变更集必须包含对 {{round.narrative_path}} 的一次 write。\n"
            "- 沉浸模式：剧情页输入自动触发本次导演交互，本次输入即要求推进剧情："
            "变更集必须包含对 {{round.narrative_path}} 的一次 write；"
            "写入会自动应用，无需等待作者批准。\n"
            "- 当前模式与玩家行动只是本次输入提供的事实，按对应模式规则行事。",
        ),
        node("概念规则", prompts.CONCEPT_RULES),
        PresetNode(name=DEFAULT_TOOL_RULES_NAME, kind=TOOL_RULES_KIND, text=""),
    ]
    context = [node("最近正文", "最近正文：\n{{plot.recent:8}}")]
    return PromptPreset(system=system, context=context, history=HistoryNode())


_DEFAULT_PRESET = _build_default_preset()


def default_preset() -> PromptPreset:
    """An independent copy of the default, with stable ids within this process."""
    return _DEFAULT_PRESET.model_copy(deep=True)


def _normalized_payload(preset: PromptPreset) -> dict:
    """The preset as canonical data: budgets always explicit, ids stripped."""
    payload = json.loads(json.dumps(preset.model_dump(mode="json", exclude_none=True)))
    payload.pop("preset_id", None)

    def strip_ids(nodes):
        for node in nodes:
            node.pop("id", None)
            if node.get("kind") == "node":
                node.pop("kind", None)
            strip_ids(node.get("children") or [])

    strip_ids(payload.get("system", []))
    strip_ids(payload.get("context", []))
    payload["total_budget"] = preset.total_budget
    history = payload.setdefault("history", {})
    history.pop("id", None)
    history["budget"] = preset.history.budget
    return payload


def preset_hash(preset: PromptPreset) -> str:
    """A stable fingerprint of the preset content, independent of node ids."""
    payload = json.dumps(_normalized_payload(preset), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def preset_uses_variable(preset: PromptPreset, name: str) -> bool:
    """Whether any enabled node in ``system`` or ``context`` references ``name``."""

    def walk(nodes: list[PresetNode]) -> bool:
        for node in nodes:
            if not node.enabled or node.kind == TOOL_RULES_KIND:
                continue
            if node.text is not None:
                for match in VARIABLE_RE.finditer(node.text):
                    arg = match.group(2)
                    full = match.group(1) + (":" + arg[1:].strip() if arg else "")
                    if full == name or (":" not in name and match.group(1) == name):
                        return True
            elif walk(node.children or []):
                return True
        return False

    return walk(preset.system) or walk(preset.context)
