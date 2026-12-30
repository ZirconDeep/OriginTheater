---
type: Plan
title: M2 世界状态与角色更新
description: M2 的当前 v3 语义——世界更新是导演对话中不写正文的变更集，玩家角色可选，交互性质与展示 target 按内容推导；保留 delete、概念/实体识别、批准前基态校验、世界树与玩家指针。历史设计及 2026-10-02 至 2026-10-09 执行记录附后。
status: stable
stale_after: "2027-03-31T00:00:00Z"
---

# 当前生效语义（v3）

- **世界更新**：导演对话产生的、不写本轮 `narrative.md` 的一组 `change_set`。它可以像其它变更集一样单独批准、立即应用，并继续同一交互；同一交互后续再写正文时，整轮按剧情推进提交。
- **玩家角色可选**：指定时仍把当前角色实体全文注入提示词；未指定时按世界设定自行叙述。入口、批准、编辑重发与引擎均无 `no_player` 门禁。
- **不存 `scope`/`target`**：事件只记录实际文件操作；API 的展示用 `target` 由内容推导；提交主题不再按内容推导（2026-12-15 起统一为轮号 + 交互序号 + 用户输入摘要，见 D37）。`scope` 不再是当前事件字段。
- **没有结构化世界更新任务**：`POST …/world-updates`、`world-update-v1`/`world-update-v3` 独立提示词、`operation`/`paths` 任务模型、`channel=world`、`kind=world_update` 均已删除。需要补全、修复、整理、合并或删除时，作者用自然语言在导演对话中说明。
- **只读 v3 事件**：读取层只认 `schema_version: 3`；旧版本行由读取层忽略，不提供兼容层，也不恢复旧 `proposal`。

# 当前要求

- 通过导演对话发起世界更新；创作模式每组变更集均由作者批准，批准前概念、索引与正文字节不变。
- 审批只在导演栏处理：世界状态视图不再放待审批卡片，只提示去导演栏批准或拒绝；冲突恢复与错误提示也回到导演栏。
- 保留 `delete` 工具与文件级净效果：`write`/`edit`/`delete` 按顺序合并，正文、`world.json` 与根 `index.md` 不可删除，`index.md` 可写入。
- 保留批准前 `before_sha256` 校验：生成后到批准前若触碰路径被外部改动，返回 `409 conflict(reason="stale", details.paths=[...])`，待批准保持；基态取工作区字节的内容哈希，不以文件 mtime 判断。
- 保留工作区脏检测与 `409 workspace_dirty`；2026-12-30 起通过「世界状态」页提供统一 Diff 查看、显式提交与还原入口，以及应用内创作文件编辑，见 [D38](/decisions/key-decisions.md)（`watchfiles` 监听仍留 M5）。
- 概念由 Markdown frontmatter 解析识别：非空 `type`/`title`/`description`，`type` 自由、路径不决定类别；可选 `entity` 把多份文件组成实体。角色实体至少含一个 `type: Character` 成员。
- 世界状态视图支持作者在线编辑/新建/删除创作文件并显式提交（见 [D38](/decisions/key-decisions.md)）；玩家指针存运行时 `data/state/players.json`，按世界保存、不随世界目录复制；指定/清除不产生叙事节点。
- 破坏性世界更新不自动创建安全分支，以审批门禁、基态校验与 Git 历史兜底；用户可见回退/分支由 M3 提供。

# 当前数据与提示词

## v3 事件

`plot/round-XX/director.jsonl` 是 append-only 事件流。当前事件类型为 `user`、`model_reply`、`tool_call`、`tool_result`、`change_set`、`approved`、`rejected`、`failed`、`assistant`、`manual_edit`；公共字段包括 `event_id`、`interaction_id`、`seq`、`at`、`round` 与 `schema_version: 3`；`user` 另带交互创建时记录的 `interaction_no`。

