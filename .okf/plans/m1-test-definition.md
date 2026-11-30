---
type: Plan
title: M1 详细测试方案
description: M1 核心叙事闭环的风险驱动测试定义——提交粒度、工作区暂存与恢复、工具调用映射、效果事务、模式门禁与凭据边界。
status: active
stale_after: "2027-03-15T00:00:00Z"
---

# 目标

验证 M1 核心叙事闭环的可观测契约：每个用户动作恰好产生一个历史节点、待审批方案可由世界历史完整恢复、世界只在生效时改变、效果失败可回滚、模式门禁与并发不变量成立。

本文**只依据规格**定义用例：语义与决策取 [M1 核心叙事闭环](/plans/m1-core-loop.md) 的“核心模型 / 数据模型 / API 与错误码 / 已定稿决策”，验收取 [MVP Stages](/plans/mvp-stages.md)。用例不按当前实现结构推导，用作独立审计与回归基线；与现有套件的差集审计及落地见下方“执行状态”。

# 定义原则

- **黑盒可观测**：只断言外部事实——Git 历史（commit 数、树内容、`director.jsonl` 记录）、world 目录字节、`data/` 文件集合、API 响应码与载荷。
- **动作即节点**：主断言是“一次用户动作 → commit 增量恰为 1”，用相对增量而非绝对提交号，避免与 M0 历史耦合。
- **世界历史唯一事实源**：恢复类用例断言重启、仅复制 world、复制整个数据根后从 Git 还原，而不是依赖进程内状态。
- **负面同样留痕**：拒绝、失败、非法操作断言“记录存在 + 正文与概念不变”。
- **不固化数量**：不写易漂移的用例总数；风险等级用于排序执行优先级。

# 用例矩阵

> 本节 A–F、H–J 是 2026-09-28 的 M1 原始 `proposal` 时代矩阵，保留用于追溯规格演进；R2 后当前事件、审批与节点语义以 [生成层重做](/plans/generation-agent-loop.md) 的 v3 定义为准。G 组另已随重新生成移除作废。当前测试文件映射见「执行状态（当前覆盖）」。

## A 节点与提交粒度（M1-D1）

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-A01 高 | 沉浸、无待审批、有效凭据；触发一次生成 | +1 commit，同一节点内含 `proposal` 与 `approved(auto:true)` 及应用结果；出现新轮正文；无待审批 |
| M1-A02 高 | 创作、无待审批；触发一次生成 | +0 commit（提案写入工作区暂存、不提交）；正文与概念字节不变；出现待审批；有效轮号不推进 |
| M1-A03 高 | 创作、有待审批；批准 | +1 commit 含 `proposal`（来自工作区暂存）+ `approved` 与应用结果；待审批清空；正文生效 |
| M1-A04 高 | 创作、有待审批；拒绝 | +1 commit 含 `proposal`（来自工作区暂存）+ `rejected`；正文与概念字节不变；无待审批 |
| M1-A05 高 | 创作、有待审批；修改 | +1 commit 含新 `proposal`；旧候选仍在自身记录；正文不变 |
| ~~M1-A06~~ | 2026-10-12 随重新生成移除 | — |
| M1-A07 高 | 模型无输出或连接/认证错误；触发生成 | +1 commit 仅含 `failed`；正文不变；待审批结束 |
| M1-A08 高 | 连续 N 次已结束的用户操作（批准/拒绝/失败/对话混合，均合法），期间混有暂存生成 | 已结束操作为 N 时 commit 增量 = N；未裁决的暂存生成 +0 |
| M1-A09 高 | 反复 GET 当前方案与剧情列表 | commit 数不变，world 文件字节不变 |
| M1-A10 中 | 切换模式 | 不产生新 commit |

## B 工作区暂存与恢复（M1-D2/D6）

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-B01 高 | 生成含 `edit` 操作的方案；读取记录 | `proposal.files[].content` 为应用后最终内容；方案可凭记录逐字恢复 |
| M1-B02 高 | 生成后扫描 world 工作树与 `data/` | 不存在提案、草稿或第二份历史文件；未裁决提案只写在本轮 `director.jsonl`（工作区、未提交），不做 `git add`/commit |
| M1-B03 高 | 构造“本轮最新记录为 `proposal` / `approved` / `rejected` / `failed`”四种状态 | 仅 `proposal` 判定为待审批，其余均无待审批；暂存行不影响其它路径的干净度判定 |
| M1-B04 高 | 有待审批时再次生成 | 返回 `conflict(pending)`；不产生新记录 |
| M1-B05 高 | 有待审批时重启进程再读取 | 待审批内容与重启前逐字一致，可继续批准 |
| M1-B06 高 | 仅复制 world 目录到新数据根后打开 | 待审批与全部历史一致恢复 |
| M1-B07 高 | 复制整个数据根后打开 | 待审批、历史与模式一致恢复 |
| M1-B08 中 | 逐行读取各轮 `director.jsonl` | 每行自带 `schema_version` |
| M1-B09 高 | 已裁决 `proposal_id` 再次批准/拒绝，或批准携带旧 `proposal_id` | 同 `proposal_id` 幂等返回首次结果；旧/未知 `proposal_id` 返回 `not_found`；不产生重复裁决 |
| M1-B10 中 | 检查被拒、被替换、失败的候选 | 三者都完整保存在记录中，可从世界恢复 |

