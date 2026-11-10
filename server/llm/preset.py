"""Prompt preset document model, built-in content and stable fingerprint.

This module is storage-agnostic. ``runtime.presets`` owns the JSON file
lifecycle; the llm layer owns what a preset means and how it is rendered.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from server.llm import prompts

PRESET_SCHEMA_VERSION = 1
DEFAULT_TOTAL_BUDGET = 16000
VARIABLE_RE = re.compile(r"\{\{\s*([a-zA-Z][\w.]*)\s*(:[^{}]*)?\s*\}\}")

Entry = Literal["advance", "chat", "both"]


def _new_id() -> str:
    return str(uuid.uuid4())


class PresetNode(BaseModel):
    """One node of the preset tree.

    ``text`` is None for group nodes and the node text for leaves. A group
    may carry an empty children list: it simply renders nothing until nodes
    are dragged in, which keeps mid-edit saves possible.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=_new_id, min_length=1)
    name: str = Field(min_length=1)
    enabled: bool = True
    entries: Entry = "both"
    text: str | None = None
    children: list[PresetNode] | None = None
    budget: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _validate_shape(self) -> PresetNode:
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
        return self

    def iter_ids(self):
        yield self.id
        for child in self.children or []:
            yield from child.iter_ids()


class PromptPreset(BaseModel):
    """The whole preset document."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = PRESET_SCHEMA_VERSION
    preset_id: str = Field(default_factory=_new_id, min_length=1)
    total_budget: int | None = Field(default=DEFAULT_TOTAL_BUDGET, gt=0)
    system: list[PresetNode] = Field(default_factory=list)
    user: list[PresetNode] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_ids(self) -> PromptPreset:
        seen: set[str] = set()
        for node in (*self.system, *self.user):
            for node_id in node.iter_ids():
                if node_id in seen:
                    raise ValueError(f"duplicate node id {node_id!r}")
                seen.add(node_id)
        return self


def _build_default_preset() -> PromptPreset:
    def node(name: str, entries: Entry, text: str) -> PresetNode:
        return PresetNode(name=name, entries=entries, text=text)

    system = [
        node(
            "导演人格",
            "both",
            "你是这个世界的叙事导演，负责推进剧情并维护世界状态。\n\n"
            "你可以分多轮完成一次工作：先查看世界，再修改，再核对。",
        ),
        node(
            "写作要求",
            "advance",
            "写作要求：\n"
            "- 正文是给玩家阅读的叙事文本，使用与用户输入一致的语言；不解释、不点评；\n"
            "  缺信息时自行决定并写进正文，不要停下来向作者提问。\n"
            "- 世界状态只沉淀重要、长期有效的事实（角色、设定、事件）；"
            "普通对白与临时细节只留在正文。\n"
            "- 正文固定写入 {{round.narrative_path}}；index.md 只在概念增删时同步更新；"
            "不得改动 world.json。\n"
            "- 已有概念优先用 edit 局部修改；新概念或整体重写用 write；删除概念用 delete；\n"
            "  合并概念时先写目标概念、再删除来源概念；不要改动未列出的文件。",
        ),
        node(
            "对话规则",
            "chat",
            "对话规则：\n"
            "- 讨论、回答与建议是默认回复方式：直接输出文字，不改变世界。\n"
            "- 想向作者确认细节时直接写在文字里；本轮会结束，作者回复后开始新的一轮。\n"
            "- 只有当作者明确要求推进剧情或维护世界状态时，才调用写入工具。\n"
            "- 推进剧情：变更集必须包含对 {{round.narrative_path}} 的一次 write。\n"
            "- 维护世界状态（补全/修复/整理/合并/删除概念）：变更集只改世界状态、不含正文；\n"
            "  删除概念用 delete；合并概念时先写目标概念、再删除来源概念；"
            "概念增删时同步更新 index.md。\n"
            "- 世界状态只沉淀重要、长期有效的事实（角色、设定、事件）；"
            "普通对白与临时细节只留在正文。\n"
            "- 正文固定写入 {{round.narrative_path}}；不得改动 world.json。\n"
            "- 已有概念优先用 edit 局部修改；新概念或整体重写用 write；"
            "不要改动未列出的文件。",
        ),
        node("概念规则", "both", prompts.CONCEPT_RULES),
    ]
    user = [
        node("玩家角色", "both", "{{player}}"),
        node("最近正文", "both", "最近正文：\n{{plot.recent}}"),
        node("已沉淀概念", "both", "已沉淀概念：\n{{concepts}}"),
        node(
            "创作模式说明",
            "chat",
            "当前是创作模式：方案在作者批准后才会生效。\n"
            "当前没有待审批变更集。作者明确要求推进时，提交一组含 "
            "{{round.narrative_path}} 的变更集：一组就是一个变更集，"
            "批准后你还可以继续修改；提交前可以先写说明文字。\n"
            "作者要求维护世界状态时（补全/修复/整理/合并/删除概念），"
            "提交只改世界状态的写入（不含正文），同样可以先写说明文字。",
        ),
        node("最近对话", "chat", "最近对话：\n{{chat.recent}}"),
    ]
    return PromptPreset(system=system, user=user)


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
            strip_ids(node.get("children") or [])

    strip_ids(payload["system"])
    strip_ids(payload["user"])
    payload["total_budget"] = preset.total_budget
    return payload


def preset_hash(preset: PromptPreset) -> str:
    """A stable fingerprint of the preset content, independent of node ids."""
    payload = json.dumps(_normalized_payload(preset), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
