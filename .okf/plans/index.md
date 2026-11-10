# Plans

- [MVP Stages](mvp-stages.md) - 分阶段 MVP 规划与逐阶段模块功能细分；M0–M4 构成 MVP。
- [Development Roadmap](roadmap.md) - MVP 阶段路线与后续方向性规划。
- [M0 走通脊柱](m0-spine.md) - M0 的目录布局、实现约束、精简范围与实现流程设计；假生成替代模型。
- [M0 详细测试方案](m0-test-definition.md) - M0 世界包、Git 事务、运行指针和重启迁移的风险驱动测试定义。
- [M1 核心叙事闭环](m1-core-loop.md) - M1 的交互记录模型、原生 `write`/`edit` 工具调用生成、模式规则、数据模型与定稿决策 M1-D1–D13。
- [M1 详细测试方案](m1-test-definition.md) - M1 核心叙事闭环的风险驱动测试定义——提交粒度、工作区暂存与恢复、工具调用映射、效果事务、模式门禁与凭据边界。
- [M1.5 导演对话](director-chat.md) - 创作模式对话线程、输出分类、推进与导演消息端点设计；以 v3 `change_set` 为方案载体，决策 DC-D1–DC-D9。
- [M2 世界状态与角色更新](m2-world-updates.md) - 世界更新设计：导演对话中不写正文的变更集，玩家可选、target 按内容推导，保留 delete、概念/实体识别、基态校验、世界树与玩家指针。
- [M2 详细测试方案](m2-test-definition.md) - M2 风险驱动验收定义——导演变更集、delete/合并、基态哈希、脏工作区、可选玩家、只读世界树与 v3-only reader。
- [M3 统一历史](m3-history.md) - M3 的节点列表与剧情轮分组、回退、分支、线路切换与垃圾回收设计；决策 M3-D1–M3-D8、数据模型、模块要点、工作包与验收。
- [M3 详细测试方案](m3-test-definition.md) - M3 统一历史的风险驱动测试定义——节点列表与轮分组、回退一致恢复、分支与切换、GC 与救回、冲突门禁、复制迁移（A–G 组用例设计）。
- [输入级重置与编辑重发](input-checkpoints.md) - v3 事件模型下的「编辑并重发」设计：重置到该交互之前，再按原入口重发文本；不新增输入级回退/分支。
- [M3.5 模型提供商配置](model-provider-config.md) - 应用内模型 profile 的增删改、active 切换、保存校验与连通性测试设计；决策 MC-D1–MC-D9、API 契约、界面布局、工作包与测试矩阵。
- [M3.5 增强：自动获取模型列表](model-list-discovery.md) - 从提供商 `/models` 自动填充模型名的设计：保存后自动获取 + 手动刷新，保留手填与保存兜底，决策 MD-D1–MD-D9 与测试矩阵。
- [节点身份与历史推导](node-identity.md) - 用提交末尾单行 `Interaction-Id` 建立提交与交互的关联设计，删除节点展示元数据与逐行归属反推。
- [交互序号与提交主题](interaction-numbering.md) - 交互创建时在 `user` 事件记录轮内序号、界面显示序号及统一提交主题格式设计。
- [历史推导模块拆分](history-split.md) - 删除 `server/world/history.py` 单体与事件转发 façade，拆为 `events/`、`log_state.py`、`attribution.py`、`views.py` 的重构设计。
