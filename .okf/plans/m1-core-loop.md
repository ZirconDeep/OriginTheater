---
type: Plan
title: M1 核心叙事闭环
description: M1 的交互记录模型（一次已结束的用户操作一个节点、AI 记录进行中暂存）、原生 `write`/`edit` 工具调用生成、模式规则、数据模型与定稿决策 M1-D1–D13、实现波次与执行结果；2026-09-28 收敛后的实现基线。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# 目标与边界

目标：打通“用户触发 → AI 生成完整方案 → 模式决定批准 → 生效写入并创建单一 commit”，把 M0 的假推进替换为真实模型、双模式与审批闭环。

做：真实模型客户端、原生 `write`/`edit` 工具调用式完整方案、一次已结束的用户操作一个交互节点、AI 记录进行中暂存（无中间状态文件）、沉浸默认批准与创作必须审批、完整方案修改、生成状态展示、`index.md` 概念区更新、导演界面。

不做：流式输出与 SSE（M1 非流式、只显示生成状态，流式仍后置）、多步工具循环与读取类工具（M1 单次调用只声明 `write`/`edit`；2026-11-03 由 [D26](/decisions/key-decisions.md) 取代——生成改为工具循环，见 [生成层重做](/plans/generation-agent-loop.md)）、提示词树（固定模板，M4）、回退与分支（M3）、世界更新方案与专门角色能力（M2）、世界树浏览编辑（M2）、凭据管理界面（手改 `data/credentials.json`）、多候选持久化、失败续写、脏工作树的自动修复（M5）。（2026-11-03：取消与 AI 受控读取世界状态由 D26 的 R2 阶段落地，不再后置。）

验收沿用 [MVP Stages](/plans/mvp-stages.md)：两种模式各完成一次推进；审批前后世界变化符合 FR-2.6 与 FR-2.7；（重新生成验收随功能移除，2026-10-12）方案生成期间节点变化时旧方案被拒绝落库；单次生效对应单个 commit 且重启后可恢复。

# 核心模型：一次已结束的用户操作一个节点，AI 记录进行中暂存

## 提交粒度

- 节点粒度 = **一次已结束的用户操作**。AI 侧的所有记录条目（思考、输出、工具调用、提案）在操作进行中只写工作区日志、**不单独成节点**；**连续的 AI 操作彼此不单独提交**。（2026-11-03：工具轨迹随 D26 落地；提案改为按轮提交的变更集，批准只是同一交互内的中间状态、不单独提交，整轮只在 `assistant`/`rejected`/`failed` 终止事件处提交一个节点，节点数仍等于用户发言次数。）
- 创作模式下生成只把 `proposal` 记录**写入工作区、暂存不提交**；批准或拒绝时，把该操作累积的记录 + 裁决记录 +（批准时）世界内容变更合并为**一个** commit（节点）。即“提案不单独成节点，和决策合为一个节点”。
- 沉浸模式下“默认批准”不是独立用户操作，自动批准并入该次生成的节点：**一次用户操作 = 一个 commit**，节点内含提案记录、批准记录与应用结果。
- 失败也按操作记节点：一次生成即使失败，其节点记录错误与已产出的部分输出；**不存在“失败前不记录”的特例**（重试会再产生一个节点，历史完整）。
- 纯查看、模式切换不产生节点；创作模式的纯对话回复仍是操作结束时的一个 `chat` 节点。

## 工作区暂存

- AI 输出的每条记录（含每个文件的**完整内容**）在操作进行中追加到本轮 `plot/round-XX/director.jsonl`，但**未提交**。它类似 git 的工作区/暂存区，是应用自有的临时状态。
- **待审批 = 本轮记录中最新一条 `proposal` 尚未被 `approved`/`rejected` 裁决**（回到“记录即提案”的推导，只是这条记录可能尚未提交）。world 与 `data/` 内都没有第二份方案文件。
- 工作区暂存只排除该轮这一个 `director.jsonl`（及已应用路径的哈希匹配）：所有“要求干净工作区”的检查与“外部改动”列举按 `AppOwned` 排除它；其它脏路径照旧触发 `409 workspace_dirty`。
- 重启、复制 world 目录、复制整个数据根后待审批方案与全部历史都可原样恢复（记录在盘上，未提交但存在）——FR-6.1/6.3、NFR-2 满足。**有意偏离**：进行中的暂存不随 `git reset/clone/archive` 迁移（临时状态，丢失后重新生成；已提交历史仍是唯一事实源）。

## 状态推导

- 本轮最近记录为 `proposal` → 存在待审批方案；为 `approved` / `rejected` / `failed` → 无待审批。
- 推进的工作轮 = 最大有效轮 + 1（未生效轮不推进轮号）；任意时刻至多一个未裁决 `proposal`。
- 已裁决的旧 `proposal_id` 一律视为不存在；批准/拒绝必须携带 `proposal_id`。

## 生成执行

