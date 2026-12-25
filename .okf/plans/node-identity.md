---
type: Plan
title: 节点身份与历史推导
description: 用提交附加行 Interaction-Id 建立提交与交互的唯一关联，删除节点展示元数据与逐行归属反推；不兼容旧实现。
status: stable
stale_after: "2027-06-15T00:00:00Z"
---

# 背景

现在的节点有两个互相独立的问题：

- 节点展示元数据（`category` / `round` / `action`）由提交主题前缀和变更路径推导，只供历史图显示；它把给人看的主题当成了机器数据。
- 事件属于哪个提交，由 `event_nodes` 逐提交统计日志新增行数反推。改写、删除并重建已提交日志后归属会静默指向旧提交；这条归属又支撑编辑重发、剧情轮与导演线程的节点、插件按轮取事实。

事件本身已经带有 `interaction_id`。一次交互的全部事件共享它，而一次交互只产生一个提交（D26/D28）。因此提交只需要携带同一个 ID，归属就不必再 diff 日志或 blame。

用户已裁定：**不需要兼容旧实现**。不保留主题/路径分类回退，也不保留逐行计数或 blame 回退。

# 决定

## N1 提交只多一行 `Interaction-Id`

提交消息保留现有主题作为给人看的文字，并在末尾追加一个独立的 trailer 段落：

```text
round-01: advance

Interaction-Id: <interaction_id>
```

**格式固定**：

- 键区分大小写，只认消息末尾的 trailer 段落；该段必须恰好只有一行 `Interaction-Id: <值>`。正文里出现的同名字样不算。
- 值固定为 32 位小写 ASCII 十六进制（`new_interaction_id()` 的格式）。写入前校验，不合法就拒绝提交，避免换行注入。
- 不写轮号、类别、动作、事件类型或哈希。提交哈希在提交后才产生，不需要提前知道，也不写进日志。
- 不新增节点记录文件、Git notes 或清单。

**在真正写 commit 的地方强制**：`effects.finalize_interaction` 是唯一的提交写入函数，统一在这里由 `records` 生成带 trailer 的 commit 消息；`commit.subject_of` 只产生主题，不能再传出可任意绕过的完整消息，底层测试也走同一规则。写前要求：

- `records` 非空、每条都带同一个合法 `interaction_id`；缺 ID 或同组 ID 不一致时拒绝提交，日志、工作区与 ref 都不变。
- 该交互在当前轮日志中存在且尚未有终止事件；若已终止（例如提交已实际落盘后的重试），不再写第二条提交，避免同一 ID 出现两个节点。

`Interaction-Id` 的编码、解析、校验放在一个不依赖其他 world 模块的纯函数叶子模块（`server/world/node_link.py`）里，由写入方和归属读取共用；不在 commit.py 中定义（commit.py 已依赖 effects，会成环）。

## N2 事件到节点只按 `interaction_id` 查找

用 `interaction_nodes(world_dir) -> dict[str, str]` 取代 `event_nodes`：

- 只看当前线路的第一父链，从完整 commit message（不是 `git.CommitInfo` 里只取首行的 `subject`）读取 `Interaction-Id`，建立 `interaction_id → commit sha`。
- 读取事件时直接取事件自己的 `interaction_id` 查表；未提交交互查不到就是 `None`。
- 删除 `event_nodes` 的按轮列表、行号索引、`_NodeCursor`、`_attribute_commits`、`_count_event_bytes`、`_blob_bytes` 及相关的 `Branch`/`Blob`/`parse_event_lines` 引用；不再读日志 blob 推断归属。
- **重复与非法**：同一 ID 出现在多个提交（历史被手工复制等）时该 ID 整体不归属，不取最新或第一个；无附加行、值不合法、同一提交多条附加行的同理。没有主题/路径/行数兜底。
- 缓存沿用进程内锁，只按世界保存 `(line, tip, mapping)`：同一 tip 复用；未命中时（新提交、回退、切线路、强制重置、同名分支重建）沿当前线路第一父链重建。不再保存字节或行数状态。
- 调用方统一取 `event["interaction_id"]` 查映射：`input_nodes`、`round_story_flow`（`input` 与正文项都按产生它的交互 ID）、`views.director_thread` / `flow.story`、`api.narrative.read_rounds`（参数从 `nodes_by_round` 改为交互映射）、`plugins.host._round_facts`。未归属时 `node=None`，交互仍存在时 `interaction_id` 保持原值；`input_nodes` 只返回有归属的用户输入。
- Git 历史图仍照常列出所有提交（含人工提交），只是没有节点归属、不可作为输入编辑锚点、插入插件按轮事实时 `commit_hash=None`。

## N3 删除节点展示元数据

