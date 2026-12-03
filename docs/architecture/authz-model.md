# Recteon 统一认证与授权架构模型

本文档是 Recteon 统一身份认证、凭证限权与资源访问控制的唯一架构模型说明，涵盖 L1–L4 四层授权模型、六元实体生命周期、凭证分类单源表、58 个业务 API 与 6 个 MCP 工具的 Scope 推导全表，以及 API Key 兼容边界与无状态 JWT 失效语义缺口。

## 1. 四层授权模型（L1–L4）与验证位置

Recteon 将访问控制严格拆分为四个正交层级，每层在代码库中有且仅有一个权威验证入口，杜绝散落判断与层级混用：

| 层级 | 核心问题 | 唯一验证入口 | 职责与边界 |
|---|---|---|---|
| **L1 身份认证** | 这个请求是谁 | `backend/recteon/security/credential.py::classify` 与 `auth.py::resolve_principal` | 按优先级识别凭证类型（`CredentialKind`），解析主体与凭证作用域；判别失败不静默降级 |
| **L2 凭证与授权关系** | 这个凭证被授予了什么 | `backend/recteon/security/credential_limit.py::credential_limit` | 归一化凭证 `scopes`（`normalize_scopes`），判定是否满足动作所需粗粒度 scope，并阻断 OAuth Token 访问禁授端点 |
| **L3 用户资源权限** | 这个用户账户级能做什么 | `backend/recteon/security/user_permission.py::user_permission` | 唯一读取 `User.is_admin` 的位置；校验账户激活状态与动作集，输出授权域（`ALL` / `SELF` / `NONE`） |
| **L4 资源访问决策** | 能否以这个身份访问这个资源 | `backend/recteon/security/access_decision.py::decide` | 唯一资源访问出口；联合 L3 ∧ L2 ∧ L4（`resource_policy`）求值，按失败层映射 HTTP 状态码 |

### 1.1 三大不变量（I1–I3）与 L2 / L3 分离约束

1. **I1（交集非并集，Scope 不能提权）**：`decide()` 固定按 `Authority.ok ∧ credential_limit ∧ resource_policy` 合取求值。`credential_limit` 只收 `(credential, scope_action)`，`user_permission` 只收 `(credential, scope_action)` 且仅依据 `User.is_active` 与 `User.is_admin` 产出授权域；L2 与 L3 的判断维度完全独立、永不合并，Scope 永远只能收敛凭证能力，不能越过用户或资源边界提权。
1. **I2（缺省拒绝，无 Scope 不等于无限 Scope）**：当 `normalize_scopes(credential)` 返回 `None`（例如缺少 scope 的 `OAUTH_ACCESS_TOKEN`）或显式空集 `frozenset()` 时，`credential_limit()` 除 `account` 类自管操作外一律拒绝。`EntryShare` 通过 `EntryShareAdapter` 显式声明 `frozenset({"read"})`，属窄而完整的作用域，不触发缺省拒绝。
1. **I3（L4 不被 L2 短路，Admin 不绕过资源规则）**：`resource_policy` 内部不读取 `is_admin`，仅消费 L3 输出的 `authority.scope`。对于团队资源（`team_id IS NOT NULL`）或容器创建，`admin_domain`（`authority.scope == "ALL" and resource.team_id is None`）不成立，因此管理员身份加上 `read` scope 仍无法绕过团队成员隔离。

```text
HTTP Request
  │
  ▼
[L1] classify(request) -> resolve_principal(request)
  │
  ▼
[L4 Gateway] decide(credential, endpoint, resource)
  ├──► [L3] user_permission(credential, scope_action) -> Authority(ok, scope, user_id)  [fail => 401]
  ├──► [L2] credential_limit(credential, scope_action) -> bool                          [fail => 403]
  └──► [L4] resource_policy(credential, authority, endpoint, resource) -> bool          [fail => deny_status]
```

## 2. 六元实体关系与生命周期四问（BDD-4）

系统由 **User**、**Credential**、**Client**、**Grant**、**Scope**、**Resource** 六类实体构成。下表给出每类实体在四个生命周期问题上的唯一答案：