- M1 使用非流式模型调用；`POST` 启动生成后立即返回，服务端内存中标记“生成中”，前端轮询状态并在界面显示生成状态；完成后出现暂存提案或新轮。生成状态不持久化（进程重启后视为未生成，重新发起即可）。
- 提交时机：生成期间不提交（只写暂存记录，进程中途被杀时本次尝试的暂存行若已落盘则仍在，未落盘则重新发起即可）。
- 成功 → 写一条 `proposal` 记录到工作区（不提交）；失败（含连接、认证等无输出的错误）→ 该操作以 `failed` 记录结束并提交一个节点（已产出的部分输出原文可缺省）。
- 不做取消（2026-11-03 修订：取消随 D26 的 R2 阶段落地——生成中中止并记 `failed(phase="cancelled")`，等待批准中取消即关闭该交互；流式仍后置）；生成中禁止新的生成、决策与模式切换。
- 单次调用产出原生工具调用：正文与概念都是 `write`（整写）/ `edit`（唯一匹配替换）调用，映射、校验后得到每个路径的最终内容；一次应答可以带多个调用。

## 批准

- 校验：请求的 `proposal_id` 是本轮最新的未裁决 `proposal`；工作树除该轮 `director.jsonl`（应用暂存）外干净（M0 不变量）。
- 效果事务：应用该记录的文件内容 → 追加 `approved` 记录（提案行已在盘上，随本轮目录一并提交）→ 单个 commit（主题 `round-XX: advance` / `world: update`）。任一步失败回滚文件与 ref，按盘上内容恢复、暂存行保留、可重试。
- 幂等：若该 `proposal_id` 已有 `approved` commit，直接返回该 commit，不重复写入。
- 沉浸模式：生成完成即执行同样的效果事务，`proposal` 与 `approved` 写入同一 commit（`auto: true`）。

## 拒绝

- 一个 commit：追加 `rejected` 记录（引用 `proposal_id`），**不改变正文与概念**；提案行与拒绝行在同一 commit；拒绝后无待审批。

## 修改（仅创作模式）

- 一个 commit：以当前待审批方案全文 + 用户修改意见为输入，模型提交**完整**新方案；写入新的 `proposal` 记录（`based_on` 指向上一个候选），成为新的待审批；旧候选完整保留在自己的记录中。

（2026-10-01 修订：本节流程取消——待审批方案为严格决策点，有待审批时不能提交替换方案；调整 = 拒绝后重新发起生成。见“定稿与同步”的后续修订与 [M1.5 导演对话](/plans/director-chat.md) 的“后续修订”。）
- 沉浸模式不提供修改。

## 重新生成

（2026-10-12 修订：重新生成/重做功能已完整移除——重做即分支，分支语义回归 M3/FR-6.6；下述相关条目为历史记录，不再适用。）

（本节功能已移除；以下为历史设计。）

## 模式与并发

- 模式按世界保存（`data/state/modes.json`），未知世界默认 `immersive`；切换不产生节点；创作 → 沉浸前必须无待审批且无生成中，否则冲突。
- 一个世界同一时间最多一个生成任务与一个未裁决提案；方案状态变更与效果事务由同一把按世界锁串行化（`WorldLocks`），模型调用不持锁。

# 数据模型

## director.jsonl 完整交互记录 v1

> 2026-10-22：本节描述的是 v1 复合记录，字段级 schema 已由 [D25 的 v2 独立事件流](/decisions/key-decisions.md) 取代；`input`/`output`/`proposal_id` 不再写入，导演消息改为 `channel=director` 的 `user` 事件。本文其余关于节点粒度、模式、暂存与审批的规则仍然有效；v2 字段见 [输入级重置与编辑重发](/plans/input-checkpoints.md)。

每轮一个 append-only 文件，是该轮导演交互的唯一事实源；一行 = 一个用户输入的完整记录，每行自带 `schema_version`：

| 记录 | 触发 | 字段 |
|---|---|---|
| `proposal` | 生成 / 重新生成 / 修改 | `schema_version`、`at`、`proposal_id`、`round`、`mode`、`target(next\|current)`、`input{type: trigger\|instruction, text}`、`based_on`（修改时）、`generator{profile,model,base_url}`、`prompt{id,hash}`、`output{raw, files[{path,op,content}]}`、`warnings` |
| `approved` | 批准（或沉浸自动） | `schema_version`、`at`、`proposal_id`、`auto`、`base_node`（应用前基态）、`files[{path,op}]` |
| `rejected` | 拒绝 | `schema_version`、`at`、`proposal_id` |
| `failed` | 生成失败 | `schema_version`、`at`、`proposal_id`、`round`、`mode`、`target`、`input{...}`、`based_on`（修改失败时）、`error{cause,message}`、`output{raw}`（已产出的部分输出原文，可缺省） |

- `files[].content` 为操作应用后的最终内容（`edit` 也存最终内容），方案可凭记录完整恢复；`warnings` 记录被丢弃的非法操作。
- `output.raw` 为模型输出逐字原文（审计留档，不参与待审批推导、差异渲染与批准）；读取与批准一律以映射后的 `files` 为准，映射逻辑演进不改变历史语义。
- M0 轮次的 v0 事件（`round_started` / `narrative_written`，无 `schema_version`）按行分支读取，不迁移。
- M2 世界更新方案在此结构上扩展，不新增第二份记录。

## 原生工具调用（M1 的模型接口）

