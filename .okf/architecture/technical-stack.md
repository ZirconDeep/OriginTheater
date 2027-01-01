---
type: Architecture
title: Technical Stack
description: 本地 Web 单进程形态、Python FastAPI 后端、React 前端与 uv 分发。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# Process Model

逻辑上分前后端，物理上生产环境单进程。后端同源托管构建后的 SPA，并暴露 `/api`；生成使用 POST 202 启动，页面轮询 `GET …/run`（生成中 200 毫秒、空闲 4 秒）拿到运行状态、世界版本号与正在流出的内容，版本号变化时整体重取该世界的查询；`/run` 与导演线程等 HTTP 查询是状态权威。开发期为 Vite dev server 加后端两个进程，由 Vite 代理 `/api`，这是开发体验而非架构边界。

选择单进程而非常驻双进程，是因为产品是单用户本地应用，没有多客户端和横向扩展需求；同源托管消除了 CORS、跨进程鉴权和端口编排成本。选择本地 Web 而非桌面壳，是为了保留浏览器访问能力；桌面壳可在需要单文件分发时后置包装。

# Privilege Boundary

世界目录、Git 仓库和模型凭据只存在于后端。前端不直接访问文件系统或模型接口，浏览器无法也不应可靠操作 Git。世界目录可整体复制、迁移并进入 Git；模型凭据、模式与玩家角色等运行时状态存放在 world 目录之外，不得提交进世界历史。待审批状态由 world 内的 `director.jsonl` 事件流推导，不存在第二份运行时方案文件。

后端仅绑定 `127.0.0.1`。M0 使用固定端口（默认 8765，可由 `ORIGINTHEATER_PORT` 覆盖），动态端口与单实例 lockfile 后置 M5。

# Stack

| 层 | 选型 |
|---|---|
| 后端 | Python + FastAPI + uvicorn + Pydantic v2 |
| 流式 | OpenAI 兼容 SSE：`ModelClient.stream()` 增量解析正文、reasoning 与工具参数，结束后汇合为同一个 `ModelReply`；明确拒绝流式或返回完整 JSON 时自动降级一次非流式，产生增量后不再重试。正在流出的内容放在运行句柄上，由 `GET /api/worlds/{id}/run` 的 `live` 字段随轮询返回，HTTP 查询保持权威 |
| Git | dulwich（纯 Python），收敛在单一薄封装模块 `server/world/git.py` |
| 模型访问 | httpx 异步直连 OpenAI 兼容 `/chat/completions`，随请求发送 `tools`、以原生 `tool_calls` 驱动生成循环（`server/llm/client.py` 与 `tools.py`）；Ollama 走同一接口 |
| OKF / YAML | python-frontmatter 读取与校验（只读；不重写 frontmatter，暂不需要 ruamel.yaml） |
| 目录监听 | 空闲轮询已通过 `manual_changes_sig` 感知外部改动（[D38](/decisions/key-decisions.md)）；`watchfiles` 实时监听留待 M5 |
| 前端 | React + Vite + TanStack Query；剧情页两栏，导演界面为右栏 |
| 类型共享 | FastAPI OpenAPI → openapi-typescript 生成前端类型 |
| 日志 | Python 标准库 `logging`：控制台 + `data/logs/origintheater.log`（轮转） |

Git 选 dulwich 是为了不依赖系统 git、可直接打包；只需 ref 移动、提交和日志，不需要 merge。world 文件会被用户或外部工具手改，因此读取一律容忍坏内容；当前只读校验 frontmatter，往返保留留到需要程序改写 concept 的阶段，届时再引入 `ruamel.yaml`。Python 后端与前端的类型不共享，用 OpenAPI 生成管线补齐。


# Logging

日志用 Python 标准库 `logging`，在进程启动时由 `server/logging_setup.py` 的 `configure_logging()` 统一配置：控制台（stderr）加 `data/logs/origintheater.log` 轮转文件（5 MB × 3），级别由 `ORIGINTHEATER_LOG_LEVEL` 覆盖，默认 INFO。配置放在数据根下，日志随 `data/` 复制迁移；`configure_logging` 幂等，uvicorn 的 logger 统一到同一格式。一次性的 app 工厂（测试、OpenAPI 导出）不写文件，只有真实入口 `server.main:create` 打开文件句柄。API 访问日志由 app 工厂的中间件按方法、路径、状态与耗时记录。密钥与凭据永不进入日志、错误详情或记录。

# Distribution

仓库仅保留源码，`web/dist/` 不入库。采用双模式启动与 Release 预构建分发：

- **预构建发行包（GitHub Releases）**：推送 `v*` tag 后，GitHub Actions 先以双平台 CI（Linux + Windows）作为门禁，通过后再构建前端，经 `scripts/package_release.py` 打成不含测试与开发工具的干净归档（`.zip` / `.tar.gz` 及校验和清单），以 Draft Release 发布。发行包不含前端源码，启动只需要 `uv`（未检测到时启动脚本交互式询问并自动安装），不需要 Node.js、Python 或 Git。
- **源码模式**：启动脚本自行同步 Python 环境，只有在前端产物缺失、过期或显式要求重建时才需要 Node 来构建前端。升级发行包建议解压至新目录并迁入 `data/`。

PyInstaller/Nuitka 单文件夹包和 Docker 作为后续可选通道。

关联：[System Overview](/architecture/system-overview.md)、[Module Relationships](/architecture/module-relationships.md)、[Key Decisions](/decisions/key-decisions.md)。
