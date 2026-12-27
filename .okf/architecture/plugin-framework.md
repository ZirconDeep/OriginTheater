---
type: Architecture
title: Plugin Framework
description: 插件如何接入本体：宿主、六种插座、动作的两条运行路径、不设时限只靠取消、调用上下文、装载与开关、世界之外的媒体库、两层设置页、只帮一层的插件间调用；依赖方向与不变量。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# Plugin Framework

一个插件是 `server/plugins/<id>/` 下的一个 Python 包，入口是 `register(host)`。宿主（`server/plugins/host.py`，拆出 `errors.py` / `declarations.py` / `media.py` / `context.py` / `loader.py`）在应用启动时导入每个包、调用 `register`、收集声明；引擎只收到一张「工具名 → 登记项」的映射，不知道插件的存在；共享登记契约（`PluginTool` / `ToolScope` / `PluginToolError`）在 `server/tool_contract.py`，执行段在 `server/engine/tool_calls.py`。内置插件目前有子代理（`server/plugins/subagent/`：一个全新的模型会话，导演经工具 `subagent__run` 请它办事，别的插件经「调用」插座请它，见[子代理插件](/plans/plugin-subagent.md)）。裁定见 [Key Decisions](/decisions/key-decisions.md) 的 D34、D35、D36；阶段与取舍见[插件系统计划](/plans/plugin-system.md)。

# 依赖方向

```text
plugins → tool_contract（登记类型 PluginTool / ToolScope / PluginToolError）
        → world（只读工具读取、目录列举、包含检查）
        → runtime（状态文件、媒体库、提供商配置）
        → llm（ModelClient、assistant_message、工具定义与解析、提示词片段）
engine  → tool_contract
engine  ⇢ plugins（不依赖）
plugins ⇢ engine（不依赖）
app     → plugins（装配：create_app(plugins=…)，缺省发现内置包）
```

# 六种插座

插件能做的只有这六件事，名字都是通用动词；以后只增不改。

| 插座 | 插件写什么 | 落在哪里 |
|---|---|---|
| 动作 | `host.action(name, handler, button=…, tool=…, exposed=…)`；`handler` 是协程，收一个 `ctx`，返回文字或 `host.ActionResult(text, media, data)` | 按钮 → HTTP（`data` 原样透传）；工具 → 生成循环；供调用 → 另一个插件 |
| 媒体 | `ctx.media.put(data, ext, fingerprint=…)`、`ctx.media.reuse(fingerprint, ext)`、`ctx.media.put_meta(dict)`、`ctx.media.get_meta()` | `data/media/<世界 id>/<交互 id>/<插件 id>-<指纹>.<扩展名>` 与旁路 `<插件 id>-meta.json` |
| 调模型 | `ctx.model()` → `ModelClient` | 插件设置里 `model` 字段所选的提供商配置，留空则用当前启用的。「必填」指 `host.settings(required_settings=…)`：插件这样声明就没有回退（字段不再有单独的 `required` 标志）。没有任何启用的配置时按「没有配置」处理：按钮路径点名设置项；设置留空时才会走到处理函数里才发现，工具与调用路径上留的是一个类名。沿用作者给配置设的超时，不重试，共用应用的连接池 |
| 只读世界 | `ctx.read(path, offset=, limit=, char_offset=, max_chars=)`、`ctx.list(path, depth=)` | 世界层的工具读取与目录列举，含作者授权的外部目录；`read` 的分页窗口与默认值同 [D35](/decisions/key-decisions.md)。两者是同步的磁盘读取：可能慢的时候（外部目录、很大的目录）由插件放进线程（`asyncio.to_thread`），引擎对自己的读与列就是这么做的 |
| 设置 | `host.settings(fields=…, secret_keys=…, required_settings=…, default_enabled=…, validate=…)` | `data/state/plugins.json` |
| 调用 | `await ctx.call(plugin, action, arguments=…)` → `ActionResult` | 宿主转交给另一个插件；只帮一层 |

# 调用上下文

每次调用新建一个冻结的 `ctx`：它属于哪个插件、哪个世界（id 与目录）、哪一轮、写这一轮正文的交互与节点（按钮路径上两者都取自历史；工具路径在生成中运行，交互已经有了、节点还没有）、这一轮的正文、本次参数、**这个插件自己的**设置、取消信号。被请来的一方继承世界、轮次、交互与取消信号，拿到调用方传来的参数和自己的设置，并且没有再请人的权利。`ctx` 里没有期限：动作不限时（见「时限与取消」）。

