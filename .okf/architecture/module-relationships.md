---
type: Architecture
title: Module Relationships
description: 当前模块职责、依赖方向与已实现的运行边界。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# Module Boundaries

```text
api → interface → engine → world
                       ├── OKF bundle
                       ├── structured narrative history
                       └── Git repository
api → llm
runtime → llm
llm ← engine / interface
plugins → tool_contract / world / runtime / llm；engine → tool_contract / world / runtime / llm；engine ⇢ plugins
frontend ↔ api

engine 内部（无环；2026-12-11 起按职责拆分）：
generation → runs, model_call, tool_calls, terminal, staging, assembly
tool_calls → staging, runs, messages
model_call → runs
assembly → messages
全部 → interaction
```

- `api`：HTTP 薄层，生产环境同源托管前端静态资源；生成采用 POST 202 启动，没有推送通道：页面轮询 `/run`（生成中 200 毫秒、空闲 4 秒），`/run` 一并返回运行状态、世界版本号、手动改动签名与正在流出的内容（运行句柄上的 `live`），版本号或手动改动签名变化时整体重取。`/run`、导演线程与世界树仍是状态权威。读端点直接读 `world`/`engine` 做数据塑形（写入路径仍经 `interface`）；提示词预览与实时装配共用 `engine/sources`，不引用任何包的私有函数；`/api/updates` 由 `server/api/updates.py` 委托 `server/runtime/updater.py` 负责手动检查 GitHub Releases、SHA-256 校验暂存与退出码 `75` 重启交接（不进世界锁）；`/api/appearance` 由 `server/api/appearance.py` 委托 `server/runtime/themes.py` 负责持久化全局外观 `data/state/appearance.json`，并在 `/api/appearance/themes` 下扫描 `data/themes/` 外置主题与白名单托管样式/静态资源（不进世界锁）。`LocalGuardMiddleware`（`server/api/guard.py`）在同源层拒绝跨站写与非回环 `Host`（2026-11-05）。
- `interface`：剧情界面、导演界面、模式与变更集流程编排；判定新交互的准入（生成中 / 待批准 / 未闭合），暴露批准、拒绝与取消端点。按域拆为 `flow.py`（生成/批准/拒绝/取消/输入编辑）、`views.py`（模式、授权、只读视图、玩家与树）、`history.py`（历史/回退/分支/清理）、`manual.py`（手动修改检查、创作文件读写删、显式提交与还原）与 `_common.py`（共用准入与检视）。
- `engine`：当前叙事节点、生成请求、待批准状态和并发校验；生成在 `engine` 内以**工具循环**执行（OpenAI 兼容原生工具调用：读/列/写，结果回灌，无工具调用即终止），循环状态是 `LoopState`（`interaction.py`，`_run` 的局部对象），不跨任务共享、不持久化；续行从日志重放。取消是**粘性**的内存句柄（`asyncio.Event` 在轮首、模型返回后与挂起前检查；任务尚未注册 handle 时到达的取消会被记住），写盘临界区不可中断。2026-12-11 起循环按职责拆成多个模块：`generation.py` 只做编排（`GenerationRunner`：入口、`_run`、`_loop`）；`interaction.py` 是交互的数据形状（`GenerationContext` / `Request` / `LoopState` / `LoopFailure`，文件顶部写明每个字段由谁写）；`tool_calls.py` 执行一轮回复的工具（坏调用、读/列、插件工具、写→变更集；写盘路径经 `asyncio.to_thread` 移出事件循环）；插件登记契约 `PluginTool` / `ToolScope` / `PluginToolError` 独立在 `server/tool_contract.py`，使 `plugins` 与 `engine` 平级；`model_call.py` 调模型（流式与非流式）；`staging.py` 暂存事件与应用变更集；`terminal.py` 终止与提交节点；`assembly.py` 装配提示词并从日志重放；`runs.py` 管占用、运行句柄（同时持有正在流出的正文、思考与工具，供 `/run` 读取）、粘性取消与取消竞速；`messages.py` 把事件变成模型看到的消息（活循环与重放共用）。`world/revision.py` 是世界版本号（进程代号加每世界计数），暂存记录、应用变更集、提交、切线路、改模式、换玩家、清理历史与插件动作各自加一；`engine/sources.py` 是「一次交互从世界读什么」的唯一装配点：`interaction_source` 冻结轮次、玩家与对话投影，`data_source` 组合概念、正文与 `DataSource`；路径变量通过注入的 `read_file` 读取，实时生成与提示词预览共用，`interface` 与 `api` 不再各自拼装。
- `world`：OKF 读写、世界变更、Git 节点、回退和分支；Git 访问封装在 `server/world/git.py`（dulwich，含 HEAD blob 读取与路径级还原）。手动创作修改与外部工作区改动统一收敛在 `server/world/manual.py`（`AppOwned` 扣除、创作白名单、unified diff、显式提交/还原与轻量签名，不依赖 `engine`）；事件词汇、构造器、常量及日志读取位于 `server/world/events/` 包（`ordered_events` 从 `events.reader` 导出，`group_interactions`/`terminal_event` 等纯序列 helper 同包；轮内手动修改写入自闭合 `manual_edit` 事件）；open/pending/status 与已应用净效果由 `server/world/log_state.py` 推导，节点归属由 `server/world/attribution.py` 的 `interaction_nodes` 读当前线第一父链 commit 末尾的 `Interaction-Id` trailer、按事件 `interaction_id` 查节点，对话/轮流/历史图投影在 `server/world/views.py`；`history.py` 与其兼容 façade 已删除（2026-12-16 拆分，不再 diff 日志）；工具循环的读/列、逐操作暂存、变更集事务应用与终止提交复用 `world/files/` 包（`paths.py`、`concepts.py`、`reads.py`、`ops.py` 与 `__init__.py` 门面）、`effects.py` 与 `commit.py`。应用自有脏路径统一由 `effects.owns_path` 判定；终止时若内容已被手改则只提交日志（结算但不声称内容）。每轮日志的解析结果按 `(路径, 大小, mtime)` 缓存（所有全轮扫描路径——含 `find_interaction`——都经缓存，应用自身 append 后显式失效），使 `run` 轮询与批准热路径只重读被追加的那一轮。
- `llm`：提示词预设文档/默认内容/哈希（`preset.py`）、展开器（`prompt_tree.py`）、模型 endpoint profile（`profile.py`）、模型访问（`client.py`）与原生工具调用映射（`tools.py`）。`client.py` 同时提供非流式 `chat()` 与可选流式 `stream()`（正文、reasoning、工具参数增量；结束后给出同一个 `ModelReply`，降级归客户端所有）。`llm` 不依赖 `runtime` 或 `world`；`runtime.presets` 只负责 JSON 持久化，世界读取由 `engine.sources` 注入，保持可整包替换。AI 受控世界状态读取已随工具循环落地（D26）。
- `plugins`：插件宿主（`server/plugins/host.py` 装配 `PluginHost` 与按钮运行路径，按职责拆出 `errors.py`、`declarations.py`、`media.py`、`context.py`、`loader.py`）与各内置插件（`server/plugins/<id>/`，各占一个包）。只依赖共享契约 `server/tool_contract.py`（`PluginTool` / `ToolScope` / `PluginToolError`）、世界层与运行时，不再导入 `engine`；引擎不依赖它，`app` 负责装配。状态文件在 `runtime/plugins.py`，媒体库在 `runtime/media.py`；接口在 `api/plugins.py` 与 `api/media.py`，都不进世界锁、不写世界仓库。详见 [Plugin Framework](/architecture/plugin-framework.md)。
- `frontend`：React + Vite SPA，通过 `/api` 通信，不直接访问文件系统或模型接口。外观与布局由 `themes/`（`ThemeProvider` + `registry` + 三套内置主题 `atelier` / `chronicle` / `minimal`）与语义化 `--ot-*` Token / `[data-slot]` 契约驱动，支持热加载 `data/themes/` 外置主题与多布局壳层（导航 `left`/`top`/`bottom`、剧情 `split-right`/`split-left`/`drawer-right`/`stacked`、世界列表 `list`/`cards`、信息密度 `compact`/`comfortable`/`spacious`），由 `/settings/appearance` 统一管理。运行状态由 `run`（`busy` / `cancelling` / `phase` / `step` / `pending_change_set` / `rev` / `live` / `manual_changes_count` / `manual_changes_sig`）驱动；只有一个观察者轮询（`useWorldPoll`），版本号或手动改动签名变化时整体重取该世界的查询，正在流出的正文、思考与工具由 `run.live` 带来，`lib/liveOverlay.ts` 判断持久线程是否已覆盖各条。手动修改统一通过 `ManualChangesPanel` 与 `UnifiedDiff` 查看 Diff、显式提交或还原；世界状态页与剧情轮提供应用内创作文件新建/编辑/删除。渲染工具轨迹、变更集卡片与取消按钮。预设归一化、视口重置、导演线程模型、世界状态索引与历史树布局均为可单测的纯 module。插件相关：剧情轮卡片（`components/StoryRound`）下的按钮行与媒体条、「插件」设置页（通用表单 + 静态注册的插件组件槽），按钮状态机、参数表单与设置表单的载荷是 `lib/plugins.ts` 里的纯函数，按钮请求经容量为 2 的队列（`lib/slotQueue.ts`）。

模块职责以本页为当前语义来源，各阶段计划只描述阶段交付差异。

开发期 `frontend` 由 Vite dev server 提供并代理 `/api`；生产期 `api` 与 `frontend` 构建产物在同一进程内。持久叙事历史使用 world 内的 Git、剧情轮文件与 `director.jsonl`，运行时指针和凭据位于 world 外的 `data/`。

关联：[System Overview](/architecture/system-overview.md)、[Technical Stack](/architecture/technical-stack.md)、[Open Questions](/open-questions.md)。
