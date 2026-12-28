---
type: Plan
title: M4 自由提示词树
description: 单 JSON 预设承载不限层数的树形提示词，固定两顶层槽位组（system/user）+ 入口适用性（advance/chat/both）+ 启用位 + 挂树节点预算；路径前缀变量与内置数据源变量、静默删除容错、系统层保留工具规则段与本次输入行、预览端点与树形编辑器；决策 PT-D1–PT-D12（2026-11-10 定稿，同日经 ponytail ultra 评审修正）。
status: stable
stale_after: "2027-05-31T00:00:00Z"
---

# 术语与目标

- **提示词预设（preset）**：`data/prompts/preset.json` 中的全局单预设——一棵不限层数的节点树，所有模式与入口共用。
- **槽位（slot）**：渲染落点。预设树根下固定两个分组——「系统提示」（system 消息）与「数据注入」（user 消息）；槽位是分组属性、向下继承，节点无 slot 字段。
- **入口（entry）**：装配场景——`advance`（剧情推进）与 `chat`（导演对话）；节点按 `entries`（advance / chat / both）过滤。
- **消息流归属**：预设只决定首两条消息（system + user 初始）的可编辑部分；消息[2]起（模型回复回灌、工具结果、变更集回灌）全部由引擎构造，预设不可触碰。
- **系统层保留内容**：展开器强制追加、预设不可修改的两段——工具规则段（系统消息末尾，只有规则、没有语法）与本次输入行（用户消息末尾）。
- **路径变量**：`{{path:相对路径}}`，只读引用世界内单个文件全文。
- **内置变量**：`{{world.name}}`、`{{round.number}}`、`{{round.narrative_path}}`、`{{plot.recent}}`（无参取最近 1 轮；支持可选正整数参数 `{{plot.recent:N}}` 取最近 N 轮，默认预设使用 `{{plot.recent:8}}`）、`{{player}}`、`{{concepts}}`、`{{chat.recent}}`。

现状（2026-11-10）：生成上下文由 `server/llm/prompts.py` 的两个固定模板（`advance-v3`/`chat-v3`）装配，`engine/generation.py:_assemble` 调用 `advance_messages`/`chat_messages`；`model_reply.prompt` 已记录 `{id, hash}`；无任何用户可编辑的提示词界面。

目标：用户可在界面内自由编辑树形预设，决定两个入口的系统消息与数据段（含业务规则、概念规则、数据源注入），编辑即时生效；坏引用静默删除、预览可诊断；工具规则段与本次输入行不可被预设删除；默认预设近似等价于现行固定模板（已知偏差显式记录）。

做：

- 预设模型与存储（单 JSON、原子读写、损坏诊断、默认种子）；
- 展开器（前序展开、两组分流、入口过滤、启用位、变量解析、挂树预算、静默删除）；
- 引擎装配接入（`_assemble` 改走展开器；记录预设标识与预设哈希）；
- API（读取、保存、展开预览）与前端「提示词」页（可折叠树编辑 + 节点编辑弹窗 + 预览）；
- 契约测试与 OKF 回填。

不做：

- 查询变量（按条件筛选或聚合数据源）、`{{summary.*}}` 实现（命名空间保留，一律按坏变量处理）；
- 多套预设、预设导入导出与云端共享（Post-MVP）；
- 提示词内嵌的模型参数（温度等）；
- 预设文件的手改友好格式（可读性由编辑器界面承担，见 PT-D2）；
- 世界内提示词目录（预设不进入世界 Git，不随世界迁移）。

# 复用边界

已有（2026-11-10 对照代码复核）：