| 实体 | 由谁创建 | 归属谁 | 生命周期由谁终止 | 权限边界是什么 |
|---|---|---|---|---|
| **User** | 自助注册（`POST /api/v1/auth/register`，首个用户自动为管理员）或管理员创建 | 自身（`users.id` 为主键，不归属任何其它实体） | 管理员禁用（`is_active=False`）或删除用户行 | 全部账户级能力由 L3（`is_active` + 授权域）表达；用户自身不携带资源 scope |
| **Credential** | 各自签发者：`SESSION_JWT` 由登录端点签发；`API_KEY` 由 `POST /api/v1/apikeys` 创建；`OAUTH_ACCESS_TOKEN` 由 AS 令牌端点签发；`MASTER_KEY` 来自部署配置；`SHARE_TOKEN` / `SHARE_COOKIE` 由分享端点生成 | 必属于一个 `User`（`MASTER_KEY` 例外：为实例级旁路凭证，无 `User` 绑定） | 各自撤销链路：`SESSION_JWT` 依赖过期或用户禁用；`API_KEY` 依赖显式撤销或过期；`OAUTH_ACCESS_TOKEN` 依赖 `revoked_at` 即时撤销；`MASTER_KEY` 依赖变更部署配置；`SHARE_TOKEN` / `SHARE_COOKIE` 依赖撤销、过期或次数耗尽 | 由 `normalize_scopes(credential)` 归一后的 scope 集合决定；`MASTER_KEY` 为实例级旁路，不受用户体系约束 |
| **Client** | 管理员（`POST /api/v1/admin/oauth/clients`）或动态客户端注册（仅当配置 `client_registration=dynamic` 时） | 不归属任何 `User`（Client 是第三方应用，而非用户个人资源） | 管理员删除（无自动过期概念） | 可请求的 scope 必须在 `RecteonOAuth.allowed_scopes` 范围内；`redirect_uris` 白名单构成硬边界 |
| **Grant** | 授权服务器 AS（仅当用户在授权确认页同意时创建；`EntryShare` 是针对单条 Entry 的既有 Grant 实现，经 `EntryShareAdapter` 与 `GrantLifecycle` 对齐） | 属于 `User`（`user_id`）且指向一个 `Client`（`client_id`）；`EntryShare` 由创建者（`created_by`）授予并绑定单个 `entry_id` | 用户撤销（`DELETE /api/v1/auth/oauth/grants/{id}`）、管理员实例级撤销、过期或 Refresh Token 重放触发整链撤销；`EntryShare` 由撤销、过期或 `max_views` 耗尽终止 | Grant 的 scope 集合受限于 Client 允许范围与用户在 L3 / L4 下实际能力的交集（I1）；Grant 绝不覆盖「不可授予」组端点 |
| **Scope** | 非持久实体（无独立数据库表与 CRUD），由 AS 或 Key 配置在签发时写入 Grant / Credential 的字符串标签 | 无归属（仅作为权限标签存在） | 随承载它的 Grant 或 Credential 生命周期一并终止 | 取值域严格限定为 `{read, write, share, delete}` 四类粗粒度标签；`forbidden` 仅作为禁授端点哨兵，不进入 scope 值域 |
| **Resource** | 用户通过业务端点创建（`POST /api/v1/entries`、`POST /api/v1/teams` 等） | 属于 `owner_id`；团队资源额外归属 `team_id` | 拥有者删除、管理员删除、TTL 过期（`expires_at`）或状态归档（`archived`） | 由 L4 `resource_policy` 表达（`is_public` / `owner` / `team_member` / `team_owner` / `admin_domain` / `grant`）；资源模型本身不含凭证信息 |

### 2.1 六元归属无冲突检验

1. **唯一双归属者**：`Grant` 是唯一同时关联 `User` 与 `Client` 的实体，但其创建权唯一属于 `User`（确认页同意动作）、指向唯一确定（`client_id`），终止权归属授权主体 `User` 与实例管理员，不存在第二套冲突规则。
1. **凭证与客户端分离**：`Credential` 归属 `User`，而 `Client` 不归属任何 `User`，两者在模型上严格区分，避免将应用身份与用户凭据混为一谈。
1. **标签无归属**：`Scope` 无独立归属关系，不会被误当作可访问资源。

## 3. 凭证分类单源表与 L2 Scope 归一规则

### 3.1 凭证分类单源表（Python / Node 同源）

