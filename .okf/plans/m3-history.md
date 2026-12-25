---
type: Plan
title: M3 统一历史
description: M3 的节点列表与剧情轮分组、回退、分支、线路切换与垃圾回收；决策 M3-D1–M3-D8、数据模型、模块要点、工作包与验收（2026-10-13 定稿，含用户四项裁定）。
status: stable
stale_after: "2027-04-30T00:00:00Z"
---

# 术语与目标

- **节点**：Git 中保存一个可恢复叙事状态的 commit（FR-6.3、DESIGN §6.2）。本产品历史恒线性（每节点恰一个父），节点列表沿第一父链。
- **线路**：Git branch 表达的历史线（DESIGN §6.2）；`main` 为默认线（`DEFAULT_LINE`）。
- **回退**：当前线路 ref 移动到目标节点并重建工作区；其后内容从当前线路不再可见，允许后续垃圾回收（FR-6.5）。
- **分支**：保留原线路，从目标节点创建并切换到新线路（FR-6.6）。
- **垃圾回收（GC）**：回收无引用 Git 对象（FR-6.8）；M3 提供显式预览与执行入口（用户裁定：提供入口和详细信息）。

目标（[MVP Stages](/plans/mvp-stages.md) M3）：用户可见地浏览叙事节点并执行回退与分支，剧情正文、世界状态和导演历史三者一致恢复（FR-6.1/6.2/6.7、NFR-3）。

做：

- 节点列表与剧情轮分组查询（commit + 交互归属；FR-6.9 轮为逻辑分组）；
- 回退（移动当前线路 ref，其后内容不再可见；从目标节点继续形成新历史）；
- 分支（创建、命名）与线路切换（FR-6.6）；
- 垃圾回收：预览（不可达对象统计与明细）与执行（prune）；GC 明细中的不可达 commit 可先「保留为线路」再回收；
- 回退/分支/切换后重建工作区（OKF 与导演记录的可见视图随工作区恢复，前端刷新既有查询即可）；
- 历史操作与进行中方案的冲突校验（生成中/待审批/脏工作区）；
- 历史面板：中间栏视图，左栏导航进入（用户裁定，同世界状态的处理）。

不做：

- 交互级节点的创建规则；历史操作本身不产生叙事节点（见 M3-D1）；
- 合并提交、三方合并、cherry-pick、rebase 等 Git 高级操作；
- 自动 GC（只提供显式入口）与不可达对象的自动保留策略；
- 外部编辑的完整支持（监听、把手改提交为节点、自动合并——M5）；
- 提示词树（M4）、摘要与历史压缩、SSE 流式。（2026-11-03：取消由 D26 的 R2 阶段落地，不属 M3。）

复用边界（2026-10-13 对照代码复核）：已有——`git.py` 的 ref/HEAD 读写（`set_ref`/`set_head`/`head_state`/`restore_head`/`delete_ref`/`branch_list`）、工作区脏检测（`worktree_changes`）、`loader.resolve_line` 的线路恢复、`runtime/state.py` 的 `current_line` 指针（M0 起）、`history.py` 的记录读取与节点内文件读取（当时的 `file_at`，2026-11-04 随 R2 清理由 `git`/`files` 直接承担）、M2-D10 手改处理（脏工作区报错）。缺失——节点遍历与归属解析、分支创建与命名校验、线路切换的全量工作区重建（checkout/reset 语义）、回退的 ref 移动事务、dulwich GC 封装、历史 API 与前端历史面板。

# 决策（M3-D1 – M3-D8）

