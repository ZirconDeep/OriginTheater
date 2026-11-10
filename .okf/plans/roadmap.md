---
type: Plan
title: Development Roadmap
description: MVP 已定稿后的方向性路线。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# Current Position

按 [MVP Stages](/plans/mvp-stages.md) 规划推进 M0–M4、M3.5、R2 与 M4.5（插件系统，排在 M5 之前）。阶段细节见 [MVP Stages](/plans/mvp-stages.md)。

# Stage Mapping

1. M0 验证本地 Web、世界骨架、Git 提交与重启恢复的最小脊柱。
2. M1/M1.5 验证双模式推进、完整方案审批与导演对话（重新生成已移除，重做即分支，随 M3 落地）。
3. M2 验证解析驱动的世界状态、实体角色、NPC 写入与玩家角色切换。
4. M3 验证 Git 统一保存剧情、世界状态和导演历史，以及回退/分支语义。
5. M3.5 验证在界面内完成模型提供商配置、连通性排障与模型名发现（M5 交付的前置）。
6. M4 计划验证自由树形提示词与显式路径引用。
7. 插件系统（M4.5）计划验证「宿主只提供动词」的插座。
8. M5 验证外部编辑支持、分发完善与迁移体验。

世界与角色维护排在历史之前：它是产品核心能力，复用 M1 的方案状态机与单 commit 写入，不引入新的节点语义，可先行落地。

历史排在提示词之前：节点、回退和分支语义是提示词展开所依赖的上下文基础，先锁定历史模型可避免提示词接入后返工。

# Remaining Details

- 插件系统：框架与首批三个插件（子代理、图像、朗读）待按阶段落地。
- M5 的外部编辑监听/提交/合并，以及分发与迁移体验。
- Post-MVP 能力的优先排序。

关联：[MVP Stages](/plans/mvp-stages.md)、Open Questions。
