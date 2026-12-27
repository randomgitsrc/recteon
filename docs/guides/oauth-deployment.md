# OAuth 部署与运维指南（TPV0107）

> 适用范围：当前主线版本内置 OAuth 2.1 与远程 MCP 支持（权威版本号见 [`VERSIONS.json`](../../VERSIONS.json)）。
> 目标：让自部署实例在**不依赖任何中心服务**的前提下，按需启用 OAuth 2.1，支持第三方 MCP Client（含 Google Gemini 与 OpenAI ChatGPT）以多用户身份安全访问，并明确升级、回滚、密钥风险与排障路径。

## 1. 架构概览与后端配置

OAuth 由实例级配置控制，**默认关闭**。关闭时 Recteon 全部既有功能（用户名密码登录、`rc_live_` API Key、分享链接、MCP `rc_live_` 模式）行为不变，且不注册 OAuth 路由或创建 OAuth 表。

远程 OAuth MCP 的**推荐主路径（多用户 Token Exchange）**：

```text
第三方 MCP Client (Gemini / ChatGPT / 自定义 Client)
  ── OAuth 2.1 (DCR/CIMD + PKCE S256 + RFC 8707 resource + RFC 9207 iss) ──▶ Recteon AS
  ── Bearer at_xxx (aud = <MCP_PUBLIC_URL>/mcp) ──────────────────────────▶ MCP Server (Streamable HTTP)
                                                                              │ 1) 使用服务账号 rc_live_ Key 调 /api/v1/auth/oauth/exchange
                                                                              │    (命中缓存时调 /introspect 实时复验撤销状态)
                                                                              ▼
                                                                           Recteon Backend
                                                                              │ 2) 签发同用户、同 scope 子集的短期下游令牌 (aud=recteon-api)
                                                                              ▼
                                                                           Recteon 业务 API (L3 身份 ∧ L2 Scope ∧ L4 资源可见性)
```

MCP Server **绝不透传**客户端入站 `at_` 令牌到业务 API；每个用户以各自真实 Recteon User 身份与授权 Scope 子集访问资源。

### 1.1 Recteon 后端环境变量（`RECTEON_OAUTH__*`）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `RECTEON_OAUTH__ENABLED` | `false` | 总开关。关闭时不注册 OAuth 路由、不建 AS 表、无 `.well-known` 元数据 |
| `RECTEON_OAUTH__ISSUER_URL` | 空 | AS 的 `issuer` 标识。留空则由 `server.base_url` 推导；**反向代理后必须显式设置**为对外可达 URL |
| `RECTEON_OAUTH__ALLOW_PUBLIC_CLIENTS` | `false` | 是否允许注册无 `client_secret` 的公共客户端（PKCE）。**接入 MCP Client 必须设为 `true`** |
| `RECTEON_OAUTH__CLIENT_REGISTRATION` | `disabled` | `disabled`（仅管理员通过 `/api/v1/admin/oauth/clients` 手工注册）或 `dynamic`（启用 RFC 7591 `POST /oauth/register` 动态注册并在 AS 元数据中公布 `registration_endpoint`；**Gemini 接入推荐 `dynamic`**） |
| `RECTEON_OAUTH__CIMD_ENABLED` | `true` | 是否启用基于 URL `client_id` 的客户端元数据发现（SEP-3149 / CIMD，**ChatGPT 首选识别方式**） |
| `RECTEON_OAUTH__CIMD_ALLOWED_HOSTS` | `[]` | 可选 CIMD 允许主机白名单（如 `["chatgpt.com"]`）；留空表示允许通过 SSRF 防护校验的公网 HTTPS 主机 |
| `RECTEON_OAUTH__REFRESH_TOKEN_ROTATION` | `rotate` | `rotate`（默认，每次刷新轮换新 RT 并吊销旧 RT）或 `persistent`（刷新时返回同一 RT 并延长有效期，适配 **Gemini Persistent Linking**；Cloud 生产栈默认设为 `persistent`） |
| `RECTEON_OAUTH__ALLOWED_SCOPES` | `["read", "write"]` | 允许客户端申请的 scope 上限，必须是 `{read, write, share, delete}` 的子集。通用默认不含 `delete`（保守安全默认值）；Cloud 生产栈默认设为 `["read","write","delete"]` 以支持远程 MCP 删除条目 |
| `RECTEON_OAUTH__ACCESS_TOKEN_TTL_SECONDS` | `3600` | 访问令牌有效期（秒） |
| `RECTEON_OAUTH__REFRESH_TOKEN_TTL_SECONDS` | `2592000` | 刷新令牌有效期（默认 30 天） |
| `RECTEON_OAUTH__SIGNING_SECRET` | 空 | OAuth 令牌签名密钥；留空回落使用会话 JWT 密钥（`~/.recteon/.secret_key`）。生产建议独立配置 ≥32 字节随机值以隔离风险 |

