---
type: Plan
title: M0 走通脊柱
description: M0 的目录布局、实现约束、精简范围、实现流程与执行结果；假生成替代模型。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# 目标与边界

目标：单进程可启动，走通“界面 → API → 假生成 → world 写入 → 单次 Git commit → 重启恢复 → 界面”的最小闭环。

做：世界创建与骨架落盘、Git 初始化与首次提交、一次推进产生一个 commit、世界列表与打开、重启恢复。
不做：真实模型、双模式与审批、提示词树、回退与分支、世界维护与角色库、流式输出、凭据处理、动态端口、玩家输入与触发模型、`index.md` 动态导航。

# 已定决策

- 目录命名不使用 `backend`/`frontend`。
- 运行状态放在程序根目录下的独立目录。
- 运行状态只保存“当前世界”与“当前线路”两个指针，当前节点取该线路 tip，不单独存节点 sha。
- 提示词预设不属于世界状态树，作为全局配置存放在 world 之外。
- 世界目录取消 `director/`，剧情轮用 `plot/round-XX/`，正文与导演交互记录同轮存放。
- 剧情正文与导演交互记录不强制 Markdown，按内容类型选择结构化格式。
- 世界身份由 `world.json` 承载；不设 `history/`。
- M0 默认端口 8765，可用 `ORIGINTHEATER_PORT` 覆盖；不做动态端口与单实例锁，二者后置 M5。
- Git 访问用单一薄封装模块 `server/world/git.py`，不拆 interface/impl。
- 模型凭据只保留一种来源：`data/credentials.json`，M1 启用。
- 世界目录名 = 名称 slug + `-` + uuid4 前 8 位，创建时确定，不随世界改名变化。
- 启动校验：线路 ref 失效或仓库无法打开时标记损坏并清空失效指针，列表可见不可打开，不做自动猜测重建。
- `index.md` 在 M0 为静态骨架，不随轮次更新；生成化与外科式写入策略留到 M1。
- 剧情页 M0 只有“推进”按钮，无玩家输入；输入与触发模型在 M1 设计。
- 世界仓库提交信息以英文短句为准，可附一行中文翻译；作者固定 `OriginTheater <origintheater@localhost>`，不读取系统 Git 配置。
- 日志系统在 M0 起始引入（随 app 工厂提交）：标准库 `logging` + 控制台 + `data/logs/origintheater.log` 轮转文件，级别由 `ORIGINTHEATER_LOG_LEVEL` 覆盖，uvicorn logger 统一格式；之后每个实现提交补齐其模块的日志。

# 目录布局

各方案的主结构对比：

| 方案 | 主结构 | 运行时数据 |
|---|---|---|
| SillyTavern | `src/` 后端、`public/` 前端、`default/` 种子、`server.js` 入口 | 根目录 `data/`，安装目录只读 |
| Immich | `server/` + `web/` + `mobile/` + `machine-learning/` | 外部 volume |
| LibreChat | `api/` + `client/` + `packages/` | 外部存储 |
| fullstack-clean-architecture（FastAPI+React） | `server/` + `web/` + `scripts/` + `docs/` | 数据库 |
| FastAPI 官方模板 | `backend/` + `frontend/` | 数据库 |

`backend`/`frontend` 主要是 FastAPI 官方模板一系；`server`/`web` 与 SillyTavern 的“安装目录只读、写入 `data/`”更贴合本项目的单进程本地形态。

```text
OriginTheater/
├── server/                 # Python 后端包（uv 项目包）
│   ├── api/                # HTTP 薄层、静态托管、错误结构
│   ├── engine/             # 当前世界与节点、生成流程
│   ├── world/              # OKF 读写、Git 封装
│   ├── llm/                # 提示词展开与模型客户端
│   └── runtime/            # 运行状态与凭据
├── web/                    # React + Vite SPA
├── scripts/                # dev / build / gen-types
├── data/                   # 运行数据，不跟踪，可用环境变量覆盖
│   ├── worlds/             # 世界根目录，每世界一个独立 Git 仓库，目录名 slug-<uuid8>
│   ├── state/              # 运行状态：当前世界与当前线路指针
│   ├── tmp/                # 创建世界的 staging 与临时文件，启动时清理
│   ├── logs/               # 运行日志：origintheater.log 轮转文件
│   ├── prompts/            # 全局提示词预设，不入世界状态树（M4 启用）
│   └── credentials.json    # 模型凭据，不入 Git（M1 启用）
├── .okf/                   # 项目知识库
├── pyproject.toml          # 根级 uv 项目
├── uv.lock
└── AGENTS.md
```

`data/` 默认位于程序根目录下，可由 `ORIGINTHEATER_DATA_DIR`（或 `--data-dir`）覆盖。启动时确保 `data/`、`worlds/`、`state/`、`tmp/`、`logs/` 存在；`prompts/` 与 `credentials.json` 分别在 M4、M1 启用，M0 不创建。

