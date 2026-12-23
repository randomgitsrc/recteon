# 设计文档：Recteon 多 Agent 来源溯源、凭据别名与默认策略体系

- **状态：** Design Proposal（已纳入 Goal G4 / `v0.1.2` 实施权威文档；源条目：`imcw3x`）
- **提出时间：** 2026-12-23
- **关联基线：** `hub.recteon.com` `0.1.1`（commit `8fb94e312daee94587f2b7f853bbdc20a04ea9f7`）
- **适用场景：** 单一人类主账号（或少量隔离账号）同时接入多个同源/异源 AI 客户端（如 Gemini A/B/C、ChatGPT D、DeepSeek Harness、Hermes、OpenCode），按项目域 Team 跨模型协作。

## 1. 背景与核心痛点

当前多个 AI 客户端共用同一个 Recteon 用户（例如 `xizhi` / `rc_user_4`）时，存在四个结构性问题：

1. **来源不可区分：** 所有条目归属同一个 `user_id`，无法从服务端可靠区分是由 Gemini A、Gemini B、ChatGPT D 还是 OpenCode 创建或修改。
2. **同源客户端撞名：** 即使读取 OAuth `client_name`，多个 Gemini 账号走 DCR 注册出的客户端名称可能完全相同，仍无法分辨 A/B/C。
3. **默认公开误伤风险：** `create_entry` 省略 `team_id` 时默认 `is_public: true`，完全依赖每个 AI 的系统提示词自觉传参，多平台场景下极易漏传。
4. **缺少单凭据级治理：** 无法按“某个 AI 连接”设置默认归属 Team、默认可见性、只能删除自己创建的条目（`delete_own_only`）或按来源检索审计。

## 2. 核心抽象：User / Credential / Client 三层模型

不靠膨胀 User 账号数量来解决溯源问题，而是明确分层：

- **User（归属与所有权主体）：** 人类主账号（或极少数需要强隔离的实验/bot 账号），掌控 Team 归属、数据所有权和最终吊销权。
- **Credential（一次具体连接/授权）：**
  - 一条 OAuth 2.1 Grant（如 Gemini A、Gemini B、ChatGPT D 各自独立授权）
  - 一把 API Key（如 `rc_live_*`，对应 DeepSeek Harness / Hermes / OpenCode）
  - **关键设计：** 每条 Credential 拥有用户自定义的 `display_label`（如 `Gemini B`）和稳定机读标识 `agent_key`（如 `gemini-b`），彻底解决同源平台撞名问题。
- **Client（协议与平台分类）：** 系统识别或用户标记的来源类型（如 `gemini`、`chatgpt`、`opencode`、`deepseek-harness`、`hermes`、`web`、`cli`），用于图标、聚合筛选与统计。

## 3. 数据模型设计

### 3.1 Credential 元数据扩展（OAuth Grants & API Keys）

在现有 OAuth grant 与 API Key 记录上统一补齐以下字段：

- `display_label`（string，用户可改名，例如 `Gemini B`）
- `agent_key`（string，slug 格式，同一用户下唯一，例如 `gemini-b`；用于筛选、CLI 和 MCP 稳定引用）
- `client_type`（enum/string，例如 `gemini`、`chatgpt`、`opencode`、`harness`、`web`、`unknown`）
- `notes`（optional string，用途说明）
- `default_team_id`（optional FK，未显式传 `team_id` 时的默认归属 Team）
- `default_visibility`（optional enum：`private` | `team` | `public`，覆盖全局默认 `public`）
- `delete_policy`（enum：`any` | `own_only` | `disabled`，控制是否仅允许删除该凭据自己创建的条目）
- `last_used_at` / `last_tool_name`（最近活跃状态，用于管理页健康检查）

### 3.2 Entries 来源盖戳字段（服务端强制写入）

在 `entries` 表新增**不可由客户端伪造**的溯源字段与快照（避免 Credential 吊销/删除后历史来源丢失）：

- `created_by_user_id`（已有，所有权归属）
- `created_by_auth_type`（`session` | `oauth` | `api_key`）
- `created_by_credential_id`（nullable，指向 OAuth grant 或 API Key）
- `created_by_snapshot`（JSON）：
  ```json
  {
    "auth_type": "oauth",
    "credential_id": "grant_xxx",
    "agent_key": "gemini-b",
    "display_label": "Gemini B",
    "client_type": "gemini",
    "client_name": "Google Gemini",
    "captured_at": "2026-12-23T07:00:00Z"
  }
  ```