## C 生成与工具调用映射（M1-D3/D13）

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-C01 高 | 触发生成后立即查询 | POST 返回 202；当前方案接口显示生成中；完成后转为待审批或新轮 |
| M1-C02 高 | 生成中再次生成 / 决策 / 切换模式 | 均返回 `conflict(generating)` |
| M1-C03 中 | 生成中重启进程 | 无残留生成中状态；重新发起可成功 |
| M1-C04 高 | 模型一次应答返回多个工具调用（参数内容含任意文本） | 全部调用按顺序映射；参数内容逐字保留、无需转义 |
| M1-C05 高 | 某个调用的参数无法使用（缺字段、类型不符）或工具名未知 | 该调用丢弃并记 warning 与原因；其余调用照常处理，不让整次应答失败 |
| M1-C06 高 | `write` 新路径 / 整体改写已有路径 | 按完整内容创建或覆盖 |
| M1-C07 高 | `edit` 旧文本在当前内容中恰好出现一次 | 完成唯一精确匹配替换 |
| M1-C08 高 | `edit` 旧文本出现 0 次或多次 | 丢弃该操作并记 warning；其他操作不受影响 |
| M1-C09 高 | 模型输出缺少正文操作 | 该次生成判定失败，写 `failed` 记录 |
| M1-C10 中 | 检查 `proposal` 记录 | `prompt.id` 与 `prompt.hash` 记录所用模板及其哈希 |
| M1-C11 高 | 生成期间观察 world；并在输出结束前终止进程 | 生成期间世界无写入；被终止的尝试不落历史；重发正常 |
| M1-C12 中 | 模型原文与解析结果不一致（含部分输出） | 记录同时保存 `output.raw` 逐字原文与解析 `files`；读取与批准以 `files` 为准 |

## D 路径与 frontmatter（M1-D4/D5/D11）

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-D01 高 | 操作 `plot/round-XX/narrative.md` | 允许 |
| M1-D02 高 | 操作任意非保留路径的有效概念 Markdown 以及根 `index.md` | 允许（概念按 frontmatter 解析识别；`index.md` 允许模型编辑） |
| M1-D03 高 | 操作 `world.json` | 一律拒绝 |
| M1-D04 高 | 绝对路径、含 `..`、越出世界或穿越符号链接的路径 | 一律拒绝并记 warning；世界外无写入、无读取泄露 |
| M1-D05 高 | frontmatter 为非法 YAML | 丢弃该操作并记 warning |
| M1-D06 高 | frontmatter 缺 `type`/`title`/`description` | 丢弃并记 warning |
| M1-D07 高 | `type` 与目录习惯不符，或使用未知但非空的 `type` | 允许；路径不决定类型，未知类型合法 |
| M1-D08 中 | 创建世界后反复推进 | `index.md` 创建时为最小骨架、之后字节不变；程序不校验链接完整性 |

## E 批准、拒绝与效果事务

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-E01 高 | 待审批未批准期间检查正文与概念 | 仅 `director.jsonl` 增长；正文与概念字节完全不变 |
| M1-E02 高 | 批准携带非最新或已裁决 `proposal_id` | 返回 `not_found`；世界不变 |
| M1-E03 中 | 工作树存在未提交修改时批准 | 拒绝并保持待审批（沿用 M0 工作树不变量） |
| M1-E04 高 | 正常批准 | 应用文件 → 追加 `approved` → 单 commit；恰好 +1 commit |
| M1-E05 高 | 注入应用或 commit 失败 | 文件与 ref 还原、index 干净、无半成品；待审批保持可重试 |
| M1-E06 高 | 重复批准同一 `proposal_id` | 直接返回首次 approve 的 commit；不新增提交 |
| M1-E07 高 | 沉浸模式下生成成功 | `proposal` 与 `approved(auto:true)` 在同一 commit |
| M1-E08 高 | 拒绝 | 追加 `rejected` 引用 `proposal_id`；正文与概念不变 |

