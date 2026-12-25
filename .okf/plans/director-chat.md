---
type: Plan
title: M1.5 导演对话
description: 把导演界面从“只处理方案”扩展为创作模式下的对话线程——chat 记录、输出分类、推进入口、导演消息端点与前端对话化；决策 DC-D1–DC-D9。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# 目标与边界

> 2026-11-08 当前语义：事件模型为 v3，`proposal` 已由 `change_set` 取代；`turn` 更名为 `model_reply`；`change_set`/`approved`/`rejected`/`failed` 不存 `target`/`scope`，玩家可选，旧版本行由读取层忽略。本文 v1/v2 的 `chat` 记录、`导演消息` 触发类型与字段表仅作历史说明；对话分类、阻断与一次用户输入一个节点的规则仍有效。当前字段见 [输入级重置与编辑重发](/plans/input-checkpoints.md)。

目标：导演界面在创作模式下成为对话线程——用户自由讨论、问答、要求推进与调整；AI 自行决定纯回复还是提交完整方案；所有交互进入统一叙事历史（FR-1.2、FR-2.2、FR-6.1、`DESIGN.md` §3.4）。

做：创作模式导演对话；`chat` 记录；输出分类（无写调用=对话，有写调用=方案）；有待审批时全面阻断（不能发消息与生成，只能批准/拒绝）、无待审批时=新一轮推进（2026-10-01 修订，原为“有待审批时方案输出=修订替换”）；删除独立“修改意见”框与 `modify` 端点；导演消息端点；前端面板对话化（线程 + 内联方案卡片 + 输入框）。

不做：沉浸模式下的对话写入（沉浸只读显示交互记录并禁用输入框；推进在剧情页，具体修改必须先切创作模式）；流式输出（仍后置）；世界状态更新与角色（M2）；历史浏览/回退/分支（M3）；提示词树（M4）；真正的世界状态预检索（沿用全量注入 + 截断）；待审批期间的修订替换（2026-10-01 取消，见“后续修订”）。（2026-11-03：取消由 D26 落地——生成改为多步工具循环。）

用户已确认的三项语义（2026-09-29）：

1. 每次发言一个节点——纯问答也落盘并提交（修订 M1-D1 的“纯问答不产生节点”）。
2. 对话写入仅创作模式提供（沉浸只读显示交互记录、输入框禁用）。
3. 对话统一取代“修改意见”框；`modify` 端点废弃，其契约测试随新规格迁移。

# 交互模型

创作模式下导演面板是一个对话线程；用户每次发言 = 一次用户操作：纯回复与失败各一个 Git 节点，提交方案时先写入工作区暂存、与批准/拒绝合并为一个节点：

| 场景 | 模型输出 | 结果记录 | 世界变化 |
|---|---|---|---|
| 问答/讨论 | 无写调用 | `chat` | 无 |
| 有待审批 + 发消息 | — | 无（请求被拒：`409 conflict(pending)`） | 无（只能批准或拒绝） |
| 无待审批 + 明确要求推进 | 写调用 | 暂存 `proposal`（不提交；`target=next`、`input.type=导演消息`） | 无；等待批准 |
| 方案校验失败（缺正文等） | 写调用 | `chat`（含 `error`/`warnings`，待审批保持） | 无 |
| 模型调用失败/空回复 | — | `chat`（含 `error`） | 无 |

- 分类由引擎按“回复是否发起写调用”判定，用户只发消息、不预选意图；判定规则写进提示词。
- 修订已取消（2026-10-01）：有待审批时全面阻断（不能发消息与生成，只能批准或拒绝）；调整走拒绝后重新发起生成（见“后续修订”）。
- 推进复用 `导演消息` 触发类型（后端已存在、此前未使用）。
- 纯讨论不改变世界、不推进剧情、不结束待审批（FR-2.2）。
- 失败也留痕（M1-D1）：对话失败写 `chat` 而不是 `failed`，避免像 `failed` 一样结束待审批。

