<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-light.svg" />
    <img src="docs/assets/logo-light.svg" alt="OriginTheater" width="72" height="72" />
  </picture>
</p>

<h1 align="center">OriginTheater</h1>

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

**自由的本地 AI 角色扮演与叙事系统。**

OriginTheater 是一个面向个人、本地优先的 AI 角色扮演与叙事系统。它不把故事锁死在固定模板或封闭聊天框里，世界观、角色、玩法与提示词都可以自由生长；你也不再只是被动等待回复，而是与 AI 协作，共同构建并演进一个动态的世界。你既可以沉浸其中、享受未知的刺激，也可以随时参与讨论、调整设定、审阅改动，或在任意节点回退与分叉重来，掌控故事的发展走向，让世界自由演进却不失控。

## 核心特性

### 自由生长的世界与角色体系
> 传统角色扮演工具大多局限于固定的角色卡模板与触发式世界书条目，结构单调，难以承载复杂而持续演进的世界观。

OriginTheater 不再把设定锁死在固定字段里：角色、地点、势力、事件、关系与自定义规则都可以自由组织、随故事自然演进。你也可以随时指定、切换或取消当前扮演的角色，按需更换视角或以旁观方式推进剧情。

### 动态维护的世界状态与轮级上下文
> 长篇游玩中，纯靠对话记录容易遗忘伏笔与吃书；把全部设定一次性塞进上下文，又会严重稀释模型的注意力。

OriginTheater 会在剧情推进中持续沉淀并维护清晰的世界资料，让 AI 在需要时主动查阅与更新，而不是把无关信息一股脑堆进窗口。同一剧情轮内保持连贯协作，跨轮时轻装开启、按需回溯，兼顾长期一致性与单轮表达质量。

### 沉浸与创作双模式协作
> 完全放手生成容易写偏失控，过度手动干预又会打断游玩节奏。

两种模式共享同一个世界与历史，随时无缝切换：
- **沉浸模式**：专注故事本身，在剧情页直接输入行动或继续推进，享受未知展开，世界状态同步更新。
- **创作模式**：左侧聚焦正文与可随时调整的行动草稿，右侧提供独立的导演对话——可以纯讨论思路、只调整设定不写正文，或合作推进新一轮。

### 剧情、设定与讨论的统一历史
> 普通聊天工具撤回或开分支时，往往只退回了对话文字，已经变动的世界状态却残留原地。

OriginTheater 将剧情正文、世界设定与导演讨论严格绑定在同一条历史线上。无论回退到任意节点、分叉出新的平行世界线、清理废弃分支，还是在原有输入上直接编辑重发，整个世界都会一同恢复到当时的状态，让你放心尝试不同走向，体验另一种可能。

### 自由提示词树
> 传统的线性提示词难以模块化管理，手动维护静态设定也容易与当前世界脱节。

OriginTheater 提供可视化的树形提示词工作台，支持自由分组、嵌套、拖拽重排与按需开关。提示词条目支持变量化引用世界内容，随世界状态演进自动更新。

## 快速开始

### 环境要求