`interface` 模块留到 M1，M0 不创建。

# world 骨架（M0 创建）

```text
world/
├── world.json          # 世界身份与格式版本
├── index.md            # OKF 导航
└── plot/               # 剧情轮，首次推进时创建 round-01
```

- `world.json` 字段 `{schema_version, id, name, created_at}`；`id` 为 uuid4，不随改名或迁移变化。
- 目录名在创建时由名称 slug 与 uuid8 组成，之后不随世界改名变化；`world.json` 的 `id` 是唯一身份。
- 不设 `director/`、`meta.json`、`history/`、`log.md` 与 world 内 `.gitignore`。
- `characters/`、`lore/` 在首次写入时创建：Git 不跟踪空目录。
- 每轮两个文件：`narrative.md` 与 append-only `director.jsonl`。
- 提示词预设不进世界仓库。

# 实现约束（2026-09-24 评审定稿）

- 线路：`git.py` 在 init 时把 HEAD 符号引用指向 `refs/heads/main` 再提交首个 commit（dulwich 默认 `master`），并提供 `active_line()` 读取仓库实际分支。
- 创建原子性：世界在 `data/tmp/staging-<uuid>/` 内构建，完成后同盘 rename 进 `data/worlds/`；启动清理 `tmp/` 残留；失败不触碰 `worlds/`。
- 推进事务：engine 内按世界加 `asyncio.Lock`，包住“读 tip → 算轮号 → 写轮目录 → commit”；失败回滚为删除轮目录并 `porcelain.reset(mode="mixed", treeish="HEAD")` 清暂存，世界停在上一 commit。
- 工作树边界：M0 的 world 工作树由应用独占，API 读取当前工作树，推进前必须与当前 Git 节点一致；任何已暂存、未暂存或未跟踪修改均返回 `workspace_inconsistent`，外部编辑与历史节点重建后置 M5/M3。
- 错误码：`world_not_found` 404、`world_corrupt` 409、`world_name_conflict` 409、`invalid_world_name` 422、`workspace_inconsistent` 500、`advance_failed` 500、`web_dist_missing` 503；Pydantic 校验错误统一包装为 `validation_error`。
- 静态托管：API router 先注册，`/assets` 后挂，catch-all 显式挡 `/api/` 返回 JSON 404；`web/dist` 按仓库根解析，可由 `ORIGINTHEATER_WEB_DIST` 覆盖；dist 缺失时 `/` 返回 503 `web_dist_missing`，API 仍可用。
- 数据根：`ORIGINTHEATER_DATA_DIR` 解析为绝对路径；`workspace.json` 只存 `schema_version`、world id、线路名，不存绝对路径；写入用临时文件 + `os.replace`。
- 编码与时间：文件读写显式 UTF-8，JSON `ensure_ascii=False`，时间用 UTC ISO8601；节点时间以 Git commit 为准，事件 `at` 仅作顺序辅助。
- 轮号：按 `round-(\d+)` 数值取最大 +1，目录名 `%02d`。
- 测试基座：`TestClient` 做 API 集成，`pytest-asyncio` 测 engine 并发；重启模拟 = 新 app 实例 + 新 TestClient。
- 生成物：`.gitignore` 增加 `data/` 与 `web/openapi.json`；`web/src/api/schema.d.ts` 入库。
- `/api/health` 返回 `{status, version, data_dir}`；`POST /api/worlds/{id}/open` 幂等。
- 前端进入剧情页时显式执行一次 `POST /open`；剧情 `GET` 查询保持只读，不通过 React Query 的查询重试隐式改变 workspace 指针。
- 日志：`server/logging_setup.py` 的 `configure_logging(layout, to_file=...)` 幂等安装/替换自带 handler（控制台 + 轮转文件），级别读 `ORIGINTHEATER_LOG_LEVEL`，并把 uvicorn 的 logger 归一到同一格式；只有真实入口 `server.main:create` 打开文件，测试与一次性工具不写文件，避免在临时数据根上留下句柄。API 访问日志由 app 工厂中间件记录（方法、路径、状态、耗时）；密钥与凭据不入日志。

# 实现流程