- `user` 只用于当前入口：剧情为 `channel=story`，导演对话为 `channel=director`；不存在 `channel=world`。
- `change_set` 保存有序操作、每路径净效果、`before_sha256`、说明文字与告警；不保存 `scope`/`target`。
- `approved`/`rejected` 通过 `in_reply_to` 引用变更集；不保存 `base_node`、`scope` 或 `target`。
- 待批准 = 未闭合交互中最新未裁决且没有更晚终止事件的 `change_set`；终止事件为 `assistant`、`rejected`、`failed`。

## 玩家指针

```json
{ "schema_version": 1, "players": { "<world_id>": "<entity_id>" } }
```

缺失、损坏、版本不支持或指针悬空时视为未指定并告警，不阻止应用启动；玩家可选，不再返回 `no_player`。

## 提示词

世界更新与剧情推进共用 M4 的树形预设与 `advance`/`chat` 入口，不存在独立 `world-update-*` 模板。导演对话规则要求模型按作者自然语言决定读、写、整理、合并或删除；未指定玩家时明确「按世界设定自行叙述」。

# 当前 API 与模块

- `POST/GET /worlds/{id}/director/messages`：发起导演对话、读取统一线程；有待批准变更集时返回 `409 pending`。
- `POST /worlds/{id}/generations`：剧情推进/继续；不再要求玩家角色。
- `POST /worlds/{id}/change-sets/{id}/approve|reject`：批准即应用并继续（202），拒绝结束交互（200）。
- `POST /worlds/{id}/interactions/current/cancel`、`GET /worlds/{id}/run`：取消与运行状态。
- `GET /worlds/{id}/tree`：只读世界树；`POST /worlds/{id}/player`：指定或清除玩家角色。
- `POST /worlds/{id}/history/edit-input`：编辑重发；导演输入只重放文本，模型重新决定变更集内容。

当前实现分别由 `server/world/events/`（v3 事件与读取）、`server/world/files.py`（工具与概念/实体）、`server/world/effects.py`（变更集应用与终止提交）、`server/engine/generation.py`（循环）、`server/engine/approval.py`（批准/拒绝/基态校验）、`server/interface/flow.py`（入口编排）、`server/api/runs.py`/`director.py`/`worlds.py`（端点）与 `server/runtime/players.py`（玩家指针）承担。M4 接入后，提示词装配由 `runtime/presets.py` 与 `llm/prompt_tree.py` 承担。

# 当前测试与验收

当前覆盖主要在 `test_api_world_state.py`、`test_api_runs.py`、`test_engine_loop.py`、`test_world_files.py`、`test_world_effects.py`、`test_world_history.py`、`test_runtime_players.py` 与 `test_llm.py`；导演对话路径另由 `test_edit_input.py` 锁定编辑重发。

验收：

1. 导演对话提出只改世界的变更集，批准前世界不变；批准后文件效果正确，同一交互可继续。
2. 未指定玩家仍可推进与维护世界；指定/切换/清除玩家只更新运行时指针。
3. `delete` 与合并的净效果、允许集、Git 历史可恢复性正确；`stale` 与脏工作区错误不改变世界。
4. 世界树只读，坏 frontmatter 仍列出并标记；重启与仅复制 world 目录后行为一致。
5. v3-only reader 忽略旧版本行；不存在结构化 `/world-updates`、`world_update` 任务、`no_player` 或存储的 `scope`/`target` 契约。

执行矩阵：`uv run pytest -q`、`uv run ruff check server`、`npm --prefix web run lint`、`npm --prefix web run build`；真实模型按需验证导演对话中的世界整理、合并、删除与 NPC 沉淀。

# 历史设计（2026-10-01 至 2026-10-22，已被 D26/D28/D30 取代）

以下内容只保留决策演进，不再作为当前实现要求：