- 一个**支持原生工具调用（`tools`）**的 OpenAI 兼容模型接口（如 Ollama、LM Studio 或任意兼容云端 API）。
- [uv](https://docs.astral.sh/uv/)：自动管理 Python 3.11+ 环境与依赖，无需预装 Python；若未安装，启动脚本会交互询问是否自动安装。
- **预构建发行包**：**无需安装 Node.js、Python 或 Git**。
- **从源码运行**：需要 Node.js `20.19+` 或 `22.12+`（含 `npm`），仅在首次构建或重建前端时用到。

### 方式一：预构建发行包（推荐）

1. 前往 **GitHub Releases** 下载最新压缩包（Windows / 通用选 `OriginTheater-v*.zip`，Linux / macOS 选 `OriginTheater-v*.tar.gz`）并解压到任意目录。
2. **Windows**：双击 `start.bat`（或在终端执行 `.\start.bat`）。
   **Linux / macOS**（需要 `curl`）：执行 `sh scripts/start.sh`。
3. 如未安装 `uv`，启动脚本会提示自动安装，随后同步运行环境并自动打开浏览器。

后续升级：在左侧 **「版本更新」** 页点击「检查更新」，下载并通过 SHA-256 校验后点击「立即重启并应用」，启动脚本会自动替换程序文件、同步依赖并在失败时回滚（`data/` 保持不动）；如需手动升级，也可停止旧服务 → 将新版压缩包解压到**新目录** → 把旧目录中的 `data/` 文件夹移过去 → 重新启动。

### 方式二：从源码运行

```sh
git clone https://github.com/ZirconDeep/OriginTheater.git
cd OriginTheater
```

**Windows**（双击根目录 `start.bat`，或在终端执行）：

```powershell
.\start.bat
```

**Linux / macOS**（就绪检测需要 `curl`）：

```sh
sh scripts/start.sh
```

启动脚本会自动同步依赖、在产物缺失或过期时构建前端并拉起本地服务，就绪后自动打开浏览器；若服务已在运行，则直接打开页面。

常用参数：Windows 支持 `-NoBrowser`（通用）与 `-Rebuild`（仅源码模式），Linux & macOS 支持 `--no-browser` 与 `--rebuild`。

<details>
<summary>手动分步启动</summary>

```sh
uv sync
npm ci --prefix web
npm run build --prefix web
uv run origintheater
```

启动后在浏览器访问 `http://127.0.0.1:8765`。

</details>

### 首次使用

1. 访问 <http://127.0.0.1:8765>（默认端口可通过环境变量修改）。
2. 打开左侧 **「模型设置」**，选择预置配置（`ollama`、`lm-studio`、`openai`）或新建配置，填写接口地址、模型名与密钥（如需要）；可点击 **「获取模型列表」** 与 **「测试连接」** 验证，保存后若非默认启用的 `ollama` 配置，请点击该配置旁的 **「使用」** 使其生效。
3. 返回 **「世界列表」** 新建一个世界，进入后即可在沉浸模式或创作模式开启第一轮故事。

> **安全提示**：服务固定绑定回环地址 `127.0.0.1`（默认端口 `8765`），面向单用户本地使用，内置跨站与主机头校验但不包含多用户登录认证，**请勿直接暴露至公网**。模型密钥仅保存在本机 `data/credentials.json` 中，不会写入日志，界面仅显示末四位提示。

## 世界存档与分享

每个世界都是本地 `data/worlds/` 下一个独立的纯文本目录（自带完整版本历史），可直接备份、迁移，或打包分享给他人，不包含你的模型密钥与本机运行配置：

```text
<世界目录>/
├── world.json            # 世界身份与元信息
├── index.md              # 世界导航索引
├── plot/                 # 按剧情轮存放的正文、玩家行动与交互记录
│   └── round-01/
│       ├── narrative.md
│       ├── player-action.md
│       └── director.jsonl
├── characters/           # 角色档案（目录结构可自由组织）
├── lore/                 # 世界观、地点、事件、规则等自定义设定
└── .git/                 # 统一保存剧情、设定与分支的完整历史
```

除 `world.json`、`index.md`、`plot/` 与 `.git/` 外，世界中的设定文件不限目录层级与分类，普通 Markdown 文件即可自然融入世界，也方便随时用任意编辑器查看与整理。

## 更多玩法，等你探索

OriginTheater 不对题材、规则或玩法做硬性限定——它可以是沉浸式互动小说、开放沙盒跑团桌、长篇故事共创工作台，或是多分支平行世界实验场。借助自由提示词树、灵活的世界结构与可扩展能力，从叙事玩法到互动体验，更多可能等你按自己的方式组合与探索。

## 许可证

本项目采用 [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE) 开源许可。

<p>
  <img src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg?style=flat-square" alt="License: AGPL-3.0" height="16" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB.svg?style=flat-square" alt="Python 3.11+" height="16" />
  <img src="https://img.shields.io/badge/Frontend-React%2019-61DAFB.svg?style=flat-square" alt="React 19" height="16" />
</p>