- 客户端（`llm/client.py`）随每次请求发送 `write` / `edit` 两个工具的 schema，模型以 OpenAI 兼容的原生 `tool_calls` 表达文件操作；一次应答可以带多个调用，没有文本标记，也没有解析告警。
- 应答原样运回：`ModelReply.raw` 是逐字回复（发起调用时为 assistant 消息〔content + tool_calls〕的规范化 JSON，否则是纯文本）；`llm/tools.py` 保存 schema 并把调用映射为类型化操作（`WriteOp` / `EditOp`，各带提供方的调用 id）。
- 记录同时保留逐字回复与映射结果；读取与批准一律以映射结果为准。
- `write` 整写：新文件与整体改写；`edit` 唯一精确匹配：0 次或多次匹配即丢弃该操作并记 warning（全文匹配，不做模糊匹配）。
- 路径 allowlist：正文固定 `plot/round-XX/narrative.md`；概念可位于任意非保留路径，但必须是 `*.md`；根 `index.md` 允许模型编辑；`world.json`、其他 `plot/**`、隐藏路径与目录穿越一律拒绝。
- frontmatter 由模型书写；引擎只校验 YAML 可解析且 `type`/`title`/`description` 为非空字符串；`type` 自由、路径不决定类别；不合成、不写时间戳。（2026-10-09 解析驱动修订）
- 缺少正文操作的生成视为失败（写 `failed` 记录）。
- 参数无法使用的调用不会让整次应答失败：该调用按丢弃处理并记下原因，其余调用照常。（2026-11-03：单次调用管线由 D26 取代——模式改为多步工具循环，工具集扩为五个，记录结构升 v3 并新增 `model_reply` / `tool_call` / `tool_result` / `change_set`。）

## index.md

- 程序只在创建世界时写入最小骨架（frontmatter + 世界名 + 空分组），之后不再读写；概念增删改由模型在文件操作中同步更新，用户可随时手改；程序不校验链接完整性。

## 凭据

`data/credentials.json`（不入 Git），多 profile：

```json
{
  "schema_version": 1,
  "active": "local",
  "profiles": {
    "local": { "base_url": "http://127.0.0.1:11434/v1", "api_key": "", "model": "qwen3:14b", "timeout_seconds": 300, "max_retries": 2 },
    "cloud": { "base_url": "https://api.openai.com/v1", "api_key": "sk-...", "model": "gpt-4.1", "timeout_seconds": 300, "max_retries": 2 }
  }
}
```

- 每次生成按 `active` 读取（改文件即生效）；记录写入 `generator.profile` 与 `base_url`，密钥永不入记录或日志；缺失/非法时应用照常启动，仅在生成时返回 `credentials_missing`。

## 模式状态

- `data/state/modes.json`（原子写）：`{"schema_version": 1, "modes": {"<world_id>": "immersive" | "creative"}}`；打开世界读取、切换更新；对账与线路恢复不涉及模式。
- 工作区状态（`workspace.json`）保持 M0 两个指针不变。

## 运行时数据边界

- `data/` 只保留：凭据、模式、工作区指针（以及非历史的进程内生成状态）；**不存在提案文件、草稿或第二份历史**。删掉 `data/state/proposals` 与全部对账逻辑。

# API 与错误码

- `POST /api/worlds/{id}/proposals`：启动一次剧情生成，body `{trigger:{type,text?}}`（`type` 为 `player_action`/`continue`）；返回 `202` 与生成中状态，前端轮询；待审批或生成中时返回冲突错误。
- ~~`POST /worlds/{id}/proposals/current/regenerate`~~：2026-10-12 移除（重做即分支，回归 M3）。
- `POST /worlds/{id}/proposals/current/modify`：创作模式修改待审批方案，body 含 `proposal_id` 与非空 `instruction`；同样返回 `202` 并轮询。
- `POST /worlds/{id}/proposals/current/approve|reject`：body 含 `proposal_id`；同步完成提交并返回 commit。
- `GET /worlds/{id}/proposals/current`：模式、生成中状态、待审批方案（含逐文件 before/after 渲染）、最近裁决；不做任何写入。
- `POST /worlds/{id}/mode`：body `{mode}`。
- `GET /worlds/{id}/story`：只列有 `narrative.md` 的轮，附 `mode` 与待审批摘要。
- 移除 M0 假端点 `POST /worlds/{id}/advance` 与 `server/engine/fake_generate.py`。
- 无 SSE、无流式事件：生成状态由前端轮询当前方案接口获得；流式仍后置，取消随 D26 的 R2 阶段落地。
- 新增错误码（合并为 6 类）：`invalid_request` 422（空触发/空修改意见/非法模式/非法路径）、`conflict` 409（`details.reason`: `pending` / `generating` / `mode_blocked` / `no_round`）、`not_found` 404（世界或提案不存在，`details.reason`: `world` / `proposal`）、`credentials_missing` 503、`model_error` 502（启动生成时快速失败，`details.cause`：auth/rate_limit/timeout/connection/server/protocol/response）、`effect_failed` 500（批准写盘失败，已回滚）。

# 模块实现要点