后端 `backend/recteon/security/credential.py` 与 MCP Server `packages/mcp-server/src/credential.ts` 严格依据下表执行凭证判别（按优先级从高到低匹配，判别失败统一返回 `None`，不将非法输入降级当作合法凭证）：

| 优先级 | 载体位置 | 判定条件 | 凭证类型（`CredentialKind`） |
|---|---|---|---|
| 1 | `X-API-Key` 或 `Authorization: Bearer` | `startswith("rc_live_")` | `API_KEY` |
| 2 | `Authorization: Bearer` | `startswith("at_")` | `OAUTH_ACCESS_TOKEN` |
| 3 | `Authorization: Bearer` | 三段式 base64url JWT 结构 | `SESSION_JWT`（解码时校验 `typ` 与 `aud`） |
| 4 | `X-API-Key` 或裸 `Authorization` | 与 `config.server.api_key` 常量时间精确匹配 | `MASTER_KEY` |
| 5 | `?share=` 查询参数 | 非空且长度不超过 64 字符 | `SHARE_TOKEN` |
| 6 | `Cookie: recteon_share_<slug>` | 值为 8 字符有效前缀 | `SHARE_COOKIE` |
| 7 | `Cookie: recteon_token` | 必须通过第 3 档 JWT 结构判别，否则忽略 | `SESSION_JWT` / `None` |
| — | 其余一切输入 | — | `None` |

### 3.2 L2 `normalize_scopes` 归一表与 Grant 生命周期

`credential_limit.py` 导出 `ALL_SCOPES = frozenset({"read", "write", "share", "delete"})` 与 `ACTION_TO_SCOPE`（`read -> read`、`download -> read`、`write -> write`、`share -> share`、`delete -> delete`、`account -> None`），并按凭证类型严格区分 `None` 与空集 `frozenset()`：

| 凭证 `kind` | 原始 `scopes` 来源 | `None` / 空值语义 | `normalize_scopes` 归一结果 |
|---|---|---|---|
| `SESSION_JWT` | 第一方登录会话 | 恒视为全权 | `ALL_SCOPES` |
| `MASTER_KEY` | 实例级部署密钥 | 恒视为全权 | `ALL_SCOPES` |
| `API_KEY` | `api_keys.scopes`（逗号分隔） | `NULL`（`None`）= 全权（兼容存量 `rc_live_`）；`""` = 显式空集（全拒） | `ALL_SCOPES` / 解析后 `frozenset` |
| `OAUTH_ACCESS_TOKEN` | `oauth_grants.scopes` | `None` = 缺省拒绝（I2）；`""` / `frozenset()` = 显式空集（全拒） | `None` / 解析后 `frozenset` |
| `SHARE_TOKEN` / `SHARE_COOKIE` | `EntryShareAdapter` 固定声明 | 固定只读 | `frozenset({"read"})` |

`EntryShare` 通过 `EntryShareAdapter` 实现 `GrantProtocol`（`scopes = frozenset({"read"})`、`granter_id = created_by`、`resource_key = entry_id`），并由 `GrantLifecycle.check()` 统一按 `REVOKED` → `EXPIRED` → `EXHAUSTED` → `ACTIVE` 顺序判定状态，不修改既有 `entry_shares` 数据库表结构。

## 4. 58 个业务 API 与 6 个 MCP 工具的 Scope 推导全表（BDD-29）

### 4.1 推导方法与风险分组汇总

Recteon 不预设细粒度权限，而是从全部 58 个既有 HTTP API 操作的实际副作用与安全风险出发，划分为 4 个可授予的同质风险组，以及 3 个不可授予/匿名控制组（共 58 项）：

| 分组 / Scope | 端点数 | 同质风险依据 |
|---|---|---|
| `read` | 11 | 只读查询与内容读取（含下载、raw、读统计读取），无状态修改副作用，不扩大访问面 |
| `write` | 10 | 修改用户可见范围内的资源状态（创建/更新条目、星标、团队成员与名称维护），可回滚或可逆 |
| `share` | 3 | 生成或撤销可交给匿名访问者的外部分享凭据，会对外放大私有资源访问面，风险高于普通 `write`，必须单列 |
| `delete` | 2 | 不可回滚的破坏性资源删除操作（删除 Entry、删除 Team），必须单列 |
| **不可授予·账户** | 2 | 账户自管操作（`GET /api/v1/auth/me`、`POST /api/v1/auth/logout`），任何已认证凭证天然可用，无需额外 scope |
| **不可授予·禁止** | 16 | 提权与敏感控制面（`apikeys/*` 4 项、账户敏感操作 3 项、`admin/*` 9 项）；对 `OAUTH_ACCESS_TOKEN` 一律返 `403` |
| **匿名** | 14 | 无需认证的公开入口、登录注册、验证码、配置与静态短链重定向，与 Grant 无关 |
| **合计** | **58** | 100% 覆盖全部既有 OpenAPI 操作 |

