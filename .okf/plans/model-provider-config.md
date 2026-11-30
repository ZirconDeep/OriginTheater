---
type: Plan
title: M3.5 模型提供商配置
description: 在应用内完成模型提供商（profile）的增删改、active 切换、保存校验与连通性测试；决策 MC-D1–MC-D10、API 契约、界面布局、工作包与测试矩阵（MC-D1–MC-D9 2026-10-21 确认，MC-D10 2026-11-06 确认）。
status: stable
stale_after: "2027-05-31T00:00:00Z"
---

# 术语与目标

- **提供商配置（model profile）**：`data/credentials.json` 中的一个 `profiles` 条目——`base_url`、`api_key`、`model`、`timeout_seconds`、`max_retries`；文件顶层的 `active` 指定当前使用哪个 profile。
- **模型设置页**：应用内完成 profile 增删改、`active` 切换、保存校验与连通性测试的界面。

现状（2026-10-21）：凭据只有手改 `data/credentials.json` 一条路径；前端没有相关界面，`web/src` 内无任何凭据字段；用户唯一的反馈是生成时 `503 credentials_missing`。M1 计划已把「凭据管理界面」明确列入「不做」（见 [M1 核心叙事闭环](/plans/m1-core-loop.md)），M4/M5 与 Post-MVP 也未排入。

目标：让用户不手改 JSON 即可完成模型接入与排障，把「凭据缺失」从生成时的死胡同变成可自助修复的状态。这也是 [M5 分发与打磨](/plans/mvp-stages.md) 验收「未安装 Python 的机器按文档可启动」的前置——非开发者不可能靠手写 `credentials.json` 配模型。因此把该能力作为独立小阶段 **M3.5**，插入在 M4 之前；MVP 完成定义仍以 M0–M4 为准，M3.5 不改变阶段范围，只补齐交付前提。

做：

- profile 的增、删、改（含 `timeout_seconds`、`max_retries`）；
- `active` 切换；
- 保存前校验与原子写；
- 连通性测试（草稿可直接测，不必先保存）；
- 凭据文件缺失/损坏时的页面内诊断与重建；
- 左侧导航项「模型设置」与对应页面；启动时把缺失的默认提供商配置直接新增进凭据文件。

不做：

- Anthropic 协议与多协议适配（客户端仍只讲 OpenAI 兼容 `/chat/completions`，本阶段不接入）；
- 每世界、每模式或每提示词不同的模型；
- 密钥加密存储、系统密钥环、凭据导出/导入/分享；
- 自定义请求参数（如 `reasoning_effort`、温度、并行度），需要时按 schema v2 单独设计；
- 认证与多用户（沿用「仅绑 `127.0.0.1`」的现状）；
- 流式、请求取消、用量统计与计费。

# 复用边界

已有（2026-10-21 对照代码复核）：

- `server/runtime/credentials.py`：`ModelProfile`/`CredentialsFile`/`load_credentials`/`active_profile`；校验覆盖 `base_url`（必须 http/https、必须有主机、禁止内嵌凭据/query/fragment、端口合法、去尾斜杠）、`model` 非空、`extra="forbid"`、`schema_version` 一致性；密钥用 `SecretStr` 包裹，错误信息只报字段名。
- `server/runtime/fs.py` 的 `write_text_atomic`（UTF-8 + fsync + `os.replace`）。
- `server/errors.py` 的 `AppError`/`InvalidRequest`/`CredentialsUnavailable` 与统一 `{code, message, details}`。
- `server/llm/client.py` 的 `ModelError.cause` 分类（auth/rate_limit/timeout/connection/server/protocol/response）与 `_http_error` 状态码映射。
- `server/app.py` 的 `APIRouter` 挂载、静态托管与 OpenAPI→TypeScript 类型管线；前端 `AppNav` 导航、React Query 客户端与 `StoryPage` 的世界页外壳。

缺失：凭据写入与序列化（目前只读）、`api_key` 保留/清除语义、连通性探测、settings 路由与 schema、前端页面与导航项、契约测试。

