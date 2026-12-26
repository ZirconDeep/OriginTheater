# OriginTheater

本地优先的 AI 叙事导演系统。M0–M4、M3.5、R2 与插件框架已交付：单进程本地 Web 应用，走通
“用户触发 → 工具循环读改世界 → 模式决定批准 → 写入 world → 单次 Git commit → 重启恢复”的闭环，
支持世界状态维护、统一历史（回退、分支、清理）、自由提示词树，以及可扩展插件框架（内置插件逐个接入中）。

## 前置要求

- [uv](https://docs.astral.sh/uv/)：负责 Python 3.11+ 环境与依赖，无需预装 Python。
- Node.js 20.19+ 或 22.12+ 与 npm：开发前端或运行 `start.bat` / `scripts/start.sh` 时需要（启动脚本会检查 `npm`）。

## 快速开始

双击根目录的 `start.bat`，或在终端运行：

```powershell
.\start.bat
```

```sh
sh scripts/start.sh
```

脚本会检查 `uv`/`npm`、同步依赖、缺失时安装前端依赖、产物过期时重建 `web/dist`，
随后启动单进程并等待 `/api/health` 就绪后打开浏览器；已在运行时会直接打开浏览器。

- Windows：`start.bat` 转发到 `scripts/start.ps1`，参数为 `-NoBrowser`、`-Rebuild`。
- POSIX：`scripts/start.sh` 的参数为 `--no-browser`、`--rebuild`；就绪检测需要 `curl`，打开浏览器需要 `xdg-open` 或 `open`。

等价的手动步骤：

```powershell
uv sync
npm ci --prefix web
npm run build --prefix web
uv run origintheater
```

浏览器访问 <http://127.0.0.1:8765>；`/api/health` 返回服务状态、版本与数据目录。
需要更新前端依赖时，在 `web/` 目录内执行 `npm install`。

## 开发

```powershell
scripts/dev.ps1
```

```sh
sh scripts/dev.sh
```

后端 <http://127.0.0.1:8765>，前端 <http://localhost:5173>，Vite 代理 `/api`。

## 测试与检查

```powershell
uv run pytest
uv run ruff check .
uv run ruff format --check server
npm run lint --prefix web
npm test --prefix web
```

## 配置

| 变量 | 默认值 | 说明 |
|---|---|---|
| `ORIGINTHEATER_DATA_DIR` | 仓库根 `data/` | 运行数据根目录：`worlds/`、`state/`、`tmp/`、`logs/` |
| `ORIGINTHEATER_PORT` | `8765` | 后端端口，同时被 Vite 代理读取 |
| `ORIGINTHEATER_WEB_DIST` | 仓库根 `web/dist` | 前端构建产物位置 |
| `ORIGINTHEATER_LOG_LEVEL` | `INFO` | 日志级别（`DEBUG`/`INFO`/`WARNING`/`ERROR`） |

`data/` 不入版本控制；世界目录与其 Git 历史可整体复制迁移。

## 日志

运行日志输出到控制台与 `data/logs/origintheater.log`（5 MB 轮转，保留 3 份），uvicorn 的日志
归一到同一格式；级别用 `ORIGINTHEATER_LOG_LEVEL` 覆盖。日志放在数据根下，随 `data/` 一起复制
迁移。模型凭据与 API key 不会写入日志。

## 模型凭据

推进剧情需要一个 OpenAI 兼容端点，且模型必须支持原生工具调用（`tools`）：端点拒绝工具请求时，
本次交互会失败并说明原因；端点若静默忽略工具，模型只能回复文字。启动时会把缺失的默认提供商配置（`ollama`、
`lm-studio`、`openai`）直接补进凭据文件；已有同名配置（含密钥、模型名）与使用中的配置
绝不改动，首次启动（凭据文件不存在时）整组写入并默认使用 `ollama`。在「模型设置」
（`/settings/models`）里调整或新建配置后保存即可生效。点「获取模型列表」可以从端点读取
模型名，保存成功后也会自动获取一次并显示完整列表；点击模型名输入框或右侧箭头即可
展开已获取的列表。列表只是输入建议，仍可直接手填模型名。获取失败只显示提示，不阻断
保存。「测试连接」只检查端点是否连通，同样不阻断保存。配置是全局的，不按世界保存；
获取到的列表只在当前页面会话中保留，不写入凭据文件。注意：主动删除的默认配置下次
启动会重新出现，不用的话留着或改成指向自己端点的配置即可。

也可以直接编辑数据根的 `data/credentials.json`：

```json
{
  "schema_version": 1,
  "active": "ollama",
  "profiles": {
    "ollama": {
      "base_url": "http://127.0.0.1:11434/v1",
      "api_key": "",
      "model": "qwen3:14b"
    }
  }
}
```

`api_key` 可留空。凭据文件缺失或损坏时，「模型设置」页会显示诊断，可直接填写并覆盖保存
修复；生成仍返回 `credentials_missing`，不影响其他功能。密钥只写入本机数据文件，界面、
响应与日志都只显示末四位提示。

## 当前状态

M0–M4、M3.5、R2 与插件框架已完成（内置插件待接入）：
世界创建与打开、真实模型推进、沉浸/创作两种模式、变更集审批与导演对话、世界状态维护与外部只读授权、
统一历史（回退、分支、清理）、流式生成状态展示、界面内配置模型提供商、自由提示词树、插件设置页（`/settings/plugins`）、
剧情轮插件动作栏与媒体条，每次用户输入一次 Git 提交，以及重启与复制数据根恢复。
M4 与插件系统的浏览器端到端走查仍待进行；MVP 剩 M5 分发与打磨，详见 `.okf/plans/mvp-stages.md`。

## 许可证

本项目采用 [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE) 开源许可。