### 1.2 关键约束（必须成对理解）

- **同源校验基准必填**：授权确认接口 `POST /api/v1/oauth/authorize/consent` 的同源校验**只信任部署配置**（`RECTEON_OAUTH__ISSUER_URL` 或 `RECTEON_SERVER__BASE_URL`），绝不信任请求 `Host` 头。两者皆空时将返回 `403 CSRF_ORIGIN_UNCONFIGURED`。
- **`allowed_scopes` 与 MCP PRM 对齐**：`RECTEON_OAUTH__ALLOWED_SCOPES` 通用默认是 `["read", "write"]`，而 Cloud 生产配置已默认将两端对齐为 `["read","write","delete"]` / `read,write,delete`。若自部署希望保持只读+写入、不开放删除，只需同步设置 `MCP_OAUTH_SCOPES=read,write`；在 `remote` + OAuth 模式下，当 `MCP_OAUTH_SCOPES` 不含 `delete` 时，MCP Server 会自动隐藏 `delete_entry` 工具，避免向客户端暴露必败工具。
- **权限不变式**：实际权限始终等于 `用户自身权限 ∩ OAuth Grant Scope ∩ 资源可见性规则`。Token Exchange 签发的下游令牌严格保留入站令牌的 Scope 子集，绝不扩权。

## 2. 数据库迁移与升级

### 2.1 表结构与幂等迁移

首次以 `RECTEON_OAUTH__ENABLED=true` 启动时自动幂等建表/加列，无需手动迁移命令：

| 表 | 用途 |
|---|---|
| `oauth_clients` | 注册的客户端（管理员注册、DCR 注册、CIMD 持久化记录，`client_id` 最长 512 字符） |
| `oauth_grants` | 用户对某客户端的授权记录（含 `scopes`、有效期、`revoked_at`） |
| `oauth_tokens` | 有状态令牌（仅存 `sha256` 摘要，含 `resource` 绑定与 `grant_id` 关联） |
| `oauth_consent_pending` | 授权确认流程待决状态（含 `csrf_token_hash`、`code_challenge`、`resource`） |

另有 `api_keys` 表新增可空列 `scopes`（`NULL` 表示历史全权 Key，非空表示限权 Key）。关闭 OAuth 时不建上述四表；若曾启用后再关闭，表与数据保留不删除。

### 2.2 升级前检查

1. 备份数据库（`recteon.db` 与 `data/` 目录）。
2. 先在隔离实例（独立 `RECTEON_STORAGE__DATA_DIR`、`RECTEON_STORAGE__DB_PATH` 与端口）完成验证，再切换生产。

## 3. MCP Server 远程多用户 OAuth 配置（推荐）

MCP Server 是独立的 Node.js 进程（`@recteon/mcp-server`），通过环境变量或 `~/.recteon/mcp-config.yaml` 配置（环境变量优先）。

### 3.1 推荐环境变量（远程多用户 Token Exchange 模式）

