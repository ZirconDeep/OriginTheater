---
type: Plan
title: 输入级重置与编辑重发（v3 事件模型）
description: 在用户输入事件上提供「编辑并重发」——把当前线重置到该交互节点之前，再按原入口重发编辑后的文本；不新建分支。当前只读 v3，旧版本行忽略；结构化 world_update 任务已删除。
status: stable
stale_after: "2027-03-31T00:00:00Z"
---

# 当前语义（v3，2026-11-08 起）

- 编辑锚点是节点归属的交互中的首条 `user` 事件（commit 末尾 `Interaction-Id` trailer → 事件 `interaction_id`）；每个交互一个 Git 节点，节点数等于用户输入次数。没有归属的节点不可编辑（2026-12-15 修订）。
- 请求只带 `{node, text}`；服务端从原事件推导入口：`story` 走剧情生成，`director` 走导演对话。
- 玩家角色可选；入口、批准、编辑重发与引擎均无 `no_player` 门禁。
- 事件不再存储 `target`/`scope`，`approved` 不再含 `base_node`；交互性质与展示用 `target` 按内容推导。
- **结构化 `world_update` 任务已删除**，不是待确认范围：没有独立 `operation`/`paths` 编辑面，也没有 `channel=world`/`kind=world_update`。导演输入编辑后只重放文本，模型重新决定读写、整理、合并或删除。
- 读取层只认 `schema_version: 3`；旧版本行由读取层忽略，不提供兼容层。

# 背景

[M3 统一历史](/plans/m3-history.md) 把回退与分支落在每个已结束交互的 Git 节点上。早期复合记录把用户输入塞进 `chat`/`proposal`/`failed`，编辑入口必须猜输入在哪；2026-10-22 曾重建为 v2 独立事件流，2026-11-03 再由 D26 的 v3 变更集模型取代。编辑重发的「重置到输入前 + 用新输入继续」语义保持有效。

# 当前事件模型（v3）

`plot/round-XX/director.jsonl` 是 append-only 事件流，`schema_version: 3`。一个交互由共享 `interaction_id` 的事件组成。

| 事件 | 用途 |
|---|---|
| `user` | 唯一请求事实源；`channel` 为 `story` 或 `director`，携带 `kind`/`text`；首条 `user` 是编辑锚点 |
| `model_reply` | 模型逐字回复与解析调用；续行重放锚点 |
| `tool_call` / `tool_result` | 工具轨迹与结果 |
| `change_set` | 一组写入的净效果、`before_sha256`、说明与告警 |
| `approved` / `rejected` | 通过 `in_reply_to` 裁决变更集 |
| `failed` | 失败或取消 |
| `assistant` | 终止性文本回复 |

公共字段包括 `event_id`、`interaction_id`、`seq`、`at`、`round`；`user` 另带创建时记录的必填轮内 `interaction_no`（旧 v3 事件缺此字段不再合法，旧世界直接删除）。`at` 只到秒，同一交互按 `seq` 排序。

关键规则：

- AI 事件不复制用户输入，只通过 `in_reply_to` 引用；`user` 是唯一请求事实源。
- 待批准 = 未闭合交互中最新未裁决且没有更晚 `assistant`/`rejected`/`failed` 的 `change_set`；多个未闭合交互按当前取消契约结算。
- 批准不提交；交互在 `assistant`/`rejected`/`failed` 终止时一次提交全部事件与已应用内容。
- 线在生成中移动时没有可裁决方案，写 `failed(cause="node_changed")`，而不是无提案的 `rejected`。
- v1/v2 行不迁移、不双读；读取层跳过所有非 v3 行。

# 方案：编辑并重发（重置语义）

1. 内联编辑框预填原 `text`。
2. 提交后，服务端把**当前线路**重置到该输入节点的父节点，全量重建工作区。
3. 在同一世界锁内按原 `channel` 重发编辑后的输入：`story` 走剧情生成，`director` 走导演对话。
4. 返回 `202` 与刷新载荷，前端重新拉取剧情、导演线程、历史与世界状态。

关键语义：

- **重置而非分支**：当前线 ref 移回父节点，该输入及其后的节点从当前线不再可见；不创建新线路。
- **旧路径可救回**：被移出的节点仍在对象库中，清理前可在「清理历史」的不可达明细里逐条「保留为线路」；若一开始就想保留旧路径，可先用上一条记录的「从此分支」，再在新线上编辑重发。
- **原子入口**：不在客户端拆成「先回退、再发送」两次请求；所有非破坏性校验在 checkout 前完成，checkout 与启动生成在同一次锁获取内，避免回退成功但新输入未启动的半状态。
- **门禁沿用**：生成中、有待批准、脏工作区一律拒绝；待批准时先拒绝再编辑。
- **节点计数**：重置本身不产生节点；编辑后的交互在结束时产生一个节点（失败也留 `user + failed`）。
- **运行时状态**：模式与玩家指针按世界保存，不随重置变化；玩家在重置点不存在时视为未指定，不再拒绝重发。
- **通道由服务端决定**：客户端不能把导演消息伪造成剧情输入；空白剧情文本按 `continue` 重发，空白导演消息返回 `422`。
- **导演世界更新**：输入只是文本；重置后模型基于新文本重新生成变更集，旧文件操作不会作为任务参数重放。

