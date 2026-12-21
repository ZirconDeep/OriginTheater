---
type: Plan
title: 交互序号与提交主题
description: 在交互创建时记录轮内交互序号，界面与提交主题读取该记录；提交主题统一为轮号、交互序号、用户输入摘要。
status: stable
stale_after: "2027-06-15T00:00:00Z"
---

# 背景

现有 `#2 · 1 次交互` 里的 `#2` 是轮号，`1 次交互` 是该轮不同 `interaction_id` 的数量，只是汇总计数。需求是显示**这次交互在本轮内排第几次**。之前的提交主题 `round-XX: advance` / `world: update` 会大量重复，且动作与轮号混在主题里；主题只作记录、不作数据来源。

用户已裁定：

- 交互序号在交互创建时直接记录，不能靠事件顺序或界面消息事后推导。
- 界面上两处都标：导演栏标题与每个交互块。
- 提交主题统一为轮号、轮内交互序号、用户输入摘要，不再写 `world:`、`advance`、`reply` 等动作。

# 决定

## 交互创建时记录 `interaction_no`

- `user` 事件新增 `interaction_no`：1 起始的正整数，只在 `user` 事件记录，同一交互其余事件沿用共享的 `interaction_id`。`user_event` 必须带该参数（无默认）；`validate_event` 要求该字段存在且为正整数（拒绝缺失、`bool`、≤0、字符串等）。不兼容缺字段的旧 v3 日志——旧世界直接删除，不迁移、不重算、不显示序号。
- 写入放在 `Staging.stage_user` 获取世界锁之后、构造 `user` 事件之前：`log_state.next_interaction_no(world_dir, number)` 取该轮已有 `interaction_no` 的最大值 + 1（没有则 1）。这样“读当前轮已有编号 + 写入新编号”在同一个世界锁内完成，不依赖前端或提交后计算。
- 回退或切线路后以当前线路留下的日志为准继续编号；旧分支的提交与事件保持当时写入的号码，不重算。续行只读已有的 `user` 事件，不重新分配。
- `validate_event` 要求 `interaction_no` 必须是正整数（拒绝 `bool`、负数、0、字符串等）；缺字段的旧 v3 `user` 事件不再合法，旧世界直接删除。
- 需要时 `log_state` 提供一个只读辅助函数（如 `next_interaction_no`）；不新增运行时计数器或存储文件。

## 导演界面：两处显示

- `DirectorEventPayload` 增加可选 `interaction_no`（目前仅 `user` 事件产生它的值，其它事件为 `None`）；`api/director._event` 原样透传，不重新编号。OpenAPI → TypeScript 类型重新生成。
- `web/src/lib/toolTrail.ts` 增加 `interactionOrdinal(entries)`：在交互块中取 `event === 'user'` 的已存 `interaction_no`；没有则为 `None`。
- `web/src/lib/directorThread.ts` 删除按 `Set(interaction_id).size` 统计的 `latestInteractions`，改为 `latestInteractionNo`：最新轮最后一条带已存 `interaction_no` 的交互的号码；标题为 `#<round> · 第<N>次交互`（没有存储值时只显示 `#<round>`）。
- `DirectorPanel.tsx` 的 `RoundBlock` 在每个 `.director-interaction` 顶部显示 `第 <N> 次交互`，标题显示最新交互的轮内序号；两处都只读记录值，不按顺序数数。
- `approval.render` / `ChangeSetPayload` 带上待批准交互的 `interaction_no`（从 `pending.user` 的已存字段取），pending-only 块也有标签；模型的最新轮与最新交互选择同时考虑 pending。

## 提交主题统一

提交主题只由三项组成：

```text
round-02 #3 · 帮我把酒馆老板加进来…
round-01 #1 · 主角推门进入酒馆
round-02 #4
```