# 决策（MC-D1 – MC-D10，MC-D1–MC-D9 2026-10-21 用户确认，MC-D10 2026-11-06 用户确认）

- **MC-D1 配置作用域与入口**：凭据是全局配置（不属于任何世界），左栏在「世界列表」之下新增「模型设置」项，路由 `/settings/models`，未打开世界时也可进入；不进入某个世界的中间栏视图（与世界状态/历史不同，那两者按世界）。理由：`data/credentials.json` 本身就是全局文件，放进世界页会误导为按世界保存。
- **MC-D2 文件与 schema**：仍使用 `data/credentials.json`，`schema_version` 保持 `1`（不新增字段 → 无迁移）；保存为**全量替换** + `write_text_atomic`，仅在写入前校验（已移除保存后回读校验与旧字节回滚）；不做文件加密或系统密钥环；日志只沿用「profile 数量 + active 名」，不记 `api_key`（现有约定见 [Key Decisions](/decisions/key-decisions.md) D16）。
- **MC-D3 读契约（损坏文件是修复路径，不是错误）**：`GET /api/credentials` **始终 200**，载荷 `{valid, error?, active, profiles}`；文件缺失、非法 JSON、`schema_version` 不支持或字段校验失败时返回 `valid=false` + 面向用户的中文 `error`，`profiles` 尽量为空，页面提供「重新开始」。**不用 503**——否则页面无法修复导致 503 的那个文件。生成路径仍用严格读取与 `credentials_missing`，两者不共用宽松语义。
- **MC-D4 写契约与密钥保留语义**：`PUT /api/credentials` body `{active, profiles: {name: {...}}}`，`api_key` 为可选字段——**缺省 = 仅在归一化 `base_url` 与已存同名配置一致时保留已存密钥**（变更 `base_url` 时缺省返回 `422 invalid_request`，须重填新密钥或显式传 `""`），`""` = 清除，非空 = 替换（前端「清除密钥」按钮显式传空串）。响应同 GET，不含密钥。`active` 可为空表示「未配置」；非空时必须存在于 `profiles`。profile 名非空、去首尾空白后 ≤ 64 字符、不含控制字符、集合内唯一；其余字段复用 `ModelProfile` 校验；失败 `422 invalid_request`，`details` 只含字段名与原因（不含提交值）。
- **MC-D5 密钥最小暴露**：任何响应、错误详情与日志都不含密钥原文；`api_key_hint` 为末 4 位（密钥长度 ≥ 8 时），否则 `****`；`api_key_set` 为布尔。前端只在受控输入框里持有明文草稿，**不写 `localStorage`**；保存成功后清空输入框，只回显提示。
- **MC-D6 连通性测试**：`POST /api/credentials/test`，body `{name?, profile: {base_url, model, api_key?, timeout_seconds?}}`——可测未保存草稿；`name` 给出且 `api_key` 缺省时仅在归一化 `base_url` 一致时用该 profile 已存密钥（变更 `base_url` 返回 422）。探测方式为 `GET {base_url}/models`（带 `Authorization: Bearer`），超时取 profile 值、上限 10 s；返回 `{ok, latency_ms, status?, cause?, message?}`，`cause` 复用 `ModelError` 分类。测试不写文件、不改变任何状态、失败不阻断保存；端点不支持 `/models` 时归为 `response` 并在文案中说明「该端点可能不提供模型列表，生成仍可能可用」。
- **MC-D7 生效时机与门禁**：保存即时生效（每次生成仍按 `active` 现读，M1-D9 不变）；**不设生成中/待审批门禁**——已启动的生成持有启动时读到的 profile，保存不影响它，下一次生成使用新配置；保存不触碰世界、不产生叙事节点、不写 `director.jsonl`。
- **MC-D8 profile 集合规则与删除语义**：允许空 `profiles` 与 `active=""` 表示「尚未配置」；**删除当前使用的 profile 时 `active` 置空、不自动切换到其它 profile**，生成随即返回 `credentials_missing`，页面显示「尚未配置」；删除非 active 的 profile 不改变 `active`（只要求一次界面确认）；改名视为「新建 + 删除」，「另存为新配置」可选、不做原地改名。
- **MC-D9 失败与文案**：错误一律走统一 `{code, message, details}`；页面把已知 `cause` 映射为中文可操作提示（认证失败 → 检查密钥；连接失败 → 检查端点地址与服务是否运行；超时 → 提高超时或确认服务负载），并保留原始分类词供排障（小字或 `title`）。界面文案全中文、无英文缩写，字段名以中文标签 + 小字技术名呈现。
- **MC-D10 默认提供商配置**：每次启动把 `DEFAULT_PROFILES`（ollama、lm-studio、openai）中缺失的 profile 直接新增进凭据文件；已有同名 profile 与 `active` 绝不改动；文件不存在时整组写入并设 `active="ollama"`；损坏文件跳过（留给设置页修复），失败只记日志不阻断启动。理由：直接补齐常见本地与托管端点，让任何数据根（新建或既有）都无需手填即可切换；同名不覆盖保证用户自定义（密钥、模型名）永远保留。