> **OAuth 新增管理端点说明**：启用 OAuth 后新增的 3 个管理员端点（`POST /api/v1/admin/oauth/clients`、`GET /api/v1/admin/oauth/clients`、`DELETE /api/v1/admin/oauth/clients/{client_id}`）属于运维管理面，受 `require_admin`（内置 `ensure_first_party_credential`）保护，同样对 `OAUTH_ACCESS_TOKEN` 返回 `403`，不计入上述 58 个业务 API 基线，也不被任何 scope 授予。

### 4.2 58 个 API 操作完整对照表

| # | Method | Path | Scope / 归组 | L4 Tier | Resource | 归组说明 |
|---|---|---|---|---|---|---|
| 1 | `GET` | `/api/v1/entries` | `read` | — | `None` | 条目列表读取（逐行过滤可见性） |
| 2 | `GET` | `/api/v1/entries/{slug}` | `read` | `read` | `Entry` | 条目详情读取 |
| 3 | `GET` | `/api/v1/entries/{slug}/download` | `read` | `read` | `Entry` | 条目归档下载（与 `read` 同等访问面） |
| 4 | `GET` | `/api/v1/entries/{slug}/raw` | `read` | `read` | `Entry` | 条目原始结构化内容读取 |
| 5 | `GET` | `/api/v1/entries/{slug}/files/{file_id}` | `read` | `read` | `Entry` | 单文件元数据读取 |
| 6 | `GET` | `/api/v1/entries/{slug}/files/{file_id}/content` | `read` | `read` | `Entry` | 单文件内容读取 |
| 7 | `GET` | `/api/v1/entries/{slug}/files/{file_id}/render` | `read` | `read` | `Entry` | 单文件 HTML 安全渲染读取 |
| 8 | `GET` | `/api/v1/entries/{slug}/reads` | `read` | `read` | `EntryReadStats` | 条目阅读事件统计读取 |
| 9 | `GET` | `/api/v1/stars` | `read` | — | `None` | 个人星标列表读取 |
| 10 | `GET` | `/api/v1/teams` | `read` | — | `None` | 个人所属团队列表读取 |
| 11 | `GET` | `/api/v1/teams/{slug}` | `read` | `read` | `Team` | 团队详情与成员读取 |
| 12 | `POST` | `/api/v1/entries` | `write` | `write` | `Container` | 创建或覆盖条目 |
| 13 | `PATCH` | `/api/v1/entries/{slug}` | `write` | `write` | `Entry` | 更新条目属性、状态或内容 |
| 14 | `POST` | `/api/v1/entries/{slug}/star` | `write` | `read` | `Entry` | 收藏条目（需可见 + 写个人星标） |
| 15 | `DELETE` | `/api/v1/entries/{slug}/star` | `write` | `read` | `Entry` | 取消收藏条目 |
| 16 | `DELETE` | `/api/v1/stars` | `write` | — | `None` | 批量清理个人星标 |
| 17 | `POST` | `/api/v1/teams` | `write` | `write` | `Container` | 创建团队 |
| 18 | `PATCH` | `/api/v1/teams/{slug}` | `write` | `write` | `Team` | 更新团队信息 |
| 19 | `POST` | `/api/v1/teams/{slug}/members` | `write` | `write` | `Team` | 添加团队成员 |
| 20 | `DELETE` | `/api/v1/teams/{slug}/members/{user_id}` | `write` | `write` | `Team` | 移除团队成员 |
| 21 | `POST` | `/api/v1/teams/{slug}/leave` | `write` | `read` | `Team` | 成员主动退出团队 |
| 22 | `GET` | `/api/v1/entries/{slug}/shares` | `share` | `share` | `Entry` | 列出分享链接前缀与配置 |
| 23 | `POST` | `/api/v1/entries/{slug}/shares` | `share` | `share` | `Entry` | 生成对外免登录分享链接 |
| 24 | `POST` | `/api/v1/entries/{slug}/shares/revoke` | `share` | `share` | `Entry` | 撤销已有分享链接 |
| 25 | `DELETE` | `/api/v1/entries/{slug}` | `delete` | `delete` | `Entry` | 不可逆删除条目 |
| 26 | `DELETE` | `/api/v1/teams/{slug}` | `delete` | `delete` | `Team` | 不可逆删除团队 |
| 27 | `GET` | `/api/v1/auth/me` | `不可授予·账户` | — | `None` | 查询当前已认证主体信息（`account`） |
| 28 | `POST` | `/api/v1/auth/logout` | `不可授予·账户` | — | `None` | 清除当前会话 Cookie（`account`） |
| 29 | `GET` | `/api/v1/apikeys` | `不可授予·禁止` | — | `None` | 列举个人 API Key（`require_non_oauth_auth`） |
| 30 | `POST` | `/api/v1/apikeys` | `不可授予·禁止` | — | `None` | 签发持久 API Key（防止第三方扩展持久权限） |
| 31 | `DELETE` | `/api/v1/apikeys/expired` | `不可授予·禁止` | — | `None` | 清理过期 API Key |
| 32 | `DELETE` | `/api/v1/apikeys/{key_id}` | `不可授予·禁止` | `delete` | `ApiKey` | 撤销 API Key（`scope: forbidden`，OAuth 恒 403） |
| 33 | `POST` | `/api/v1/auth/change-password` | `不可授予·禁止` | — | `None` | 修改登录密码（高危账户接管风险） |
| 34 | `PATCH` | `/api/v1/auth/me` | `不可授予·禁止` | — | `None` | 修改当前用户资料 |
| 35 | `DELETE` | `/api/v1/auth/me` | `不可授予·禁止` | — | `None` | 注销当前用户账号 |
| 36 | `GET` | `/api/v1/admin/stats` | `不可授予·禁止` | — | `None` | 管理员全局统计（`require_admin`） |
| 37 | `POST` | `/api/v1/admin/cleanup` | `不可授予·禁止` | — | `None` | 管理员数据清理 |
| 38 | `GET` | `/api/v1/admin/users` | `不可授予·禁止` | — | `None` | 管理员用户列表 |
| 39 | `DELETE` | `/api/v1/admin/users/{user_id}` | `不可授予·禁止` | — | `None` | 管理员删除用户 |
| 40 | `POST` | `/api/v1/admin/users/{user_id}/disable` | `不可授予·禁止` | — | `None` | 管理员禁用用户 |
| 41 | `POST` | `/api/v1/admin/users/{user_id}/enable` | `不可授予·禁止` | — | `None` | 管理员启用用户 |
| 42 | `POST` | `/api/v1/admin/users/{user_id}/promote` | `不可授予·禁止` | — | `None` | 管理员提权操作 |
| 43 | `POST` | `/api/v1/admin/users/{user_id}/demote` | `不可授予·禁止` | — | `None` | 管理员降权操作 |
| 44 | `POST` | `/api/v1/admin/users/{user_id}/reset-password` | `不可授予·禁止` | — | `None` | 管理员重置用户密码 |
| 45 | `GET` | `/` | `匿名` | — | `None` | 首页入口 |
| 46 | `POST` | `/api/v1/auth/login` | `匿名` | — | `None` | 用户密码登录 |
| 47 | `POST` | `/api/v1/auth/register` | `匿名` | — | `None` | 用户注册 |
| 48 | `POST` | `/api/v1/captcha/challenge` | `匿名` | — | `None` | 验证码挑战生成 |
| 49 | `POST` | `/api/v1/captcha/redeem` | `匿名` | — | `None` | 验证码兑换 |
| 50 | `POST` | `/api/v1/captcha/siteverify` | `匿名` | — | `None` | 验证码服务端校验 |
| 51 | `GET` | `/api/v1/config/captcha` | `匿名` | — | `None` | 验证码公开配置 |
| 52 | `GET` | `/api/v1/config/diagram` | `匿名` | — | `None` | 图表渲染公开配置 |
| 53 | `GET` | `/api/v1/config/limits` | `匿名` | — | `None` | 上传与大小限制公开配置 |
| 54 | `GET` | `/health` | `匿名` | — | `None` | 健康检查探针 |
| 55 | `GET` | `/llms.txt` | `匿名` | — | `None` | Agent 发现文档 |
| 56 | `GET` | `/metrics` | `匿名` | — | `None` | Prometheus 指标导出 |
| 57 | `GET` | `/{path}` | `匿名` | — | `None` | SPA 前端路由与短链入口 |
| 58 | `GET` | `/{slug}/raw` | `匿名` | — | `None` | 短链重定向至 `/api/v1/entries/{slug}/raw` |