# 数据模型

## chat 记录 v1

每轮 `director.jsonl` 新增一种 append-only 记录：

| 字段 | 说明 |
|---|---|
| `schema_version` | 1 |
| `record` | `"chat"` |
| `at` | 提交时间（UTC ISO） |
| `proposal_id` | 本次用户发言的唯一标识 |
| `round` | 记录所在轮 |
| `mode` | 固定 `creative` |
| `input` | `{type: "chat", text}` |
| `generator` | `{profile, model, base_url}` |
| `prompt` | `{id: "chat-v1", hash}` |
| `output` | `{text, raw?}`；失败时 `{text: "", error: {cause, message}}` |
| `warnings` | 解析/校验警告 |

- `output.text` 为 AI 对话回复；`output.raw` 保留模型逐字原文（可缺省）。
- 记录归属：有待审批时写入待审批轮；否则写入工作轮（最大有效轮 + 1，允许轮目录先于 `narrative.md` 存在）。
- 提案状态透明：`pending_proposal` / `status_snapshot` / `latest_decision` / `latest_failure` 只在 `proposal`/`approved`/`rejected`/`failed` 四类记录之间判断“最新”；`chat` 不结束待审批、不影响裁决与失败展示。
- `proposal` 记录可选扩展 `output.text`：回复里的说明文字（逐字原文），用于线程展示；不影响既有字段与“解析结果优先”规则。

## 线程视图

- 由记录推导的统一线程项：`chat`（用户消息 + AI 回复）、`proposal`（方案卡片：路径/op/轮次/时间）、`approved`/`rejected`（裁决标记）、`failed`（失败标记），按（`at`, round, line）排序。
- 首版线程范围：当前工作轮 ∪ 待审批轮 ∪ 最近有效轮，保证批准后刚结束的对话仍在视野；更早历史浏览归 M3。

# 提示词 chat-v1

- 系统模板（新增，`CHAT_TEMPLATE_ID = "chat-v1"`）：导演角色 + 现有写作/概念/路径规则 + 判定规则：
  - 默认只回复文字，不改变世界；
  - 仅当用户明确要求推进剧情或整理世界状态时，才通过 `write`/`edit` 工具调用提交完整方案；
  - 提交方案前可先写一段说明文字（逐字保留用于展示）；正文路径固定为下一轮（推进）；
  - 不得输出与方案无关的文件改动；不得改动未列出文件与 `world.json`。
- 上下文：世界名、模式、最近正文、已沉淀概念、最近对话（预算切片）、最新用户发言（不注入待审批方案）。
- 预算：默认 16000 字符；对话不注入待审批方案；对话切片保留最近消息、从旧到新截断；概念与正文沿用现有分片。
- 说明文字：回复里工具调用之外的内容（逐字保留）用于展示；携带写调用时存入 `proposal.output.text`（方案说明），无写调用时即 `chat.output.text`；说明不参与校验。

# API

- 新增 `POST /worlds/{id}/director/messages`：body `{text}`；启动对话生成并返回 202 `{mode, round, generating}`；门禁：非空文本（422）、创作模式（409 `mode_blocked`）、无进行中生成（409 `generating`）、凭据缺失（503）；待审批存在时拒绝（`409 conflict(pending)`，只能批准或拒绝）。
- 新增 `GET /worlds/{id}/director/messages`：只读；返回 `{messages: DirectorMessage[]}`（上述线程视图）；不写世界、不产生节点。
- 删除 `POST /worlds/{id}/proposals/current/modify` 与 `ModifyRequest`；移除 `flow.modify`，其基于 `based_on` 的完整替换管线保留并并入对话任务。
- `GET /worlds/{id}/proposals/current`、`generate`、`regenerate`、决策与模式端点语义不变（既有 M1 契约不回退）。
- 前端类型由 OpenAPI 重新生成。