# 动作的两条路径

- **按钮**是普通 HTTP 请求（`POST /api/plugins/{id}/actions/{动作}`）。宿主用「插件、动作、世界、轮次」识别进行中的请求，并持有它的取消信号：同一按钮再点回 `409 in_progress`，同时最多两个（第三个回 `409 busy`），插件未装载或未运行回 `409 plugin_not_running`。作者经 `POST /api/plugins/{id}/actions/{动作}/cancel` 请它停下：在运行回 202，原请求随之以 `409 cancelled` 结束，被它请来的插件一并停下；没有在运行的任务回 `404 not_running`。处理函数运行前检查必需设置（缺则 `409 not_configured`）。它产出的媒体先暂存在数据目录的 `tmp` 下，动作成功返回后才整份落盘，落盘本身也是全有或全无（中途写失败会删掉已写入的）；失败、被取消都不留可见的半成品，被放弃的处理器事后再写暂存会被拒绝。设置页上的按钮不属于任何一轮，请求里不带世界与轮次；它的上下文里没有一个真实的世界目录（站在数据根目录下一个从不创建的目录里），读不到任何世界或数据文件。按钮路径看的是**启动时**的开关，与工具、调用一致：关掉开关后到重启之前按钮照常可用。
- **工具**由引擎在生成循环里执行：排在读之后、写之前，一条回复里的多个调用顺序执行，取消由引擎所有（[生成层重做](/plans/generation-agent-loop.md)）。宿主只负责由引擎给的调用范围构造 `ctx`；调用与结果成对进世界的 `director.jsonl`，交给模型的是尾部。引擎取消交互时置位的是同一个取消信号。

# 时限与取消

插件任务没有任何任务级的时间限制（[D36](/decisions/key-decisions.md)）：按钮动作、被请去运行的动作、插件自己的模型调用都不会因为时间到了而结束。一个动作提前结束的方式只有一种——有人置位它的取消信号：

- **作者**：取消接口。宿主置位后不等处理器响应就释放名额；守约的处理函数在自己的收尾里跑完，吞掉取消的会被留在后台并记一条只含类名的日志。
- **引擎**：取消整轮交互时置位工具路径上的信号。
- **服务退出**：`server.main` 的 `Server` 在 uvicorn 等待请求之前先请所有宿主的按钮动作停下，再给 uvicorn 5 秒的退出宽限（兜底少量在途普通请求；2026-12-18 撤掉 SSE 后已无常驻连接）。按钮任务不靠它：守约的处理函数收到取消就停，带着运行中的任务退出只要 0.17 秒。**有两种情况仍会让退出拖到第二次 Ctrl+C**，都是处理函数违约，原先超时放弃后同理，这次没有解决：每次都吞掉取消的处理器（被放弃后仍是事件循环里的任务，`asyncio.run` 收尾时会等它）；卡在线程里的阻塞调用（协程停了，线程停不了，默认线程池要等它返回）。这一步只挂在 `origintheater` 入口上；开发脚本直接起 uvicorn 命令行，不经过它。

浏览器断开连接不会取消任务：刷新或关掉标签页之后任务照常跑完。界面上再点同一个按钮得到 `409 in_progress` 时会露出「取消」；取消请求本身被拒时按钮保持运行态并显示原因，因为任务还在跑。模型请求仍受作者在提供商配置里设的超时约束（设置页上的连通性测试与模型列表探测另有 10 秒上限）；它们是单次请求的超时，不是任务时限。

处理函数的契约：必须 `await` 可取消的操作，不得吞掉取消，不在事件循环上直接做磁盘读取——读世界（`ctx.read` / `ctx.list` 是同步的）放进 `asyncio.to_thread`；长时间的阻塞调用则不要丢进线程（线程停不下来，会拖住退出——用可取消的异步 I/O，例如 `httpx.AsyncClient`）；多步循环每一步都会在 `await` 处收到取消。

# 装载、开关与状态