### 4.3 MCP 6 工具对照表

MCP Server 暴露的 6 个工具仅覆盖后端 API 的只读、写入与删除子集，全部收敛于上述 4 类粗粒度 scope 之内，无需为单个工具衍生细粒度权限标签：

| MCP 工具 | 对应后端 API | 所需 Scope | 风险说明 |
|---|---|---|---|
| `create_entry` | `POST /api/v1/entries` | `write` | 创建新条目快照 |
| `publish_files` | `POST /api/v1/entries` | `write` | 本地文件发布或按 slug 覆盖发布 |
| `get_entry` | `GET /api/v1/entries/{slug}` 与 `GET /api/v1/entries/{slug}/raw` | `read` | 读取条目标题、文件树与原始内容 |
| `list_entries` | `GET /api/v1/entries` | `read` | 列出当前凭证可见的条目列表 |
| `delete_entry` | `DELETE /api/v1/entries/{slug}` | `delete` | 不可逆删除条目 |
| `list_teams` | `GET /api/v1/teams` | `read` | 列举当前用户所属团队供发布选择 |

## 5. 已知边界与失效语义声明

### 5.1 API Key（`rc_live_`）兼容语义与全权边界（BDD-12）

1. **向后兼容策略**：数据库 `ApiKey`（表 `api_keys`）新增可空 `scopes` 列（默认 `NULL`）。存量及默认创建的 `rc_live_` API Key 其 `scopes` 为 `NULL`，在 `normalize_scopes()` 中映射为 `ALL_SCOPES`，无需重签即可继续通过 Bearer 与 `X-API-Key` 使用。若显式设置为空字符串 `""`，则归一为 `frozenset()` 并按 I2 拒绝作用域操作。
1. **已接受的风险边界**：第一方 API Key（`rc_live_`）用于本地 CLI、自动化脚本与受信任个人集成，不经过第三方 OAuth 授权隔离。因此，当管理员账号创建默认 `scopes=NULL` 的 `rc_live_` Key 时，该 Key 持有与该管理员账户等效的完整权限（可访问 `/api/v1/admin/stats` 等管理端点）。同时，L4 资源隔离对 `rc_live_` 仍然严格生效：普通用户的 `rc_live_` Key 无法删除或读取他人私有资源（统一返回 `404`）。

### 5.2 无状态 Session JWT 登出与改密失效缺口（BDD-15）

1. **现存缺口说明**：Recteon 的网站会话采用无状态 HS256 JWT（`SESSION_JWT`，存放在 `recteon_token` Cookie 或 `Authorization: Bearer` 请求头）。调用登出端点 `POST /api/v1/auth/logout` 仅会清除浏览器客户端的 Cookie，**不会**在服务端建立 JWT 黑名单或吊销已签发的 token 字符串；同理，用户调用 `POST /api/v1/auth/change-password` 修改密码后，**既有未过期的 Session JWT 仍可在有效期内继续通过认证**。
1. **唯一既有即时阻断路径与 OAuth 差异**：针对 `SESSION_JWT` 与 `rc_live_` API Key，服务端当前唯一的即时账户级失效手段是管理员禁用用户（`User.is_active = False`）。相比之下，新引入的第三方 `OAUTH_ACCESS_TOKEN` 采用数据库有状态校验（`oauth_tokens.revoked_at`），用户撤销授权或触发 Refresh Token 重放检测后可在下一次请求立即失效。该无状态 Session JWT 失效缺口已明确记录为既有设计输入，未在本次统一认证改造中擅自引入额外的 Session 黑名单表。