## F 修改语义的后续替代（M1-D12 / D19）

> `modify` 端点与独立修改框先由导演对话取代；2026-10-01 又取消待审批期间的修订替换。下列矩阵按现行语义定义：待审批时全面阻断继续，调整必须拒绝后重新发起生成；旧的 `instruction`、`based_on` 与候选链只要求兼容读取，不再产生。

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-F01 高 | 沉浸模式提出具体修改 | 不可用或被拒；需切换创作模式；不产生修改提案 |
| M1-F02 高 | 创作模式有待审批时发送导演消息或继续生成 | `409 conflict(pending)`；待审批保持；世界不变 |
| M1-F03 高 | 拒绝待审批后重新发起推进，可携带导演指令 | 正常产生独立新方案；不产生 `based_on`、候选链或 `input.type=instruction` |
| M1-F04 中 | 读取历史中的 `instruction`、`based_on` 或候选链 | 保持可读，不影响当前待审批推导 |
| M1-F05 中 | 新方案在写调用旁附带说明文字 | 说明保留在 `proposal.output.text`，不参与文件校验 |

## G 重新生成（M1-D7）

（2026-10-12 修订：重新生成/重做功能已完整移除——重做即分支，分支语义回归 M3/FR-6.6；下述相关条目为历史记录，不再适用。）

（G01–G07 全组作废；以下为历史用例行。）

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-G01 高 | 存在待审批时重新生成 | `conflict(pending)` |
| M1-G02 高 | 零有效轮（无 `narrative.md`）时重新生成 | `conflict(no_round)` |
| M1-G03 高 | 有有效轮时重新生成 | 目标 = 最高有效轮目录；轮号不变；commit 按用户输入计数 |
| M1-G04 高 | 重新生成生效 | 该轮受管路径先还原到首次 `approved` 的 `base_node`，再应用新方案；正文与概念整体替换；旧版本仍可从历史读取 |
| M1-G05 中 | 沉浸模式重新生成 | 自动生效单节点（`proposal`+`approved` 同一 commit） |
| M1-G06 中 | 创作模式重新生成 | 生成节点进入待审批，批准后 +1 节点，共 2 节点 |
| M1-G07 中 | 对更早的已关闭轮次请求重新生成 | 不在范围；不得静默改写更早轮（需 M3 回退） |

## H 模式与并发（M1-D8）

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-H01 高 | 新世界首次读取模式 | 默认 `immersive` |
| M1-H02 高 | 打开已记录模式的世界；切换模式 | 读取 `data/state/modes.json` 的按世界值；切换更新且不产生节点 |
| M1-H03 高 | 有待审批时创作→沉浸；或生成中切换 | `conflict(mode_blocked)` / `conflict(generating)` |
| M1-H04 中 | 沉浸→创作 | 允许 |
| M1-H05 高 | 同一世界并发两次生成 | 至多一个生成任务；第二个 `conflict` |
| M1-H06 中 | 生成调用进行中发起读取 | 读取可响应（模型调用不持锁） |
| M1-H07 中 | 两个世界各自生成 | 互不阻塞，各自提交正确 |
| M1-H08 高 | 待审批/裁决与效果事务并发 | 按世界锁串行化，无半应用状态可见 |

## I 凭据与运行时边界（M1-D9/D2）

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-I01 中 | 多 profile，切换 `active` | 生成按 `active` 读取；改文件即生效 |
| M1-I02 高 | 检查 `proposal` 记录、日志与错误详情 | 记录含 `generator.profile` 与 `base_url`；任何位置都无密钥 |
| M1-I03 高 | 凭据缺失或非法 | 应用照常启动；仅生成时返回 `credentials_missing` |
| M1-I04 高 | 连接/认证/超时/服务端/协议/无输出等失败 | 均写 `failed` 记录并留痕，种类可被观测；应用不崩溃 |
| M1-I05 高 | 扫描 `data/` 目录 | 只含凭据、模式、workspace 指针与非历史的进程内生成状态；无提案/草稿/第二份历史 |
| M1-I06 中 | 写模式状态的过程观察 | 原子写，不产生半写文件 |

## J API 契约与只读性

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M1-J01 高 | 空触发 / 空修改意见 / 非法模式 / 非法路径 | `invalid_request`（422） |
| M1-J02 高 | `pending` / `generating` / `mode_blocked` / `no_round` | `conflict`（409）且 `details.reason` 对应 |
| M1-J03 中 | 世界或提案不存在 | `not_found`（404）且 `details.reason` 为 `world`/`proposal` |
| M1-J04 中 | 批准写盘失败 | `effect_failed`（500）且已回滚 |
| M1-J05 高 | GET 当前方案 / GET 剧情 | 纯只读：不产生 commit、不写文件 |
| M1-J06 中 | GET 剧情 | 只列有 `narrative.md` 的轮，附 `mode` 与待审批摘要 |
| M1-J07 高 | POST 生成 | 立即 202 并轮询；无 SSE/流式事件 |
| M1-J08 中 | 调用 M0 假推进端点 | 不再存在（`not_found`/无效） |

