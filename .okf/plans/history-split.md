---
type: Plan
title: 历史推导模块拆分
description: 把 server/world/history.py 拆成事件词汇、日志状态推导、节点归属、界面投影，删除兼容门面并更新全部调用方。
status: stable
stale_after: "2027-06-15T00:00:00Z"
---

# 背景

`server/world/history.py` 现在是单体：593 行、26 个自有符号，还转发 46 个来自 events / world_file 的名字（构造器、常量、`applied_hashes`、`utc_now_iso` 等）。全仓 19 个生产文件、18 个 `test_*.py` 与 `support.py` 使用 `history`，共 38 个文件；约 530 处 `history.` 访问中约 373 处只是取转发名。

`history.py` 混着四件事：事件词汇转发；运行状态与已应用净效果推导；交互 ID 到节点归属；对话/剧情/历史图投影。纯状态函数与磁盘扫描、Git 读取、线程缓存同处一文件。`events/interactions.py` 也声称纯函数却包含 `ordered_events(world_dir)` 磁盘读取。拆分只是结构整理，不改行为、事件 schema、提交主题或节点归属规则。需要纠正一个误读：纯推导只被真实世界夹具间接覆盖并不成立——状态与编号推导是不碰磁盘的纯函数，`test_world_history.py` 的纯推导用例早已直接调用它们。`history.py` 真正的问题是兼任事件词汇的转发入口，大量引用只是绕道取构造器、常量等转发名，拆分解决的是这个转发层。

# 目标模块

保留 `server/world/events/` 作为唯一事件入口，新增三个模块，删除 `history.py`，不留兼容 façade / 别名：

- `server/world/events/`：构造器、常量、校验、读取与解析缓存、只处理事件序列的 helper。`events/__init__.py` 在现有 `__all__` 上补 18 个事件/通道/kind 常量：`USER`、`MODEL_REPLY`、`TOOL_CALL`、`TOOL_RESULT`、`CHANGE_SET`、`APPROVED`、`REJECTED`、`FAILED`、`ASSISTANT`、`DECISIONS`、`TERMINALS`、`CHANNEL_STORY`、`CHANNEL_DIRECTOR`、`CHANNELS`、`KIND_PLAYER_ACTION`、`KIND_CONTINUE`、`KIND_MESSAGE`、`STORY_KINDS`；`SCHEMA_VERSION` / `EVENT_KEY` / `EVENT_TYPES` / `REQUIRED_FIELDS` / `parse_event_lines` 不扩成包级 API。当前 `history.py` 顶部的交互生命周期/终态说明迁到 `events/__init__.py`。
- `server/world/events/reader.py`：`ordered_events(world_dir)` 从 `events/interactions.py` 移到 `iter_round_events` 旁（函数内延迟导入 `round_events_cached`，避免 cache ↔ reader 初始化环），仍经 `events.__init__` 导出；`events/interactions.py` 只留 `first_user_of` / `group_interactions` / `terminal_event` / `undecided_change_set` 等纯序列 helper，移除 `rounds`、cache 和 `iter_round_events` 再导出。
- `server/world/log_state.py`：`OpenInteraction`、`PendingChangeSet`、`RunStatus`、`find_interaction`、`_open_from`、`abandoned_interactions`、`open_interaction`、`status_snapshot`、`pending_change_set`、`next_seq`、`next_interaction_no`、`approved_change_sets`、`applied_net_effect`、`applied_workspace`。依赖 events / rounds / paths；不再持有 `_round_events_cached` 私有别名，改用公共 `events.round_events_cached`。
- `server/world/attribution.py`：`_InteractionNodesCache`、`_NODE_CACHE`、`_NODE_CACHE_LOCK`、`interaction_nodes`、`input_nodes`。缓存保持模块私有；依赖 events、git、node_link、`WorldCorrupt`、`DEFAULT_LINE`。
- `server/world/views.py`：`read_conversation`、`_event_text`、`chat_exchanges`、`round_entries`、`_interaction_status`、`GraphNode`、`WorldGraph`、`graph`、`branches`。依赖 events、git、rounds、paths；不依赖 `log_state` / `attribution`。
- `utc_now_iso` 唯一调用方 `engine/interaction.py` 改从 `world_file` 导入；事件构造器与常量从 `server.world.events` 导入；`FileOp` / `AppOwned` 来自 `events`；状态函数来自 `log_state`；归属函数来自 `attribution`；投影函数来自 `views`。
- 依赖单向：`views → events/git/rounds`，`attribution → events/git/node_link`，`log_state → events/rounds`；没有任何新 `__init__` 再导出包或新抽象层。