- `updated_by_auth_type` / `updated_by_credential_id` / `updated_by_snapshot`（最后一次修改来源）
- `declared_context`（optional JSON，明确标记为 **unverified**，用于存客户端自报的会话 ID、分支名、任务名等辅助定位信息）

### 3.3 独立审计事件表 `entry_audit_events`

记录全生命周期操作，支持按用户、Team、Entry、Credential 回溯：

- `id`, `entry_id`, `entry_slug`, `team_id`, `owner_user_id`
- `action`（`create` | `update` | `delete` | `archive` | `restore` | `visibility_change` | `permission_denied`）
- `actor_user_id`, `actor_auth_type`, `actor_credential_id`, `actor_snapshot`
- `mcp_tool_name`（如 `create_entry`、`delete_entry`）
- `request_id`, `declared_session_ref`
- `diff_summary`（如变更了哪些字段、文件增删数、可见性前后值）
- `created_at`

## 4. 鉴权与 Token 透传链路

结合当前 `hub.recteon.com` 的 FastAPI + Express `mcp-server` 架构：

1. **OAuth Exchange 透传（`POST /api/v1/auth/oauth/exchange`）：**
   - 下发短寿命下游 token（`aud: recteon-api`）时携带 `cid`（credential/grant ID）与 `ctype`（`oauth`）。
   - 后端 L1/L2 鉴权与写入时，按 `cid` 解析当前有效的 Credential 记录读取最新 `display_label`、`agent_key`、`default_team_id`、`default_visibility`、`delete_policy`（兼顾改名即时生效与策略热更新）。
2. **Express `mcp-server` 透传：**
   - 透传可信调用信息：`X-Recteon-MCP-Tool: <tool_name>`（仅在内网/经 `MCP_INTROSPECTION_API_KEY` 保护或内部调用路径下信任）。
   - 若客户端后续支持传会话上下文，存入 `declared_context`，严格与服务端鉴权推导的 `actor_snapshot` 隔离，禁止覆盖可信来源。
3. **默认策略解析优先级（`create_entry`）：**
   - 若请求显式传了 `team_id` → 使用显式 `team_id`
   - 否则若 Credential 配置了 `default_team_id` → 自动归入该 Team
   - 若请求显式传了 `is_public` → 使用显式值
   - 否则若 Credential 配置了 `default_visibility` → 使用该默认值（强烈建议新建 AI 凭据时界面默认推荐 `private` 或 `team`）
4. **细粒度删除校验（`access_decision.py`）：**
   - 当 `delete_policy == "own_only"` 时，除校验 `delete` scope 外，额外校验 `entry.created_by_credential_id == credential.id`；不匹配时返回 HTTP 403 且明确 reason：`Credential may only delete entries it created`。

## 5. 隐私与可见性边界

来源元数据**默认视为内部工作信息**，避免在公网页面暴露用户的工具栈与多账号结构：

- **Owner 本人与同 Team 成员：** 完整可见 `display_label`、`agent_key`、`client_type`、最后修改来源与 `entry_audit_events` 时间线。
- **公网访客（`is_public: true` 页面）：** 默认隐藏 `credential_id`、`agent_key`、`display_label` 及审计流；仅展示 Owner 昵称。可选提供条目级或 Team 级开关 `expose_origin_publicly`（默认 `false`），开启后也仅展示脱敏类型（如 `Published via AI`）。
- **API / 导出安全：** 永不在任何日志、快照或响应体中写入 token 原文、client secret 或 API Key 明文。

## 6. 产品交互与接口设计

### 6.1 OAuth 授权同意页（`OAuthConsentView.vue`）

用户完成 OAuth 同意时，提供轻量可选配置区（折叠或紧凑表单，不阻断快速授权）：

- **连接名称：** 如 `Gemini B`（自动建议 `agent_key`: `gemini-b`）
- **默认可见性：** 推荐默认勾选 `私有`（或 `仅团队可见`）
- **默认 Team：** 下拉选择（可留空）
- **删除策略：** 默认 `仅限删除自己创建的条目` / `允许删除全部` / `禁用删除`

授权完成后即刻拥有清晰身份，后续无需再手动去设置页补配。

### 6.2 设置页 → Connected Apps & API Keys

统一管理面板（按 OAuth Grants 和 API Keys 分组或标签切换）：

- 每行展示：`display_label`（支持行内改名）、`agent_key`、`client_type` 图标、Scopes、默认 Team/可见性、删除策略、最近活跃时间、近 30 天读写删次数。
- 操作：编辑策略、查看该凭据创建的条目（一键跳筛选列表）、暂停/恢复、吊销（Revoke）。

### 6.3 Entries 列表与详情页