- `world`：`history.py` 记录渲染与解析（四种记录、v0/v1 分支）、工作轮/有效轮查询、受管路径推导；`files.py` 操作应用与校验（路径校验、edit 唯一匹配、frontmatter 校验）；`effects.py` 效果事务（应用、追加 `approved`、单 commit、快照回滚、重生成还原受管路径）；`rounds.py` 创建轮目录、追加记录、区分有效轮；`skeleton.py` 只写最小骨架。
- `llm`：`client.py` 非流式 OpenAI 兼容调用（超时/重试/错误归类按 profile）；`tools.py` 工具 schema 与调用映射（write/edit）；`prompts.py` 固定模板 `advance-v2`（通过工具调用提交文件操作、既有概念优先 edit、新建用 write、修改时提交完整方案）；`runtime/credentials.py`。
- `engine`：`proposal.py` 待审批推导、`proposal_id` 校验、状态判定；`generation.py` 生成任务（内存状态、失败留痕、修改、沉浸自动批准、效果调用）。（2026-11-04：`engine/proposal.py` 与 `api/proposals.py` 已随 R2 删除，改由 `engine/approval.py` 与 `api/runs.py` 承载；本页其余 W3/W4 行列的是当时的交付物，见 D26。）
- `interface`：`modes.py` 模式规则与门禁；`flow.py` 生成/修改/批准/拒绝/模式切换编排与短临界区锁。
- `api`：`proposals.py`、`modes.py` 端点与错误码；schema 进入 OpenAPI；无 SSE。
- `runtime`：`modes.py` 按世界读写模式；`credentials.py` 不回显密钥；删除提案持久化。
- `frontend`：剧情页为两栏布局，正文主区在左、导演界面为右侧栏；剧情页输入与生成状态（轮询、禁用重复提交）；沉浸完成后直接显示新轮；导演栏按文件展示待审批方案与 before/after、批准/拒绝（模式切换后移至左侧导航栏）；方案展示内容可配置（正文 / 变更摘要 / 概念列表 / 差异 / 完整内容），仅影响展示、不改变审批对象；展示配置按世界存 localStorage；TanStack Query。

## 界面布局（M1）

- 应用外壳：取消顶部栏，改为常驻左侧导航栏（品牌 Logo＝回世界列表、「世界列表」导航项、底部「切换模式」按钮；沿用“有待审批方案不能切沉浸、生成中禁用”的既有规则）；内容区固定在视口内并内部滚动。
- 左侧导航栏可拖拽右边界调宽（←/→ 键微调，最小/最大值夹紧、窗口变窄时按容器收缩），宽度按全局记入 `localStorage`；窄屏（< 64rem）收敛为窄图标条（约 3.5rem，只显示图标 + 悬浮提示）。
- 剧情页：正文主区与导演栏分列左右并铺满视口高度；导航栏右侧、剧情与导演之间各以 2px 竖线分隔（约 20%），三处空隙一致；剧情/导演之间的 1.5rem 空隙即拖拽调宽区（悬停竖线加深，←/→ 键微调）。
- 栏内不再使用卡片边框：每栏内部只保留两条 2px 横线（标题行下方、输入区上方，与竖线同色，且正好落在分段边界上、无多余间距），把每栏分成「标题区 / 内容区 / 输入区」三段；标题行文字垂直居中、两侧行高一致（剧情＝世界名 + 「创作/沉浸模式 · N 轮」；导演＝状态 + 「#N · 第M次交互」（取最新交互已存序号；2026-12-15 修订，原为总数），两侧均为小字，不出现「导演界面」文字；轮块标题为 `#N` 小字；每个交互块顶部显示 `第M次交互`）。
- 内容区：剧情轮卡片与导演轮块同款（圆角、1px 边框约 30%、浅底色约 4%、内边距 1rem 1.25rem），轮内 AI 内容框约 8%、用户输入框约 12% 形成层次；两栏显示标准滚动条（`scrollbar-gutter: stable`，2026-10-10 修订：此前滚动条被隐藏），内容与标题行、输入区左右对齐。**剧情轮卡片是一条单流时间线**（2026-10-12 修订：推翻“输入分列正文上下”的分组做法）：只含该轮的**剧情输入**（`player_action`/`continue`，含被拒的；文本**原样显示、不加「你的行动」等前缀**）与正文，各按**发生位置**排列（正常一轮=一条用户输入+一段正文；一轮无剧情输入时只显示正文，正文仍出现在产生它的节点位置）；**重做（重新生成）不算剧情输入**（FR-2.8 独立操作、不开启剧情推进；分支语义后置 M3/FR-6.6，2026-10-10 决定先不实现），导演指令与导演对话只在导演栏显示——剧情输入与导演交互是两个概念（2026-10-10 修订，推翻原先“卡片显示获批方案输入”与“输入全部堆在正文上方”的做法）。
- 输入区：剧情与导演输入框一致（单行高、可手动拉高；提示文本作为框内占位符，框上不设可见标签、标签保留为屏读隐藏）；推进为输入框右侧、与输入框同高的方形图标按钮（空输入＝继续推进）；（2026-10-12：轮卡片上的重新生成小图标按钮已移除。）
- 世界列表页：创建世界按钮独立成行，位于世界列表上方。
- 导演栏宽度默认随视口自适应（约 16–22rem），可拖拽两栏之间的空隙自由调整（←/→ 键微调），除两侧各自的最小可用宽度（约 4–6rem）外不设固定上限、窗口变窄时按容器收缩；覆写值按世界记入 `localStorage`，与展示配置共用同一份偏好。
- 沉浸模式与创作模式都常驻显示导演栏（不再有收起/展开控件）；沉浸模式下导演记录只读、输入禁用，且拖到很窄（< 8rem）时隐藏面板内容、只留空白栏（拖宽即恢复），创作模式以导演栏为主要工作区（FR-1.3；对 FR-1.4“沉浸默认隐藏/弱化”的偏离以只读记录 + 禁用输入 + 窄栏置空体现，`DESIGN.md` §3.4）。
- 方案展示内容按世界记入 `localStorage`；展示内容从正文、变更摘要、概念列表、差异、完整内容中选择，选择只影响展示，审批对象始终是完整方案（`DESIGN.md` §3.2）。
- 窄屏下侧栏回落到正文下方堆叠，不隐藏功能。
- `infra`：新增依赖 `httpx`、`python-frontmatter`、`ruamel.yaml`（**不需要 sse-starlette**）；导出 OpenAPI 并生成前端类型；README 补凭据说明。