| 变量 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `MCP_MODE` | 是 | `local` | 远程部署必须设为 `remote` |
| `MCP_OAUTH_ENABLED` | 是 | `false` | 设为 `true` 启用 OAuth 2.1；`false` 时保持原有 `rc_live_` API Key 兼容模式且不暴露 PRM |
| `RECTEON_URL` | 是 | — | MCP Server 访问 Recteon 后端的内网基址（如 `http://127.0.0.1:8080`） |
| `RECTEON_PUBLIC_URL` | 是 | — | Recteon Web 对外基址（如 `https://hub.recteon.com`），用于返回给用户的条目分享链接 |
| `MCP_PUBLIC_URL` | 双域名必填 | 回退 `RECTEON_PUBLIC_URL` | MCP Server 自身对外基址（如 `https://mcp.example.com`），用于 PRM `resource`、`WWW-Authenticate` `resource_metadata` 与 RFC 8707 `expected_audience` |
| `MCP_OAUTH_ISSUER_URL` | 推荐 | 回退 `RECTEON_URL` | Recteon AS 的 `issuer`，须与 `RECTEON_OAUTH__ISSUER_URL` 完全一致 |
| `RECTEON_API_KEY` | OAuth 必填 | — | MCP Server 调用 `/api/v1/auth/oauth/introspect` 与 `/exchange` 的第一方服务端凭证（详见 §3.2） |
| `MCP_CORS_ORIGINS` | 推荐 | 回环地址 | 精确 Origin 白名单（逗号分隔，Cloud 默认含 `https://claude.ai,https://cursor.sh,https://chatgpt.com,https://gemini.google.com`），防止跨站与 DNS rebinding |
| `MCP_OAUTH_SCOPES` | 可选 | `read,write,delete` | PRM `scopes_supported` 列表（逗号/空格分隔），应与后端 `RECTEON_OAUTH__ALLOWED_SCOPES` 对齐（Cloud 默认 `read,write,delete`；不含 `delete` 时 remote OAuth 模式自动隐藏 `delete_entry`） |

> **多用户远程模式无需也不应设置 `MCP_OAUTH_REFRESH_TOKEN`**。未设置该变量时，MCP Server 自动启用多用户 Token Exchange 主路径，支持任意数量的授权用户并发使用同一 MCP 实例且彼此严格隔离。

### 3.2 服务端凭证 `RECTEON_API_KEY` 的用途、风险与最小化建议

- **实际用途**：在 `MCP_OAUTH_ENABLED=true` 模式下，`RECTEON_API_KEY` **仅**用于 MCP Server 作为第一方调用方访问后端的 `POST /api/v1/auth/oauth/introspect`（实时撤销复验）与 `POST /api/v1/auth/oauth/exchange`（换取短期 per-user 下游令牌），**绝不**用于代替 OAuth 用户调用业务 API。
- **为什么当前要求全权 `rc_live_` Key**：后端第一方守卫 `require_non_oauth_auth`（`credential_limit(..., "forbidden")`）要求调用方为第一方会话凭据或具备全部四类 Scope（`read`/`write`/`share`/`delete`，或创建时不限 `scopes` 的 legacy Key）的 `rc_live_` Key。若误配限权 Key（如仅 `read,write,delete`），`/introspect` 与 `/exchange` 会返回 `403`，导致所有 OAuth 客户端请求表现为 `401`。
- **泄露后的影响评估**：
  - 若使用**管理员账号**签发该 Key：攻击者可调用 `/api/v1/admin/*`（管理用户与 OAuth Client）并操作该管理员可见的全部资源——**多用户/团队部署强烈不建议**（单人自用实例可结合自身风险承受度自行权衡）。
  - 若使用**专用非管理员服务账号**签发该 Key：攻击者**无法**调用任何管理员接口（`403`），**无法**读写其他用户的私有或团队条目（L4 资源隔离阻止），也**无法**在没有用户有效 `at_` 令牌的情况下凭空换取其他用户的下游令牌（`/exchange` 强校验 `subject_token` 签名与数据库状态）。泄露暴露面被收敛为：以该空服务账号自身身份操作公开/自建条目，以及在已窃取他人有效 `at_` 令牌的前提下调用自省/换取接口。