- **M3-D1 节点与历史操作的提交语义**：节点 = commit，节点列表沿第一父链（本产品无合并提交）；不再有 `category`/轮号/动作展示元数据；交互节点在 commit 消息末尾带一行 `Interaction-Id: <32 位小写 hex>` 关联交互，事件按 `interaction_id` 归属（2026-12-15 修订：删除原主题前缀与变更路径兜底规则）。**历史操作（回退/分支/切换/GC）不产生叙事节点、不写 `director.jsonl`、不新增 commit**——Git ref 变化即事实源；这是对 FR-6.10「纯查看与历史操作是否创建节点」的裁定。
- **M3-D3 分支语义**：从目标节点创建新 ref（= 目标 sha）并切换到新线路；原线路 ref 不动。分支名用户可命名，校验 Git ref 规则（非空、不含空白/`..`/`~^:?*[\\`、不以 `-`/`.`/`/` 开头或以 `.lock` 结尾）；重名 → `409 conflict(reason="branch_exists")`。目标节点默认为当前线路上的节点；**扩展**：允许对象库中任意 commit sha（含 GC 明细中的不可达 commit），用于回收前救回——此为对 FR-6.5「目标节点」的增强，记入偏离。重做路径 = 从更早节点分支（2026-10-12 重新生成移除后的既定回归）。
- **M3-D4 线路切换**：HEAD 指向目标线路并全量重建工作区到该线 tip；`workspace.json.current_line` 更新。运行时状态：模式（`modes.json`）与玩家指针（`players.json`）按世界保存、不随线路变化；玩家实体在目标线不存在时指针悬空 → 既有「悬空视为未指定」语义自然生效。重启后状态保持（ref + 工作区即事实源）。
- **M3-D5 冲突门禁（用户裁定）**：回退/分支/切换/GC 一律在世界锁内执行并要求——生成中 → `409 conflict(reason="generating")`；**有待审批方案 → `409 conflict(reason="pending")`（全部禁止，保持严格决策点）**；工作区脏（含已暂存）→ `409 conflict(reason="workspace_dirty")`。非法目标/名称 → `422`；目标不在对象库或不是 commit → `404/422`；切换目标线路不存在 → `404 not_found`。
- **M3-D6 垃圾回收（用户裁定：提供入口和详细信息）**：显式双入口——预览（不可达对象统计：数量、字节估计、类型分布；明细列出不可达 commit 的 sha/主题/时间）与执行（dulwich `garbage_collect(prune=True)`）。可达性**不计 reflog**（`find_unreachable_objects(include_reflogs=False)`），保证回退后对象可回收（与 FR-6.5「不再可见」一致）。预览明细中的 commit 提供「保留为线路」操作（走分支端点，M3-D3 扩展）；执行前不要求工作区干净（GC 不动工作区），但要求非生成中、无待审批；**预览为只读、不受门禁**（2026-10-14 规格复审定稿）。执行返回回收统计（`pruned_objects`/`bytes_freed`/packs 与 loose objects 前后数）。不做自动 GC。
- **M3-D7 世界历史视图与操作入口（用户裁定）**：左导航项命名**「世界历史」**（对齐「世界状态」），路由 `/worlds/:id/history`，与世界状态同款世界页外壳、导演栏保持常驻（2026-11-12 修订：状态/历史视图不再保留导演栏，见「界面布局（M3）」）；中间栏为**单栏整库树**（完整库的所有线路节点；初版为泳道图，2026-11-13 修订为世代树点线图，见「界面布局（M3）」），不再分索引/内容两栏。回退/分支操作**内联在剧情与导演界面的每条记录下方**（参考主流 agent 在消息/记录下的操作），世界历史树在初版节点行放置同一套按钮（2026-11-13 修订后收进节点弹卡）；不设节点模态对话框。对 FR-1.2「历史操作在导演界面」的字面归属记需求偏离（同 2026-10-08 世界状态处理）。
- **M3-D8 轮级回退为界面便利**：FR-6.9 的两种粒度是同一恢复能力；节点级「回退到此」为基元（内联在记录下方与树节点行），剧情轮卡片标题另提供「回退到本轮之前」（目标 = 该轮首节点的前驱）作为便利入口，不新增语义。

# 数据模型