# 数据模型（API 载荷）

- `ProfilePayload`：`base_url`、`model`、`timeout_seconds`、`max_retries`、`api_key_set`、`api_key_hint`。
- `CredentialsPayload`：`valid`、`error?`、`active`、`profiles: {name: ProfilePayload}`。
- `TestRequest`：`name?`、`profile {base_url, model, api_key?, timeout_seconds?}`。
- `TestResponse`：`ok`、`latency_ms`、`status?`、`cause?`、`message?`。

请求载荷（`PUT`）不含 `api_key_set`/`api_key_hint`；`profiles` 的条目允许省略 `timeout_seconds`/`max_retries`（用 `ModelProfile` 默认值 300 / 2）。

# API

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/credentials` | 只读视图；始终 200；不含密钥；损坏时 `valid=false` |
| `PUT` | `/api/credentials` | 全量保存；校验 → 原子写；`422` 非法结构、`409` 保留（当前无冲突场景，如将来并发保存再加） |
| `POST` | `/api/credentials/test` | 探测 `GET {base_url}/models`；返回分类与耗时；不写文件 |

三者都不进入世界锁、不读写世界仓库。

# 模块要点

- `server/runtime/credentials.py`：新增 `save_credentials(layout, state)`（校验 → `write_text_atomic`）、`inspect_credentials(layout)`（宽松读取，产出 `valid`/`error`）、`api_key_hint()`、`profile_name_error()` 与 `CredentialsInvalid`；`load_credentials` 保持严格语义，供生成路径使用。
- `server/api/settings.py`：三个端点；`server/api/schemas.py` 增加上述载荷；`server/app.py` 挂载。
- `server/llm/client.py`：把 `_http_error` 的状态码映射提为可复用的模块级函数（探测与生成共用同一分类，避免复制映射）。
- 前端：`web/src/pages/ModelSettingsPage.tsx`（列表 + 表单 + 测试结果）、`components/AppNav.tsx` 新项、`App.tsx` 路由、`api/client.ts` 方法与 query keys、`schema.d.ts` 重新生成。

# 界面布局（草案）

- 内容区两栏：左侧 profile 列表（当前项标「使用中」，每项带「使用」「删除」），右侧表单与操作区；顶部标题「模型设置」，右侧小字显示当前状态（`正在使用：ollama · qwen3:14b` 或「尚未配置」）。
- 表单字段：端点地址、模型名、密钥（密码框，占位符显示「已设置（末四位 xxxx）」）、超时（秒）、重试次数；底部「测试连接」「保存」。
- 默认提供商配置（启动时直接新增，不在前端放按钮）：每次启动把缺失的默认 profile 直接加进凭据文件——ollama（`http://127.0.0.1:11434/v1`）、lm-studio、openai；已有同名 profile（含密钥与模型名）与 `active` 绝不改动，文件缺失时整组写入并设 `active="ollama"`；损坏文件留给设置页修复，写入失败只记日志不阻断启动。
- 凭据文件无效时：顶部横幅显示 `error` 与「重新开始」，表单初始为空并允许直接保存覆盖。
- 布局细则（窄屏单列、键盘可达、按钮同高）在实现时按 M1 界面规则对齐（见 [M1 核心叙事闭环](/plans/m1-core-loop.md) 的「界面布局（M1）」）。

