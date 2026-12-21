---
type: Plan
title: M2 详细测试方案
description: M2 世界状态与角色更新的当前 v3 风险驱动验收——导演对话变更集、delete/合并、基态哈希、脏工作区、可选玩家、只读世界树与 v3-only reader；旧结构化世界更新矩阵已 superseded。
status: active
stale_after: "2027-03-31T00:00:00Z"
---

# 目标

验证 M2 当前可观测契约：世界更新由导演对话中的变更集承载，批准前不改变世界；delete 与合并净效果正确；外部改动通过 `stale`/`workspace_dirty` 拦截；玩家角色可选；世界树与玩家指针读写不产生叙事节点；事件读取只认 v3。

语义取 [M2 世界状态与角色更新](/plans/m2-world-updates.md) 的「当前生效语义／当前要求／当前数据与提示词／当前 API 与模块」，需求取 FR-3.5 与 FR-4，验收取 [MVP Stages](/plans/mvp-stages.md) M2。原始 M2 矩阵建立在 `proposal`、结构化 `/world-updates`、`no_player` 与存储 `scope`/`target` 上，已由 D26/D28/D30 取代，不再作为当前验收基线。

# 定义原则

- **黑盒可观测**：断言 Git 历史、world 字节、`director.jsonl`、`data/state/players.json`、API 响应与模型请求。
- **一次用户输入一个节点**：批准不提交；终止事件把整轮事件与已应用内容合并为一个 commit。
- **世界历史唯一事实源**：删除文件仍可从 Git 历史读取；恢复类用例覆盖重启与仅复制 world 目录。
- **错误不破坏世界**：`stale`、`workspace_dirty`、`pending` 等断言「错误码 + 世界/ref 不变 + 可恢复」。
- **不固化数量**：风险等级只用于排序，不以易漂移的测试总数作为契约。

# 当前验收矩阵（v3）

## A 导演对话、变更集与节点

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M2-V01 高 | 创作、无待批准；导演消息要求只整理世界概念，模型提交不含正文的写调用 | 产生 `change_set`，API 展示 `target="world"`（按内容推导）；批准前概念、索引与正文字节不变；不要求玩家 |
| M2-V02 高 | V01 待批准；批准 | 文件立即应用，approve 本身不新增 commit；循环终止后整轮 +1 节点，主题为 `round-XX #N · 用户输入摘要`（统一格式，不写动作/world；2026-12-15 修订），待批准清空 |
| M2-V03 高 | 世界变更集待批准；拒绝 | 未批准内容不写入；交互以 `rejected` 终止并 +1 节点，概念与索引不变 |
| M2-V04 高 | 同一导演交互提交两组世界变更集并分别批准 | 两组均可应用；终止后仍只 +1 节点，日志含两组变更集与两次批准 |
| M2-V05 高 | 未指定玩家；导演对话维护世界，或剧情入口推进 | 均可正常发起；提示词含无玩家叙述说明，不返回 `no_player` |
| M2-V06 高 | 有待批准变更集；再发导演消息/推进 | `409 conflict(reason="pending")`；不产生新用户事件，待批准保持 |
| M2-V07 中 | 世界变更集后同一交互继续写正文 | 不触发 scope 不相容失败；终态主题统一为 `round-XX #N · 用户输入摘要`（不再按实际内容写动作） |

## B delete、合并与事务

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M2-V08 高 | `delete` 删除有效概念 | 批准后文件消失；`files[].op="delete"`；Git 历史仍可读取；不自动创建安全分支 |
| M2-V09 高 | 同一路径 `write`→`delete` 或 `delete`→`write`；目标 write + 来源 delete 的合并 | 净效果分别为删除、写入、合并；记录保留有序操作 |
| M2-V10 高 | `delete` 指向 `plot/**`、`world.json`、根 `index.md`、非概念或越界路径 | 拒绝/丢弃并记录原因；世界外无副作用，其它合法调用不受影响 |
| M2-V11 高 | 一组写调用全部无效 | 不产生空 `change_set`；每个调用有失败结果，循环可继续或按协议终止 |
| M2-V12 高 | 注入应用或终止提交失败 | 无半成品节点；文件/ref 按事务规则恢复，世界可继续操作 |

## C 基态、脏工作区与只读

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M2-V13 高 | 生成变更集后手改将触碰的路径；批准 | `409 conflict(reason="stale", details.paths=[...])`；世界与待批准不变 |
| M2-V14 高 | 批准时工作区有无关脏文件、已暂存改动或脏路径相交 | 分别按当前脏树策略拒绝；不卷入手改，不返回裸 500 |
| M2-V15 高 | 反复 GET 世界树、剧情、导演线程与 run | commit 数不变，world 文件字节不变 |
| M2-V16 中 | 概念 frontmatter 非法 | 世界树仍列出并标 `invalid`，不静默隐藏 |
| M2-V17 中 | 指定/切换/清除玩家；仅复制 world 目录 | 只更新 `players.json`，不产生节点；指针不随世界复制，新数据根视为未指定 |