# 实现波次（工作包）

四波，按依赖顺序；W2 与 W3 可在 W1 后并行。下表只定义工作包与依赖，不预设提交数量与边界：

| 波次 | 依赖 | 交付物 |
|---|---|---|
| W1 基础 | — | 依赖；`world/history.py`（记录、轮查询、受管路径）、`rounds.py` 扩展 |
| W2 模型 | W1 | `llm/client.py`、`llm/tools.py`、`llm/prompts.py`、`runtime/credentials.py` |
| W3 引擎与效果 | W1、W2 | `engine/proposal.py`、`engine/generation.py`、`world/effects.py`、`world/files.py` |
| W4 接口与前端 | W3 | `interface/`、`api/proposals.py`、`api/modes.py`（移除假 advance）、前端与类型再生成、端到端测试 |

提交按 [Commit Hygiene](/conventions/commit-hygiene.md) 划分；提交前跑受影响用例与 `uv run ruff check server`，W4 后追加 `npm --prefix web run build`，收尾跑全量 `uv run pytest -q`。

# 测试与验收

> 本表是 2026-09-28 M1 原始规格（含 v0/v1 读取与 `proposal` 审批），保留用于历史追溯；当前 v3 测试与验收以 [生成层重做](/plans/generation-agent-loop.md) 与 [M1 详细测试方案](/plans/m1-test-definition.md) 的当前覆盖为准。

| 风险 | 契约 |
|---|---|
| 提交粒度 | 每个已结束的用户操作 +1 commit；创意生成只写工作区暂存（+0 节点）、批准/拒绝与提案合并为一个节点；沉浸生成+自动批准为单节点；失败与纯对话各一节点；纯查看与模式切换不产生节点 |
| 工作区暂存 | 待审批方案可从工作区 `director.jsonl` 的 `proposal` 行恢复；world 内与 `data/` 内均无第二份方案文件；暂存只排除该轮 `director.jsonl` |
| 重启与迁移 | 重启、只复制 world 目录、复制整个数据根后，待审批状态与全部历史一致可恢复 |
| 审批前世界不变 | 待审批期间正文与概念不变；仅该轮记录文件在工作区暂存（未提交） |
| 批准幂等 | 批准后重试同一 `proposal_id` 直接返回原 commit；旧 `proposal_id` 返回 `not_found` |
| 效果回滚 | 应用或 commit 失败 → 文件与 ref 还原、无半成品、待审批保持可重试 |
| 沉浸单节点 | 沉浸生成成功 = +1 commit（含记录与应用结果）；失败 = +1 `failed` 节点 |
| 创作两节点 | 创作生成（1 节点）→ 批准（+1 节点）；拒绝（+1 节点）不改变内容 |
| 拒绝与失败留痕 | 拒绝与失败都写记录、都不改变正文与概念；失败含部分输出原文 |
| 修改替换 | 修改写新的 `proposal`（`based_on` 指向旧候选），旧候选完整保留；未列出文件不保留 |
| ~~重新生成~~ | 2026-10-12 随功能移除（重做即分支，回归 M3） |
| 工具调用映射 | 一次应答的多个调用全部映射、顺序不变；参数无法使用的调用 → 丢弃 + warning（不让整次应答失败）；`edit` 匹配 0/多次 → 丢弃 + warning；缺正文 → 失败 |
| 路径与 frontmatter | 越界路径、非法 YAML、type 与目录不符 → 丢弃操作 + warning；`world.json` 与穿越一律拒绝 |
| 模式门禁 | 待审批时创作 → 沉浸返回 `conflict(mode_blocked)`；生成中禁止生成、决策与切换 |
| 凭据隔离 | 密钥不入日志、错误详情与记录；缺失时仅生成返回 `credentials_missing` |
| v0/v1 读取 | M0 轮次的 v0 事件与新 v1 记录按行分支读取，不误判 |
| 生成状态 | 生成中可从当前方案接口读到；完成后转为待审批或新轮；进程重启后不残留 |

