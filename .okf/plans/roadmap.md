---
type: Plan
title: Development Roadmap
description: MVP 已定稿后的方向性路线。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# Current Position

M0–M3、M3.5、R2 生成层重做、M4 提示词树、插件系统（M4.5，框架与内置子代理插件；图像、朗读已拆出为独立插件仓库）、上下文树与剧情轮历史、多格式文本与 YAML 概念以及**手动修改与外部编辑兼容**（[D38](/decisions/key-decisions.md)：应用内创作文件编辑、统一 Diff、显式提交/还原、轮内 `manual_edit` 历史投影与空闲轮询自动刷新）均已实现。阶段细节见 [MVP Stages](/plans/mvp-stages.md)。

# Stage Mapping

1. M0 已验证本地 Web、世界骨架、Git 提交与重启恢复的最小脊柱。
2. M1/M1.5 已验证双模式推进、完整方案审批与导演对话（重新生成已移除，重做即分支，随 M3 落地）。
3. M2 已验证解析驱动的世界状态、实体角色、NPC 写入与玩家角色切换。
4. M3 验证 Git 统一保存剧情、世界状态和导演历史，以及回退/分支语义。
5. M3.5 验证在界面内完成模型提供商配置、连通性排障与模型名发现（2026-10-21 插入并交付，M5 交付的前置）。
6. M4 已验证自由树形提示词与显式路径引用（2026-11-11 交付）。
7. 插件系统（M4.5，框架与内置子代理插件已实现）验证「宿主只提供动词」的插座。
8. M5 进行中：双平台 CI、tag 触发 Draft Release 预构建 SPA 分发、免 Node 交互装 `uv` 的双模式启动脚本，以及应用内手动检查 → SHA-256 校验暂存 → 启动脚本托管替换与失败自动回滚的升级流程（`/api/updates` + `/settings/updates` + `scripts/apply_update.py`）均已实现；待按需补齐单实例 lockfile、端口占用处理、`watchfiles` 实时监听、排障 runbook 与迁移体验（手动修改 Diff/显式提交/还原与应用内编辑已由 [D38](/decisions/key-decisions.md) 完成）。

世界与角色维护排在历史之前：它是产品核心能力，复用 M1 的方案状态机与单 commit 写入，不引入新的节点语义，可先行落地。

历史排在提示词之前：节点、回退和分支语义是提示词展开所依赖的上下文基础，先锁定历史模型可避免提示词接入后返工。

# Remaining Details

- 插件系统：框架与内置子代理插件已实现（图像、朗读已拆出为独立插件仓库）。
- M5 的单实例 lockfile、端口占用处理、`watchfiles` 实时目录监听、排障 runbook 与迁移体验验证（CI、Draft Release 预构建前端打包、免 Node 启动脚本与应用内手动检查/重启更新流程已实现）。
- Post-MVP 能力的优先排序。

关联：[MVP Stages](/plans/mvp-stages.md)、[Open Questions](/open-questions.md)。