# 工作包

不预设提交数量与边界（见 [Commit Hygiene](/conventions/commit-hygiene.md)）。

| 工作包 | 内容 | 依赖 |
|---|---|---|
| W1 运行时凭据读写 | `save_credentials`/`describe_credentials`/`api_key_hint` + 单元测试 | — |
| W2 API 与类型生成 | `api/settings.py`、schema、OpenAPI → `schema.d.ts` | W1 |
| W3 前端页面与导航 | 模型设置页、导航项、路由、客户端方法 | W2 |
| W4 契约测试与文档 | `server/tests/test_settings_api.py`、README 的凭据说明改为「可在界面配置，也可手改文件」、OKF 回填 | W1–W3 |

# 测试契约（K 组，落地为 `server/tests/test_settings_api.py`）

| 编号 | 风险 | 场景 | 断言 |
|---|---|---|---|
| K01 | 高 | 全新数据根，无凭据文件 | `GET` 200、`valid=true`、已补齐默认 profile（`active=ollama`）、无 503 |
| K02 | 高 | 保存一个 profile | `GET` `valid=true`、`active` 正确、`api_key_set=true`、响应无密钥原文 |
| K03 | 高 | `PUT` 省略 `api_key` | 磁盘密钥不变；`load_credentials` 仍读到旧密钥 |
| K04 | 高 | `PUT` 传 `api_key=""` | 密钥清空、`api_key_set=false` |
| K05 | 高 | 非法 `base_url`（内嵌凭据 / query / fragment / `ftp://`） | 422，磁盘字节不变 |
| K06 | 高 | `active` 不在 `profiles` | 422 |
| K07 | 中 | 删除当前使用的 profile；删除非 active 的 profile；清空全部 profile | 删除 active 后 `active=""`、文件仍合法、生成 `credentials_missing`；删除非 active 后 `active` 不变；空集合保存成功 |
| K08 | 高 | 凭据文件为非法 JSON | `GET` 200 `valid=false`；`PUT` 覆盖后生成恢复正常 |
| K09 | 高 | 扫描响应、错误详情与 `caplog` | 任何位置都不出现完整密钥 |
| K10 | 中 | 保存前后对比数据根 | 仅 `credentials.json` 变化；世界仓库与 `director.jsonl` 零改动、零节点 |
| K11 | 中 | 测试端点（`httpx.MockTransport`） | 成功返回 `ok=true` 与耗时；认证/连接/超时分别映射 `cause` |
| K12 | 高 | 凭据损坏时应用启动与生成 | 应用照常启动；生成仍 `503 credentials_missing`（沿用 I03） |

# 执行结果（2026-10-21）

四个工作包全部落地，无范围外改动。