执行矩阵：`uv run pytest -q`、`uv run ruff check server`、`npm --prefix web run build`；真实模型验收用 OpenAI 兼容端点或本地 Ollama，两种模式各完成一次推进与一次创作修改后批准，并做一次进程重启、一次仅复制 world 目录与一次复制数据根的验证。不固化易漂移的测试数量。

# 执行结果（2026-09-28）

按 W1–W4 落地，并经 code-reviewer 与 code-simplifier 评审、按结论修复。分支评审（2026-10-16）发现的 5 项修复（符号链接安全、修改解析、性能、`modes.json` 损坏保护、重复与死代码）已落地。实际交付：

- W1 `world`：`server/world/history.py`（v1 记录、v0/v1 分支读取、待审批/裁决推导、受管路径与 `file_at`）与轮查询/追加；依赖 `httpx`、`python-frontmatter`（reviewer 判定 `ruamel.yaml` 冗余，移除）。
- W2 `llm`：`runtime/credentials.py`、`llm/client.py`、`llm/tools.py`、`llm/prompts.py`（advance-v2、非流式）。
- W3 `world`：`world/files.py`（路径白名单、frontmatter 校验、操作应用）与 `world/effects.py`（交互/效果事务、重生成还原、`effect_failed`）。
- W3 `engine`：`engine/proposal.py`、`engine/generation.py`（生成任务、失败留痕、陈旧节点拒绝）。
- W4 `api`：`interface/`、`runtime/modes.py`、`api/proposals.py`、`api/modes.py`、story 载荷，移除假 `advance` 与 `fake_generate.py`/`llm/stub.py`。
- W4 `web`：客户端与类型重生成、剧情输入/状态、导演界面。
- W4 `test`：当时的 M1 端到端验收套件；该套件后来删除，当前覆盖见 [M1 详细测试方案](/plans/m1-test-definition.md)。

实现偏差与取舍：

- `world/files.py`+`effects.py` 先于 `engine` 落地（与上方波次表的交付物顺序相反），以满足依赖顺序并保持每步可测。
- `model_error 502` 未作为 HTTP 响应实现：生成是异步的（POST 202 + 轮询），模型失败按“失败也留痕”写成 `failed` 节点，错误种类经 `GET .../proposals/current` 的 `last_failure` 暴露；凭据缺失仍在启动生成时同步返回 `credentials_missing`。
- 待审批推导按全局最近记录（`at`、轮号、行序）判定，`failed` 也结束待审批；批准幂等通过回溯 Git 历史定位首次 `approved` 所在 commit（`history.approval_commit`），而非返回当前 tip。
- 读取类端点（`GET current`、`GET story`）同样取世界锁，避免观察到半应用的效果事务。
- 请求体校验错误统一映射为 `invalid_request`（含 FastAPI 自动 422）。
- 修改保留被替换提案的 `target`（推进提案修改后仍为 `next`），避免批准时误触发重生成还原。
- `index.md` 与概念文件由模型写入，程序只在创建世界时初始化，符合 M1-D5。
- 世界状态读取：M1 未实现真正的系统预检索，而是按提示词预算全量注入概念并截断（`files.scan_concepts`），与 [Key Decisions](/decisions/key-decisions.md) 的“系统预检索优先、AI 受控读取后置”只达成后半句；检索式选择留待后续阶段，已在 [Open Questions](/open-questions.md) 记录。（2026-11-03：AI 受控读取世界状态由 D26 的 R2 工具循环落地；预检索的取舍仍待后续评估。）
- 界面布局按上游设计补齐（`DESIGN.md` §2/§3.2/§3.3/§3.4、FR-1.3/FR-1.4）：剧情页两栏、导演界面右栏、沉浸默认收起可展开、创作默认展开，方案展示内容可选；实现落在 M1 前端提交，规则见本文件“界面布局（M1）”。后续修订（2026-09-30）：取消顶部栏、改为左侧导航栏承载品牌/世界列表/模式切换；导演栏常驻展开（不再有收起控件），沉浸模式以只读记录 + 禁用输入体现弱化（对 FR-1.4 的偏离已在“界面布局（M1）”记录）。

验证：`uv run pytest -q`、`uv run ruff check server`、`npm --prefix web run lint` 与 `npm --prefix web run build` 全部通过（交付时为 221 通过 / 1 跳过；后续 M1 契约用例与日志回填扩充为 260 通过 / 3 跳过）。真实模型手工验收已由用户于 2026-09-29 完成：两种模式各一次推进、沉浸模式一次重新生成、创作模式一次修改后批准；未落数值化的工具调用成功率与提示词预算采样。

补充落地（2026-09-29）：规格要求的“前端展示配置”已实现——导演面板的“展开文件内容”与“显示修改前”偏好在 `localStorage` 按世界保存（`web/src/hooks/useDisplayPrefs.ts`）；同时把状态轮询路径的访问日志降为 DEBUG、世界创建在 `skeleton` 层降为 DEBUG，避免噪音。

# 风险与未决