# 模块实现要点

- `world/history.py`：`CHAT` 类型与 `REQUIRED_FIELDS`、`chat_record()` 构造器、线程读取辅助（复用 `read_records`）；提案推导与快照过滤 `chat`。
- `llm/prompts.py`：`chat_messages()`、`chat_template_hash()`、`CHAT_TEMPLATE_ID`。
- `llm/tools.py`：工具 schema 与调用映射；回复文字作为说明文字来源。
- `engine/generation.py`：`GenerationRunner.start_director_turn(...)`；`_Attempt` 增加对话种类标记；`_finish` 按“是否有写调用 + 是否有待审批”分流到对话记录 / 修订 / 推进；对话失败写 `chat`（含 error）；沿用单世界 in-flight 门禁与结束时一次提交。
- `interface/flow.py`：`chat_message()` 编排（锁内校验、解析记录轮、调度任务）；删除 `modify()`。
- `api/director.py`（新）+ `api/schemas.py`：消息端点与 DTO（`DirectorMessage` 判别联合：`chat` / `proposal` / `approved` / `rejected` / `failed`）。
- `frontend`：`DirectorPanel` 改为对话线程（消息列表、内联方案卡片保留批准/拒绝与展示配置、底部输入框、生成中占位、自动滚动）；沉浸模式不提供对话输入（显示切换到创作模式的提示与按钮）；`client.ts` 新增方法与查询键；删除修改意见 UI。

# 实现波次（工作包）

| 波次 | 依赖 | 交付物 |
|---|---|---|
| W1 记录 | — | `history.py` chat 类型、推导透明、线程读取 |
| W2 模型 | W1 | `prompts.chat_messages`、说明文字提取 |
| W3 引擎与接口 | W1、W2 | 对话任务与分类、失败留痕、`flow.chat_message`、导演消息端点、移除 modify、类型重生成 |
| W4 前端 | W3 | 导演面板对话化 |
| W5 测试 | W3、W4 | 契约与端到端用例、M1 用例迁移 |

上表只定义工作包与依赖，不预设提交数量与边界；提交前 `uv run pytest -q`、`uv run ruff check server`，前端追加 `npm --prefix web run lint` 与 `build`。

# 测试与验收

| 风险 | 契约 |
|---|---|
| 节点粒度 | 纯回复与失败各 +1 commit（含纯问答）；提交方案写入工作区暂存（+0），批准/拒绝时与提案合并为一个节点；GET 与模式切换不产生节点 |
| 状态透明 | `chat` 不结束待审批；裁决、失败展示与批准幂等不受影响 |
| 输出分类 | 无写调用=chat；有写调用=方案（剧情生成/世界更新）；缺正文=chat 错误；待审批时任何发消息请求被 409 阻断（2026-10-01 修订） |
| 决策阻断 | 有待审批时发消息 → `409 conflict(pending)`，不产生节点；批准或拒绝后恢复 |
| 方案说明文字 | 带写调用的回复携带说明文字 → 存入 `proposal.output.text` 并随卡片展示；失败时随 `chat` 记录保留；说明不参与校验 |
| 模式门禁 | 沉浸模式发消息 → `conflict(mode_blocked)`；生成中禁止发消息、决策与切换 |
| 恢复 | 重启与仅复制 world 目录后线程、待审批一致 |
| 只读 | GET 消息端点不写世界、不产生节点 |
| 凭据 | 缺失 `credentials_missing`（503）；密钥不入记录与日志 |
| 预算 | 待审批方案超预算时明确失败并留痕 |
| M1 迁移 | modify 相关既有用例按新规格改写为对话路径（[M1 详细测试方案](/plans/m1-test-definition.md) F 组）；当前覆盖为 `test_api_runs.py`、`test_engine_loop.py`、`test_edit_input.py`、`test_world_history.py`。待审批时发消息被阻断 / 拒绝后重新生成的语义不变 |

