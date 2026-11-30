---
type: Plan
title: M0 详细测试方案
description: M0 世界包、Git 事务、运行指针和重启迁移的风险驱动测试定义。
status: active
stale_after: "2027-03-15T00:00:00Z"
---

# 目标

验证 M0 的可恢复闭环：创建世界、写入一轮、生成单个 Git 历史节点、重启恢复、失效指针清理和数据根迁移。测试优先保护数据丢失与历史污染风险，而不是重复 API 状态码的基础覆盖。

# 现有覆盖审计

`server/tests/test_world.py` 已覆盖身份、命名、原子创建、Git ref 恢复、无提交仓库和预暂存拒绝；`test_engine.py` 已覆盖轮号、正文/导演记录、并发事务、提交失败、HEAD/ref 回滚，以及已暂存、未暂存和未跟踪工作树修改的推进拒绝；`test_runtime.py` 覆盖原子 workspace 写入；`test_api_worlds.py` 与 `test_m0_spine.py` 覆盖 API 闭环、重启、复制数据根、失效世界指针和列表中的损坏世界。新增契约测试不重复这些断言。

# 新增高风险契约

| 风险 | 契约 | 测试 |
|---|---|---|
| 历史不可追溯 | 初始化提交和轮提交的 author/committer 固定为 `OriginTheater <origintheater@localhost>` | `test_world_commits_use_fixed_author_and_committer` |
| 导航被运行时改写 | 推进前后 `index.md` 字节完全相同 | `test_advance_preserves_static_index_and_commits_only_round_files` |
| 单次推进污染历史 | 新提交树只包含原有骨架和本轮 `narrative.md`、`director.jsonl` | 同上 |
| 写入失败留下半成品 | 轮目录删除、HEAD/ref 恢复、index 清洁且提交数不变 | `test_failed_write_removes_round_and_restores_clean_git_state` |
| 线路指针过期 | 重启时以 Git 有效线路恢复，并持久化修正后的 workspace 指针 | `test_restart_recovers_invalid_workspace_line_to_git_line` |
| Git 元数据损坏 | 世界仍可列出但标记损坏，打开返回 `world_corrupt` | `test_unreadable_git_metadata_is_listed_corrupt_and_cannot_open` |

# 执行矩阵

- 快速反馈：`uv run pytest -q server/tests/test_m0_contract.py`。
- 后端回归：`uv run pytest -q`，目标是新增用例与现有全量用例均通过，不在计划中固化易漂移的测试数量。
- 静态质量：`uv run ruff check server`。
- 分发验收：`npm --prefix web run build`。
- 迁移/重启：通过新 app 实例、复制完整 `data/` 和修改 `ORIGINTHEATER_DATA_DIR` 验证；不得把绝对路径写入 `workspace.json`。

# 覆盖差距与后续

M0 不覆盖真实 LLM、提示词凭据、角色/设定首次写入、回退/分支、SSE、垃圾回收、动态导航生成和 world 外部编辑；这些属于 M1 或后续阶段。M0 由应用独占 world 工作树，检测到任何未提交修改时拒绝推进。仍需在 M1 定稿 `director.jsonl` 正式事件字段、迁移旧版本 schema 的策略，以及跨进程并发推进的锁语义。