- 工具调用依赖模型按 schema 发起调用：漏写文件、参数不合用仍可能发生，由映射校验、warning 与失败记录兜底；端点或模型不支持原生工具调用时本次生成失败并说明原因。（2026-11-03：单次调用管线由 D26 取代。）
- 非流式调用在本地小模型上可能较慢（默认超时 300s）；生成状态轮询缓解等待焦虑，流式输出随后续里程碑补上。
- 一次已结束的用户操作一个节点会让 Git 历史较密（本地仓库、频率低）；未生效轮目录需要剧情列表过滤与轮号规则。
- 重生成的受管路径还原是 M1 最复杂部分，也是 M3 回退的预演；必须由回滚测试覆盖。
- 修改要求模型提交完整方案，长世界成本高于增量协议；换取语义简单与候选可恢复。
- 记录同时携带解析结果与 AI 逐字原文，历史体积约为内容两倍并随尝试次数增长；本地文本可接受。
- 固定模板仍有上下文预算上限，长世界按预算截断；M4 提示词树接管。
- 沿用 M0 工作树独占：外部编辑仍拒绝推进（M5 再做监听与合并）。

# 已定稿决策（逐项评审）

- **M1-D1 一次已结束的用户操作一个节点**：节点粒度 = 一次已结束的用户操作（推进、世界更新、批准、拒绝、对话、失败）；AI 记录条目（思考/输出/工具调用/提案）进行中不单独成节点，连续 AI 操作不各自提交；创作模式生成只把提案写入工作区暂存、与决策合并为一个节点；沉浸自动批准并入生成节点；纯查看与模式切换不产生节点。
- **M1-D2 工作区暂存、无中间文件**：操作进行中 AI 记录写入本轮 `director.jsonl`（工作区、未提交）；待审批 = 本轮最新未裁决 `proposal`；世界与 `data/` 都没有第二份方案文件；暂存只排除该轮 `director.jsonl`，操作结束时与其裁决、世界内容一起提交为一个节点。
- **M1-D3 原生工具调用**：M1 的模型只通过 OpenAI 兼容的原生 `write`/`edit` 工具调用表达文件操作，一次应答可带多个调用。（2026-11-03 修订：工具循环由 D26 取代——工具集扩为 `read`/`list`/`write`/`edit`/`delete`，记录升 v3。）
- **M1-D4 操作集与 frontmatter**：`write` 整写 + `edit` 唯一精确匹配；frontmatter 由模型书写，引擎校验可解析且 `type`/`title`/`description` 非空，失败丢弃操作 + warning；2026-10-09 起 `type` 自由且路径不决定类别。
- **M1-D5 index 初始化后交给用户与 AI**：程序只写最小骨架，之后不读写；概念变化由模型同步更新。
- **M1-D6 导演记录为唯一事实文件**：每轮 `director.jsonl` 的 `proposal`/`approved`/`rejected`/`failed` 记录完整保存用户输入、模型输出原文与解析结果（读取与批准以解析结果为准）；被拒、被替换、失败的候选都因此可从世界恢复。
- ~~**M1-D7 重新生成与普通生成同一流程**~~（2026-10-12 作废：重新生成功能移除，重做以分支语义回归 M3/FR-6.6）。
- **M1-D8 模式按世界保存**：`data/state/modes.json`；未知世界默认沉浸；切换不产生节点。
- **M1-D9 多 profile 凭据**：`data/credentials.json`；生成时读取，记录写入 profile 与 `base_url`，密钥永不入记录。
- **M1-D10 移除假 advance**：删除假端点与 `fake_generate.py`，测试与前端改走 proposals 流程。
- **M1-D11 核心概念组织建议（2026-10-09 修订）**：`characters/`、`lore/`、`lore/events/` 分别是角色、设定、事件的推荐组织路径，不构成类型约束；概念身份只由 frontmatter 解析决定。
- **M1-D12 完整方案修改（2026-10-01 修订：取消修订替换，本条不再生效）**：原语义为“修改只在创作模式的待审批方案上进行；模型基于当前完整方案与修改意见重新提交完整方案，替换待审批，旧候选留在记录中”；现待审批为严格决策点，调整走拒绝后重新发起生成。
- **M1-D13 流式与取消后置**：M1 非流式调用、无 SSE、无取消、只显示生成状态；生成状态不持久化。（2026-11-03 修订：取消升为循环硬前置并随 D26 的 R2 阶段落地，记为 `failed(phase="cancelled")`；流式仍后置。）
- **后续修订（2026-09-29，M1.5）**：导演对话成为独立小阶段——纯问答不再免节点（每次发言写 `chat` 记录、对提案状态透明）、对话统一取代 `modify` 修改框（有待审批=修订替换、无待审批=新一轮推进）、`modify` 端点废弃；M1-D1 的“纯查看与纯问答不产生节点”修订为“纯查看与模式切换不产生节点”。见 [M1.5 导演对话](/plans/director-chat.md)。
- **后续修订（2026-10-01）**：待审批方案为严格决策点并全面阻断继续，取消修订替换（M1-D12 修订）——有待审批时不能发消息、不能生成，只能批准或拒绝（发消息 `409 conflict(pending)`）；任何带文件修改的输出按不合格记 `chat` 错误的时代随之结束（请求在入口被阻断）。调整走拒绝后重新发起生成（推进，可带导演指令）。对话来源的方案允许携带说明文字（回复里写调用之外的文字，存入 `proposal.output.text` 展示；M1.5 的“提交方案时不写说明”限制取消）。实现层移除与门禁（`based_on`/候选链/`instruction` 不再产生）**已落地**；旧记录保持可读。见 [M1.5 导演对话](/plans/director-chat.md) 的“后续修订”与 [Key Decisions](/decisions/key-decisions.md) D19/D20。
- **后续修订**：节点粒度细化为“一次已结束的用户操作”（M1-D1/D2 修订）——AI 记录条目进行中只写工作区日志、不提交，连续 AI 操作不各自成节点；创作生成改暂存、批准/拒绝把该操作的记录与裁决合并为一个节点（主题 `round-XX: advance` / `world: update`）；工作区暂存只排除该轮 `director.jsonl`（干净度检查与外部改动列举按 `AppOwned` 排除，外部改动仍报 `409 workspace_dirty`）。对照主流编码 agent 的共识（Aider/Cline/Kilo Code/opencode/Claude Code/Cursor/stagewise/Warp）。见 [Key Decisions](/decisions/key-decisions.md) D22 与 [M3 统一历史](/plans/m3-history.md)。