不新增独立记录文件（FR-6.4）；节点与交互的关联只在 commit 消息末尾一行 `Interaction-Id` trailer 中（2026-12-15 修订）。`workspace.json` 仅 `current_line` 在分支/切换时更新（schema 不变）；`modes.json`/`players.json` 不变。

## 节点条目（API 派生）

- `sha`（40 位）、`short`（8 位）、`subject`（提交主题首行）、`at`（commit_time ISO）；
- ~~`category` / `round` / `action`~~（2026-12-15 删除）：节点标签用提交主题（空主题退回 short）；不再暴露轮号或动作字段；
- `parents`（父 sha 列表，通常 1 个）与 `tips`（该节点所属的线路名列表，非 tip 为空）——供前端做整库车道布局与分叉点判定（多于一个子节点的节点为分支点）；
- 节点覆盖**完整库**（所有线路可达的 commit），非仅当前线路。

## 线路条目

- `name`、`tip`、`current`（bool）、`tip_at`（tip 提交时间）。

## GC 载荷

- 预览：`{objects: {count, bytes, types: {commit, tree, blob, tag}}, commits: [{sha, short, subject, at}]}`（commits 为不可达 commit 明细，时间倒序）；
- 执行结果：`{pruned_objects, bytes_freed, packs_before, packs_after, loose_objects_before, loose_objects_after}`（dulwich `GCStats`）。

# API

均在世界锁内、阻塞 Git 工作走工作线程（沿用 `asyncio.to_thread` 模式）；读端点不写世界、不产生节点。

- `GET /worlds/{id}/history`：`{world, current_line, lines: [BranchPayload], nodes: [NodePayload]}`——`nodes` 覆盖**完整库**（所有线路可达节点，含 `parents`/`tips`），前端据此构建单栏整库世代树（初版为泳道树）；`current_line` 标出当前线路。实现偏离：`BranchPayload` 只含 `name`/`tip`/`current`（不含 `tip_at`，节点时间由 `nodes` 提供）；回退成功返回 `{world, line, tip}`（不含 `nodes`），节点列表由客户端重新拉取 `/history`；分支名上限为 64 字符（Windows 引用文件路径约束）。
- `GET /worlds/{id}/branches`：`{branches: [BranchPayload]}`（线路列表；也可由 history 的 `lines` 提供，保留独立端点为契约对齐）。
- `POST /worlds/{id}/history/rollback`：body `{node}`；成功返回 `{world, line, tip, nodes}` 同款摘要；门禁见 M3-D5，目标规则见 M3-D2。
- `POST /worlds/{id}/history/branch`：body `{node, name}`；创建并切换；成功返回 `{branch, world, line, tip}`。
- `POST /worlds/{id}/history/switch`：body `{line}`；成功返回 `{world, line, tip}`；目标不存在 → `404`。
- `GET /worlds/{id}/history/gc`：GC 预览（只读统计，不回收）。
- `POST /worlds/{id}/history/gc`：执行回收；门禁见 M3-D6。

错误结构沿用 `{code, message, details}`；`conflict` 的 `details.reason ∈ {generating, pending, workspace_dirty, branch_exists}`。OpenAPI → `schema.d.ts` 再生成。

# 模块实现要点