- `server/llm/prompts.py`：`ConceptEntry`、概念/玩家/对话段的渲染与截断（`_concept_text`、`_player_section`、`_concepts_section`、`_conversation_section`、`_truncate` 及截断标记）、`PromptBudgetExceeded`；工具规则与概念规则素材（`_TOOL_RULES`、`_CONCEPT_RULES`、`_FRAME_TAG_RE` 转义）；`system_prompt`/`chat_system_prompt`。
- `server/engine/generation.py`：`_assemble`（唯一装配点）、`_prompt`（`model_reply.prompt` 构造）。（2026-12-11：`_assemble` 现为 `server/engine/assembly.py` 的 `Assembly.assemble`，`_prompt` 仍在 `generation.py`。）
- `server/world/files.py`：`scan_concepts`（概念数据源）；`rounds.py` 的轮号与正文路径；`views.chat_exchanges`（对话数据源）。
- `server/runtime/`：`fs.write_text_atomic`（原子写）、`credentials.py` 的「校验 → 原子写」与宽松只读视图模式（M3.5 同款）。
- `server/api/settings.py` 的 `SettingsRoute`（422 清洗为字段名 + 原因）；`app.py` 路由挂载；OpenAPI → `schema.d.ts` 管线。
- 前端：`ModelSettingsPage` 的表单模式、`WorldStateView` 的树形浏览、`AppNav` 导航与路由。

缺失：预设文档模型与读写、展开器与变量解析器、预览端点、编辑器页面、`data/prompts/` 目录。

# 决策（PT-D1–PT-D12，2026-11-10 用户裁定；同日经 ponytail ultra 评审修正）