验收：创作模式下完成一次纯问答、一次带说明文字的方案、一次对话式推进、一次拒绝后重新生成的调整；节点计数与恢复一致；沉浸模式只读显示对话且输入禁用；除修订语义外现有 M1 行为不回退。

# 风险与未决

- 模型误判（闲聊被当成推进）由分类规则与审批门禁兜底；待审批期间没有任何输入通道（发消息被 409 阻断）；沉浸无对话入口，自动批准风险已消除。
- 非流式：对话回复需等整轮输出（M1-D13 流式后置）；等待体验依赖生成状态展示。
- 历史密度：纯回复与失败各一个节点；方案与决策合并为一个节点；本地仓库、文本量小，可接受。
- 上下文预算：对话 + 概念 + 正文共享字符预算；取消修订替换后对话不再注入待审批方案全文，预算压力降低（替换段已移除）。
- 线程范围（工作轮/待审批轮/最近有效轮）为首版口径；跨轮完整浏览与回退归 M3。
- 提示词遵循依赖模型；工具调用映射校验与 warning/失败留痕兜底（同 M1）。

# 执行结果（2026-09-29）

按用户要求把 W1–W5 一起实现（后端、前端、测试与 OKF 同步落地）。实际交付：

- W1 `world/history.py`：新增 `chat` 记录（`chat_record`、必填字段校验）与 `read_conversation`/`chat_turns` 线程读取；提案推导与状态快照只看四类生命周期记录（`latest_record`/`status_snapshot`），`chat` 对提案状态透明。
- W2 `llm/tools.py`：工具 schema 与调用映射，回复文字作为说明文字来源；`llm/prompts.py` 新增 `chat-v1` 模板与 `chat_messages`（待审批方案全文、预算分片、对话切片、超预算报错）；移除 `modify-v2` 与 `modify_messages`。
- W3 `engine/generation.py`：新增 `GenerationRunner.chat` 与输出分类（无写调用=chat 记录；有写调用+待审批=修订 `based_on`；有写调用无待审批=新一轮 `导演消息`）；对话失败与方案校验失败写入 `chat`（含 error），待审批保持；`interface/flow.py` 新增 `chat_message`/`messages`、移除 `modify`；新增 `api/director.py`（`POST/GET /worlds/{id}/director/messages`），移除 `modify` 端点与 `ModifyRequest`；新路径加入轮询访问日志降噪；OpenAPI 与前端类型重新生成。
- W4 `web`：`DirectorPanel` 改为对话线程（用户/AI 气泡、内联方案卡片含批准/拒绝与展示配置、生成中占位、自动滚动；沉浸模式只读显示线程并禁用输入框）；导演交互按剧情轮分块（每轮一个边框块 + `第 N 轮` 标题、`data-round` 锚点，块内条目以分隔线与类型标签区分、不再单独分框）；桌面下页面不整体滚动，剧情面板与导演面板各自内部滚动（剧情输入框与导演输入框分别钉在底部），双栏按轮双向同步滚动（仅当对应块不可见时对齐，窄屏或侧栏关闭时停用）；`StoryPage` 轮询并失效对话查询；`client.ts` 新增 `directorEvents`/`sendMessage`、移除 `modify`。
- W5 测试：当时新增导演对话契约套件，并把 modify 相关既有用例迁移为对话路径；该套件后来删除。当前覆盖为 `test_api_runs.py`、`test_engine_loop.py`、`test_edit_input.py`、`test_world_history.py` 与 `test_llm.py`。
- 输入保留显示：剧情轮展示其来源输入——`RoundPayload.trigger` 由 `history.round_trigger` 取该轮最近一次批准记录所引用 proposal 的 `input`（玩家行动/继续推进/导演指令/修订要求，M0 轮为空）；导演线程的方案条目与待审批卡片同样显示输入。用户输入与 AI 内容分框呈现：剧情轮内用户输入与 AI 正文各自单独成框（用户框带左侧强调线，正文框为浅底色），导演线程的用户消息与输入标注同为输入框样式，AI 回复与方案内容留在轮框内。