- **推荐部署规范**：
  1. 使用幂等初始化脚本 `scripts/bootstrap-mcp-service.py` 自动创建专用非管理员服务账号 `mcp-service`（校验 `is_admin=false`、0 条目、0 Team）并签发服务 `rc_live_` Key（重复执行不产生重复账号或重复 Key；如需轮换可传 `--rotate`）：
     ```bash
     # 本地 / 宿主机直连数据库
     python3 scripts/bootstrap-mcp-service.py --db-path /data/recteon.db
     # Docker Compose 容器内执行（输出可直接写入 deploy/.env.cloud 的 MCP_INTROSPECTION_API_KEY）
     docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud \
       exec -T recteon python3 - < scripts/bootstrap-mcp-service.py
     ```
  2. 将生成的 `rc_live_` Key 注入 MCP 进程的 `RECTEON_API_KEY`（Cloud Compose 中对应 `deploy/.env.cloud` 的 `MCP_INTROSPECTION_API_KEY`）。
  3. 仅在服务端环境变量或 `0600` 权限的密钥文件中保存，不提交到代码库，不暴露到前端，按周期轮换。

### 3.3 已废弃的旧模式说明：`MCP_OAUTH_REFRESH_TOKEN`（Legacy 单用户模式）

- **状态**：**已废弃（Deprecated）**，已被多用户 Token Exchange 主路径取代；仅为兼容既有单用户脚本/测试保留。
- **限制**：
  - 仅限单用户场景：入站令牌属主必须与固定 Refresh Token 属主一致，否则 `401`。
  - **防越权约束**：MCP Server 会校验下游令牌的 Scope 集合必须是入站 OAuth Grant Scope 集合的子集（`downstream_scopes ⊆ inbound_scopes`）；若静态 Refresh Token 权限大于入站授权范围，请求将被直接拒绝（`401`），不允许借旧模式提权。
  - 仍需要 `RECTEON_API_KEY` 用于入站自省。新部署请勿配置 `MCP_OAUTH_REFRESH_TOKEN`。

### 3.4 原有 `rc_live_` API Key 模式兼容

保持 `MCP_OAUTH_ENABLED=false`（默认）时，MCP Server 不暴露 `/.well-known/oauth-protected-resource*`，仅接受用户传入的 `rc_live_` API Key 直接认证，与升级前行为完全一致。

## 4. 完整部署示例（ChatGPT & Gemini 远程多用户 MCP）

> **Cloud Compose 官方模板默认对齐**：`deploy/docker-compose.cloud.yml` 与 `deploy/.env.cloud.example` 已默认配置 `RECTEON_OAUTH__REFRESH_TOKEN_ROTATION=persistent`、`RECTEON_OAUTH__ALLOWED_SCOPES=["read","write","delete"]` 与 `MCP_OAUTH_SCOPES=read,write,delete`，并在 `MCP_CORS_ORIGINS` 中包含 `https://gemini.google.com`、`https://claude.ai`、`https://cursor.sh` 与 `https://chatgpt.com`。

### 4.1 Recteon 后端启动配置

```bash
export RECTEON_OAUTH__ENABLED=true
export RECTEON_OAUTH__ISSUER_URL=https://hub.recteon.com
export RECTEON_OAUTH__ALLOW_PUBLIC_CLIENTS=true
# Gemini 自动接入需开启 RFC 7591 DCR；ChatGPT 同样兼容
export RECTEON_OAUTH__CLIENT_REGISTRATION=dynamic
# ChatGPT 首选客户端识别方式（CIMD）；可按需配置白名单 RECTEON_OAUTH__CIMD_ALLOWED_HOSTS='["chatgpt.com"]'
export RECTEON_OAUTH__CIMD_ENABLED=true
# 适配 Gemini Persistent Linking（刷新时返回同一 RT 并续期）；若仅需轮换保持默认 rotate
export RECTEON_OAUTH__REFRESH_TOKEN_ROTATION=persistent
# 如需允许远程 MCP 删除条目（Cloud 默认）包含 "delete"；保守只读写可设为 '["read","write"]'
export RECTEON_OAUTH__ALLOWED_SCOPES='["read","write","delete"]'
# 生产建议配置独立的 OAuth 签名密钥（>=32 字节随机值）
export RECTEON_OAUTH__SIGNING_SECRET="$(openssl rand -hex 32)"
```

### 4.2 MCP Server 启动配置