- **PT-D1 入口规则可预设化**：预设可编辑两个入口的全部业务内容——人格、写作要求、概念规则、对话规则、数据注入与编排。系统层只保留两段：工具规则段（五个工具的行为规则、终止契约、工具结果安全说明——只有规则，没有语法，工具本身经 API 的 `tools` 声明）与本次输入行（世界、轮号、触发文本或作者消息、终止指令行）。理由：工具规则与终止契约是引擎与模型之间约定的一部分，被预设破坏会导致交互无法收尾；其余内容是纯提示词，交给用户。
- **PT-D2 单 JSON 存储**：`data/prompts/preset.json`，单文件承载整棵树（节点、顺序、启用位、预算）；可读性由编辑器界面承担、不依赖文件手改友好（先裁 YAML、同日改回 JSON）；校验 → 原子写，与凭据同一模式。
- **PT-D3 节点模型与固定槽位组**：树根下固定两个分组——「系统提示」（渲染进 system 消息）与「数据注入」（渲染进 user 消息）；两个分组由系统创建、不可删除不可改名不可禁用；槽位是分组属性、向下继承，**节点无 slot 字段**。节点字段 `{id, name, enabled, entries, text, children?, budget?}`——`id` 为 uuid4 稳定标识；分组节点 `text: null` 只承载结构（`children` 列表序即排序）；叶节点 `text` 为非空字符串；`enabled: false` 递归禁用子树；前序遍历展开、分组不产生文本；深度不限。分组预算约束同组内产出之和（组内只有一种槽位，聚合无歧义）。
- **PT-D4 变量与静默删除**：`{{path:相对路径}}` 引用世界内单文件全文（不二次展开变量；`world.json`、`.git`、`plot/` 与越界路径禁止，前缀匹配**大小写不敏感**；路径规范化：统一正斜杠、去 `./`、去首尾空白、空段拒绝）。内置变量引用运行时数据源。坏变量（路径不存在、不可读、语法非法、未实现命名空间）从展开结果中静默删除；**数据源缺失走各源空态文案、不删除**（如未指定玩家 → 空态行）；替换后为空的节点整节点跳过；诊断只在预览端点与 DEBUG 日志出现，请求不失败。注入文本不得破坏 `<change_set>` 框架标签的配对（测试断言）。
- **PT-D5 预算模型（挂树节点、递归判定、默认只设总预算）**：预算是**节点字段**——任何层级的节点都可携带 `budget`（正整数，字符数），约束**该节点子树的渲染产出**（叶节点 = 展开后的文本；分组 = 组内全部参与渲染的后代产出之和）；顶层 `total_budget`（默认 16000，**允许 null = 不限**）只约束 user 槽「数据注入」组的渲染总量，**只作用于预设可变部分**（系统层追加的本次输入行不计入，与现行 `char_budget` 语义一致）；system 槽不受总预算约束。判定递归进行：节点产出超过自身 `budget` → 截断带标记；分组聚合后超过自身 `budget` → 对聚合文本截断（子节点各自的预算先生效，父层只管总和）。节点 `budget` 缺省 = 不设上限。`{{player}}` 保持**从不截断**：其全文超过所在作用域的有效预算时请求失败（沿用 M1 的「玩家不静默截断」不变量）；其余内容超限一律截断带截断标记。字面文本与变量展开都计入预算；同一变量出现两次按各自所在节点作用域独立计算。**变量源内装填算法保留**（如 `chat.recent` 的「从最新往回装、装不下整条丢弃」、概念的按序拼接）——节点/总预算只做外层上限，不改变源内取舍逻辑。默认预设**不设任何节点预算**（用户裁定：不预设份额，靠预览实际字符数由用户自行调整）——按树顺序从总预算先到先得扣减；与现行共享池「正文/概念对半、对话四分之一」分配为**近似等价偏差**（长正文可挤占概念段，用户可用节点预算保底），预览面板的字符计数与警示（PT-D11）是对账手段。
- **PT-D6 `{{concepts}}` 全量概念**：注入全部已沉淀概念（含当前玩家实体的成员），不做玩家排除；同时使用 `{{player}}` 会重复注入玩家内容，由用户自行取舍。默认预设同时使用两者，接受玩家实体内容出现两次作为与现行装配的已知偏差（多约一份实体文本的上下文）。
- **PT-D7 预览与补全的世界上下文独立配置**：预览面板自带世界选择器（默认当前打开的世界，可切换到任意已有世界，不打开世界也可用提示词页）；未选世界时世界相关变量列为未解析。自动补全的世界树跟随预览面板的当前选择；引用的路径在该世界中解析失败时自然置灰并提示无效。
- **PT-D8 编辑器布局与交互（2026-11-11 按交付修订）**：左栏「提示词」导航项进入；页面主体是「系统提示」「数据注入」两棵 **react-arborist** 可折叠树，支持**拖拽同级重排、跨组重挂（re-parent）**与虚拟滚动，另有启用开关；点击节点打开**编辑弹窗**（名称、入口、预算、启用、文本编辑 + 变量校验 + 世界树浏览与点选插入引用；**不做输入中自动补全**，只做已有变量的校验与置灰），弹窗内可预览单个节点，页面预览区按世界/入口展示最终请求消息、系统消息与数据段的字符数、超阈值警示与未解析诊断。空分组合法：空 `children` 渲染为空，保存不因空分组失败；结构校验归后端（422 按字段提示），前端只校验总预算为合法数值。编辑器搜索推迟 M5（浏览器 Ctrl+F 兜底）。历史说明：2026-11-10 初稿曾采用同级上移/下移 + 移入/移出相邻分组按钮与右栏双页签；W5 按用户反馈改为拖拽（按钮太难用），交付为两棵可折叠树加编辑弹窗。
- **PT-D9 默认预设与损坏处理**：仅在预设文件缺失时种子默认预设（不覆盖已有文件）；**种子共用同一内置常量**——GET 缺失返回默认内容不落盘、PUT 首次保存落盘、生成路径首次读取时落盘，三处看到的默认内容一致。默认预设的节点化内容与现行 `advance-v3`/`chat-v3` 模板**近似等价**（已知偏差见 H 契约：玩家实体在 `{{concepts}}` 中重复、共享池→树序先到先得、chat 的 player 空态行统一、装填算法差异）。`schema_version != 1` 一律按损坏处理（不预留迁移通道）。文件损坏或非法时：`GET /api/prompts` 返回 `valid=false` + 诊断 + 内置默认草稿供设置页覆盖修复；生成路径与预览端点直接报错拒绝（`PresetInvalid` / 422），不再静默回退内置默认。
- **PT-D10 API 与记录**：`GET`/`PUT /api/prompts` + `POST /api/prompts/preview`（预览不产生节点、不触发请求、不写任何状态、不加世界锁，但**读世界工作区即时状态**做数据源展开）；保存即时生效、不设生成中门禁（进行中的交互持有启动时展开的消息，下一次交互用新预设）。`model_reply.prompt` 扩展记录 `{preset_id, preset_hash}`——`preset_id` 为预设顶层字段（首次保存生成 uuid4，PUT 保留已有值）；**`preset_hash` 对预设 JSON 规范化字节（排序键、无空白）计算**，是真正的预设指纹（与数据源无关，可跨交互比对检测漂移）；展开结果不再单独记哈希。
- **PT-D11 预览字符计数与警示**：预览面板显示各消息与各节点的实际字符数；system 消息超过阈值（如 32000）或 user 数据段超过 `total_budget`×1.5 时警示——防「大段内容挪进 system 槽无上限」「预算配置异常」直到模型报上下文溢出才暴露。阈值仅提示、不阻断。（2026-12-10 注记：实现里 system 侧仍是超过 32000 字符；user 侧的警示条件是「数据段被 `total_budget` 截断」，不设 ×1.5 阈值——总预算截断本身即预算配置异常的信号。为此而设的 `USER_WARN_FACTOR` 常量从未被引用，已随异常处理整理删除。）
- **PT-D12 resume 重展开**：续行（resume）沿用现行实现**重新调用装配**（当前预设 + 当前数据源），上下文可能与原交互启动时不同——这是现行行为的延续（日志只存哈希不存初始消息），不是 M4 回退；`model_reply.prompt` 记录**当前**预设的 `preset_id`/`preset_hash`（重展开用的就是它）。