| 波次 | 模块 | 交付物 |
|---|---|---|
| W1 工程骨架 | infra | 根 `pyproject.toml` + `uv.lock` + lint 配置；`.gitignore` 增加 `data/`；`web/` Vite + React + TS 脚手架 |
| W2 开发脚本 | infra | `scripts/dev.ps1`、`dev.sh` 双进程与 `/api` 代理；`README.md` 启动、构建与测试说明 |
| W3 运行状态 | runtime | `data/` 布局；`state/workspace.json` 当前世界与当前线路指针；`ORIGINTHEATER_DATA_DIR` 覆盖 |
| W4 API 骨架 | api | app 工厂与依赖装配；统一错误 `{code,message,details}`；`/api/health`；静态托管与 SPA fallback；仅绑定 `127.0.0.1` 固定端口 |
| W5 世界与 Git | world | `server/world/paths.py` 布局常量；world 骨架创建与失败回滚；`server/world/git.py` 薄封装（init/open/commit/log/branches）；首次 commit；世界列表与加载 |
| W6 假推进 | engine, llm | 固定模板占位；假生成；`server/world/rounds.py` 写入 `plot/round-XX/` 并提交单 commit |
| W7 API 端点 | api | world 列表、创建、打开；推进；OpenAPI schema |
| W8 前端闭环 | frontend | 世界列表页、创建表单、剧情界面、推进按钮与假正文渲染 |
| W9 类型与验收 | infra, api | `scripts/export_openapi.py` + `scripts/gen-types.*` → `web/src/api/schema.d.ts`；集成测试与重启恢复验证 |

# 提交粒度

上表只定义工作包（交付物与依赖顺序）；本阶段不预设提交数量与边界，提交按 [Commit Hygiene](/conventions/commit-hygiene.md) 划分——一个提交一个语义自洽的工作单元。

提交信息遵循 `[type](scope): subject` 加 `[Overview]`、`[Analysis]`、`[Solution]`、`[Impact]` 正文；单测随所属模块，跨模块集成测试单独收口。

# 验收

- 先 `npm --prefix web run build`，再 `uv run` 可启动单进程并经浏览器访问，`/api/health` 正常。
- 创建世界后磁盘出现 world 骨架与 `.git`，且产生首次 commit；创建失败不留下半成品目录。
- 一次推进使 commit 数增加且仅增加 1，`plot/round-XX/` 出现正文与导演记录；并发推进不产生重复轮号。
- 重启进程后可列出并打开已创建世界，当前线路 tip 与 Git 一致；指针失效时回到列表，损坏仓库可见但不可打开。
- 停服后整体复制 `data/` 并改 `ORIGINTHEATER_DATA_DIR`，仍可打开原世界。

# 待确认

- 每轮 `director.jsonl` 的事件类型与字段集合：建议首事件 `round_started`（`at`、`trigger`、`generator: "stub"`、`prompt_preset: null`）加 `narrative_written`，字段保持可扩展。

# 执行结果（2026-09-24）

- 全部工作包落地；评审（含全量复评）发现的问题已修复。
- 2026-09-29 日志回填：日志系统在 M0 起始阶段就位（`logging_setup.py`、`data/logs/`、访问日志中间件与 `main.create()` 配置），其余模块与 M1 各功能分别补齐自己模块的日志，测试与 lint 通过。日志实现见 [Technical Stack](/architecture/technical-stack.md) 的 Logging 一节。
- 复评修复要点：advance 只暂存本轮目录并拒绝索引中预先暂存的改动、ref 必须指向 commit 对象、失败回滚恢复原 HEAD、OpenAPI 补全统一错误响应、前端开启 strict TypeScript 与错误归一化。
- 实现顺序：runtime 与 API 工厂先于 dev 脚本与 README，避免出现悬空引用（`server.main` 尚未存在）。
- 计划外新增的小模块：`server/runtime/fs.py`（原子写）、`server/world/errors.py`、`server/world/world_file.py`、`server/engine/locks.py`、`server/engine/session.py`、`scripts/export_openapi.py`。
- 测试基座使用 `httpx` 与 FastAPI `TestClient`；类型生成用 `npx openapi-typescript@7.13.0`（其 peer 范围早于 Vite 模板的 TypeScript 6）。
- 恢复阶梯按 dulwich 实际能力调整为：HEAD ref → 最新有效分支 → 提交图 tip（dulwich 不写 reflog，且提交时间只有秒级精度）。
- 验收全部通过：后端全量测试（含端到端脊柱）、`uv run origintheater` 真实进程重启恢复、SPA 深链 200、复制数据根可用。
- 待确认项仅剩 `director.jsonl` 的正式事件字段集合（M1 与方案状态机一起定稿）。

# 风险

- dulwich 为同步库，需统一线程池封装，避免阻塞事件循环；1.2.15 实测默认分支为 `master`、`porcelain.reset` 的 mode 参数为字符串，实现以锁定版本为准。
- SPA fallback 与 `/api` 路由匹配顺序需在 app 工厂显式约束。
- Windows 下 `data/` 路径与长路径需在 W3 验证。

关联：[MVP Stages](/plans/mvp-stages.md)、[Roadmap](/plans/roadmap.md)、[Technical Stack](/architecture/technical-stack.md)、[Module Relationships](/architecture/module-relationships.md)、[World Bundle Structure](/conventions/world-bundle-structure.md)、[Key Decisions](/decisions/key-decisions.md)、[Open Questions](/open-questions.md)。