# API

`POST /api/worlds/{id}/history/edit-input`

- 请求：`{node, text}`。
  - `node`：原 `user` 事件所在节点，必须是当前线路上的祖先节点。
  - `text`：编辑后的文本；`null` 或空串对剧情等价于 `continue`，对导演消息非法。
- 服务端：校验门禁、模式、凭据与节点；读取该节点归属交互里的 `user`（无归属或非用户输入即 `422`）；checkout 到父节点；重读玩家指针（可选）；按通道启动 `runner.generate` 或 `runner.chat`；同步返回 `202`。
- 响应：`{world, line, tip, round}`。
- 错误：节点不存在 `404`；无父节点、节点不在当前线、节点不引入可编辑输入、空导演消息 `422`；门禁 `409`（`generating` / `pending` / `workspace_dirty` / `mode_blocked`）。当前错误列表不含 `no_player`。

# 界面

- 剧情页只渲染 `channel=story` 的 `user` 事件；导演线程渲染当前 v3 事件（`user`、`model_reply`、工具轨迹、`change_set`、裁决与终止事件）。
- 所有 `user` 输入右对齐，编辑图标紧跟在输入文本之后并与首行对齐；AI 回复、变更集说明与剧情正文左对齐。输入按原样显示，不添加合成前缀。
- 编辑框预填原文；剧情输入可清空为 `continue`，导演消息不能为空；`Esc` 取消，`Ctrl/Cmd+Enter` 提交。
- 提交前用共享 `confirmEditInput` 说明破坏性重置与旧节点可救回；提交后刷新剧情、导演、历史、清理与世界状态。
- 生成中 / 待批准 / 脏工作区禁用编辑并显示原因；导演消息在沉浸模式下禁用；**未指定玩家不禁用剧情输入**。
- 待审批卡片不重复携带输入行；用户输入来自同一交互的 `user` 事件。
- 「回退到此」与「从此分支」仍只出现在用户输入节点下方，保持节点级语义；不为输入级新增独立动作。

# 边界与测试点

- 编辑最新输入：重置后立即重发；旧 AI 结果从当前线消失。
- 编辑较早输入：其后的全部记录离开当前线；剧情、世界概念与导演记录与检查点一致；继续生成形成新的第一父链。
- 被拒 / 失败的交互：同样可编辑重发；重置后待批准推导不残留。
- 导演消息产生的世界变更集：只重发新文本，模型重新决定文件操作。
- 创作模式批准节点：输入 + 变更集 + 批准一并撤销；世界概念回到输入前。
- 玩家在重置点不存在：重发仍可进行，按无玩家叙述；切回原线且实体存在时指针恢复有效。
- 门禁：生成中 / 待批准 / 脏工作区拒绝且世界与 ref 不变。
- 事件模型：一个交互一个节点；旧版本行忽略；当前事件不要求 `target`/`scope`/`base_node`。
- 容错：节点缺失、无父节点、跨线节点、损坏对象不崩溃且不误改 ref。
- 重启与复制：重置后重启保持；复制 world 目录后行为一致。
- 前端：只有用户事件显示入口；空 `continue` 可编辑为文本；提示与错误为中文；编辑完成后刷新剧情/导演/历史。

# 历史 v2 字段表（2026-10-22，仅供考古）

v2 曾使用 `user`/`assistant`/`proposal`/`approved`/`rejected`/`failed`，并允许 `channel=world`、`kind=world_update`、`operation`/`paths`。当时 `approved` 字段包括 `in_reply_to`、`target`、`scope`、`auto`、`base_node`、`files`。这些均不是当前 v3 要求；D26/D28/D30 已删除对应概念、入口与存储字段，v2 行现在整体忽略。

# 执行结果

- 2026-10-22：后端与前端按 v2 独立事件流实现编辑重发，OpenAPI 与前端类型再生成；当时 v1 不支持。
- 2026-11-03：D26 将事件升 v3，`proposal` 改为 `change_set`，决策规则转由 `engine/approval.py` 承载。
- 2026-11-04：D28 把节点粒度明确为一次用户输入一个节点，并删除结构化世界更新入口。
- 2026-11-08：D30 删除存储的 `target`/`scope` 与 `no_player`；编辑重发继续有效，玩家在重置点缺失不再阻断。
- 当前契约覆盖：`test_edit_input.py`、`test_api_runs.py`、`test_engine_loop.py`、`test_world_history.py`。

# 待确认

1. 待批准时是否提供「拒绝并重发」一体化动作；当前仍按先拒绝再编辑处理。
2. 被重置的节点目前只在二次确认与编辑框提示中说明可保留为线路，未在重置完成后主动弹出提示；如需主动提示，应避免与生成中的轮询提示竞争。

关联：[M3 统一历史](/plans/m3-history.md)、[M3 详细测试方案](/plans/m3-test-definition.md)、[生成层重做](/plans/generation-agent-loop.md)、[Key Decisions](/decisions/key-decisions.md) D21/D25/D26/D28/D30、[Glossary](/glossary.md)、[Open Questions](/open-questions.md)。