# 定稿与同步

（无待确认项）逐项评审覆盖全部原待确认项，本页决策为 M1-D1 – M1-D13；2026-09-28 两轮收敛（删除草稿；合并拒绝/放弃；删除增量修改；存储模型改为记录即提案；协议补充多调用与不可用调用的处理；流式与取消后置）后为重新实现的基线。（2026-11-03：流式仍后置；取消与工具循环由 D26 取代，见 [生成层重做](/plans/generation-agent-loop.md)。）已同步：[MVP Stages](/plans/mvp-stages.md)、[Key Decisions](/decisions/key-decisions.md)、[Open Questions](/open-questions.md)、[World Bundle Structure](/conventions/world-bundle-structure.md)、[Index](/index.md)。测试定义见 [M1 详细测试方案](/plans/m1-test-definition.md)（按 M0 做法在实现阶段补充）。

# 评审修订（2026-09-28 二轮：存储模型与协议）

二轮收敛：**存储模型**从“运行时 pending 文件 + 交互节点记录”改为“记录即提案”（每次用户输入一个节点、提案全文在记录中、待审批由记录推导、删除运行时方案文件与对账）；**协议**维持原生 `write`/`edit` 工具调用，补充一次应答可带多个调用、参数无法使用的调用不让整次应答失败；**流式与取消后置**（非流式调用、生成状态轮询，无 SSE）；**提交时机与原文留档**：生成类输入在输出结束时一次提交，记录同时保存解析结果与 AI 逐字原文（读取以解析结果为准）。一轮收敛保留：删除运行时草稿（失败/取消只留交互记录）、`reject` 与 `discard` 合并为单一拒绝、删除 `revise` 增量机制（修改改为完整方案重生成）、`regenerate` 与普通生成同一管线。

# 评审修订（2026-09-25）

独立评审后修订的要点：新增/替换两类节点校验分支；未生效裁决即时落盘；沉浸提取/效果失败补降级为 pending 与界面入口；效果事务补“写盘 → commit → 删除 pending”的顺序与崩溃窗口对账；方案与变更模型改归 `runtime`、engine 只留规则；提取上下文补概念正文与 update 合并规则；补创作模式 tip 轮重生成与零轮错误码；决策端点强制携带标识 id 并统一按世界锁；断开语义以正文流结束为界拆分；事件 v1 归一化并明确 v0 读取；工作区 v2 对账保留 mode；概念 frontmatter 合成公式定稿。

逐项评审（2026-09-25 起）：第 1 项定稿为交互级节点（M1-D1）；第 2 项定稿为失败记录 + 运行时草稿引用（M1-D2，已于二轮收敛删除草稿）；第 3 项定稿为原生工具调用文件操作生成（M1-D3，二轮补充多调用与不可用调用的处理）；第 4 项定稿为 `edit`（优先）+ `write` 两种操作与模型全权 frontmatter（M1-D4）；第 5 项定稿为程序仅初始化 index、之后交给用户与 AI（M1-D5）；第 6 项定稿为导演记录合并为唯一事实文件、完整保留 I/O（M1-D6）；第 7 项定稿为重生成前置与范围（M1-D7）；第 8 项定稿为模式按世界保存（M1-D8）；第 9 项定稿为多 profile 凭据（M1-D9）；第 10 项定稿为直接移除假 `advance` 端点（M1-D10）；第 11 项定稿为事件概念放 `lore/events/` 子目录（M1-D11）。

（本节为历史记录；D2、D3、D6、D7 的内容已于 2026-09-28 二轮修订，并新增 M1-D12、M1-D13。）

关联：[MVP Stages](/plans/mvp-stages.md)、[M0 走通脊柱](/plans/m0-spine.md)、[World Bundle Structure](/conventions/world-bundle-structure.md)、[Key Decisions](/decisions/key-decisions.md)、[Open Questions](/open-questions.md)、[Commit Hygiene](/conventions/commit-hygiene.md)。