# 契约定稿（对账结果，2026-09-28）

规格内部与执行记录之间的四处张力已对账定稿，用例按下列口径断言：

- **`model_error 502` 不落地**：M1 生成异步（POST 202 + 轮询），模型失败一律写 `failed` 节点并经状态接口的 `last_failure` 暴露；仅凭据缺失在启动生成时同步返回 `credentials_missing`（503）。OpenAPI 描述表残留的 502 条目无端点声明，属保留占位。对应 M1-A07/I04/J07。
- **旧修订记录保持兼容**：历史中的 `instruction`、`based_on` 与候选链保持可读；现行流程不再产生它们，调整通过拒绝后重新发起推进完成。对应 M1-F02–F04/G01。
- **`effect_failed` 落地为 500**：`EffectFailed` 经统一错误结构映射为 `effect_failed`（500）；受控故障注入下断言世界未变、待审批保持可重试。对应 M1-E05/J04。
- **提交计数用相对增量**：一律断言“动作前/后 commit 数之差”，不依赖绝对提交号或 M0 提交数量。对应 M1-A08。

# 执行状态（当前覆盖）

M1 原始契约套件在后续重构中删除。当前契约覆盖主要由 `test_api_runs.py`、`test_engine_loop.py`、`test_world.py`、`test_world_commit.py`、`test_world_effects.py`、`test_world_files.py`、`test_world_history.py`、`test_world_nodes.py`、`test_llm.py` 与 `test_tools.py` 承担，覆盖节点粒度、生成/审批/取消、事件读取、工具映射、效果事务、凭据与失败路径。

2026-09-28 的原始契约为 255 通过 / 3 跳过（后续收尾为 260/3）；2026-09-29 M1.5 导演对话落地后，相关用例迁移到对话路径。当前导演对话覆盖见 `test_api_runs.py`、`test_engine_loop.py`、`test_edit_input.py` 与 `test_world_history.py`；这些数字是历史执行记录，不是当前测试数量。

# 执行矩阵

- 快速反馈：`uv run pytest -q server/tests/test_api_runs.py server/tests/test_engine_loop.py server/tests/test_world.py server/tests/test_world_commit.py server/tests/test_world_effects.py server/tests/test_world_files.py server/tests/test_world_history.py server/tests/test_world_nodes.py server/tests/test_llm.py server/tests/test_tools.py`。
- 后端回归：`uv run pytest -q`，目标是当前全量用例通过。
- 静态质量：`uv run ruff check server`。
- 前端：`npm --prefix web run lint` 与 `npm --prefix web run build`。
- 端到端：每动作一节点、创作审批/拒绝、待批准阻断、失败留痕、生成期节点变化拒绝、重启恢复、跨世界并发（对齐 [M1 核心叙事闭环](/plans/m1-core-loop.md) 验收）。
- 真实模型（2026-09-29 的历史验收）：当时完成两种模式推进、沉浸重新生成与创作修改后批准；其中“修改后批准”流程已于 2026-10-01 被待审批阻断 + 拒绝后重新生成取代，工具调用成功率与提示词预算继续按需观察。
- 不固化易漂移的测试数量。

# 覆盖差距与后续

M1 不覆盖，故本文件不定义：流式与 SSE（仍后置）、多候选持久化、失败续写、脏工作树自动修复（M5）、世界更新方案与角色能力（M2）、回退与分支（M3）、提示词树（M4）。（2026-11-03：取消与 AI 受控读取世界状态由 [D26](/decisions/key-decisions.md) 的 R2 阶段落地，测试矩阵见 [生成层重做](/plans/generation-agent-loop.md)。）

真实模型对工具调用的遵循度（漏写文件、参数不合用、`edit` 唯一匹配失败率）依赖真实端点采样，不作为确定性自动化断言，只做观察指标。手工验收与调用健壮性观察结果决定是否扩展本文件，而不是在实现中加入隐式兜底。

关联：[M1 核心叙事闭环](/plans/m1-core-loop.md)、[MVP Stages](/plans/mvp-stages.md)、[M0 详细测试方案](/plans/m0-test-definition.md)、[World Bundle Structure](/conventions/world-bundle-structure.md)、[Commit Hygiene](/conventions/commit-hygiene.md)。