```bash
export MCP_MODE=remote
export MCP_OAUTH_ENABLED=true
export MCP_PORT=33333
export RECTEON_URL=http://127.0.0.1:8080
export RECTEON_PUBLIC_URL=https://hub.recteon.com
export MCP_PUBLIC_URL=https://mcp.example.com
export MCP_OAUTH_ISSUER_URL=https://hub.recteon.com
# 与后端 RECTEON_OAUTH__ALLOWED_SCOPES 对齐（省略 delete 时自动隐藏 delete_entry 工具）
export MCP_OAUTH_SCOPES=read,write,delete
# 使用 §3.2 中 scripts/bootstrap-mcp-service.py 创建的专用非管理员服务账号 rc_live_ Key
export RECTEON_API_KEY=rc_live_dedicated_non_admin_service_key
# 精确 Origin 白名单
export MCP_CORS_ORIGINS=https://claude.ai,https://cursor.sh,https://chatgpt.com,https://gemini.google.com

recteon-mcp serve --port 33333
```

### 4.3 上线后可执行验证步骤

隔离环境一键全链路验证（使用官方 `deploy/docker-compose.cloud.yml`、`scripts/bootstrap-mcp-service.py` 与真实 OAuth 2.1 + Token Exchange + MCP 闭环）：

```bash
bash scripts/verify-cloud-stack.sh
```

该脚本自动覆盖：Cloud 模式与匿名写 `401`、AS/PRM 发现元数据、幂等初始化非管理员 `mcp-service` 服务账号、DCR（`POST /oauth/register`）、PKCE S256 + RFC 8707 `resource` + 同源 CSRF 授权确认 + RFC 9207 `iss` 校验、`POST /oauth/token` 换取 `read write` 令牌、MCP `initialize` / `create_entry` / `get_entry` 回读 / `delete_entry` 缺 `delete` scope 拒绝，以及撤销 Grant 后 `/mcp` 立即返回 `401`。

公网实例快速探测命令：

```bash
# 1. 验证 AS 元数据（应 200 JSON，含 authorization_response_iss_parameter_supported: true；dynamic 下含 registration_endpoint）
curl -sf https://hub.recteon.com/.well-known/oauth-authorization-server | jq '{issuer, registration_endpoint, authorization_response_iss_parameter_supported, client_id_metadata_document_supported}'

# 2. 验证 OIDC 发现别名（Gemini / 通用 OIDC 客户端）
curl -sf https://hub.recteon.com/.well-known/openid-configuration | jq '{issuer, authorization_endpoint, token_endpoint}'

# 3. 验证 MCP PRM 根路径与路径插入形式（RFC 9728，两者 JSON 应一致且 resource == https://mcp.example.com/mcp）
curl -sf https://mcp.example.com/.well-known/oauth-protected-resource | jq .
curl -sf https://mcp.example.com/.well-known/oauth-protected-resource/mcp | jq .

# 4. 验证无凭据 401 挑战（应含 resource_metadata 且不含 error="invalid_token"）
curl -si -X POST https://mcp.example.com/mcp \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | grep -iE 'HTTP/|WWW-Authenticate'

# 5. 验证非法 Bearer 401 挑战（应含 error="invalid_token"）
curl -si -X POST https://mcp.example.com/mcp \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer at_invalid_probe' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | grep -iE 'HTTP/|WWW-Authenticate'
```

## 5. 日常运维：客户端管理与撤销语义

### 5.1 管理员客户端管理

当 `RECTEON_OAUTH__CLIENT_REGISTRATION=disabled`（或需手动管控客户端）时，管理员可通过以下第一方端点管理客户端（OAuth 令牌调用一律 `403`）：

- `POST /api/v1/admin/oauth/clients`：创建（`201`）或幂等更新（`200`）
- `GET /api/v1/admin/oauth/clients`：列出客户端
- `DELETE /api/v1/admin/oauth/clients/{client_id:path}`：删除/禁用客户端并立即吊销其下全部 Grant 与 Token（支持 URL 型 CIMD `client_id`）

### 5.2 用户自助撤销与即时生效

用户可在「设置 → 已授权应用」（`/settings?tab=authorized-apps`）查看或撤销自己的 Grant（`GET/DELETE /api/v1/auth/oauth/grants`）。