- `world/git.py`：`walk_graph()`（遍历所有 ref 可达 commit，返回 sha/主题/时间/父列表/所属线路提示，供整库树）；`create_branch(name, sha)` 与分支名校验；`reset_hard(path, line)`（全量重建工作区到 ref tip，内部用 HEAD/ref 状态快照 + 失败恢复，复用 `head_state`/`restore_head`）；`move_ref(path, line, sha)`（回退）；`unreachable_objects(path)` 与 `run_gc(path)`（dulwich `find_unreachable_objects(include_reflogs=False)` / `garbage_collect(prune=True)`）。
- `world/attribution.py` / `world/views.py`（2026-12-16 由 `world/history.py` 拆分；状态推导在 `world/log_state.py`）：`interaction_nodes` 读当前线第一父链 commit 消息末尾的 `Interaction-Id` trailer 建立 `interaction_id → sha`；`input_nodes` / `round_story_flow` 按交互 ID 取节点；整库图辅助（父列表/线路 tip/分支点判定）。`node_meta` 与日志 diff 归属已删除（2026-12-15 修订）。
- `interface/flow.py`：`views.round_story_flow`、`branches`、`rollback`、`branch_line`、`switch_line`、`gc_preview`、`gc_run` 编排；统一门禁（M3-D5/M3-D6）；成功后更新 `workspace.json.current_line`（分支/切换）并返回刷新载荷。
- `engine`：无新任务；生成中状态查询复用 `GenerationRunner.is_generating`（2026-12-11 起为 `runner.runs.is_generating`）。运行时状态重置即 M3-D4 的指针语义（无需额外状态文件）。
- `api/history.py`（新增 router）+ `api/schemas.py`（Node/Branch/History/Gc 请求响应模型）；`web/openapi.json` 与 `schema.d.ts` 再生成。
- `frontend`：`WorldHistoryView.tsx`（中间栏单栏整库世代树点线图；2026-11-13 由初版泳道图修订）——布局计算见 `web/src/lib/historyTree.ts`，SVG 贝塞尔连线、画布平移/缩放、点击节点弹卡展示标题/时间/短码/线路末端与回退/分支操作、顶部清理与返回剧情按钮及线路切换图例；`HistoryActions.tsx`（回退/分支小图标内联操作条，图标来自 `icons.tsx` 的内联 SVG）内联到剧情记录、导演记录与历史节点弹卡；清理对话框（预览统计 + 可清理节点明细 + 逐行「保留为线路」小图标 + 二次确认执行）；回退确认与分支命名对话；门禁禁用与提示（脏工作区由服务端 `409 workspace_dirty` 报错，展示不一致路径后重试）。`App.tsx` 增 `/worlds/:worldId/history` 路由（与 state 同外壳；2026-11-12 修订：外壳在状态/历史视图下不渲染导演栏），`AppNav` 增「世界历史」项，`api/client.ts` 增端点，文案全中文。

# 界面布局（M3）

- 世界页三态中间栏：剧情 / 世界状态 / 世界历史。导演栏只在剧情视图渲染（2026-11-12 修订，推翻 2026-10-08「右栏常驻、切换不重挂载」的外壳）：世界状态与世界历史为满宽单列（`story-page-solo`），把导演栏让出的宽度还给树与文件浏览；导演栏随视图切换卸载，切回剧情视图即恢复（宽度偏好仍按世界保留），导演线程也只在剧情视图轮询。
- **世界历史 = 世代树点线图**（2026-11-13 修订，推翻「泳道图 + 节点行列表」）：y 为距根的世代数（分叉的兄弟同排）、x 为 Reingold–Tilford 居中子树列，树**自上而下**生长（根在顶部、最新节点在底部）；节点渲染为「点 + 主题标签（过长截断，完整标题见 title）」，连线为 SVG 贝塞尔路径按线路着色（端点即圆心，点线串联）；点统一为线路色实心（当前节点 = 外环高亮，分叉点不做区分——2026-11-13 用户裁定）。布局数学在 `web/src/lib/historyTree.ts`（`buildTree`/`layoutTree`/`lineOrder`/`buildEdges`，node --test 覆盖）。**详情按需展开**：点击节点弹卡（subject 全文、时间、短码、线路末端、回退/分支操作），点空白或 Esc 关闭；不显示常驻文字行（短码、时间戳、chips）。**画布可平移（拖拽）与缩放**（Ctrl+滚轮 / 工具栏 ± / 重置回到当前节点，0.5–1.6×）。线路切换在顶部图例（色点 + 名称，点非当前项切换）。最初渲染自动居中到当前 tip。
- **操作内联、无模态对话框**：剧情界面每条剧情输入/正文记录下方、导演界面每条线程记录（对话、方案卡、决定）下方，均内联回退/分支小图标操作条（默认淡显、悬浮/聚焦显现；图标为内联 SVG，动作名保留为 `title`/`aria-label`）；世界历史树节点行同款（2026-11-13 修订：历史树的操作收进节点弹卡）。每个记录恰对应一个节点，映射精确。
- 破坏性操作（回退、执行清理）经二次确认；分支需命名输入并即时校验（重名/非法名映射为输入框红字）。
- **界面文案全中文、不使用英文缩写**：`GC`→「清理历史」，可清理对象按「节点/目录树/文件内容」表述，`tip`→「当前节点」，「保留为线路」；数据字段与 API 路径保持英文不变。
- 门禁：生成中/待批准时按钮禁用并提示原因；脏工作区由服务端 `409 workspace_dirty` 报错（自动恢复延后）。
- 操作成功后失效并刷新 story/director/tree/workspace 查询，中间栏切回剧情视图。