- 列表卡片/表格展示来源小徽标（如 `gemini-a`、`opencode`），若创建与最后修改不是同一个凭据，可悬停/副标显示 `edited by chatgpt-d`。
- 筛选栏新增：**来源凭据（多选）**、**平台类型（`client_type`）**、**鉴权方式（`oauth` / `api_key` / `web`）**。
- 详情页新增「来源与审计」侧栏/抽屉，展示创建来源、最后修改来源及 `entry_audit_events` 时间线。

### 6.4 MCP 工具接口增强

- **`get_profile`：** 新增返回当前调用凭据自省信息（`credential`: `{ id, auth_type, agent_key, display_label, client_type, default_team_id, default_visibility, delete_policy, scopes }`），让 Agent 开局就知道“我是谁、我默认往哪发、我能不能删”。
- **`list_entries`：** 新增过滤参数 `created_by_agent`（匹配 `agent_key`）、`client_type`、`auth_type`；返回列表中包含来源徽标摘要。
- **`get_entry`：** 返回 `origin`（创建/更新来源快照）与可选参数 `include_audit: boolean`。
- **`create_entry`：** 支持可选 `client_ref`（会话/分支/任务引用，写入 `declared_context`）；未传 `team_id` / `is_public` 时自动应用当前 Credential 的默认策略；返回文本中明确回显实际生效的 `Created By`、`Visibility` 和 `Team`。
- **（可选新工具）`list_audit_events`：** 供运维/复盘 Agent 查询最近一段时间的跨客户端操作记录（仅限本人/Team，默认 `read` scope）。

## 7. 边界情况与兼容策略

- **历史老条目：** `created_by_credential_id` 和 `created_by_snapshot` 允许为空，UI 显示为 `Legacy / Unknown`（不回填伪造数据）。
- **Credential 改名：** `created_by_snapshot` 保留写入当时的名称快照，UI 同时可关联当前最新 `display_label`（或在详情页提示“原名：xxx”）；`agent_key` 尽量保持不可变或保留旧别名映射，避免破坏筛选条件。
- **Credential 吊销/删除：** 条目不级联删除，保留 `created_by_snapshot` 供永久溯源；吊销后该凭据调用立即 401。
- **并发与幂等：** `create_entry` 重试命中 `idempotency_key` 时保留首次创建的 `origin` 快照，不覆盖。
- **API 向后兼容：** 新增字段全部为 optional / nullable，不影响现有客户端和旧版 MCP 工具调用。

## 8. 分阶段落地计划（M1–M3）

- **M1（核心底座）：**
  - 数据库迁移：Credential 元数据字段 + `entries` 溯源快照字段 + `entry_audit_events` 表
  - `oauth/exchange` 与 API Key 鉴权透传 `cid`
  - 服务端强制盖戳 + `default_team_id` / `default_visibility` 生效
  - `get_profile` 返回 `credential` 自省信息
- **M2（治理与交互）：**
  - `OAuthConsentView.vue` 接入时命名与默认策略配置
  - 设置页 Connected Apps & API Keys 统一管理与行内编辑
  - Entries 列表/详情来源徽标 + 多维筛选 + `list_entries` / `get_entry` 参数支持
- **M3（策略与可观测）：**
  - `delete_policy: own_only` 与后端 `access_decision.py` 规则集成
  - `entry_audit_events` 完整时间线 UI 与 `list_audit_events` MCP 工具
  - 凭据级活跃统计（近 7/30 天调用量、错误率、创建/删除计数）与公网脱敏自动化测试

## 9. 验收标准

1. 同一个 `xizhi` 用户下绑定 Gemini A、Gemini B 两个独立 OAuth grant 并分别命名为 `gemini-a`、`gemini-b` 后，各自调用 `create_entry` 生成的条目在 `list_entries` / Web 列表上可精确区分来源且不可伪造。
2. 吊销 `gemini-a` 授权后，其历史条目依然保留 `gemini-a` 来源快照，且该授权立即失效。
3. 为 `opencode` API Key 设置 `default_team_id: recteon`、`default_visibility: private`、`delete_policy: own_only` 后：
   - 不传 `team_id` / `is_public` 创建条目时自动私有并归入 `recteon` 团队；
   - 尝试删除 `gemini-b` 创建的条目返回 HTTP 403 且 reason 明确为 `Credential may only delete entries it created`；
   - 删除自己创建的条目正常成功。
4. 公网访问 `is_public: true` 条目时，默认不泄露任何 `agent_key`、`display_label`、`credential_id` 或审计事件。
5. `get_profile` 能准确返回当前调用凭据的别名、默认 Team、可见性与删除策略。