删除 `NodeMeta`、`_path_meta`、`node_meta`、类别常量与路径正则，以及：

- `GraphNode` 与 `HistoryNodePayload` 的 `category`、`round`、`action`；
- 历史图接口与生成的 TypeScript 类型里的对应字段（其它 payload 的同名字段不动）；
- 前端 `categoryLabel`、依赖 `node.category` 的 `cat` class 与动作文字。

节点标签与详情标题直接使用已有的 `subject`，空主题才退回短 sha。把 `subject || short` 提成可单测的纯 helper；标签加最大宽度和省略号（历史树列宽固定 132px，长主题不能溢出），详情标题已经是 subject 后不再重复显示同一个 subject 段落。保留 `sha`、`short`、`subject`、`at`、`parents`、`tips`、`branch_point`；`parents` 来自提交，`tips` / `branch_point` 从分支引用和提交图计算，仍只在读取时派生，`subject` 只显示不做分类。

## N4 `history.py` 拆分（2026-12-16 已作为独立后续完成）

模块拆分、删除转发门面和全仓导入迁移是独立的结构整理，不是修好节点归属的前提。本轮当时保留 `history.py`；其后按 [历史推导模块拆分](/plans/history-split.md) 拆为 `events/`、`log_state.py`、`attribution.py`、`views.py` 并删除门面。

# 范围

做：以上 N1–N3、其调用方与测试迁移、OKF 对应语义更新。不做：旧格式迁移与回退；blame；Git notes / 清单；改事件 schema；改交互粒度或一次交互一个节点的规则；SSE/轮询；历史图布局（只给标签加截断与换文案）；模块拆分与导入整理。

旧世界不迁移：没有 `Interaction-Id` 的提交仍会在历史图里，但不再有节点归属，也不能编辑其输入；不加“找不到就猜”的兼容分支。

# 测试与验收

- **提交消息**：所有终止路径（`advance` / `update` / `reply` / `reject` / `failed` / 取消 / 启动结算 / 提交失败重试）生成的提交恰好带一行 `Interaction-Id`，值等于该交互的事件 ID；主题仍是第一行。缺 ID、同组 ID 不一致、值非 32 位小写 hex、控制字符注入被拒绝且不落盘；已落盘后再次提交不会产生第二个同 ID 节点。`effects.finalize_interaction` 直接调用也受同一强制。
- **归属**：一个交互多条事件 → 同一个提交；只覆盖当前线路的第一父链；未提交交互为 `None`；同 tip 缓存命中、未命中时沿第一父链重建（新提交、切线路、回退、同线路强制重置、同名分支重建都正确）。直接构造带附加行的提交，不依赖日志 diff 或字节数。已提交日志被改写或删除后，已有交互的归属不变；无附加行的人工提交不被归属；同一 ID 跨两提交、同提交两条附加行、非法值、正文里出现同样文字均不得归属。
- **使用方**：`input_nodes` 只返回有归属的、受支持通道的用户输入，同一交互多个可编辑输入仍报损坏；`round_story_flow` 的输入与正文节点、导演线程节点、插件的按轮事实都按交互 ID 取值；没有归属时 story/director 的 `node=None`、编辑返回 422 且 tip 不变、插件 `commit_hash=None` 而 `interaction_id` 保留；剧情/导演/编辑接口的原有契约通过。
- **元数据删除**：历史图测试只断言拓扑、父节点、tips、分支点与提交字段；API 响应不再含三个字段并断言其不存在；`test_history_api.py` 自己原带的 category 断言随该 API 提交一起删。历史树单测夹具删除旧字段；标签 helper 覆盖空/长主题；确认长主题样式不溢出。重新生成 OpenAPI TypeScript 类型（别误删其它 payload 的 `round` 等字段），清理生成文件里对应字段。
- 后端全量 `pytest`、`ruff check .`；前端 `oxlint`、`vite build`、`node --test`。

# 结果（2026-12-15）

已实现：由 `server/world/node_link.py` 负责 `Interaction-Id` 编解码与校验，`effects.finalize_interaction` 统一生成并校验 trailer；`interaction_nodes` 与按线路/tip 的归属缓存取代原 `event_nodes` 与行数反推；`NodeMeta` 及图/API/TypeScript/前端标签的展示元数据已全部移除。后续 `history.py` 已按 [历史推导模块拆分](/plans/history-split.md) 拆分为 `events/`、`log_state.py`、`attribution.py`、`views.py`；旧世界无 trailer 的提交不迁移、不归属。

关联：[Open Questions](/open-questions.md)、[Key Decisions](/decisions/key-decisions.md)、[M3 统一历史](/plans/m3-history.md)、[生成层重做](/plans/generation-agent-loop.md)、[World Bundle Structure](/conventions/world-bundle-structure.md)。