- 装载失败（包导入失败、`register` 时抛异常、处理函数不是协程、声明不合规）是**只放在内存里**的运行时状态，由列表接口显示，不写进状态文件；一个插件失败不影响其他插件与本体启动。
- 状态文件里只有作者的东西：每个插件一个开关和一个不加类型的设置字典。开关在重启后生效，所以「开关」与「是否在运行」可以不一致，界面提示「重启后生效」；设置保存即生效。
- 插件异常的文字不进日志：被放弃的处理器事后抛出的异常只记类名（宿主取回结果并记下，asyncio 不会用自己的「从未取回」行把异常原文写出来）；设置的校验函数抛出非预期的异常时按「拒绝」处理并只记类名，不落进内部错误处理去记整条 traceback。
- 默认开关由插件自己声明。读取走现有的状态文件助手：损坏时读空并告警、保存被拒。

# 媒体

媒体属于「写这一轮正文的那次交互」，所以回退、切线路时跟着正文走；手写的正文没有交互，不显示媒体也不显示按钮。插件产出的图片/语音定位为**本地临时体验增强**，不是每轮必需状态，不进世界目录、不进世界 Git，也不要求随世界目录迁移（2026-12-19 用户裁定）。目录就是索引。宿主只管安全落盘、原子提交/回滚（含覆盖元数据失败时恢复旧元数据）与交互归属，**不规定插件数据的业务范式**：插件可经 `ctx.media.put_meta(dict)` 随交互原子保存一份无类型的旁路 JSON（`<插件 id>-meta.json`），宿主不校验也不直出 `.json`，只在 `/story` 的 `plugin_data[插件 id]` 里原样透传；前端在 `web/src/plugins/registry.ts` 的 `roundMediaRenderers` 注册了本轮渲染组件的插件接管自己的 `media` 与 `plugin_data`，未注册的沿用默认 `MediaStrip`（裸 `<img>` / `<audio>`）。缓存按内容指纹命中：同一世界里**任何一次交互**为同一插件存过同样的内容就算命中（命中后把文件复制进当前交互），所以每轮都在新交互里运行的工具型动作也能跳过后端。读取只认显式白名单里的类型（按扩展名），拒绝网页与 SVG，整段相对路径过世界层的包含检查（根为媒体目录），带 `nosniff` 与私有的不可变缓存策略；删除接口后置。

# 设置页

两层：能用声明表达的一律由宿主渲染（文本、密钥、数字、开关、下拉、提供商配置六种字段，另有插件放在设置页上的按钮）；声明表达不了的由插件自带一个前端组件，用静态注册表登记，渲染在表单下方，注册表缺项时提示需要重新构建前端。表单只写它声明的键，组件只写自己的键，保存一律合并。设置键只能用字母、数字、下划线与连字符（不带点），字段类型为「密钥」的键与列在 `secret_keys` 里的键同样对待。密钥按键名在任意深度识别：读取时置空并给末四位提示，留空即保留，以明文存于本机状态文件。

# 不变量

- 插件之间互不可见；停用或删除任一插件不影响其他插件与本体。
- 插件异常的文字不进世界 Git：引擎只记插件用 `PluginToolError` 明确给出的文字，否则只记异常类名；服务端日志另记类名与出错位置。
- 没有激活的插件工具时，模型请求、日志与运行句柄上的实时状态与没有插件时逐项一致（守护测试加变异验证）。
- 动作名是 `<插件 id>__<动作名>`：装载时查长度，引擎构造请求时再查一次格式；内置五个工具不进登记表。
- 引擎取消交互时，正在运行的插件处理器随之取消——包括它请来的另一个插件的处理器；不留拿着上下文的孤儿。
- 没有任务级的时间限制：动作提前结束只有取消信号一种方式，信号只在三处被置位——取消接口、引擎取消交互、服务退出。
- 按钮路径不进导演日志；插件之间的调用只记最外层。工具路径上，插件用 `ActionError` 给出的文字原样进日志；因取消结束的记作 `cancelled`，不算失败。

这些不变量各自的用例见[插件系统详细测试方案](/plans/plugin-system-test-definition.md)。

关联：[System Overview](/architecture/system-overview.md)、[Module Relationships](/architecture/module-relationships.md)、[插件系统计划](/plans/plugin-system.md)、[插件系统详细测试方案](/plans/plugin-system-test-definition.md)、[Open Questions](/open-questions.md)。