> 落地时序说明：本节 W2/W3 中的“移除 `modify` / `modify_messages` / `ModifyRequest`”晚于对话路径落地——M1.5 只新增对话路径，`modify` 相关代码保留到 M2/M3 的对齐改动才移除。

验证：`uv run pytest -q` 275 通过 / 3 跳过、`uv run ruff check server`、`npm --prefix web run lint` 与 `npm --prefix web run build` 全部通过。未做真实模型手工验收（对话路径的模型行为按 M1 的观察指标处理）。

# 决策（DC-D1 – DC-D9）

- **DC-D1 每次发言一个节点**：用户每条导演消息 = 一次用户操作；纯回复与失败各恰好一个 commit；AI 提交方案时先写入工作区暂存，随批准/拒绝与决策合并为一个 commit（不单独成节点）。纯问答也落盘（修订 M1-D1 的“纯问答不产生节点”）。
- **DC-D2 写入仅创作模式**：导演对话的写入（发消息）只在创作模式提供；沉浸模式仍显示导演交互记录（只读）并禁用输入框，推进仍走剧情页，具体修改必须先切换创作模式（FR-2.9、D3）。
- **DC-D3 统一入口（2026-10-01 修订）**：删除独立“修改意见”框与 `modify` 端点；推进（无待审批）由对话中的方案输出产生；待审批期间的修订替换已取消——有待审批时全面阻断（不能发消息与生成），只能批准或拒绝，调整走拒绝后重新发起生成；`based_on`/候选链不再产生。
- **DC-D4 引擎按输出分类**：有写调用=方案、无写调用=对话；用户不预选“讨论/推进/修改”。
- **DC-D5 提案状态透明**：提案推导只看 `proposal`/`approved`/`rejected`/`failed`；`chat` 不结束待审批。
- **DC-D6 对话失败留痕**：模型失败、空回复、方案校验失败都写 `chat`（含 `error`/`warnings`），不用 `failed`，待审批保持。
- **DC-D7 记录归属**：有待审批写入待审批轮，否则写入工作轮。
- **DC-D8 并发沿用**：对话与生成共用单世界 in-flight 门禁与轮询；生成中禁止新对话、决策与切换。
- **DC-D9 流式后置**：沿用 M1-D13；模型接口沿用 M1-D3 的原生工具调用。（2026-11-03 修订：取消由 D26 落地——生成改为多步工具循环；流式仍后置。）

# 后续修订（2026-10-01）

待审批方案改为**严格决策点，并全面阻断继续**：有待审批时不能发消息、不能生成（推进/重新生成/对话/维护一律要求无待审批），只能批准或拒绝；发消息返回 `409 conflict(reason="pending")`。取消修订替换（连同 M1-D12）：调整方案的方式是拒绝后重新发起生成（推进或重新生成，可在触发文本写导演指令）。同时取消「提交方案时不写说明」的限制：AI 可先写说明文字再发起写调用，说明存入 `proposal.output.text` 随卡片展示、不参与校验（D20）。实现层改动（`based_on`、候选链与 `input.type=instruction` 不再产生；`chat-v1` 去掉替换段与不写说明的限制；待审批门禁与前端禁用提示；测试迁移）**已落地**，本页上方交互模型、DC-D3 与测试契约按此修订理解。

关联：[MVP Stages](/plans/mvp-stages.md)、[M1 核心叙事闭环](/plans/m1-core-loop.md)、[M1 详细测试方案](/plans/m1-test-definition.md)、[Key Decisions](/decisions/key-decisions.md)、[Open Questions](/open-questions.md)、[World Bundle Structure](/conventions/world-bundle-structure.md)、[Glossary](/glossary.md)。