# 测试契约

风险驱动矩阵见 [M3 详细测试方案](/plans/m3-test-definition.md)（A 节点与分组、B 回退、C 分支、D 线路切换、E GC、F 冲突门禁、G API 契约与迁移）。高风险点：回退后三者一致恢复、回退后续写新历史的父链与轮目录复用、分支互不影响、GC 救回与可达性（不含 reflog）、pending/脏树/生成中门禁、复制 world 目录后线路完整（NFR-2）。

# 工作包

按依赖递进的实现顺序（不预设提交数量与边界，提交粒度见 [Commit Hygiene](/conventions/commit-hygiene.md)）：

| 工作包 | 交付物 |
|---|---|
| H0 | 设计与详细测试方案定稿（本文件 + 测试方案），并同步 `open-questions.md`、`key-decisions.md`、`mvp-stages.md`、`glossary.md` |
| H1 | `world`：节点遍历与交互归属、分支创建/命名校验、ref 移动与全量工作区重建、GC 封装（unreachable 统计 + prune）；`world` 单测 |
| H2 | `engine`/`interface`：历史操作编排与门禁（回退/分支/切换/GC）、`current_line` 指针更新；单测 |
| H3 | `api`：history/branches/rollback/branch/switch/gc 端点与 schema、OpenAPI 类型再生成；API 测试 |
| H4 | `web`：世界历史单栏整库树（初版泳道图，2026-11-13 修订为世代树点线图）、内联操作条与节点弹卡、清理对话框、回退确认与分支命名、线路切换、门禁恢复、client 与类型 |
| H5 | `test`：`test_world_nodes.py`、`test_history_flow.py`、`test_history_api.py`、`test_edit_input.py` 覆盖测试方案矩阵、输入锚点与损坏对象边界 |
| H6 | 执行结果与验收记录回填 |

# 验收

- 回退到 N3 后剧情正文、世界状态和导演历史均与 N3 一致（v3 已提交节点只含已结束交互，不含未提交待批准变更集），从 N3 继续生成形成新历史且父链正确；
- 分支后原线路仍可切回，两条线路互不影响（正文/世界/导演记录各自独立）；
- 回退与分支后重启进程状态保持；复制 world 目录到新数据根后线路与历史完整（NFR-2）；
- 历史操作在生成中/待审批/脏工作区时被 409 拒绝且不改变世界；脏工作区须由用户在应用外处理后再试（不提供列举或丢弃入口，M2-D10）；
- GC 预览列出回退产生的不可达对象，执行后对象被回收、当前线路不受影响；执行前「保留为线路」的节点不被回收；
- 全量验证：后端 `pytest`、`ruff`、前端 `oxlint` 与 `vite build` 全绿。

# 需求偏离（记录）