# 调用方映射（迁移时按符号分派）

- 只用 `events`：`api/director.py`、`api/runs.py`、`engine/interaction.py`（另改 `world_file.utc_now_iso`）、`engine/messages.py`、`engine/terminal.py`、`engine/tool_calls.py`。
- 只用 `log_state`：`app.py`、`engine/assembly.py`、`world/commit.py`。
- 只用 `views`：`api/history.py`、`api/narrative.py`。
- `log_state` + `views`：`engine/sources.py`。
- `attribution` + `views`：`plugins/host.py`。
- `events` + `log_state`：`engine/approval.py`、`engine/generation.py`、`engine/session.py`、`engine/staging.py`、`world/effects.py`。
- 四者都用：`interface/flow.py`。
- 测试与 `server/tests/support.py` 共 19 个文件同步改导入；不得通过 `history` 或新增 re-export 逃避。`api/director.py` 不导入 `views`，`api/*` 没有直接使用 `log_state`。
- 保持 `round_entries(..., nodes=...)`、`interaction_nodes`、`input_nodes` 等公开签名与语义不变；`views._interaction_status` 继续作为展示状态 helper 留在 `views`，不强行搬入 `log_state`。

# 测试与边界

- 全量测试改导入作为行为守护；`test_world_history.py` 的纯推导用例改为从 `log_state` 直接导入。
- 补 `log_state._open_from`（跳过无 user / 已终止，多个开放项按 `(number, at)` 取最新）、`log_state.approved_change_sets`（批准以 `in_reply_to` 关联 `change_set.event_id`）、`views._interaction_status`（assistant/rejected/failed cancelled/普通 failed/pending/approved/running 分支）的直接单测；保留现有 `round_entries` 状态测试。
- 边界守护用 AST 与文件存在性：无 `server/world/history.py`，无 `from server.world import history` 或 `from server.world.history` 导入；`events/interactions.py` 不导入 cache/rounds/iter_round_events；`ordered_events` 只由 `events.reader` 定义并由 `events` 导出；`_round_events_cached` 不存在。不要做宽泛的 `history` 词扫描（`api/history.py`、`/history` 路由与旧提交日志是合法的）。
- 后端全量 `pytest`、`ruff check .`；前端跑 `oxlint`、`vite build`、`node --test`（无功能改动，仅回归）。
- 需同步的当前语义/源码说明至少包括：`.okf/architecture/module-relationships.md`（删除 history façade 说法）、`.okf/open-questions.md`、`.okf/plans/{interaction-numbering,m3-history,generation-agent-loop,node-identity,m4-prompt-tree,plugin-system}.md` 中写 `history` 模块/函数的现行描述；`events/__init__.py`、`events/interactions.py`、`world/effects.py` 的旧 docstring；本计划页加入 `.okf/plans/index.md`。

# 结果（2026-12-16）

已实现：`events/` 接收事件词汇与 `ordered_events`（移至 `reader.py`），新增 `server/world/log_state.py`、`attribution.py`、`views.py`，删除 `server/world/history.py` 与全部历史转发/私有 `_round_events_cached` 别名；全仓 38 个调用文件改为 `events`/`log_state`/`attribution`/`views` 导入。新增 `test_module_boundaries.py`（含 `ordered_events` 唯一定义、`events` 导出与 `attribution` 依赖方向断言）及 `log_state._open_from`、`approved_change_sets`、`views._interaction_status` 的直接单测。

关联：[节点身份与历史推导](/plans/node-identity.md)、[交互序号与提交主题](/plans/interaction-numbering.md)、[Module Relationships](/architecture/module-relationships.md)。
