---
type: Convention
title: Engineering Principles
description: 简洁优先、不为极端边界做防御兜底、遇异常直接报错的工程实现与评审原则。
status: stable
stale_after: "2027-06-30T00:00:00Z"
---

# 核心原则

OriginTheater 是面向个人、本地单用户的工具。实现与评审坚持**简洁优先、直接报错**：

- **不为极端边界做防御性兜底**：不为罕见、假设性的边缘场景（如特殊文件类型、非标准格式变体、局部权限细粒度降级、多层静默回退等）堆叠兼容或兜底代码。
- **遇异常直接报错留痕**：超出常规预期的输入或运行时错误直接返回明确原因并留痕，交给作者或调用方处理，不静默吞错、不猜意图。

# 必须守住的不变量 vs 不兜底的极端情况

## 必须守住

- **路径与安全围栏**：世界与外部授权目录的包含检查、隐藏段（解析前后）以及符号链接 / Windows junction / 重解析点拒绝。
- **数据与基态一致性**：Git 提交事务、变更集与应用内手动保存的 `before_sha256` 基态校验与 `AppOwned` 脏路径豁免。
- **凭据隔离**：API key 与其他密钥永不进入日志、事件记录或错误详情。
- **基础可用性**：单个非 UTF-8 文件不导致 `/tree`、提示词装配或整次生成 500。

## 不做兜底

- 罕见文件系统对象（如命名管道 / FIFO、特殊设备节点）或单个受限 ACL 子项的局部跳过降级。
- 非标准或极端格式变体（如罕见 YAML 文档结束标记、非有限浮点特殊值、超长分块边界手工切分与回退）。
- 假设性并发、多用户或无观察证据的极端调用场景（例如额外猜测性的无进展刹车、多层降级链）。

# 评审与重构口径

- 代码评审聚焦**真实 Bug、契约不一致与可精简的复杂度**。
- 发现过度防御逻辑时优先简化或删除，不为「以防万一」增加额外分支和状态。
- 本原则与 [D33](/decisions/key-decisions.md)（轮询优先于推送通道）、[D35](/decisions/key-decisions.md)（简洁的读取分页与插件结果策略）、[D36](/decisions/key-decisions.md)（取消业务超时、改为手动取消）及[子代理插件](/plans/plugin-subagent.md)（不为极端的空任务/非法参数另加兜底）的既有裁定一脉相承。

关联：[Commit Hygiene](/conventions/commit-hygiene.md)、[World Bundle Structure](/conventions/world-bundle-structure.md)、[Key Decisions](/decisions/key-decisions.md)。