- 历史面板不放导演栏（FR-1.2 字面），改为中间栏视图 + 左栏导航进入（M3-D7，同 2026-10-08 世界状态处理）。
- GC 提供显式入口、明细与救回操作（FR-6.8 仅要求「允许后续回收」；入口与明细为增强，M3-D6）。
- 分支目标扩展到对象库任意 commit（M3-D3，用于 GC 前救回）。
- 历史操作不产生叙事节点（FR-6.10 裁定，M3-D1）。
- 脏工作区时拒绝历史操作并报错（自动恢复延后；open question 裁定，M3-D5）。
- 有待审批方案时禁止全部历史操作（open question 裁定，M3-D5）。

# 执行结果

M3 已实现并通过评审（2026-10-14）：H0–H6 工作包全部落地，并经 code-reviewer 与 code-simplifier 子代理评审、按结论修复。交付内容：

| 工作包 | 交付内容 |
|---|---|
| H0 | 设计与详细测试方案定稿（含前端设计三轮调整） |
| H1 | `world`：整库图（全 ref 可达、拓扑序）、交互归属、分支名校验与创建、`checkout_line`（ref 移动 + 硬重置 + 失败恢复）、`changed_paths`、`is_ancestor`、`unreachable_summary`、`run_cleanup`；`test_world_nodes.py` |
| H2 | `engine`/`interface`：`history_view`/`branches`/`rollback`/`branch_line`/`switch_line`/`cleanup_preview`/`cleanup_run` 与门禁；`session.set_line`；`loader.resolve_line` 改为以 HEAD 分支为准 |
| H3 | `api`：history/branches/rollback/branch/switch/gc 端点、schema 与类型再生成；分支名 Windows 友好化与 64 字上限；中文契约对齐；每条剧情/导演记录附带其归属节点（按 `interaction_id` 查当前线第一父链的 `Interaction-Id` trailer，按世界/线路/tip 缓存；2026-12-15 修订，删除 blame 式重建），`round_entries` 的 `node` 按交互映射取得 |
| H4 | `web`：左栏「世界历史」、中间栏单栏整库树（初版泳道图，2026-11-13 修订为世代树点线图与节点弹卡）、剧情/导演记录内联回退/分支小图标、轮级「回退到本轮之前」小图标、清理对话框、门禁与共享刷新 |
| H5 | `test`：当时的契约套件覆盖回退三者一致、续写新历史、分支独立、重启与复制、清理与保留线路、门禁与错误契约；该套件后来删除，当前覆盖为 `test_world_nodes.py`、`test_history_flow.py`、`test_history_api.py`、`test_edit_input.py` |
| H6 | 执行结果与验收回填 |

验证：后端 `pytest` 全绿、`ruff` 全绿；前端 `oxlint` 与 `tsc -b && vite build` 全绿（不固化易漂移的测试数量）。

评审发现并修复的要点：H1 的 `checkout_line` 失败恢复与畸形 sha 兜底、`branch_name_error` 的 Windows 字符/长度缺口、`unreachable_summary` 容忍损坏对象与计数；H2 的 `resolve_line` 语义变更（HEAD 优先）与分支创建失败清理；H3 的分支名 500 风险、`BranchResponse.branch` 与 history `lines` 契约对齐、预览 `objects{count,bytes,types}` 嵌套、事件循环内 FS 移出、极端时间戳兜底；H3.5 的跨分支 blame 缺陷（旧实现；2026-12-15 已改为 `Interaction-Id` 归属）；H4 的「保留为线路」刷新不完整、tip/离线节点回退门禁、加载窗口竞态、分支内联校验与中文错误映射；H5 的假阳性断言（回退 tip 回显、清理在保留后无回收对象、离线场景未验证目标规则等）已加严。

已知残留（后续可跟进，不影响验收）：`keep-as-line`（保留为线路）会切换线路并跳回剧情视图，符合 M3-D3 的「创建并切换」语义，但界面上未额外提示「已切换线路」。其余见「需求偏离」。