# 数据模型

预设文件（`data/prompts/preset.json`）：

```json
{
  "schema_version": 1,
  "preset_id": "…uuid4…",
  "total_budget": 16000,
  "groups": {
    "system": [{"id": "…", "name": "导演人格", "enabled": true, "entries": "both", "text": "你是这个世界的叙事导演…"}],
    "user": [
      {"id": "…", "name": "数据注入", "enabled": true, "entries": "both", "text": null, "budget": 12000,
       "children": [{"id": "…", "name": "已沉淀概念", "enabled": true, "entries": "both", "text": "{{concepts}}"}]}
    ]
  }
}
```

- 顶层字段：`schema_version`（=1，≠1 按损坏）、`preset_id`（uuid4，首次保存生成、PUT 保留）、`total_budget`（正整数或 null=不限，缺省 16000；只约束 user 组可变部分）。
- `groups.system` / `groups.user`：两个固定槽位组的根节点列表（系统创建不可删；「组」本身不是节点、无 id）。
- 节点字段：`id`（uuid4，树内唯一）、`name`（非空）、`enabled`（缺省 true）、`entries`（advance|chat|both，缺省 both）、`text`（string = 叶；null = 分组，`children` 可为空列表）、`children?`（仅分组）、`budget?`（正整数，约束该节点子树产出；任意层级可设，**无 slot 字段**）。
- 保存校验：id 唯一、枚举合法、叶/分组互斥、budget 正整数；校验失败 422、磁盘字节不变。

展开结果：`[{"role": "system", "content": "…"}, {"role": "user", "content": "…"}]`；预览响应附带 `diagnostics: [{node_id, variable, reason}]` 与各消息/节点字符数。

API 载荷：`PromptPresetPayload`（PUT 主体，即文件结构的 Pydantic 模型）、`PromptPresetResponse {valid, error?, preset}`（GET 主体，损坏时 `valid=false` + 诊断）、`PromptPreviewRequest {world_id, entry}`、`PromptPreviewResponse {messages, diagnostics, char_counts, preset_id, preset_hash}`。