## D v3-only reader 与编辑重发

| 用例 | 前置与输入 | 期望可观测结果 |
|---|---|---|
| M2-V18 高 | 读取 `schema_version: 3` 的当前事件 | 正常推导交互、待批准、节点与线程 |
| M2-V19 高 | 日志混入 v1/v2 行、v3 `proposal` 行或错误版本类型 | 全部忽略；不报错、不参与 pending/节点/裁决推导，不提供兼容层 |
| M2-V20 高 | 检查当前 `change_set`/`approved`/`rejected`/`failed` | 不要求 `scope`/`target`/`base_node`；`target` 只允许作为 API 展示派生值 |
| M2-V21 高 | 编辑已批准的世界变更集对应导演输入 | 重置后按导演通道重放新文本；模型重新决定文件操作，不重放旧 `operation`/`paths` |
| M2-V22 中 | 调用已删除的结构化 `/world-updates` 或构造 `channel=world`/`kind=world_update` | 端点不存在/请求无效；旧通道不产生可编辑输入或当前事件 |

# 当前覆盖位置

- API 与世界树/玩家：`test_api_world_state.py`。
- 生成、批准、拒绝、取消与 run 状态：`test_api_runs.py`。
- 工具循环、变更集、重放、提交主题与无玩家路径：`test_engine_loop.py`。
- delete/合并与路径允许集：`test_world_files.py`。
- 应用事务、基态哈希与脏树策略：`test_world_effects.py`。
- v3 事件读取、状态推导、线程与旧行忽略：`test_world_history.py`。
- 玩家指针、原子写与损坏/悬空语义：`test_runtime_players.py`。
- 工具映射与提示词数据源：`test_llm.py`、`test_tools.py`。
- 导演输入编辑重发与模型重新决策：`test_edit_input.py`。

# 执行矩阵

- 快速反馈：`uv run pytest -q server/tests/test_api_world_state.py server/tests/test_api_runs.py server/tests/test_engine_loop.py server/tests/test_world_files.py server/tests/test_world_effects.py server/tests/test_world_history.py server/tests/test_runtime_players.py server/tests/test_llm.py`。
- 后端回归：`uv run pytest -q`。
- 静态质量：`uv run ruff check server`。
- 前端：`npm --prefix web run lint` 与 `npm --prefix web run build`。
- 真实模型：按需观察导演对话中的世界整理、合并、delete 与 NPC 沉淀；不作为确定性断言。

# 历史执行与 superseded 用例

- 2026-10-03：M2 原始实现与契约套件落地；2026-10-04：规格复审增补并通过全量验证。当时的套件与计数已在后续重构中删除，不再作为当前命令。
- 原始 H08（`POST /world-updates` 受理）、B07/B08（`world-update-v1` 与 `input.operation`/`paths`）、A01/A03/D07/D09（存储 `target`/`scope`）、F03/F04/F06/F10/F12（`no_player`）、G03–G06/H01（结构化范围校验）均随结构化入口与玩家必选删除而 superseded。
- 原始 I01/I02/I08（缺省或非法 `scope` 兼容）已 superseded：当前 reader 只认 v3，旧版本行整体忽略；当前兼容断言见 V18–V20。
- 原始「创作生成 +1、批准 +1」的两节点矩阵已 superseded：当前批准不提交，一次用户输入只在终止事件产生一个节点。
- 2026-10-09 的解析驱动概念识别、`entity` 分组与非 Markdown 边界仍有效，已并入当前 V08–V10/V16–V17 的验收目标。

# 覆盖差距与后续

本文件不定义 PNG 角色卡导入、向量检索、自动摘要与历史压缩、M3 回退/分支、M4 提示词树、外部编辑监听/自动合并（M5）与查询变量。真实模型对 delete 与世界整理的遵循度仍按需采样。

关联：[M2 世界状态与角色更新](/plans/m2-world-updates.md)、[MVP Stages](/plans/mvp-stages.md)、[生成层重做](/plans/generation-agent-loop.md)、[输入级重置与编辑重发](/plans/input-checkpoints.md)、[M1 详细测试方案](/plans/m1-test-definition.md)、[M1.5 导演对话](/plans/director-chat.md)、[M3 详细测试方案](/plans/m3-test-definition.md)、[Commit Hygiene](/conventions/commit-hygiene.md)。