- **W1 运行时**：`CredentialsInvalid`、`profile_name_error`、`CredentialsInspection`、`inspect_credentials`、`save_credentials`、`api_key_hint`；`CredentialsFile` 允许空 `profiles` 与 `active=""`，非空 `active` 必须存在；`load_credentials` 对空集合仍抛 `CredentialsMissing`。保存仅做写入前 Pydantic 校验与 `write_text_atomic`（已移除回读校验与旧字节回滚），错误信息只含字段名。
- **W2 API**：`server/api/settings.py` 的 `GET`/`PUT /api/credentials` 与 `POST /api/credentials/test`；`SettingsRoute` 把框架校验错误清洗为 `{code, message, details: {fields: [{field, message}]}}`，去掉 `input` 等提交值；`server/llm/client.py` 提出模块级 `error_for_status`、`probe_models` 与 `ProbeResult`（探测不抛异常）；`schema.d.ts` 与 `openapi.json` 已重新生成。计划表格中的 `409` 未实现——当前没有并发保存冲突场景（与表格注记一致）。
- **W3 前端**：`ModelSettingsPage`（列表 + 表单 + 测试结果 + 损坏横幅）、左栏「模型设置」、`/settings/models` 路由、客户端类型与三个方法、`.settings-*` 样式；selection 从数据派生（`undefined` = 首次自动选 active，`null` = 新建），避免在 effect 内 setState；新建的第一个 profile 自动成为 active，之后保存不改 `active`；删除 active 后 `active=""` 并在确认文案里说明不会自动切换；密钥框只持有明文草稿，保存成功即清空。
- **W4 测试与文档**：`server/tests/test_settings_api.py` 27 个用例覆盖 K01–K12 与 W1 的回滚、末四位；README「模型凭据」改为界面优先、手改文件仍可用。

验证：

- `uv run pytest -q` → 475 passed, 3 skipped；`uv run ruff check server` → 全绿。
- `npm --prefix web run lint` 与 `npm --prefix web run build` 全绿。
- 浏览器冒烟（临时数据根 + 端口 8799，未触碰真实 `data/`）：空白数据根显示「尚未配置」横幅；新建并保存后顶部显示「正在使用：…」、列表标「使用中」、密钥占位符显示末四位；对不可达端点的「测试连接」给出「无法连接」与 `connection` 分类；再保存第二个配置时 `active` 不变；删除非 active 只减列表；删除 active 后 `active=""`、页面回到「尚未配置」；响应与服务日志均无密钥原文。

未覆盖：验收第 1 条的「保存后直接生成」只验证到凭据可被严格读取（K02/K03），未用真实模型跑一次生成；验收第 3 条的非法 JSON 修复由 K08 覆盖，未在浏览器里单独造损坏文件。

# 风险与开放问题

- **无认证的边界**：`LocalGuardMiddleware` 已提供 Host/Origin 防护——所有 API 请求要求回环 `Host`，非安全方法要求同源 `Origin`，无 `Origin` 的非浏览器客户端放行，`/api/health` 豁免。启动随机 token 未做（同源校验已拦浏览器向量，非浏览器本地客户端无需 token）。该中间件不是用户认证，本机任意进程仍可调用 API；见 [Open Questions](/open-questions.md) 的已定稿项。
- **明文落盘**：保持现有 `data/credentials.json` 形态；系统密钥环与加密留 Post-MVP。
- **`/models` 探测不是所有兼容端点都实现**（例如部分自建网关），结果只作提示，不作为保存门槛。
- **启动补齐无跨进程锁**：`ensure_default_credentials` 的读-改-写在单进程（服务只绑 `127.0.0.1`、`create_app` 先于任何请求）下安全；不支持多进程共享同一数据根，两个进程同时启动可能互相覆盖对方的补齐写入。
- **自定义请求参数**（如 `reasoning_effort`、温度、上下文长度）不在本阶段；需要时应按 `schema_version: 2` 设计并写明迁移。

# 验收

1. 全新数据根进入「模型设置」，新建 profile 并保存 → 直接可生成，全程未手改文件。
2. 密钥在任何界面、响应与日志中都不可回显（只有末四位提示）。
3. 把 `credentials.json` 写成非法 JSON 后，页面能显示诊断并覆盖修复。
4. 测试连接对正常端点返回成功与耗时，对错误密钥/错误地址返回对应分类与中文提示。
5. 不改密钥保存后仍能生成；删除当前使用的 profile（或清空全部配置）后生成返回 `credentials_missing`，页面显示「尚未配置」。
6. 后端 `pytest`、`ruff`、前端 `oxlint` 与 `vite build` 全绿。

关联：[MVP Stages](/plans/mvp-stages.md)、[M1 核心叙事闭环](/plans/m1-core-loop.md)、[M5 分发与打磨](/plans/mvp-stages.md)、[Key Decisions](/decisions/key-decisions.md)。
