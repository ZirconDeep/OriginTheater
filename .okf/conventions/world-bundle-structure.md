---
type: Convention
title: World Bundle Structure
description: 世界是 OKF bundle，叙事历史由同一 Git 仓库统一保存。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# World

一个世界是一个可整体复制和迁移的目录及 Git 仓库。OKF concept 继续使用 Markdown + YAML frontmatter、index 导航和 Markdown 链接。

# Core Concepts

- **概念由解析识别**（2026-10-09 起；2026-12-29 扩展至 YAML）：世界内非保留路径不限文件后缀，可写入/编辑 Markdown、YAML、JSON、纯文本等任意 UTF-8 文本文件，并可删除任意已存在的非保留文件（含世界树中可见的非文本文件）。Markdown 概念文件（非 `index.md`）需带合法 YAML frontmatter 且 `type`、`title`、`description` 非空；YAML（`.yaml`/`.yml`）与 JSON（`.json`）写入时校验语法合法性、不强制字段结构，YAML 若在一级字段填写非空字符串 `type`（如 `type: Character`，可配 `title`、`description`、`entity` 等与 Markdown 一致的字段）同样识别为概念。`type` 是自由字符串（约定：角色 `Character`、设定 `Lore`、事件 `Event`），与路径无关，未知类型合法。
- 路径只作组织建议：角色建议 `characters/`、设定建议 `lore/`、事件建议 `lore/events/`；可建子目录，位置不决定类别。
- **多文件实体**：一组文件用相同 `entity` 值（建议放同一目录），如 `entity: hero`；缺省时单文件实体 id 即文件路径。同一实体的成员类型不必一致，每个文件按自身 `type` 呈现。
- **保留路径**（永不视为概念）：`plot/**`、`world.json`、任意非 `plot/` 目录下的 `index.md`、隐藏目录（`.git` 等）。写入与删除校验遵循宿主机大小写语义，并拒绝符号链接、junction 或其他重解析点别名；同一交互内跨变更集出现仅大小写不同的路径时保守拒绝，避免普通 Windows 与大小写敏感 NTFS 出现双重哈希或漏提交。提示词路径变量与工具读取/列表复用同一别名与隐藏路径保护。
- **正文非空**：本轮 `narrative.md` 去除首尾空白后必须有内容；空写、空编辑和伪造的空白变更集都在应用前拒绝。
- **概念列表只是展示过滤**：变更集 API 不重复返回概念标志；界面按已校验操作的路径类别过滤（非保留且非 `world.json` / `index.md` / `plot/` 的路径），删除文件显示修改前内容。世界树端点返回全部非保留文件（含普通文本与非文本文件，后者 `raw=null`、界面不展示内容）；概念身份仍只由解析结果决定。
- **当前玩家角色**：至少含一个 `type: Character` 成员的概念实体；指针存实体 id（`data/state/players.json`），指定时注入实体全部成员文件的全文。
- **外部只读授权**：作者可按世界授权世界外目录供模型 `read`/`list`，存 `data/state/grants.json`——运行状态，不写世界 Git、不随世界复制或迁移；`write`/`edit`/`delete` 永不放宽。见 [Key Decisions](/decisions/key-decisions.md) D32。
- `plot/`：剧情轮，每轮一个 `plot/round-XX/` 目录。

Markdown 概念文件使用 YAML frontmatter，必需 `type`、`title`、`description`（三者非空），其他字段自由；YAML 文件（`.yaml`/`.yml`）仅在写入/编辑时校验语法，若一级字段含非空字符串 `type`（可配 `title`、`description`、`entity`）同样识别为概念。任意非 `plot/` 目录下的 `index.md` 都作为导航页：免除概念三字段校验，不视为概念（不进入 `{{concepts}}` 或玩家角色），但在世界树视图中可见；根 `index.md` 由程序创建后交用户与 AI 维护且不可删除，子目录 `index.md` 允许创建、编辑与删除。

不设 `history/` 或方案文件：Git（含工作区）本身即叙事历史。操作进行中该交互的 `user` 与 AI 事件的**工作区暂存**落在该轮 `plot/round-XX/director.jsonl`（未提交），它是应用自有的临时状态——干净度检查与「外部改动」列举按 `AppOwned` 排除未闭合交互的本轮日志、已应用变更集的路径（内容哈希必须与日志期望一致），以及当前目标轮的 `player-action.md` 草稿；其它未提交改动通过「世界状态」页展示统一 Diff 并显式提交为手动节点或还原（[D38](/decisions/key-decisions.md)），否则仍触发 `409 workspace_dirty`；操作结束时与其裁决事件、世界内容一起提交为一个节点。见 [Key Decisions](/decisions/key-decisions.md) D22/D25/D38。

提示词预设不属于世界状态树，作为全局配置存放在 world 之外，见 [Key Decisions](/decisions/key-decisions.md) D12。

目录只是当前草案，不代表所有路径必须固定。正文与导演记录可以使用 Markdown、JSON、JSONL、YAML 或其他适合迁移和恢复的格式，不要求全部使用 Markdown。

# World Identity

世界根目录的 `world.json` 由程序维护并随世界提交进 Git，字段 `{schema_version, id, name, created_at}`。`id` 为创建时生成的 uuid4，不随目录改名或迁移变化；`name` 可编辑；`index.md` 保持纯导航，不承载身份。缺少或非法 `world.json` 的目录不视为世界。世界目录名在创建时由名称 slug 与 uuid4 前 8 位组成（如 `雾港-3f9a2c1b`），此后不随世界改名变化；slug 保留 Unicode 字母数字（含 CJK）、空白折为单个 `-`、截断 40 字符、为空时用 `world`。

# Plot Layout

取消独立 `director/` 目录：导演交互历史与剧情正文按剧情轮同目录存放，交互级回退即截断该轮导演事件。

```text
plot/
└── round-01/
    ├── narrative.md    # 剧情正文，散文
    └── director.jsonl  # 交互事件流（user / model_reply / tool_call / tool_result / change_set / approved / rejected / failed / assistant / manual_edit），append-only
```

每轮不设独立元数据文件：轮序号来自目录名，时间与节点身份来自 Git，模式、通道、生成来源与提示词预设标识记入该轮 `director.jsonl` 的事件。格式按内容类型选择：散文用 Markdown 并以 frontmatter 承载结构化字段，事件流用 JSONL。

`characters/`、`lore/` 等目录在首次写入时创建，因为 Git 不跟踪空目录。

# Git Semantics

Git commit 是统一叙事历史节点。交互节点在 commit 消息末尾只带一行 `Interaction-Id: <32 位小写 hex>`，与事件自带 `interaction_id` 一起建立提交与交互的唯一关联；提交主题只作记录，统一为 `round-<两位轮号> #<轮内交互序号> · <用户输入摘要>`（无用户文本只到 `#N`），轮内序号在创建时写入 `user` 事件的 `interaction_no`。手动创作修改的轮外提交不带 `Interaction-Id`（主题 `manual: <摘要>`），轮内提交带 `Interaction-Id` 并写一条自闭合 `manual_edit` 事件（主题 `round-XX · 手动修改 · <摘要>`），见 [D38](/decisions/key-decisions.md)。不再有 `category`/轮号/动作展示元数据，也不从主题前缀或变更路径归类（2026-12-15 修订）。回退移动当前线路并允许后续无引用对象被垃圾回收；分支保留原线路并从目标节点创建新线路。OKF 内容不维护 `branches/` 概念。

关联：[System Overview](/architecture/system-overview.md)、[Glossary](/glossary.md)。