# API

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/prompts` | 始终 200；`{valid, error?, preset}`；缺失时返回默认预设内容（不落盘）；损坏时 `valid=false` + 诊断 |
| `PUT` | `/api/prompts` | 全量替换；校验 → 原子写；422 非法结构；`preset_id` 保留已有值 |
| `POST` | `/api/prompts/preview` | 选定世界/入口展开；返回消息、诊断、字符数与哈希；不写任何状态、不加世界锁、读世界工作区即时状态 |

三者都不进入世界锁、不写世界仓库、不产生叙事节点。`data/prompts/` 目录随保存/落盘时创建（不依赖启动补齐）。

# 模块要点

- `server/runtime/presets.py`（新）：预设文档模型（Pydantic）、默认预设定义（由现行模板文本转译）、`load_preset`（严格，损坏抛 `PresetInvalid`）/`inspect_preset`（宽松，`valid=false` 诊断）/`save_preset`（校验 → 原子写）、种子逻辑。
- `server/llm/prompt_tree.py`（新）：展开器——前序遍历、槽位/入口/启用过滤、变量解析器（`{{path:}}` + 内置变量 → 复用 `prompts.py` 的段渲染）、每出现点限额、静默删除与诊断收集、系统层保留内容追加（复用 `prompts.py` 的规则素材）、预设哈希。
- `server/llm/prompts.py`：保留 `ConceptEntry` 与段渲染函数、工具规则素材；`advance_messages`/`chat_messages` 与四个模板常量随引擎接入删除或降级为默认预设的转译来源（实现时以测试迁移为准）。
- `server/engine/generation.py`：`_assemble` 改调展开器（预设来自 `runtime/presets`，数据源不变）；`_prompt` 记录 `preset_id`/`preset_hash`；损坏预设直接报错拒绝。
- `server/api/prompts.py`（新）+ `schemas.py` + `app.py` 挂载；OpenAPI → `schema.d.ts` 再生成。
- 前端：`web/src/pages/PromptTreePage.tsx`（两棵可折叠树 + 页面内节点编辑弹窗与预览）、`web/src/lib/promptTree.ts` 等树操作辅助、`AppNav` 新项「提示词」、`/settings/prompts` 路由、客户端方法。

# 默认预设的节点化（转译基线）

| 节点 | 组 | 入口 | 内容来源（现行模板段落） |
|---|---|---|---|
| 导演人格 | system | both | 「你是这个世界的叙事导演…你可以分多轮完成一次工作…」（chat 的「正在创作模式下与作者对话」措辞统一为 both 版，已知偏差） |
| 写作要求 | system | advance | 正文语言与不解释、世界状态只沉淀重要事实、正文路径与 index.md/world.json 约束、写入策略（edit/write/delete/合并） |
| 对话规则 | system | chat | 讨论默认、确认写在文字里、明确要求才发起写调用、推进含正文 write、维护世界状态约束 |
| 概念规则 | system | both | `_CONCEPT_RULES` 全文 |
| 玩家角色 | user | both | `{{player}}`（未指定时的空态文案 =「当前未指定玩家角色：按世界设定自行叙述即可。」，两入口统一——独立字面节点会在有玩家时误渲染，故并入变量空态） |
| 最近正文 | user | both | `{{plot.recent}}`（现行「最近正文：」段） |
| 已沉淀概念 | user | both | `{{concepts}}` |
| 创作模式说明 | user | chat | 现行用户段开头「当前是创作模式…」「当前没有待审批变更集。作者明确要求推进时…」「作者要求维护世界状态时…」（实现排在「最近对话」之前：装填源看到的预算不被后续兄弟占用） |
| 最近对话 | user | chat | `{{chat.recent}}`（排在 user 组最后，装填按剩余预算 newest-first） |

系统层保留：工具规则段（五个工具的行为规则、终止契约，以及「需要行动时直接调用提供的工具，不要用文字模拟工具调用」的输出方式）、本次输入行（世界、轮号与触发/作者消息、创作模式说明行、终止指令行）。

# 工作包

不预设提交数量与边界（见 [Commit Hygiene](/conventions/commit-hygiene.md)）。

| 工作包 | 内容 | 依赖 |
|---|---|---|
| W0 | 本计划定稿 + 详细测试方案（规格驱动，独立文档）——已完成 | — |
| W1 | `runtime/presets.py`：模型、默认预设、读写与种子 + 单元测试 | W0 |
| W2 | `llm/prompt_tree.py`：展开器、变量解析、限额、静默删除、系统层追加 + 单元测试 | W1 |
| W3 | 引擎接入：`_assemble` 改造、`model_reply.prompt` 扩展、损坏回退；既有 `test_llm.py` 用例迁移 | W2 |
| W4 | API：`api/prompts.py`、schema、`schema.d.ts` 再生成 + 契约测试 | W1–W3 |
| W5 | 前端：提示词页（可折叠树 + 节点编辑弹窗 + 预览）、导航、预览接线 | W4 |
| W6 | 测试定义落地核对（[M4 详细测试方案](/plans/m4-test-definition.md) A–I 组）、OKF 回填 | W1–W5 |

# 测试契约（摘要，详见测试定义文档）

- **A 存取与校验**：缺失种子（三处共用内置常量）、损坏 `valid=false`、`schema_version != 1` 按损坏、PUT 原子性与回滚、id 唯一/枚举/叶与分组互斥/budget 正整数、`preset_id` PUT 保留、零世界改动。
- **B 展开**：前序与同级顺序、入口过滤、禁用递归、两组分流（system/user）、固定组不可删改、空展开仍注入系统层。
- **C 变量**：`{{path:}}` 全文引用与不二次展开、保留路径拒绝（`world.json`/`plot/`/越界，大小写不敏感）、路径规范化（反斜杠/`./`/空段/首尾空白）、内置变量各源与空态（**数据源缺失 = 空态文案，不删除**）、静默删除与空节点跳过、`{{summary.*}}` 按坏变量、注入文本不破坏 `<change_set>` 框架标签配对。
- **D 限额**：节点 `budget` 约束子树产出、分组聚合截断、嵌套预算（子先生效父管总和）、`total_budget` 只约束 user 组可变部分且允许 null=不限、system 组不受总预算、无预算不设上限、字面文本计入、`{{player}}` 超作用域请求失败、其余截断带标记、源内装填算法保留（chat.recent 最新优先整条取舍不被截断破坏）、默认预设仅总预算（树序先到先得）。
- **E 系统层**：工具规则段与本次输入行不可删改、规则段只含规则不含语法。
- **F 记录**：`model_reply.prompt` 的 `preset_id`/`preset_hash`；`preset_hash` 对预设 JSON 规范化字节计算（同预设跨交互哈希稳定）；resume 重展开记当前哈希。
- **G 预览**：世界/入口组合、未解析诊断含原因、无世界时的未解析清单、各消息/节点字符数与超阈值警示、不产生节点不写状态。
- **H 等价性**：默认预设展开与现行 `advance_messages`/`chat_messages` 逐段对照，已知偏差显式记录——玩家实体在 `{{concepts}}` 中重复注入、共享池比例分配 → 树序先到先得（概念段可被长正文挤占）、chat 的 player 空态行统一到两入口、`chat.recent` 装填算法差异；等价性测试写成「默认预设展开 vs 模板常量渲染」双向断言，新旧两轨在迁移期共享断言体。

# 执行结果（2026-11-11）

W1–W5 落地并经逐包子代理评审（W1 修 1 P0 2 P1；W2 修 3 P1 player 判定缺陷；W3 修 1 P1 测试隔离 + 补 F 组用例；W4 修 5 P1 预览等价面；W5 修 1 P0 空分组死锁 + 4 P1）。验证：后端 558 passed / 4 skipped、`ruff`、前端 `oxlint`、`vite build`、`node --test`（15）全绿；临时数据根 API 冒烟通过（默认视图不落盘、保存/回读、损坏→默认内容修复、世界创建、chat 预览含节点统计、坏引用静默删除带原因）。

- **W1 预设存储**：`llm/preset.py`（文档模型、内置默认预设、`preset_hash`）与 `runtime/presets.py`——宽松 inspect（5 类 reason，UTF-8 损坏归 unreadable）、严格 load（缺失落盘种子、损坏抛 `PresetInvalid`）、原子保存（保留盘上 preset_id；已移除保存后回读与旧字节回滚）。
- **W2 展开器**：`llm/prompt_tree.py`——前序展开、入口/启用过滤、变量解析（path 规范化与禁止前缀大小写不敏感、7 内置变量、空态不删除、summary/未知/无数据分类 reason）、挂树预算（叶/分组/嵌套、total 只作用 user 组可变部分且允许 null、玩家从不截断——「玩家段自身装不下才失败」统一三层判定、装填源按剩余预算 newest-first）、系统层两段（工具规则段、输入行含终止指令）、诊断与字符统计。
- **W3 引擎接入**：`_assemble` 改走展开器（`preset_loader` 可注入，app 显式绑定 layout）；`_LoopState` 携带 preset 标识；`model_reply.prompt` 记录 `{preset_id, preset_hash}`；固定模板常量与 `advance_messages`/`chat_messages`/双哈希/`_player_budget` 删除，`prompts.py` 收敛为素材库；15 个提示词用例迁移为默认预设等价断言。
- **W4 API**：GET/PUT `/api/prompts` + POST `/api/prompts/preview`——GET 缺失=默认视图（valid=true 不落盘）、损坏=诊断+默认内容（valid=false 供修复）；PUT 校验→原子写（preset_id 保留、省略可）；预览复用引擎数据源（`_player_entry`、`_latest_narrative`、`_conversation_rounds`）、装配走 worker 线程、玩家超预算映射 422、损坏预设直接返回 422（已移除 `preset_valid` 字段与默认回退）。
- **W5 前端**：`/settings/prompts` 提示词页——react-arborist 两棵可折叠树（拖拽同级重排/跨组重挂、虚拟滚动、启用、删除确认）、节点编辑弹窗（名称/入口/预算/启用/文本/变量校验/世界树点选插入引用〔跟随预览世界〕、可预览单个节点）、页面预览区（世界×入口、最终消息、系统消息与数据段字符数、超阈值警示、诊断中文映射、损坏提示）；空分组允许保存（空 `children` 渲染为空）；结构校验归后端（422 字段中文映射），前端只校验总预算为合法数值；树操作纯函数测试。
- **W6 收尾**：API 冒烟走查通过（见上）。

2026-12-21 验收回归修复：全新数据根的默认视图在 GET 与预览中统一为有效、不落种子且保持未选世界诊断；默认内容每次返回独立副本但进程内标识稳定，使 GET 的内置默认节点可直接单节点预览。后续收紧口径：损坏预设不再回退默认展开，预览直接返回 422、生成直接报错，GET 仍返回 `valid=false` + 默认草稿供设置页修复，原损坏字节不被改写；对应 API/存储回归见 [M4 详细测试方案](/plans/m4-test-definition.md)。

已知偏差（相对固定模板，均已在测试锁定或记录）：玩家实体在 `{{concepts}}` 重复（`== 2`）；共享池比例 → 树序先到先得；chat 空态行统一两入口；chat.recent 装填边界；chat 人格行 both 化；user 组段落顺序（创作模式说明前置）。

# 风险与开放问题

- **默认预设等价性为近似**：四处已知偏差（H 契约）会改变升级后的请求上下文（尤其概念段可被长正文挤占——用户裁定不预设份额、靠预览字符数对账）；真实模型冒烟（W6）关注生成质量无回退。
- **`prompts.py` 旧接口的删除范围**：`advance_messages`/`chat_messages` 被引擎弃用后，`test_llm.py` 约 54 个用例迁移是最大单项工作量；保留双轨（旧函数 + 展开器）会留下两套装配语义，倾向单轨删除；等价性断言共享使迁移只删旧函数不删测试逻辑。
- **预设与进行中交互**：保存即时生效但进行中交互不受影响（PT-D10）；resume 重展开见 PT-D12（上下文可能偏离原交互，现行行为延续）。
- **`{{concepts}}` 重复注入玩家**：用户裁定的简单语义；若真实模型走查发现玩家内容重复导致行为异常，再评估在概念渲染中标记玩家（不改排除语义）。
- **并发保存**：两个标签页 PUT 后写赢、无版本检测，本地单用户可接受；前端用 TanStack Query invalidation 保证保存后预览刷新。

# 验收

1. 编辑预设节点后，下一次生成的请求上下文随之改变（预览与日志可证）。
2. 坏引用静默删除、请求不失败；预览面板列出全部未解析引用与原因。
3. 展开预览可选世界 × 入口，结果与实际请求消息一致。
4. 任何预设编辑都无法删除或改写工具规则段与本次输入行。
5. 预设损坏时设置页（`GET /api/prompts`）可诊断并提供默认草稿修复；生成与预览直接报错拒绝，不再静默回退默认预设。
6. 保存预设零世界改动、零叙事节点；`model_reply` 记录预设标识与预设哈希（JSON 规范化字节，跨交互稳定）。
7. 后端 `pytest`、`ruff`、前端 `oxlint` 与 `vite build` 全绿。

关联：[MVP Stages](/plans/mvp-stages.md)、[生成层重做](/plans/generation-agent-loop.md)、[Key Decisions](/decisions/key-decisions.md)、[Open Questions](/open-questions.md)。