- 格式为 `round-<两位轮号> #<interaction_no>`，有用户输入时再跟 ` · <摘要>`；没有文本（如 `continue`）只保留前两项。不再包含轮类型、动作或 `world: update`。
- 摘要取该交互首条 `user` 事件的 `text`，把空白/换行折叠为空格、去首尾空白，截取前 24 个字符，超出加 `…`；不截断出半个代理对。
- 主题在真正提交时由 `effects.finalize_interaction` 从当前轮日志里该交互的 `user` 事件读取 `interaction_no` 与 `text`，拼成主题后交给 `node_link.message` 追加完整的 `Interaction-Id` trailer。主题不参与节点归属、状态推导或序号计算。
- `commit.subject` / `subject_of` 与动作主题逻辑删除（或不再被读取）；`commit.Operation` 的 `kind` 若不再使用一并移除，调用点同步。`effects.finalize_interaction` 不再接收外部拼好的主题（或由 `number` / 日志中的 user 事件自行生成）。
- 旧提交没有新格式的主题不回填、不重写；新提交才使用新格式。`Interaction-Id` trailer 格式与解析不变。

# 测试与验收

- **记录**：同轮连续创建两个交互得到 `interaction_no` 1、2；不同轮各自从 1 开始；同一交互续行不重新分配；回退后按当前轮已有最大号 +1；`user` 缺字段/非正整数时 `validate_event` 为 false；旧世界数据不要求可读。
- **API/UI**：导演消息载荷的 `user` 带已存号码、其它事件为 `None`；组内多交互时标题显示最新交互的 `第N次交互`（不是计数），每个交互块显示自己的 `第N次交互`；无存储值时不显示 `第0次`；空用户文本不出现 `0` 或 `None` 文案。前端单测覆盖 `interactionOrdinal` 与 `buildDirectorThreadModel`。
- **提交主题**：推进、纯回复、只改世界、拒绝、失败、取消都生成统一的 `round-XX #N · 摘要`；无文本只到 `#N`；长文本/换行/空白截断；`Interaction-Id` trailer 仍在末尾且归属不变；旧的动作主题测试替换。
- 后端全量 `pytest`、`ruff`、前端 `oxlint`、`vite build`、`node --test`；未闭合/待批准回归照常覆盖。

# 主要改动模块

- 事件/世界：`server/world/events/constructors.py`、`server/world/log_state.py`、`server/engine/staging.py`、`server/world/effects.py`、`server/world/node_link.py`、`server/world/commit.py`
- 请求与提交：`server/engine/interaction.py`、`server/engine/generation.py`、`server/engine/terminal.py`、`server/engine/session.py`、`server/interface/flow.py`
- API：`server/api/schemas.py`、`server/api/director.py`、`server/engine/approval.py`
- 前端：`web/src/lib/directorThread.ts`、`web/src/lib/toolTrail.ts`、`web/src/components/DirectorPanel.tsx`、`web/src/index.css`、生成的 `web/src/api/schema.d.ts`

# 结果（2026-12-15）

已实现。`user` 事件写入 `interaction_no`（构造器与校验都必填正整数；缺字段的旧 v3 事件不读取，旧世界直接删除，不迁移、不重算），`Staging.stage_user` 在世界锁内按当前轮已有最大号 +1 分配；`DirectorEventPayload` 透传 `user` 序号，导演栏标题显示 `#<round> · 第<N>次交互`，每个交互块显示 `第<N>次交互`（pending-only 同理由 `ChangeSetPayload` 取已存值）。提交主题统一为 `round-XX #N · 用户输入摘要`（无输入时 `round-XX #N`），动作主题与 `Operation.kind` 一并删除；摘要折叠空白、截断 24 码点、加省略号。旧世界的提交与日志不作兼容（直接删除）；`Interaction-Id` trailer 与节点归属不变。

未改：实时块的瞬态条目不单列序号；它仍是临时层，持久化 user 事件到达后标题/交互块显示存储序号。（2026-12-18：实时块改由 `/run` 的 `live` 提供，不再是 SSE overlay。）

关联：[节点身份与历史推导](/plans/node-identity.md)、[生成层重做](/plans/generation-agent-loop.md)、[Key Decisions](/decisions/key-decisions.md)。
