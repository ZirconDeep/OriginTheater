---
type: Architecture
title: System Overview
description: 双模式 AI 叙事导演、OKF 世界状态和 Git 统一叙事历史。
status: stable
stale_after: "2027-03-15T00:00:00Z"
---

# 产品形态

OriginTheater 是 AI 叙事导演系统。用户明确触发剧情推进，AI 导演决定 NPC、事件和场景内容；用户闲置时不后台推进。

# 两种模式

- **沉浸模式**：剧情界面优先，AI 提交的变更集自动批准并立即应用，循环不会为提问挂起（模型缺信息时自行决定并写进正文）。用户不能在此模式直接要求内容修改，需要切换到创作模式。
- **创作模式**：仍是 AI 导演型角色扮演，导演界面优先，用户可以具体要求 AI 调整；每组变更集都必须审批，同一轮可以多次批准。

两种模式共享同一世界、角色、提示词预设和历史。

# 世界状态

世界使用开放的 OKF bundle。角色、设定和事件是优先支持的核心概念；其他概念类型可扩展。AI 侧读取只读，AI 写入必须进入变更集与模式审批流程；作者侧支持应用内与外部手动修改创作文件（禁止系统文件），通过统一 Diff 显式提交为手动节点或还原（见 [D38](/decisions/key-decisions.md)）。

# 统一历史

剧情正文、世界状态、导演交互、AI 变更集与工具轨迹、审批结果同属统一叙事历史。Git 保存可恢复节点；回退移动当前线路并移除其后续，分支保留原线路并创建新线路。恢复必须同步恢复剧情和导演历史。历史记录文件不限定 Markdown。

关联：[Technical Stack](/architecture/technical-stack.md)、[World Bundle Structure](/conventions/world-bundle-structure.md)、[Key Decisions](/decisions/key-decisions.md)。
