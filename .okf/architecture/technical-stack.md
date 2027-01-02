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
| 前端 | React + Vite + TanStack Query；声明式多布局主题壳层（支持左/顶/底导航、双栏/抽屉/上下剧情布局与本地 `data/themes/` 热加载，见 [D39](/decisions/key-decisions.md)） |
| 类型共享 | FastAPI OpenAPI → openapi-typescript 生成前端类型 |
| 日志 | Python 标准库 `logging`：控制台 + `data/logs/origintheater.log`（轮转） |

Git 选 dulwich 是为了不依赖系统 git、可直接打包；只需 ref 移动、提交和日志，不需要 merge。world 文件会被用户或外部工具手改，因此读取一律容忍坏内容；当前只读校验 frontmatter，往返保留留到需要程序改写 concept 的阶段，届时再引入 `ruamel.yaml`。Python 后端与前端的类型不共享，用 OpenAPI 生成管线补齐。


# Logging

日志用 Python 标准库 `logging`，在进程启动时由 `server/logging_setup.py` 的 `configure_logging()` 统一配置：控制台（stderr）加 `data/logs/origintheater.log` 轮转文件（5 MB × 3），级别由 `ORIGINTHEATER_LOG_LEVEL` 覆盖，默认 INFO。配置放在数据根下，日志随 `data/` 复制迁移；`configure_logging` 幂等，uvicorn 的 logger 统一到同一格式。一次性的 app 工厂（测试、OpenAPI 导出）不写文件，只有真实入口 `server.main:create` 打开文件句柄。API 访问日志由 app 工厂的中间件按方法、路径、状态与耗时记录。密钥与凭据永不进入日志、错误详情或记录。

# Distribution

仓库仅保留源码，`web/dist/` 不入库。采用双模式启动与 Release 预构建分发：

- **预构建发行包（GitHub Releases）**：推送 `v*` tag 后，GitHub Actions 先跑双平台 CI（Linux + Windows），再构建 `web/dist/`，经 `scripts/package_release.py` 打包为不含源码测试与开发工具的 `.zip` / `.tar.gz`（内含 `release-manifest.json` 与纯标准库的 `scripts/apply_update.py`）及 `SHA256SUMS.txt`，并以 Draft Release 上传。用户在无 `web/src` 的发行包中启动时，脚本跳过 `npm` 并执行 `uv sync --frozen --no-dev` 与 `uv run --no-sync origintheater`（注入 `ORIGINTHEATER_SUPERVISED=1`），无需预装 Python、Node.js 或 Git；若未检测到 `uv`，启动脚本交互式询问并自动安装。
- **应用内更新与重启应用**：仅在用户在「版本更新」页手动点击「检查更新」时联网查询 GitHub Releases（不自动后台联网）。在预构建发行包模式下，后端（`server/runtime/updater.py`）负责流式下载发行包与 `SHA256SUMS.txt`、校验 SHA-256、安全解压并验证版本与受保护目录（禁止触碰 `data/`、`.venv/`、`.git/`、`.update/`），两步确认后写入 `<app_root>/.update/pending.json` 并以退出码 `75` 优雅退出；启动脚本（`scripts/start.sh` / `scripts/start.ps1`）接管后调用暂存副本 `.update/apply.py` 完成托管目录/文件的备份与整目录替换（消除残留旧文件）、重新 `uv sync --frozen --no-dev` 并校验 `/api/health`，任一步失败自动从备份回滚并记录结果。生成中或有插件动作运行时拒绝重启（`409 conflict(busy)`）。
- **源码模式**：`start.bat` / `scripts/start.ps1` / `scripts/start.sh` 执行 `uv sync`，仅在 `web/dist/index.html` 缺失、过期或传入 `--rebuild` / `-Rebuild` 时检查并调用 `npm` 构建前端。源码模式下仅允许检查新版本与查看发布说明，拒绝应用内覆盖替换（提示使用 `git pull`）。

PyInstaller/Nuitka 单文件夹包和 Docker 作为后续可选通道。

关联：[System Overview](/architecture/system-overview.md)、[Module Relationships](/architecture/module-relationships.md)、[Key Decisions](/decisions/key-decisions.md)。