- 2026-10-01 的 M2-D1–M2-D11 曾把世界更新建模为 `target=world`、`approved.scope`、玩家必选（`no_player`）与独立世界更新方案；这些存储字段和门禁已删除。
- 2026-10-02 术语统一曾引入 `world-update-v1`、`POST …/world-updates` 与 `input.type=world_update`；2026-10-22 的 v2 事件流又改为 `channel=world`、`kind=world_update` 与 `operation`/`paths`。D28 已删除整条结构化入口。
- 2026-11-03 D26 用 v3 `change_set` 取代 `proposal`；2026-11-04 D28 删除结构化世界更新入口；2026-11-08 D30 删除存储的 `scope`/`target` 与 `no_player`。
- 初稿的重生成还原集、受管路径按 scope 过滤、旧 v2 记录兼容等规则均已随对应功能删除；当前只保留 delete、基态哈希、脏树策略、概念/实体与玩家指针等仍有效能力。

# 历史执行结果（2026-10-02 至 2026-10-09）

按当时的 W0–W7 计划实施，每个工作包经 code-reviewer 与 code-simplifier 评审；下列术语描述当时交付，不代表当前 v3 模型：

- W0：M2 详细测试方案按需求与规格先行定稿。
- W2：`delete` 工具 schema/映射、`world-update-v1`、`advance-v2`/`chat-v1` 更新与玩家全文注入；独立世界更新提示词后来随 D28 删除。
- W1：概念级删除允许集、按 `op` 的净效果合并、基态哈希、交互提交脏树策略与工作区脏检测；当时的 scope 过滤后来随 D30 删除。
- W3：世界更新任务与识别、基态哈希采集、提交前缀与玩家注入；当时的 `no_player` 门禁后来删除，任务分类现由导演对话与变更集内容承担。
- W4：`players.json` 原子读写、损坏保护与写锁；指针保留，必选门禁删除。原计划的「工作区改动列举与丢弃」按 M2-D10 取消，残留助手随后清理。
- W5：tree/player 与世界更新端点、批准冲突校验、范围契约和类型再生成；世界更新端点后来删除，tree/player 与 stale/workspace_dirty 契约保留。
- 2026-10-09 修订：概念识别改为解析驱动，引入 `entity` 分组与 `scan_tree`，删除 `kind` 透传；该修订仍有效。
- W6：世界状态中间栏两栏视图、角色指定、冲突提示与导演对话界面；2026-10-08、2026-10-12 的布局迭代以「状态/历史视图不保留导演栏」为最终态。
- W7：当时的契约与端到端套件覆盖记录、delete/合并、陈旧、旧记录、玩家与端点门禁；该套件后来删除，当前覆盖见上节。
- 2026-10-04 收尾审计：审批收紧为只在导演栏处理，补齐玩家指针与切换门禁；当时「未指定玩家时禁用剧情输入」的界面规则已随 D30 删除。

当时验证：后端 `pytest`、`uv run ruff check server` 全绿；前端 `npm --prefix web run lint` 与 `npm --prefix web run build` 通过。

# 风险与未决

- 世界更新可能大范围改写或误删概念：审批门禁、基态哈希与 Git 历史共同兜底。
- 外部编辑现已支持统一 Diff 查看、显式提交与还原（见 D38）；实时文件监听（`watchfiles`）与自动合并留 M5。
- 玩家可选后，模型可能写第三人称或自造主角；作者可通过导演对话与玩家指针纠正。
- 玩家指针不随世界复制：迁移后需重新指定。
- 大范围整理仍可能超出上下文预算；真实模型遵循度按需采样，不加入隐式兜底。

关联：[MVP Stages](/plans/mvp-stages.md)、[生成层重做](/plans/generation-agent-loop.md)、[输入级重置与编辑重发](/plans/input-checkpoints.md)、[M2 详细测试方案](/plans/m2-test-definition.md)、[M1.5 导演对话](/plans/director-chat.md)、[Key Decisions](/decisions/key-decisions.md) D18/D26/D28/D30、[World Bundle Structure](/conventions/world-bundle-structure.md)、[Glossary](/glossary.md)、[Index](/index.md)。