| 撤销对象 | 校验机制 | 生效时机 |
|---|---|---|
| OAuth Grant 撤销 | 后端查 `oauth_grants.revoked_at`；MCP 缓存命中时通过 `/introspect` 实时复验 | **立即**（入站与已换取下游令牌同步失效） |
| OAuth Client 删除/禁用 | 后端查 `oauth_clients` 状态 | **立即** |
| 用户禁用 | 后端查 `User.is_active` | **立即** |
| API Key 删除 | 后端查 `api_keys` 行 | **立即** |

## 6. 回滚

OAuth 关闭是配置级回滚，不删除数据：

```bash
export RECTEON_OAUTH__ENABLED=false
sudo systemctl restart recteon
```

同时将 MCP Server 的 `MCP_OAUTH_ENABLED` 设回 `false` 重启即可恢复纯 `rc_live_` 模式。四张 OAuth 表保留在库中，旧版本程序可正常读写原有表不受影响。

## 7. 排障

| 现象 | 可能原因 | 处理 |
|---|---|---|
| `.well-known/*` 返回 `404` 或 `200 text/html` | `RECTEON_OAUTH__ENABLED` 未开启，请求落入 SPA | 设为 `true` 并重启 |
| DCR / 公共客户端注册返回 `400 public_clients_disabled` | `RECTEON_OAUTH__ALLOW_PUBLIC_CLIENTS=false` | 设为 `true` |
| 所有 `/mcp` OAuth 请求返回 `401`，后端日志见 `/introspect` 或 `/exchange` `403` | `RECTEON_API_KEY` 配置了限权 Key 或 OAuth 令牌 | 改用 §3.2 专用非管理员服务账号的全权 `rc_live_` Key |
| 首个 `/mcp` 请求返回 `500` 且日志含 `MCP OAuth misconfigured` | 未配置 `RECTEON_API_KEY` | 配置 `RECTEON_API_KEY` 并重启 MCP |
| 双域名部署下全部 `/mcp` 请求返回 `401` | 未设置 `MCP_PUBLIC_URL`，导致 PRM `resource` 与 `expected_audience` 指向了 `RECTEON_PUBLIC_URL` | 显式设置 `MCP_PUBLIC_URL=https://mcp.example.com` |
| 授权确认页点击同意返回 `403 CSRF_ORIGIN_UNCONFIGURED` | `RECTEON_OAUTH__ISSUER_URL` 与 `RECTEON_SERVER__BASE_URL` 皆未配置 | 配置其一并重启 |
| 客户端申请 `delete` 返回 `scope_forbidden` | 后端 `RECTEON_OAUTH__ALLOWED_SCOPES` 默认仅含 `["read","write"]` | 保持保守策略并设 `MCP_OAUTH_SCOPES=read,write`，或按需在后端加入 `"delete"` |

## 8. 兼容性验证边界说明

- **已通过真实双进程端到端验证（无 Mock）**：完整 OAuth 2.1 发现（AS / OIDC / PRM 根与 `/mcp` 路径插入）、DCR、CIMD 元数据解析与 SSRF 拦截、PKCE S256、登录与授权确认（含 CSRF 与 RFC 9207 `iss`）、RFC 8707 `resource`/`aud` 绑定、Refresh Token 轮换与 `persistent` 模式、MCP `initialize` / `tools/list`（含 `annotations` 与 `_meta.securitySchemes`）/ `get_profile` / 读 / 创建 / 删除及缺 `delete` scope 拒绝、Grant 撤销后即时 `401`、双用户并发隔离、专用非管理员服务账号 Key、`rc_live_` 旧模式兼容。
- **已通过公网 HTTPS 实机验证（`0.1.1` / Google Gemini Connected Apps）**：在公网 Google Gemini Connected Apps 上完成 `OAuth 2.1 + DCR + stateless Streamable HTTP` 全链路联调，实测覆盖：
  - `read`：`get_profile`、`list_teams`、`list_entries`
  - `write`：`create_entry`
  - `delete`：`delete_entry`（`confirm: true`）
- **待在公网 HTTPS 环境由运维补验**：OpenAI ChatGPT（Custom MCP / Plugins）托管 Web 控制台点击授权与对话调用（尚未在公网 UI 完成实点验收）。
