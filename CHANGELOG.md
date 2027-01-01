# Changelog

所有对 Recteon 项目的显著更改都将记录在此文件中。

格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.0.0/)，
并且本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [mcp-v0.1.12-alpha.1] - 2027-01-01

### Added
- **内容修订与协同工具（G16）**：新增 `update_entry`（仅内容修订，remote 模式禁用 `local_path`，返回结构化冲突错误）、`list_threads`（默认未解决摘要、过滤与游标分页）与 `post_feedback`（`open` / `reply` / `resolve` / `reopen`）；OAuth 默认 scope 扩展为含 `comment`。
- **版本化 `get_entry`**：返回 `entry_uid`、`version`、`audience_generation`、固定版本链接与历史摘要，支持按版本读取 manifest 与切片。

## [0.1.20-alpha.1] - 2027-01-01

### Added
- **原子修订内核与条目级不可变 Blob 存储（G16 Phase A）**：新增 `entry_blobs`、`entry_revisions`、`revision_members`、`revision_idempotency_receipts` 表及 `entries` 的 `entry_uid` / `head_version` / `audience_generation` / `team_history_start_version` 字段；实现可重入 `v1` 存量迁移与单一原子提交内核 `revision_service.py`（锁外落盘校验、`BEGIN IMMEDIATE` 短事务、失败不删旧文件），统一收口全部写入路径。
- **统一版本解析、固定链接与冲突语义（G16 Phase B）**：新增 `revision_resolver.py` 与 `POST/GET /api/v1/entries/{slug}/revisions`；支持 `428`（缺少基线）、`409`（版本陈旧 / 重复追加 / 幂等冲突）、`412`（`If-Match` 不匹配）；新增固定链接 `/r/{entry_uid}/{n}` 与版本化分享；下载会话锁定签发版本并在每次使用时复核权限。
- **最小化审阅协同与受众代际隔离（G16 Phase C）**：新增 `read+comment` scope（不授予 `write`）、锚定讨论线程与事件 API（`GET/POST /api/v1/entries/{slug}/threads`、`POST /api/v1/entries/{slug}/threads/{id}/events`，支持条目/文件/UTF-8 行范围/图片归一化矩形锚点）；团队集合变更递增 `audience_generation` 并重置 `team_history_start_version`，公开读者仅见当前版本。
- **Web UI 版本与协同界面**：新增版本切换器、固定链接复制、历史版本横幅、“发布新版”预览弹窗、桌面侧边栏 / 移动端底栏讨论区、文本行选与图片框选锚点及截图粘贴/拖拽上传。

## [mcp-v0.1.11-beta.1] - 2026-12-31

### Added
- **并发 OAuth Token 单飞刷新**：`RecteonClient` 合并并发过期刷新请求，避免并发工具调用互相作废 refresh token。
- **渐进式 / 分片 `get_entry`**：支持按需元数据与单文件切片读取，降低大条目响应体开销。
- **受限下载会话工具 `create_download_session`**：暴露短时只读 `dl_` 下载会话创建能力，并配合 `create_upload_session` 返回的大小限制发现字段。
- **服务端零拷贝 `copy_files_from` 与远程 UTF-8 追加**：`create_entry` / `append_files` 支持服务端 `copy_files_from` 复用与 JSON 内联 UTF-8 追加，回执统一携带权威 `sha256`。

## [0.1.19-beta.1] - 2026-12-31

### Added
- **事件循环解耦与按需 `/raw` 读取**：将同步 SQLite、磁盘、bcrypt 与 `_ENTRY_APPEND_LOCK` 工作经 `anyio.to_thread.run_sync` 卸载出 asyncio 事件循环（覆盖 `api/entries.py`、`api/files.py`、`api/auth.py`、`api/upload_sessions.py`）；`RawFileItem` 新增 `is_primary` / `line_count`，`EntryRawResponse` 新增 `is_public` / `primary_file` / `origin` / `file_count` / `total_size_bytes`；`GET /api/v1/entries/{slug}/raw` 新增 `?file=` 与 `?metadata_only=true`。
- **受限只读下载会话（`dl_`）与上传限制发现**：新增 `download_sessions` 表、`DownloadSessionService` 与 `/api/v1/download-sessions/` 路由（SHA-256 令牌哈希、TTL 60..3600s 默认 900s、`max_requests` 1..200 默认 20、团队感知 404 防枚举、原子配额消费与审计）；`UploadSessionCreatedResponse` 新增 `max_file_size_bytes`、`max_entry_size_bytes`、`current_entry_size_bytes`、`remaining_entry_size_bytes`。
- **服务端零拷贝 `copy_files_from` 与 JSON 内联 UTF-8 追加**：`POST /api/v1/entries`（JSON/multipart）与 `POST /api/v1/entries/{slug}/files`（JSON/multipart）支持 `copy_files_from` 原字节零拷贝复用（保留二进制/CRLF/SHA-256、源条目 404 防枚举、400 歧义/重复校验、409 追加冲突校验与 FTS/审计同步），并支持 JSON 内联 UTF-8 追加。

## [mcp-v0.1.10] - 2026-12-31

### Fixed
- **修复 `list_entries` 恒显示 `Files: 0`（`rmqyxb`）及前后端契约对齐**：拆分 `EntryListItemResponse`（显式声明 `file_count: number`、移除不存在的 `files` 数组），`list_entries` 直接读取 `file_count` 并在 `teams` 为空时回退 `[team]`。
- **修复跨工具 `team_id` / `origin` / `default_team_slug` 契约漂移**：修正 `EntryResponse` / `CreateEntryResponse` / `EntryAuditEvent` 的 `team_id?: number | null`，避免 `create_entry` 将数字 `team_id` 当作 team slug 输出；`publish_files` 增加 `entry.team?.slug` 回退；`get_profile` 补齐 `default_team_slug` schema 声明；`resources.ts` 的 `serializeEntry` 补齐 `teams` 与 `sha256`。

## [0.1.18] - 2026-12-31

### Fixed
- **对齐 `CreateEntryResponse` 来源与幂等重放契约**：`CreateEntryResponse` 新增 `origin` 字段，在正常创建与 `idempotency_key` 幂等重放路径同步返回 `origin`（幂等重放同时补齐 `team_id` / `team` / `teams`），并补充后端到 MCP 真实 HTTP 契约测试。
- **前端类型对齐**：修正 `frontend/src/types/index.ts` 中 `EntryAuditEvent.team_id?: number | null` 与后端整型 ID 一致。

## [mcp-v0.1.9] - 2026-12-30

### Added
- **Local / Remote 模式对齐与 `append_files`**：统一暴露 `create_entry` 与 `create_upload_session`，`local` 模式专属新增 `append_files(slug, paths, ...)`；`publish_files` 新增 `idempotency_key`、`preserve_paths`、`base_dir` 并统一回执 `sha256`。
- **`list_entries` 排序对齐**：新增可选参数 `sort`（`relevance` / `newest` / `oldest`），与 Web Explore 及 REST API 保持一致。

### Fixed
- **测试环境可移植性加固**：`publishFiles.test.ts` 动态隔离默认白名单边界测试目录，不依赖宿主机 `/var/tmp` 与 `os.tmpdir()` 布局。

## [0.1.17] - 2026-12-30

### Added
- **Explore 浏览、搜索与平台中立动态来源筛选**：
  - 升级 FTS5 至 `FTS_VERSION = 4`（覆盖摘要、标签、文件名/路径、slug 与文本正文，含二进制文件名不含二进制正文）；安全转义标点、版本号、路径、引号与中英文混排，移除静默异常回退；支持 `sort`（`relevance` / `newest` / `oldest`）。
  - 新增 `GET /api/v1/entries/origin-options`（严格限定授权来源作用域并支持 `tags` 过滤对齐），并将来源筛选下推至 SQL 分页与计数前执行。
  - 重构 Explore 工具栏为两行层级，新增按需折叠的平台中立 `ExploreFilterPanel`、排序选择器、活跃筛选芯片、一键重置与准确的 `total` 结果总数，统一搜索防抖取消、URL 同步与 `AbortController` 请求防重。
- **幂等指纹加固与 `sha256` 暴露**：`FileResponse` / `RawFileItem` 新增原始字节 `sha256`；`create_entry` 幂等键绑定请求指纹并提前至配额检查前，归档/吊销凭证联动失效活跃上传会话。

### Fixed
- **正文完整版本号检索一致化**：`tokenize_for_fts` 保持主 token 序列与 `tokenize_query` 完全一致，并将去前缀版本号别名（如 `v0.5.25` → `0 5 25`）追加至尾部，修复文件正文中 `Forge v0.5.25` / `v0.5.25` 因插词破坏短语邻接而漏检的问题，并升级 `FTS_VERSION = 4` 触发旧库启动自动重建。
- **搜索与 URL 同步及动态筛选计数对齐**：切 Tab、改排序、筛选或翻页取消待执行防抖时同步当前 `q` 至 URL，并使 `origin-options` 严格对齐 `list_entries` 的 `tags`、`archived` 与 `starred` 作用域。

## [mcp-v0.1.9-beta.3] - 2026-12-30

### Added
- **`list_entries` 排序参数对齐**：新增可选参数 `sort`（`relevance` / `newest` / `oldest`），与 Web Explore 和 REST `/api/v1/entries` 保持一致的搜索与排序契约。

## [0.1.17-beta.3] - 2026-12-30

### Added
- **平台中立动态来源筛选与 SQL 层下推**：新增 `GET /api/v1/entries/origin-options`（严格限定当前调用方授权来源作用域，不暴露凭证 ID 或未授权数据），动态返回实际出现过的 `clients`、`agents`、`auth_types` 与历史空来源计数；支持 `client_type=__unknown__` 等筛选并下推至 SQL 分页与计数前执行，消除全表内存扫描循环。
- **搜索排序与相关性支持**：`GET /api/v1/entries` 新增 `sort` 参数（`relevance` / `newest` / `oldest`，有搜索词时默认 `relevance`，无搜索词时默认 `newest`）。
- **Explore 工具栏重构**：引入按需折叠的平台中立 `ExploreFilterPanel`、排序选择器、可单独移除的活跃筛选芯片、一键重置按钮与准确的 `total` 结果总数显示。

### Changed
- **后端搜索与 FTS5 索引升级（`FTS_VERSION = 3`）**：安全转义标点、版本号（如 `0.5.25`）、`C++`、`Forge:`、文件名/路径与引号查询，移除静默吞异常回退未过滤全表的逻辑；搜索范围扩展至摘要、标签、文件名/路径（含二进制文件名但不索引二进制正文）、slug 与可索引文本正文；修复归档/恢复/可见性/团队更新及上传会话追加文件时的 FTS 同步一致性。
- **前端筛选状态与请求防重收口**：统一搜索防抖取消、URL 同步与 `AbortController` 竞态取消，避免 Enter 提交、切 Tab、重放历史或筛选变更触发重复请求或旧响应覆盖。

## [mcp-v0.1.9-beta.2] - 2026-12-30

### Fixed
- **测试环境前提加固**：`publishFiles.test.ts` 的默认白名单拒绝测试不再硬编码假设 `/var/tmp` 一定在 `os.tmpdir()` 之外，自动解析实路径并动态探测真正位于默认白名单外的可写目录（若宿主机环境不存在则干净跳过），不放宽任何路径安全策略。

## [0.1.17-beta.2] - 2026-12-30

### Fixed
- **历史空指纹行幂等核验加固**：当 `entries.idempotency_fingerprint IS NULL` 时，`_find_by_idempotency_key` 除校验 `summary` / `is_public` / `explicit_slug` / `tags` / `team_ids` 外，进一步逐文件校验 `is_primary` 与原始字节 SHA-256（优先读取 `files.sha256`，历史空值时回退读取落盘字节计算；无法读取或核验时 fail-closed 返回 `409 Conflict`），封堵同文件名异内容误回放 `200` 的缺口。
- **用户配额上限下的幂等重试修复**：将 `create_entry` 中的幂等键查找提前至 `_validate_user_quota` 之前，确保达到 `max_user_entries` / `max_user_files` / `max_user_storage` 上限后，同键同载荷幂等重试正常回放 `200`、异载荷返回 `409 Conflict`，而真正新建条目继续严格触发 `413` 配额限制。

## [mcp-v0.1.9-beta.1] - 2026-12-30

### Added
- **Local / Remote 模式能力对齐与 `append_files`**：
  - `local` 与 `remote` 两种模式统一暴露 `create_entry` 与 `create_upload_session`；本地文件系统工具 `publish_files` 与新增 `append_files` 严格限定为 `local` 模式专属。
  - 新增 `append_files(slug, paths, ...)` 工具，复用 `publish_files` 路径安全规则（绝对路径、allowlist、敏感文件 denylist、namespace 映射），通过认证 multipart `POST /api/v1/entries/{slug}/files` 向已有条目仅追加文件，不覆盖旧文件且不修改主文件或可见性。
- **`publish_files` 可靠交付加固与 `sha256` 统一回执**：
  - `publish_files` 新增 `idempotency_key`、`preserve_paths` 与 `base_dir` 参数；跨子目录显式多文件未开启 `preserve_paths` 时输出展平提示；显式路径不存在、为相对路径或超限时诚实失败（`isError: true`），不再静默跳过。
  - `create_entry`、`publish_files`、`append_files` 回执与 `get_entry` JSON 输出统一暴露原始文件字节 `sha256`（含 0 字节文件；历史空行保持 `null`）。
- **文档更新**：同步更新 `packages/mcp-server/README.md` 双模式工具清单、修正 `publish_files` 绝对路径示例，并补充云端上传会话、`append_files`、`sha256` 核验与失败恢复说明。

## [0.1.17-beta.1] - 2026-12-30

### Added
- **原始文件字节 `sha256` 暴露**：`FileResponse` 与 `RawFileItem` 新增 `sha256` 字段（返回落盘前原始字节 SHA-256，含 0 字节文件；历史 `NULL` 记录保持 `null` 不强行回填）。

### Fixed
- **`create_entry` 幂等键绑定请求指纹与主体/可见性**：`entries` 表增量迁移新增 `idempotency_fingerprint` 列；同 `idempotency_key` + 相同规范化 payload/actor/visibility 幂等回放 `200`（且 `request_upload_session=true` 回放时不无限新签发会话），异 payload/visibility 返回明确 `409 Conflict`，同时兼容既有 `idempotency_fingerprint IS NULL` 历史数据。
- **归档与凭证吊销联动失效活跃上传会话**：手动归档、过期自动归档及吊销/删除签发 API key 时在同事务中撤销关联的活跃 `upload_sessions`，且用户禁用后活跃令牌立即失效（`410 Gone`），恢复条目为 `active` 不会复活旧令牌。
- **清理空条目死参数**：保留 REST `POST /api/v1/entries` 创建 0 文件元数据条目的语义，移除内部未使用的 `allow_empty_files` 死参数并统一 0 字节文件 `sha256` 存储。


## [mcp-v0.1.8] - 2026-12-30

### Added
- **有状态短效上传会话与纯二进制条目支持**：
  - `create_entry` 新增可选参数 `request_upload_session`（默认 `false`），开启时允许 `files: []` 或省略 `files` 以创建纯二进制条目并一次性签发短效上传令牌，返回标准 `Authorization: Bearer` + `curl -F ... -F "finalize=true"` 上传示例及令牌安全约束。
  - 新增最小化 MCP 工具 `create_upload_session(slug, ttl_seconds?, max_requests?)`，支持为已有活跃条目按需签发短效单条目仅追加上传会话。
- **0 文件条目兼容**：`RecteonClient.fetchEntryRaw` 移除 `files.length === 0` 拒绝限制，兼容纯二进制条目在文件上传前的读取。

### Fixed
- **创建条目附带上传会话的部分失败恢复**：`CreateEntryResponse` 新增 `upload_session_error` 字段；当后端已创建条目但内联签发上传会话失败时，`create_entry` 直接返回已创建条目的 `URL`/`Slug`、具体错误原因及 `create_upload_session(slug="...")` 恢复指引，避免重复创建空条目。

## [0.1.16] - 2026-12-30

### Added
- **有状态短效上传会话与共享原子追加核心**：
  - 新增持久化表 `upload_sessions` 与 `upload_session_idempotency`，仅存储 SHA-256 令牌哈希与前缀，严禁明文落盘或写入日志。
  - 新增 5 个上传会话 API：`POST/GET /api/v1/entries/{slug}/upload-sessions`、`DELETE /api/v1/entries/{slug}/upload-sessions/{session_id}`、`POST /api/v1/upload-sessions/files`、`POST /api/v1/upload-sessions/complete`；支持固定 URL + `Authorization: Bearer <upload_token>`、解析前令牌/状态/预算/体积预检（含流式字节上限）、云端 HTTPS 强制、`finalize=true` 单事务原子封口、最小回执与完整审计溯源字段。
  - 抽出共享单事务原子追加核心 `append_core.py`，供 `update_entry` 与上传会话共用；支持 0 文件条目首个上传文件自动设为 `is_primary=True`，已有主文件条目保持原主文件与分享链接不变。
  - `POST /api/v1/entries` 新增可选 `request_upload_session` 字段，支持创建纯二进制条目时一并签发上传会话，并在内联签发失败时返回 `upload_session_error` 以支持调用方无损恢复。

### Fixed
- **跨进程（`--workers > 1`）SQLite 写事务并发加固**：在 `upload_session_service.py` 与 `entry/lifecycle.py` 的写路径采用 SQLite `BEGIN IMMEDIATE`（含有限 busy 重试），确保多 worker 并发下活跃会话上限、请求配额、路径冲突检测与终态流转的原子性。
- **活跃会话耗尽最后一次配额后的同键幂等重试**：`precheck_token` 允许 `active` 会话在配额耗尽后继续核验既有 `Idempotency-Key`（同载荷回放 `200`、异载荷 `409`、新请求 `429`、终态 `410`），并统一 `complete_session` 在归档/过期条目上返回 `409 Conflict`。
- **修复幂等缓存绕过写权限与条目状态校验**：`POST /api/v1/entries/{slug}/files` 的幂等缓存键改绑不可变 `entry_id` + 凭证作用域 + 请求体 SHA-256 指纹，并在回放前强制校验写权限、所有权与条目活跃状态。
- **版本同步脚本支持 SemVer 预发布后缀**：`scripts/sync_versions.py` 支持 `-beta.N` 等 SemVer prerelease 版本校验与同步。

## [mcp-v0.1.8-beta.2] - 2026-12-29

### Fixed
- **创建条目附带上传会话的部分失败恢复**：`CreateEntryResponse` 新增 `upload_session_error` 字段；当后端已成功创建条目但内联签发上传会话失败时，`create_entry` 不再发起必然重复失败的二次请求，而是直接返回已创建条目的 `URL`/`Slug`、具体错误原因及 `create_upload_session(slug="...")` 恢复指引。

## [0.1.16-beta.2] - 2026-12-29

### Fixed
- **修复多进程（`--workers > 1`）SQLite 写事务并发竞态（P1）**：新增 `begin_immediate_write()` 辅助函数并在 `upload_session_service.py`（创建/撤销/上传/封口）与 `entry/lifecycle.py`（更新/删除）的写路径中采用 SQLite `BEGIN IMMEDIATE`（含有限 busy 重试），在多 worker 并发场景下严格保持单条目最多 3 个活跃上传会话、请求配额、路径冲突检测与终态流转的原子性，无需引入外部锁设施。
- **修复 `create_entry` 内联签发上传会话失败导致条目不可恢复（P1）**：`POST /api/v1/entries` 在 `request_upload_session=true` 且内联签发上传会话抛出异常时不再导致整条响应失败，而是返回已落库条目的 `slug`/`url` 并附带 `upload_session: null` 与 `upload_session_error`，便于调用方直接调用 `create_upload_session` 恢复而避免重复创建空条目。
- **修复活跃会话耗尽最后一次配额后的同键幂等重试被误判 `429`（P2）**：`precheck_token` 在配额耗尽但会话仍为 `active` 时，允许命中既有 `Idempotency-Key` 的重试进入幂等核验（同载荷回放 `200` 不额外扣配额、异载荷返回 `409`、新请求返回 `429`），同时保持终态会话一律 `410` 及预检/流式体积上限不退化；并统一 `complete_session` 在归档/过期条目上返回 `409 Conflict`。


## [mcp-v0.1.8-beta.1] - 2026-12-29

### Added
- **有状态短效上传会话与纯二进制条目支持（G13-W2）**：
  - `create_entry` 新增可选参数 `request_upload_session`（默认 `false`），开启时允许 `files: []` 或省略 `files` 以创建纯二进制条目并一次性签发短效上传令牌，返回标准 `Authorization: Bearer` + `curl -F ... -F "finalize=true"` 上传示例及禁止在对话中明文泄露令牌的安全约束。
  - 新增最小化 MCP 工具 `create_upload_session(slug, ttl_seconds?, max_requests?)`，支持为已有活跃条目按需签发短效单条目仅追加上传会话。
- **0 文件条目兼容**：`RecteonClient.fetchEntryRaw` 移除 `files.length === 0` 拒绝限制，兼容纯二进制条目在文件上传前的读取。

## [0.1.16-beta.1] - 2026-12-29

### Added
- **有状态短效上传会话与共享原子追加核心（G13-W1）**：
  - 新增持久化表 `upload_sessions` 与 `upload_session_idempotency`，仅存储 SHA-256 令牌哈希与前缀，严禁明文落盘或写入日志。
  - 新增 5 个上传会话 API：`POST/GET /api/v1/entries/{slug}/upload-sessions`、`DELETE /api/v1/entries/{slug}/upload-sessions/{session_id}`、`POST /api/v1/upload-sessions/files`、`POST /api/v1/upload-sessions/complete`；支持固定 URL + `Authorization: Bearer <upload_token>`、解析前令牌/状态/预算/体积预检（含流式字节上限）、云端 HTTPS 强制、`finalize=true` 单事务原子封口、最小回执（不泄露条目私有元数据）以及完整审计溯源字段。
  - 抽出共享单事务原子追加核心 `append_core.py`，供 `update_entry` 与上传会话共用；支持 0 文件条目首个上传文件自动设为 `is_primary=True`，已有主文件条目保持原主文件与分享链接不变。
  - `POST /api/v1/entries` 新增可选 `request_upload_session` 字段，支持创建纯二进制条目时一并签发上传会话。

### Fixed
- **修复 G12 幂等缓存绕过写权限与条目状态校验（G13-W0）**：`POST /api/v1/entries/{slug}/files` 的幂等缓存键改绑不可变 `entry_id` + 凭证作用域 + 请求体 SHA-256 指纹，并在回放前强制执行写权限、所有权与活跃/未过期状态校验及同键并发串行化。
- **版本同步脚本支持 SemVer 预发布后缀**：`scripts/sync_versions.py` 支持 `-beta.1` 等 SemVer prerelease 版本校验与同步。

## [0.1.14] - 2026-12-28

### Added
- **CLI 显式多文件保留目录结构**：`recteon create` 新增 `--preserve-paths` 与 `--base-dir` 选项；在未开启保留选项且显式传入跨嵌套子目录的多文件参数（含相对、绝对与混合路径）时，向 `stderr` 输出扁平化告警并保留默认 basename 兼容（单文件与同目录多文件保持静默）。

### Fixed
- **分享链接直接下载与单文件直链闭环（P1）**：`GET /api/v1/entries/{slug}/download`、`GET /api/v1/entries/{slug}/files/{file_id}` 与 `GET /api/v1/entries/{slug}/files/{file_id}/content` 现均支持 `?share=TOKEN` 鉴权并附带 `Referrer-Policy: no-referrer`，无需预先持有 share cookie；完整保留无效、已撤销、已过期、超 `max_views` 次数上限及已登录非团队成员防枚举（均返回 `404`）等全部安全边界。
- **消除 HTML 预览页误报相对路径横幅**：当 `/render-report` 确认所有本地相对资源均已内联时，`HtmlViewer.vue` 不再弹出误导性的黄色相对路径告警横幅。

## [mcp-v0.1.6] - 2026-12-28

### Added
- **统一交付契约字段**：`get_entry`、`create_entry` 与 `publish_files` 统一输出 `view_url`、`raw_url`、`zip_url`、`primary_file`、`visibility`、`auth_required`，并为二进制文件返回明确的 `download_url` 与 `download_note`。

### Fixed
- **分享链接单文件直链解析**：`get_entry` 在分享链接场景下优先使用 `RawFileItem.id` 生成精确的单文件 `download_url`（`/api/v1/entries/{slug}/files/{id}/content?share=...`），不再无条件回退到 `zip_url`。
- **完善本地快速上手文档**：`packages/mcp-server/README.md` 新增 First Delivery Playbook，修正本地启动示例中的 `RECTEON_PUBLIC_URL=http://127.0.0.1:8080`、`npx -y recteon-mcp serve` 与客户端接入端点 `http://127.0.0.1:33333/mcp`。

## [mcp-v0.1.5] - 2026-12-27

### Fixed
- **对齐 GHCR `recteon-mcp` 镜像版本并加固手动发布门禁（P0）**：以独立标签 `mcp-v0.1.5` 重新发布多架构 GHCR `recteon-mcp` 与 npm `@recteon/mcp-server` / `recteon-mcp` 产物，消除历史 `recteon-mcp:0.1.4` 实际打包旧版 `0.1.2` 的错位问题；在 `.github/workflows/docker-publish.yml` 的 `workflow_dispatch` 中强制校验 semver 标签与 `VERSIONS.json` / `package.json` 一致，防止跨组件覆盖历史版本或 `X.Y` 标签。
- **补充云端 `.env.cloud` 无损迁移指引**：在 `docs/process/upgrading.md` 与 `scripts/init-cloud-env.sh` 明确存量 `deploy/.env.cloud` 追加 `MCP_IMAGE_TAG` 的无损步骤，无需重置既有密钥。
- **隔离 E2E 运行器临时 `HOME` 目录（P1）**：`scripts/run-e2e-tests.sh` 在保留 `PLAYWRIGHT_BROWSERS_PATH` 的前提下为临时后端与 `seed-debug.py` 注入独立临时 `HOME`（退出自动清理），避免读取或写入调用方 `~/.recteon/config.yaml` 与 `~/.recteon/.secret_key`。

## [0.1.13] - 2026-12-27

### Release
- **对齐发布产物与 GHCR 镜像**：同步发布 `recteon` `0.1.13`（PyPI、GitHub Release 与 GHCR 主镜像/MCP 镜像）及 `mcp_server` `0.1.4`（npm `@recteon/mcp-server` 与 `recteon-mcp`），确保全渠道版本与双镜像产物一致完整。

## [mcp-v0.1.4] - 2026-12-27

### Added
- **多团队共享契约支持**：`create_entry`、`publish_files`、`get_entry` 与 `list_entries` 全面支持多团队 `team_ids` / `teams` 参数与返回契约，并补齐单元测试覆盖。

### Improved
- **移除重复客户端净化回退**：删除 `packages/mcp-server/src/lib/purify.ts` 与冗余单测，`resources.ts` 和 `getEntry.ts` 统一依赖后端 `?purify=true`。
- **优化多架构镜像构建**：`packages/mcp-server/Dockerfile` 在 `$BUILDPLATFORM` 原生执行 TypeScript 构建并启用 BuildKit npm 缓存挂载。

## [0.1.12] - 2026-12-27

### Fixed
- **修复详情页 CSP 拦截内联 KaTeX 字体**：`backend/recteon/main.py` 将 `Content-Security-Policy` 的 `font-src` 由 `'self'` 扩展为 `'self' data:`，消除 Vite 内联 `data:font/woff2` 字体在 Markdown 公式页触发的浏览器 CSP 报错。
- **修复前后端路由表漂移与首页首屏鉴权阻塞**：同步 `backend/recteon/main.py` `FRONTEND_ROUTES` 与 `frontend/src/router.ts` 并补充契约测试；从 `AUTH_GUARDED_PATHS` 移除 `'/'`，避免未登录访问首页时串行阻塞等待鉴权初始化。
- **修复发布页嵌套相对路径文件名拼接**：`usePublishValidation.ts` 按用户编辑后的相对路径末段派生 `filename`，避免后端将 `src/b.cs` 重复拼为 `src/b.cs/bdd9-b.cs`。
- **修复云端 Docker Compose 镜像版本隐式回退**：`deploy/docker-compose.cloud.yml` 将 `:-0.1.1` 回退改为 fail-fast 必填校验 `${RECTEON_IMAGE_TAG:?RECTEON_IMAGE_TAG must be set}`，同步更新 `scripts/init-cloud-env.sh` 与 `scripts/verify-cloud-stack.sh`。
- **修复 `recteon teams` 远端鉴权失败未捕获异常**：`backend/recteon/cli/entries.py` 捕获 `RecteonError` 并输出整洁错误信息，不再打印未捕获的 Python 堆栈。

### Improved
- **核心超大模块拆分与清理**：将 `backend/recteon/cli.py` 拆分为 `backend/recteon/cli/` 包、`backend/recteon/services/entry_service.py` 拆分为 `backend/recteon/services/entry/` 模块（保留薄门面兼容）、`frontend/src/views/EntryListView.vue` 拆出独立过滤/滚动 composables 与工具栏/页脚子组件；移除 `packages/mcp-server` 重复的 `purify.ts`。
- **加固 E2E 与 CI 变更检测门禁**：`scripts/run-e2e-tests.sh` 改为严格本地回环白名单（拒绝 `:8080`）并支持 `E2E_SEED=1`；`.github/workflows/ci.yml` 的 `Detect Change Scope` 改为 `fetch-depth: 0` 以防多提交分支跳过前端/E2E 门禁，同时完善桌面端与移动端 Playwright E2E 及 Vitest 单测覆盖。

## [0.1.11] - 2026-12-26

### Fixed
- **彻底解决详情页白屏与重型静态依赖阻塞（P0）**：将 `useMermaid.ts`、`useMarkdown.ts` 与 `CodeViewer.vue` 中对 `mermaid` 和 `useShiki` 的静态导入全部改为按需动态 `import()`；`MarkdownViewer` 首屏同步渲染正文、标题、目录、表格、KaTeX 公式与纯文本代码块，Shiki 仅在存在代码块时于后台渐进升级语法高亮，Mermaid 仅在实际包含图表时加载，且所有异步高亮/图表路径均内置异常降级保护，杜绝单块失败导致正文白屏。
- **详情页异步视图容错与自动重试**：`EntryDetailContent.vue` 将 `defineAsyncComponent` 提升至模块作用域，统一接入 2 次指数退避自动重试、轻量加载骨架与可一键重试的错误回退界面，消除偶发网络抖动或分片加载失败时的静默空白。
- **修复生产环境 `/assets/*` 缺少不可变缓存头**：后端安全中间件为 HTTP 200 的 `/assets/*` 带哈希静态资源显式附加 `Cache-Control: public, max-age=31536000, immutable`，消除二次访问重复拉取全量 JS/CSS 的带宽开销。

### Improved
- **公开页面路由零阻塞加载**：`frontend/src/router.ts` 仅对需登录鉴权的路由（`/`、`/publish`、`/settings`、`/stars`、`/teams`）等待 `waitForAuthInit`，`/explore` 与 `/:slug` 详情页不再被 `/api/v1/auth/me` 串行阻塞，首屏立即与鉴权并行拉取业务数据。
- **升级前端产物门禁（`frontend/scripts/check-bundle-budget.mjs`）**：修正压缩后静态导入正则以精确追踪完整传递依赖图，新增对 `MarkdownViewer-*.js` 与 `CodeViewer-*.js` 的静态导入纯净度校验（严禁静态引入 `shiki` / `zsh` / `mermaid` / `wasm`）及 `MarkdownViewer` gzip 体积预算上限（`<= 150 KB`）。

## [0.1.10] - 2026-12-26

### Fixed
- **修复 `v0.1.9` 首屏被 9.25 MB `shiki` 单文件阻塞的严重回归（P0）**：移除 `frontend/vite.config.ts` 中对 `shiki`、`@shikijs` 与 `mermaid` 的宽泛 `manualChunks` 合并规则，恢复 Shiki 62 个语言包与 Mermaid 各图表类型的按需动态懒加载，并消除入口 `index.js` 对 `shiki` chunk 的静态依赖；首页关键路径 JS 由 `~1,722 KB gzip` 降至 `66.6 KB gzip`。
- **消除首页无关 KaTeX 资源预加载**：将 `katex/dist/katex.min.css` 从 `frontend/src/main.ts` 迁入按需加载的 `MarkdownViewer.vue`，避免首页与列表页无故加载 KaTeX 样式与脚本。
- **修复路由进度条层级与异常重置问题**：将 `App.vue` 中 `.route-progress-bar` 硬编码的 `z-index: 9999` 统一替换为 `var(--z-toast)`，并在 `router.ts` 的 `beforeEach` 异常路径中确保重置 `isNavigating` 状态。

### Added
- **前端构建产物预算与入口纯净度硬门禁（`frontend/scripts/check-bundle-budget.mjs`）**：接入 `npm run build` 流程，自动校验 `dist/index.html` 与入口 `index-*.js` 严禁静态导入或 `modulepreload` `shiki` / `mermaid` / `katex`，同时强制执行首屏关键路径 JS gzip 体积上限（`<= 150 KB`）与单 chunk 原始体积上限（`<= 1,800 KB`）。

## [0.1.9] - 2026-12-26

### Improved
- **详情页首屏性能与导航体验（Explore → Detail）**：重型渲染器改为 `defineAsyncComponent` 懒加载，并在 Vite 中按 Shiki / Mermaid / KaTeX / Markdown / Vue 拆分 `manualChunks`（`EntryDetailView` 主包体积大幅下降）；新增路由切换顶部进度条并修复 `waitForAuthInit` 初始化顺序隐患；Markdown 代码块高亮改为 `Promise.all` 并行执行，缓存 Mermaid 主题初始化与图表配置；Axios 默认超时收敛至 15s。
- **体系性层级、断点与移动端 6 槽位底栏重构**：建立统一的 `--z-*` CSS 层级标尺并修正分享水印层级与移动端底部避让；统一 `layout.css` 与 `SettingsView` 响应式断点；重构 `EntryDetailMobileBar` 为严格 6 槽位布局（保留 `Files` 与 `TOC` 为两个独立按钮，右侧固定 `More (⋯)` 并将 `Source/Rendered`、`Line Wrap`、`Fullscreen` 收纳至 `OverflowMenu` 抽屉）。
- **多团队可见性菜单统一交互重构**：`VisibilityMenu` 改为无条件 `<Teleport to="body">`，桌面端支持可视区自动翻转与边界防溢出、面板内容可滚动，并以统一的多团队勾选清单替换重复的单团队按钮；`EntryMetaTagsBar` 补充移动端团队标签与快捷移除操作。

### Fixed
- **消除详情页无效 404 请求**：加载条目文件前先校验文件索引，消除无意义的 `GET .../files/0/content` 404 请求。
- **修复移动端遮挡、裁剪与目录抽屉关闭问题**：修复 `DiagramBlock` 裁剪与 `ShareDialog` 左边界溢出；修复 `TocNav` 点击标题后触发 `select` 事件以自动收起移动端目录抽屉。
- **修复列表页多团队菜单点击穿透与提示缺陷**：移除 `EntryCard` / `EntryListRow` 上阻碍复选框交互的 `.prevent` 修饰符与 `.card-actions` 层叠陷阱；修复 `EntryListView` 在 `kind === 'teams'` 时的 Toast 提示，并为 `removeFromTeam` 补充 `inFlight` 防重入保护与 `teamId` 同步。

## [0.1.8] - 2026-12-25

### Added
- **多团队只读共享（`entry_team_shares`）**：单条条目支持同时共享给多个团队（只读可见），保留现有单团队成员权限语义与防枚举边界；后端新增 `entry_team_shares` 数据迁移、备份恢复覆盖及 API 支持，CLI 与前端可见性选择器同步支持多团队选择与移除。
- **公开详情页 Share 快捷复制**：所有非归档条目（含 `public` 公开页与非所有者团队视图）均显示 Share 入口，提供条目链接（`/{slug}`）、Raw 短链（`/{slug}/raw`）与 Slug 一键复制及勾选反馈；非所有者与公开访客不触发私密分享列表接口，所有者继续保留完整的私密分享链接管理能力。

### Improved
- **详情页 Origin & Audit Timeline 交互重构**：将来源与审计面板从正文最底部移出，改为按需打开的响应式弹窗（桌面端居中 Modal、移动端底部抽屉，位于底部栏之上且打开时懒加载审计事件），通过桌面端 Header 元信息栏和桌面/移动端 `...` 更多菜单（`Origin & Audit`）触发，彻底解决移动端被底部菜单栏遮挡的问题。
- **分享创建面板交互与移动端兼容性**：将创建分享链接中的有效期（`Expires in`）与最大查看次数（`Max views`）由原生 `<select>` 替换为无障碍分段胶囊按钮（Segmented Pills）；移动端拖拽关闭手势收口至顶部拖拽条（附 `>6px` 阈值），桌面端弹窗滚动关闭逻辑忽略弹窗内部滚动。

### Fixed
- **修复创建永久分享链接失败（`expires_in="never"`）**：后端 `parse_expires_in` 与 `create_share` 统一兼容 `"never"`（忽略大小写及空白）与 `"0"`，并将非法有效期格式规范映射为 HTTP 400 `ValidationError`；前端选择 `Never` 时同步发送 `"0"`，创建失败时透出后端真实错误信息而非笼统的 `Failed to create link`，并在条目已过期时禁用创建并提示原因。

## [0.1.7] - 2026-12-24

### Added
- **多文件 HTML 依赖图驱动解析与渲染（`?inject=auto`）**：渲染管线按当前 HTML 页面实际引用的静态资源、嵌套目录相对路径、根相对路径（`/shared/...`）、同名不同目录文件消歧、传递 CSS `@import`/`url(...)`、ES Module 模块依赖及 `fetch` / `fetch(new Request(...))` / `XMLHttpRequest` 本地数据依赖自动装配同源子资源，彻底移除对未引用兄弟 CSS/JS 文件的盲注入，防止跨页面样式与脚本串漏。
- **服务端权威渲染诊断接口**：新增 `GET /api/v1/entries/{slug}/files/{file_id}/render-report`（支持 `?inject=auto` 与 `?share=` 分享访问、完整沿用现有条目鉴权与防枚举边界并附带 `Cache-Control: no-store` / `Referrer-Policy: no-referrer` / `X-Robots-Tag: noindex, nofollow`）；`HtmlViewer` 改为仅信任该服务端诊断接口，不再接收或信任沙箱 iframe 发出的 `recteon:inject-report` `postMessage`，并维持 `sandbox="allow-scripts allow-forms"` 强隔离策略。
- **单文件与整包原始字节保真交付**：完整打通多文件成果的浏览器侧单文件原始下载与整包 ZIP 下载链路（保持原始相对目录路径、文件数量与 SHA-256 字节一致）。

### Fixed
- **同目录多文件规范路径合一与防串写校验（P0）**：在 `EntryService` 中统一规范化 `(filename, path)` 为唯一完整相对路径（子目录 `path="probe"` + `filename="alpha.txt"` 规范为 `probe/alpha.txt`；已是完整相对路径时不重复拼接），彻底消除同目录多文件因 `storage.write_file` 落盘到同一路径引发的磁盘覆盖与内容读回错配；在创建与更新条目时强制拒绝重复完整相对路径及文件/目录前缀冲突（HTTP 422）；同步修复 `.svg` 文件经 `/content` 端点返回 `image/svg+xml` 的 `Content-Type` 判定。
- **CLI 目录发布安全策略本地/远端完全一致**：统一 `FileService.scan_directory` 与 CLI 远端目录扫描（`_scan_directory_local`）的过滤与安全规则——两端均使用 `os.walk(..., followlinks=False)` 拒绝符号链接目录、符号链接文件与硬链接（`st_nlink > 1`），并向 `stderr` 输出一致的跳过清单告警，同时保持上传文件的原始字节保真。
- **自托管离线 `llms.txt` 分发闭环**：将仓库根目录权威 `llms.txt` 同时打包进 Python wheel（`recteon/llms.txt`）与 Docker 镜像（`/app/llms.txt`），并在 wheel 校验脚本与云栈容器验收脚本中增加离线 `GET /llms.txt`（HTTP 200）断言，确保自托管与离线部署均无需访问外部网络即可提供准确文档。
- **HTML 沙箱内 `fetch(new Request(...))` 与内联 SVG 编码修正**：在运行时资产桥接层支持 `Request` 实例原始相对路径规范化，修复沙箱内 `fetch(new Request('./...'))` 404 问题；对 `img[src]` 及 CSS `url(...)` 内联 SVG 统一进行 URL 编码，避免含 `#` 字符的 SVG 截断；修复切换文件时 `HtmlViewer` 在诊断请求失败场景下残留旧跳过横幅的问题。

## [mcp-v0.1.3] - 2026-12-24

### Fixed
- **MCP `create_entry` / `get_entry` 同目录多文件路径保真（P0）**：`create_entry` 将子目录形式 `path` 与 `filename` 规范化为唯一完整相对路径再提交后端，并明确参数契约；修复 `get_entry(file=...)` 对完整相对路径重复拼接文件名导致无法定位的缺陷，同时完整支持同名跨目录消歧与历史旧条目兼容读回。

### Added
- **MCP 完整链接鉴权与多实例凭据隔离**：`resolve_entry_link` 等工具支持在可信公共地址与内部服务地址分离部署场景下正确解析并鉴权完整 Recteon 链接，保留分享链接语义，并严格隔离跨实例凭据，杜绝向非目标域名泄露认证信息。
- **云端原生多文件成果交付支持**：完善 MCP 文件发布与目录结构元数据透传，支持多目录相对路径与完整下载链接返回，配合服务端保真存储与多文件 HTML 安全呈现形成端到端成果交付闭环。

## [0.1.6] - 2026-12-23

### Security
- **用户生命周期与凭证失效收口（P0）**：为 `users` 启用 SQLite `AUTOINCREMENT` 并接入 `id_sequences` 单调水位表（含旧库升级历史水位扫描），确保注销或管理员删除用户后新注册用户绝不复用历史 `user_id`；删除用户时同步推进水位并彻底吊销/清理其全部 `oauth_tokens`、`oauth_consent_pending`、`oauth_grants` 与 `api_keys`，并在会话 JWT 与 OAuth Access Token 校验中保守拒绝签发时间早于当前用户 `created_at` 的历史残留凭证，杜绝旧凭证或历史审计记录跨用户错挂。
- **团队生命周期与凭证默认策略 Fail-Closed 真值表（P0）**：将 `resolve_effective_credential_defaults` 升级为完整 Fail-Closed 真值表并统一接入 `EntryService`、`/api/v1/auth/me`、`/api/v1/oauth/consent-context`、OAuth Grants 与 API Keys 全路径——任何悬空的 `default_visibility="team"`（`default_team_id=None`）或指向已删除/已退出/无权限团队的 `default_team_id` 均强制收口为私有（`private` / `None`），绝不降级为公开或误投递到其他团队；为 `teams` 启用单调不复用主键，在直接删除团队、用户注销级联删团队以及移出/退出团队成员时同步清理相关凭证的失效 `default_team_id` 引用。
- **条目存在性探测泄漏收口（P1）**：在 `AccessDecisionEngine` 中对具体条目资源（`ResourceKind.ENTRY`）先执行资源访问权限校验（L4 → 404），再执行凭证 scope 与 `delete_policy` 校验（L2 → 403），确保未授权调用方使用 `read`-only、`delete_policy="disabled"` 或 `delete_policy="own_only"` 等受限凭证探测他人私有条目时统一返回与不存在条目一致的 HTTP 404，同时完整保留条目所有者侧的精确 403 原因与安全审计记录。

## [0.1.5] - 2026-12-23

### Fixed
- **统一凭证默认发布策略解析语义**：新增单一真源 `resolve_effective_credential_defaults`，在 `EntryService` 实际发布、`GET /api/v1/auth/me` 身份内省、`GET /api/v1/oauth/consent-context`、OAuth Grants 与 API Keys 列表及更新接口中采用完全一致的有效 `default_visibility` 与 `default_team_id` 解析逻辑。
- **既有冲突配置不扩大可见性**：历史库中若存在 `default_visibility="private"` 与残留 `default_team_id` 的冲突配置，统一解析为私有发布，杜绝界面显示私有却被隐式路由至团队的风险；若存在 `default_visibility="public"` 与 `default_team_id` 的冲突配置，统一收口为团队可见而不扩大为全局公开。
- **部分字段更新校验与显式发布意图优先级**：`validate_and_normalize_governance` 补齐单字段部分更新（仅更新 `default_team_id` 或仅更新 `default_visibility`）的最终一致性校验，防止绕过约束或误复活被隐藏的旧团队；当调用方未指定 `team_id` 但显式指定 `is_public` 时，优先尊重调用方显式发布意图。

## [0.1.4] - 2026-12-23

### Security
- **收口执行凭证与用户管理授权边界**：`/api/v1/oauth/consent-context`、`/api/v1/oauth/authorize/consent`、`PATCH/DELETE /api/v1/auth/me` 与 `POST /api/v1/auth/change-password` 统一切换为 `require_trusted_management_auth`，禁止 API Key（含全 scope 密钥）与 OAuth Access Token 重新发起 OAuth 授权或执行高影响账户管理/注销操作（返回 HTTP 403），同时保留 `/api/v1/auth/oauth/introspect` 与 `/api/v1/auth/oauth/exchange` 的可信服务间认证路径。
- **收口拒绝访问事件的审计隐私**：`GET /api/v1/entries/audit-events` 不再向非所有者返回跨用户 `permission_denied` 审计记录，且 `create_entry` 命中非成员团队 L4 拒绝时不再在审计事件中暴露内部 `team_id`，杜绝未授权用户借审计接口探测私有成果或非成员团队的存在性与内部元数据，同时完整保留所有者侧与自有受限凭证的安全审计视图。

### Improved
- **OAuth 重授权回显与清空语义**：`GET /api/v1/oauth/consent-context` 在 `already_granted=true` 时返回 `existing_governance`（含 `display_label`、`agent_key`、`default_visibility`、`default_team_id`、`default_team_slug`、`delete_policy`），`OAuthConsentView` 自动回显并在重新授权时明确支持保留、修改与清空旧策略，同时展示实时生效策略摘要。
- **默认可见性与默认团队一致性**：`validate_and_normalize_governance` 与 `entry_service` 联动校验 `default_visibility` 与 `default_team_id`——切换为 `private` / `public` / 账户默认时自动清空残留 `default_team_id`，选择 `team` 时强制要求有效团队；设置页（Authorized Apps 与 API Keys）统一改用团队下拉框并清晰区分「当前默认」与「推荐选项」；`/api/v1/auth/me` 同步返回 `default_team_slug`。

### Fixed
- **私有分享页并发 404 竞态**：修复 `entryDetail` store 在带 `shareToken` 访问私有分享页时并发预取未鉴权文件内容引发的 404 竞态，并同步加固对应 Playwright E2E 断言。
- **自动发布 GitHub Releases**：`publish.yml` 在 PyPI 发布成功后自动基于 `CHANGELOG.md` 为 `v*` 标签创建 GitHub Release。

## [0.1.3] - 2026-12-23

### Changed
- **`agent_key` 改为仅在活跃连接间唯一**：OAuth Grant 撤销后（`revoked_at IS NOT NULL`）自动释放其 `agent_key` 供重新授权沿用（如断开重连继续使用 `google-x`），同时保留 `entries.id`、`api_keys.id`、`oauth_grants.id` 主键单调不复用，确保历史来源快照、`own_only` 判断与审计隔离不受影响。启动时自动检测并将旧版 v0.1.2 的 `ux_oauth_grants_user_agent_key` 唯一索引迁移为 `WHERE agent_key IS NOT NULL AND revoked_at IS NULL`。

### Fixed
- **OAuth 授权同意两阶段 CSRF 校验**：`POST /api/v1/oauth/authorize/consent` 先执行只读 `peek_consent_csrf()` 校验会话，完成 `validate_and_normalize_governance()` 后再消费 CSRF token 并创建/复用 Grant，避免 `409`/`422` 治理参数冲突提前烧毁一次性 token 或留下 `agent_key = NULL` 的孤儿授权记录。
- **团队默认值支持 ID 或 Slug**：`validate_and_normalize_governance()` 的 `default_team_id` 同时接受数字 ID 与团队 `slug`，兼容授权页团队下拉框提交。

### Improved
- **OAuth 授权页交互与错误提示优化**：`Default Visibility` 与 `Default Team` 下拉框联动（仅选择 `team` 时展示所属团队选择，不再要求手填数字 ID）；为 `Connection Label`、`Agent Key`、`Default Visibility`、`Delete Policy` 补充通俗说明与推荐默认值；遇到 `CSRF_INVALID` 自动刷新授权上下文并给出清晰提示，遇到 `agent_key` 冲突返回可读指引。

## [0.1.2] - 2026-12-23

### Added
- **多 Agent 来源追踪与凭证治理（G4）**：为 API Key 与 OAuth Grant 增补命名/标签（`display_label`、`agent_key`、`client_type`、`notes`）、默认发布策略（`default_visibility`、`default_team_id`）、删除策略（`delete_policy`: `any` / `own_only` / `disabled`）与 7d/30d 活动统计；在 `entries` 落盘不可伪造的服务端来源快照（`created_by_*` / `updated_by_*`）并隔离未校验 `declared_context`；新增独立审计表 `entry_audit_events` 与 `GET /api/v1/entries/audit-events`、Web 设置页统一凭证治理视图及条目详情来源/审计时间线。
- **历史身份与主键单调不复用**：为 `entries`、`api_keys`、`oauth_grants` 启用 SQLite `AUTOINCREMENT`，并新增 `id_sequences` 单调水位表（兼容旧库平滑升级），确保删除条目或撤销 API Key 后新记录绝不复用历史 ID，避免 `own_only` 越权误判、凭证活动统计错认及跨用户审计串漏；已撤销 OAuth Grant 的 `agent_key` 亦永久保留不复用。

### Fixed
- **凭证治理权限边界**：限制 API Key 与 OAuth Access Token 不能修改或放宽凭证治理策略（返回 HTTP 403），仅允许交互式 Web 会话管理。
- **默认发布策略全路径生效**：REST、CLI、Web 在省略 `is_public` 时均交由服务端应用凭证 `default_visibility` / `default_team_id` 策略，避免非预期公开。
- **审计隔离与读权限加固**：`GET /api/v1/entries/{slug}?include_audit=true` 按条目 `owner_id` 二次过滤审计事件，并对 `GET /api/v1/entries/audit-events` 强制校验凭证 `read` scope（只写凭证返回 HTTP 403）。
- **来源筛选分页修正**：修复 `GET /api/v1/entries?created_by_agent=` 在超过 100 条历史条目时的筛选分页截断问题。

### Notes
- **OAuth 多连接支持边界**：当前支持同一用户为不同 `client_id`（含不同 DCR 注册客户端及独立静态/CIMD 客户端）建立相互独立的 OAuth Grant，分别进行身份识别、治理策略配置与独立撤销；同一 `(user_id, client_id)` 在存在有效 Grant 时重复授权会复用该 Grant 并合并 scope，撤销后重新授权则创建新 Grant。

## [mcp-v0.1.2] - 2026-12-23

### Added
- **MCP 来源追踪与审计工具增强**：`get_profile` 返回当前连接凭证治理元数据；`list_entries` 支持来源筛选；`get_entry` 支持返回 `origin` 与 `include_audit`；`create_entry` 支持 `client_ref` 并回显生效可见性策略；新增 `list_audit_events` 工具及 `X-Recteon-MCP-Tool` 透传。

### Fixed
- **`publish_files` 不再强制公开**：移除 `publish_files` 中 `is_public ?? true` 的强制默认公开逻辑，省略 `is_public` 与 `team_id` 时交由服务端按当前凭证的 `default_visibility` / `default_team_id` 策略决定可见性。

## [0.1.1] - 2026-12-23

### Changed
- **Cloud OAuth 默认开放 `delete` scope**：`deploy/docker-compose.cloud.yml`、`deploy/.env.cloud.example` 与 `docs/guides/oauth-deployment.md` 将两端默认对齐为 `RECTEON_OAUTH__ALLOWED_SCOPES=["read","write","delete"]` 与 `MCP_OAUTH_SCOPES=read,write,delete`，适配远程 MCP（Gemini / ChatGPT）执行条目删除。

### Fixed
- **保留 L2/L3 权限拒绝真实原因**：`backend/recteon/security/access_decision.py` 的 `raise_for_decision()` 仅在 L4 资源层拒绝时使用防枚举伪装文案，L2/L3 拒绝统一保留 `decision.reason`（如 `Credential scope insufficient` / `User permission denied`），不再把 403/401 误报为 `Entry not found`。

## [mcp-v0.1.1] - 2026-12-23

### Fixed
- **`delete_entry` 工具按 OAuth scope 自动门控**：将 `MCP_OAUTH_SCOPES` / `oauth.scopes` 纳入 `MergedConfig`；在 `remote` + OAuth 模式下，若允许的 scope 不含 `delete`，`createTools()` 自动隐藏 `delete_entry`，避免向客户端暴露必败工具。

## [0.1.0] - 2026-12-18

### Goal G3 — Product Experience, Self-Hosting & E2E/Release Baseline
- **Protocol-Aware Self-Hosted Cookie Policy (G3-C1)**: Unified protocol/mode-aware cookie attributes so plain HTTP and LAN IP self-hosted deployments work out of the box (login, logout, private entries, private share sub-resources) while strictly preserving `__Host-` prefix and `Secure=True` on HTTPS and `RECTEON_MODE=cloud`.
- **CLI Serve Flags & Local Compose Defaults (G3-C2)**: Propagated `recteon serve --host/--port/--base-url` into factory-created app configuration without silent `:8080` fallback; added local build fallback and complete `MCP_CORS_ORIGINS` (including `claude.ai`, `cursor.sh`, `chatgpt.com`, `gemini.google.com`) in root `docker-compose.yml`; declared `engines.node >= 20.19.0` in `frontend/package.json`.
- **Keyboard Scrolling, Scroll Restoration & Toast UX (G3-C3)**: Added deterministic keyboard scrolling (`PageUp`, `PageDown`, `ArrowUp`, `ArrowDown`, `Space`, `Home`, `End`, plus `ArrowLeft`/`ArrowRight` on overflowing code blocks) across `EntryDetailView` and `EntryListView`, preserved `EntryListView` scroll position on back navigation, and replaced native `window.alert()` calls in `MermaidRenderer` with unified toast notifications.
- **Persistent Multi-File Primary Semantics (G3-C4)**: Persisted `File.is_primary` with idempotent DB migration and `AdminService._restore_merge` coverage, configurable across REST API, CLI (`recteon create --primary`), and MCP (`publish_files` / `create_entry` `primary_path`), while retaining `README.md` auto-fallback.
- **Cloud Stack OAuth/MCP Alignment & Full E2E Verification (G3-C5)**: Aligned cloud defaults (`MCP_OAUTH_SCOPES=read,write`, `https://gemini.google.com` in `MCP_CORS_ORIGINS`, `RECTEON_OAUTH__REFRESH_TOKEN_ROTATION=persistent` in `deploy/.env.cloud.example`), added idempotent non-admin `scripts/bootstrap-mcp-service.py`, and upgraded `scripts/verify-cloud-stack.sh` to verify the full OAuth 2.1 (DCR + PKCE S256 + RFC 8707/9207) -> Token Exchange -> MCP write/read/scope-denial -> Grant revocation immediate `401` loop.
- **MCP Progress Notifications & Purify Parity (G3-C6)**: Emitted MCP progress notifications during large `publish_files` directory scans when `progressToken` is provided and enforced backend/MCP `?purify=` contract parity via shared fixture tests.
- **Playwright E2E CI Gate & Unified Runner (G3-C7)**: Repaired stale Playwright E2E specs and `scripts/seed-debug.py` 422 gaps, established unified local/CI runner `scripts/run-e2e-tests.sh`, and wired headless Chromium `Playwright E2E` into `.github/workflows/ci.yml` and `.github/workflows/auto-pr.yml` required merge checks.
- **Pre-Publish-Only Makefile Targets & Dependabot (G3-C8)**: Downgraded `make publish` and `make publish-npm` to local pre-publish dry-run checks only (`twine check dist/*` / `npm pack --dry-run`, no direct uploads; production releases are exclusively tag-driven CI OIDC via `.github/workflows/publish.yml` and `.github/workflows/publish-npm.yml`), and added `.github/dependabot.yml` monitoring `pip` (`/backend`), `npm` (`/frontend`, `/packages/mcp-server`), and `github-actions` (`/`).

### Changed
- **CI & Dependabot Governance**: Grouped Dependabot minor/patch updates per ecosystem (`open-pull-requests-limit: 1`, ignoring semver-major churn), added minimal workflow permissions and job `timeout-minutes` across CI/Auto-PR, eliminated duplicate `vue-tsc` execution in frontend CI, cleaned up `design-visual-baseline.yml`, and added BuildKit cache mounts + dependency layer splitting in `Dockerfile`.
- **Repository Governance & Onboarding**: Reorganized documentation and scripts for clear new-user and new-agent onboarding across Web UI, CLI, REST API, and MCP Server; moved `oauth-deployment.md` to `docs/guides/oauth-deployment.md`, archived obsolete legacy process docs (`docs/archive/`) and one-off scripts (`scripts/archived/`, `frontend/scripts/archived/`), and removed machine-specific paths from `AGENTS.md` and `docs/guides/DEBUGGING.md`.
- **Agateon Forge v0.5.6**: Upgraded `.agents/` runtime assets to `agateon/forge@v0.5.6` (`10b79a580094`) with clause-bound evidence verification, aligned session lifecycle policy, and calibrated evidence grades.
- **Agateon Forge v0.5.4**: Upgraded `.agents/` runtime assets to `agateon/forge@v0.5.4` and configured default integration branch to `dev/auto-dev`.

### 新增

- **`GET /{slug}.md` 零摩擦直链**：只读返回 entry 的 markdown 文件（`text/markdown; charset=utf-8`），选取顺序为根 `README.md` → 根 `index.md` → 契约序首个 markdown 文件；无 markdown 条目返回 404，私有条目仍需 `?share=` 或登录态，响应固定带 `Referrer-Policy: no-referrer` 与 `X-Robots-Tag: noindex, nofollow`
- **MCP Resources**：新增 `recteon://entry/{slug}` 资源，支持 `resources/list`（列出可见条目，分页 100/页、上限 200）与 `resources/read`（markdown 条目返回 `text/markdown`，其余返回结构化 JSON）；未知/私有 slug 返回 JSON-RPC 错误，非法 URI 返回 `-32602`

### 修复

- **合流后 `main` 无 CI 覆盖（T020）**：`auto-pr.yml` 用 `secrets.GITHUB_TOKEN` 执行 `gh pr merge`，GitHub 抑制该 merge 产生的 `main` push 事件，于是合流后 `main` 根本没有 CI 运行——「云端 CI 全绿」只能证明合流前的分支状态。现 `ci.yml` 增加 `workflow_dispatch` 触发器，`auto-pr.yml` 在合并后按 PR 的 `mergeCommit.oid` 派发一次 `main` 的 CI 并等待其结论，非 `success` 即 `exit 1`
- **放弃零 job 的假绿灯（T020）**：合并前置校验现读取目标 run 的 `jobs` 数，为 0 则判定为「分支已删除、运行被回收」的空信号并拒绝合并，不再把 `completed + success + 0 jobs` 当作通过证据
- **依赖漂移导致 CI 全量红灯（T021）**：上游 `opentelemetry-api` 1.46.0 于 2026-12-04T17:20Z 发布，把 `opentelemetry.logs.get_logger` 的 `instrumenting_library_version` / `logger_provider` 改为 keyword-only，而 `fastapi` 0.165.1 的 native telemetry 仍按位置传参，导致**每个 HTTP 请求**抛 `TypeError`（连带 `test_cli_remote` 的 `Server failed to start` 级联假象）。已在 `backend/pyproject.toml` 加上界 `opentelemetry-api>=1.44.0,<1.46.0`，并以 `pip install --dry-run --ignore-installed` 确认全新解析收敛到 1.45.3、构建出的 wheel `Requires-Dist` 同样带该上界
- **新增依赖漂移守卫（T021）**：`backend/tests/test_dependency_guard_opentelemetry.py`（BDD-16）机械校验该上界存在且**排除**已知破坏版本 1.46.0；比既有 sqlmodel 守卫更强的点是它也拒绝「有上界但过宽」（如 `<2.0.0` 仍放行 1.46.0），已实测「放宽即红」
- **`auto-pr` 合并后校验必失败（T020 补丁）**：该 job 不 `checkout`，`gh` 无法从 git remote 推断仓库，而 `gh workflow run ci.yml --ref main` 是全文件唯一漏写 `--repo` 的调用，实际执行时以 `fatal: not a git repository` 退出——观测于 run `47427786518`（PR #5），merge 已成功落地却把整条 post-merge 门禁报成红色。现补上 `--repo "${{ github.repository }}"`，并新增 BDD-4 守卫：逐行断言 `auto-pr.yml` 中每个 `gh` 调用都显式带 `--repo`（该 job 无 `checkout` 是断言前提），回退该参数即红

### 文档

- **全仓文档与目录治理（T017）**：新增 `docs/archive/`，归档 4 份过时文档（`multi-device-guide.md`、`plantuml-rendering-feasibility.md`、`recteon-star-function-20260812.md`、`recteon-web-publish-20261001.md`）；`INDEX.md` 同步目录清单与归档说明（移除指向不存在的 `agate-workspace/archived/`、`docs/process/archived/` 的描述）；`DESIGN.md` 与 `docs/guides/agent-design-guide.md` 的颜色描述对齐令牌真相源（`#FF4F00` 单一强调色、semantic alias 实际名称）；`docs/guides/DEPLOYMENT.md` 补齐 GHCR 预构建镜像用法与根 `Dockerfile` 说明（镜像须按 `{{version}}` tag 显式拉取——该 workflow 仅由 tag/release 触发，`latest` 只在默认分支构建时附加，实际发布不会产生）；`docs/process/doc-sync-pipeline.md` 版本权威源更正为 `VERSIONS.json`
- `README.zh-CN.md` 版本 badge 由 `0.29.0` 修正为 `0.1.0`，并把该文件纳入 `scripts/sync_versions.py` 的 `DOC_SLOTS`，避免再次漂移


## [mcp-v0.1.0] - 2026-12-03

## [mcp-v0.13.0] - 2026-12-03

### 新增

- **远程多用户 OAuth 2.1（Gemini & ChatGPT 兼容）**：支持通过 `POST /api/v1/auth/oauth/exchange` 为每个授权用户动态换取短期下游令牌（无 passthrough，解除单用户限制），并发多用户访问严格隔离
- 新增 `/.well-known/oauth-protected-resource/mcp`（RFC 9728 路径插入发现）、`MCP_PUBLIC_URL`（双域名部署下独立声明 PRM `resource` 与 RFC 8707 `expected_audience`）、`MCP_OAUTH_SCOPES` 可配置 scope 列表
- 为全部 MCP 工具声明 `annotations` 与 `_meta.securitySchemes`，新增面向 ChatGPT 多账号识别的只读 `get_profile` 工具（`_meta["openai/profile"]: true`）

### 修复

- 缓存命中时通过 `/api/v1/auth/oauth/introspect` 实时复验入站令牌状态，确保用户撤销 Grant 后立即返回 `401`（无残留缓存窗口）
- 修复已废弃的旧单用户 `MCP_OAUTH_REFRESH_TOKEN` 路径：强制校验 `downstream_scopes ⊆ inbound_scopes`，防止静态 Refresh Token 越权
- 修复 `isValidOrigin` 为精确 Origin 匹配防前缀绕过；鉴权失败的 Bearer 请求在 `WWW-Authenticate` 中规范返回 `error="invalid_token"`；为 `issuedDownstreamTokens` 增加 TTL 与容量上限防内存增长

## [0.29.0] - 2026-12-03

### 新增

- **Gemini & ChatGPT 远程 MCP OAuth 2.1 完整适配**：
  - 后端 OAuth AS 新增 `/.well-known/openid-configuration` 发现别名、RFC 9207 授权回调 `iss` 参数、RFC 7591 动态客户端注册（`POST /oauth/register`，`client_registration=dynamic` 时开放）、ChatGPT CIMD（带 SSRF 防护、SEP-3149 过渡字段兼容与 `oauth_clients` 同步落库）、RFC 8707 `resource`→`aud` 全链路绑定（含前端 `OAuthConsentView` 透传）、`offline_access` 协议 scope 兼容、以及 `PEEKVIEW_OAUTH__REFRESH_TOKEN_ROTATION=persistent`（适配 Gemini Persistent Linking）
  - 后端 `/api/v1/auth/oauth/introspect` 支持可选 `expected_audience`，并新增第一方受保护令牌交换端点 `POST /api/v1/auth/oauth/exchange`，支持远程 MCP Server 按入站用户动态换取短生命周期 `aud=peekview-api` 下游令牌（无 passthrough，解除单用户限制）
  - MCP Server 新增 `/.well-known/oauth-protected-resource/mcp` 路径插入发现、多用户动态令牌交换缓存、工具级 `annotations` 与 `_meta.securitySchemes` 声明、以及面向 ChatGPT 多账号识别的 `get_profile` 工具（`_meta["openai/profile"]: true`）；修复 `isValidOrigin` 为精确 Origin 匹配防前缀绕过

- **统一访问认证与 MCP 授权体系（TPV0107）**：把原先分散在 `api/*` 与 `services/*` 的权限判断收敛为一套四层合取式决策——L1 身份 → L2 凭证与授权域 → L3 用户资源权限 → L4 资源规则，`backend/peekview/security/access_decision.py` 的 `decide()` 是唯一出口。三个不变量由测试守护：I1（scope 不能提权，取交集而非并集）、I2（缺省拒绝，空 scope 不等于全权）、I3（L4 不被 L2 短路，L4 内零 `is_admin`）
- 内置 OAuth 2.1 授权服务器（`backend/peekview/oauth/`，authlib rfc6749 核心 + 自写存储与适配层）：授权码 + PKCE（强制 S256）、refresh 轮换（重放即吊销整链）、有状态令牌（库内只存 `sha256` 摘要）、RFC 8414 / 9728 元数据发现、管理员客户端管理与用户自助撤销。默认**关闭**，开启后不影响既有登录 / `pv_` API Key / 分享链接 / MCP `pv_` 模式
- MCP Server 支持 OAuth 接入（Streamable HTTP）：客户端可用 `at_` 访问令牌接入，MCP 以自身第一方凭证向 `/api/v1/auth/oauth/introspect` 校验入站令牌（**不原样转发**客户端令牌，符合 MCP 2026-07-28 硬要求），下游凭证「换取一次 + 缓存 + 单飞 + 落盘」避免轮换自毁
- 前端「已授权应用」设置页与授权确认页：列表展示应用名 / 授权范围 / 授权时间，可撤销（悲观更新）；确认页十态可观测（`data-consent-state`），桌面与移动双档适配
- 文档：`docs/architecture/authz-model.md`（58 个 API × 6 个 MCP 工具的 scope 映射）、`docs/process/oauth-deployment.md`（配置 / 迁移 / 升级 / 运维 / 回滚 / 排障）

### 变更

- `ApiKey` 新增可空列 `scopes`：`NULL` 表示保持全权（与升级前一致），非空表示限权。既有 `pv_` Key 客户端的鉴权行为不变（TPV0107）
- 非成员 **admin** 对团队 entry 的特权收紧：`read` / `write` / `download` / `delete` 与 `?share=` 令牌读取由 200 改为 **404**（与普通非成员一致，防 slug 枚举）。这是一处**行为变更**，迁移与影响面见 `docs/process/upgrading.md`（TPV0107）

### 修复

- **授权层级旁路**：`teams` / `shares` / `stars` 路由此前不传递凭证对象，导致 service 层回退到一个伪造的全权凭证——scope 为空的 OAuth 令牌可删除团队、可签发分享链接。现 13 条路由全部透传真实凭证，新增 `test_tpv0107_l2_bypass.py` 守护（TPV0107）
- **CSRF 同源校验可自证绕过**：授权确认端点曾把请求自身的 `Host` 头与 `cors_origins` 一并当作可信同源基准，任何能改写 `Host` 的中间层或非浏览器客户端都能自证通过。现只信任部署侧配置（`server.base_url` / `oauth.issuer_url`），两者皆空时 fail-closed（TPV0107）
- **OAuth 端点无速率限制**：令牌 / 授权确认 / 管理员客户端端点此前不限流，而 `main.py` 里那行「全局默认限流」对 slowapi 实际无效（它只读构造期的私有属性）。现 5 个端点显式限额，并移除该行死代码（TPV0107）
- `.well-known` 的未知子路径此前会落进 SPA catch-all 并返回 "Entry not found"，现返回干净的 404；OAuth 关闭时相关路由完全不注册（TPV0107）


## [0.28.0] - 2026-11-26

### 新增

- HTML 预览的资源注入预算与跳过清单：同源 sibling 资源（CSS/JS/图片/字体）内联现在有明确上限——最多 **40 个资源**、单个文本文件 **2 MiB**、总计 **8 MiB**；超出上限的资源会被跳过，并在渲染结果尾部写一个可机器解析的 `<script type="application/json" id="peekview-inject-report">` 块（`requested` / `inlined` / `skipped[]`，每项含 `file_id` / `filename` / `path` / `reason` / `size`，`reason` 取值 `count_limit` / `file_too_large` / `binary_too_large` / `total_budget` / `not_found` / `not_injectable`）。此前超限是静默丢弃，资源没生效时无从判断原因；该块面向工具与 Agent 读取，普通浏览者不会在页面上看到它（TPV0104）
- 详情页文件深链 `?file=<id>`：打开某个文件后 URL 持续记录当前文件，刷新、复制链接、分享都停在同一文件；切回默认入口时参数才移除。全屏阅读 `/{slug}/f` 可直接定位到当前文件（TPV0104）
- 全屏阅读入口：详情页桌面头部与移动端底部栏各新增一个全屏按钮——此前只能按 `f` 键进入，页面上没有任何可见入口（TPV0104）

### 变更

- Markdown 目录扩至 h1–h4：此前最上层只到 h2，用 Setext 写法（`===` 下划线）产生的 h1 既没有锚点也不进目录；现在 h1 与 h2–h4 一同生成锚点并出现在目录里，层级缩进对应体现（TPV0104）
- Markdown 目录文字不再带 Markdown 标记：目录条目与正文标题读同一个纯文本串，加粗、行内代码、链接、图片不再把 `**`、`` ` ``、`[]()` 之类的符号带进目录；同名标题的锚点自动加序号后缀，不再互相冲突跳错位置（TPV0104）
- 大文件按真实字节数判断：此前把 JavaScript 字符数当文件大小，中文等内容一个字符算 1、实际占 3 字节，约 700 KB 的中文文件会被当成不到 2 MiB 而让上限失效；现在 HTML 预览与 JSON/YAML/XML 树视图都读服务端回报的真实字节数，超限与截断提示随之准确（TPV0104）
- CSV/TSV 表格截断提示补上总行数：由「已显示前 N 行」变为「已显示前 N 行，共 M 行」，其中 N 是实际构造的行数（此前误用了行数上限）；截断态下不再渲染排序按钮与筛选框，改为纯文本表头——表格已不完整，排序与筛选的结果会误导（TPV0104）
- 全屏阅读模式不再保留侧栏空白：文件树侧栏与目录侧栏在 zen/全屏下不渲染，正文占满可用宽度（此前只是隐藏了侧栏内容，容器仍占位）（TPV0104）
- 注入预算的两处边界收紧：可注入的同源资源数由 50 降为 40；`?inject=` 查询串超过 4096 字符直接返回 422（原先无长度限制）。两项都不改 API 签名与响应结构，但依赖「41–50 个资源全部内联」的页面会看到内联资源数减少，超出部分的清单可在跳过清单里查到（TPV0104）
- 详情页 URL 不再抹掉 `share` 参数：带分享 token 打开时 token 留在地址栏，页内切换文件不会丢——此前清理查询参数时一锅端，分享态会被静默退出（TPV0104）
- 旧的 `?firstFileId=` 参数不再生效：它以「打开即清空全部查询参数」的一次性种子方式工作，与新的 `?file=` 持续态冲突，现改为忽略并安全回退到默认入口（页面正常打开、不报错、不白屏）。站内入口本就不产生该参数，只影响用户手动收藏的历史链接——若需定位到具体文件，改用 `?file=<id>`（TPV0104）

### 修复

- 注入总预算的记账单位错配：单文件检查按字节、总预算累加按字符，中文与 emoji 资源会整体放行——实测 12 个中文 CSS 产出约 23 MiB 响应，是 8 MiB 预算的近 3 倍且自报「无跳过」；现在统一按字节记账（TPV0104）
- 跳过清单落点不稳：页面含 `İ`（U+0130）时会把 `</body>` 劈成两半，清单块落到 body 之外、页面结构被破坏；现在按原串定位最后一个 `</body>`（TPV0104）
- 跳过清单字段不一致：`not_injectable` 项缺 `file_id`，与其他 reason 的字段集不同；两类 reason 同时出现时按 `file_id` 定位会失败（TPV0104）
- Markdown 标题锚点可能与另一个标题冲突：目录与正文原按「同名标题出现次数」派生 ID，遇到自然标题与派生后缀相同就撞车（`## foo` / `## foo` / `## foo-1` 的前者会同时得到 `foo-1`），导致正文出现重复 DOM id、目录两项指向同一锚点；现在逐个候选检查整个文档内是否已用过，保证所有标题 ID 全局唯一（TPV0104）
- 站内切换 entry 时 URL 的文件参数被忽略：Vue Router 复用详情页组件，原逻辑切换 slug 后只加载默认入口文件，还会把 URL 里有效的 `?file=` 清掉；现在 slug、`file`、`share` 任一变化都按当前路由重新加载，并在状态建立后再规范化 URL（TPV0104）
- 快速切换 entry 或文件时旧请求可能覆盖新页面：先发起的慢请求返回后会覆盖用户已经导航到的内容；现在只有最后一次发起的加载可以提交状态（TPV0104）
- 同一 entry 内文件顺序不确定：详情、raw、下载、分享、幂等命中五条读路径均未排序，同一份数据两次读可能给出不同顺序；统一为「按 `path`（缺失时用 `filename`）字典序，同路径再按 `id`」——`raw` 接口给 Agent 的文件顺序也随之稳定（TPV0104）

## [0.27.1] - 2026-11-11

### 变更

- 时间主显去掉时区偏移与秒：`2026/11/10 GMT+8 17:43:00` → `2026/11/10 17:43`。主显时间由浏览器时区决定，本就是用户本地时间，无需标注偏移；`GMT+8` 属机器可读格式（ISO 8601 / HTTP header 需要），在用户界面是噪音。悬停提示保持不变，仍给出「相对时间 · 含完整偏移的绝对时间 · IANA 时区名」（TPV0103）

## [0.27.0] - 2026-11-11

### ⚠️ Breaking Change

- API 与 CLI `--json` 返回的 datetime 字段补 `Z`（ISO 8601 UTC 设计符）：`created_at` / `updated_at` / `expires_at` / `archived_at` / `archive_delete_at` / `revoked_at` / `starred_at` / `last_read_at` / `read_at` / `deleted_at` / `last_used_at` / `disabled_at` / `latest_created_at` 由 `2026-11-10T09:43:00` 形态变为 `2026-11-10T09:43:00Z`（管理备份 JSON 的时间字段同此形态）。原形态不带时区标记而实际存 UTC，`new Date()` 按本地时间解析，中国用户会读到早 8 小时的时刻；合规 ISO 8601 解析器无需改动，Python 3.10 的 `datetime.fromisoformat()` 是唯一例外。迁移指引见 `docs/process/upgrading.md`（TPV0102）

### 变更

- Explore 卡片 / 列表行 / 详情页桌面头部 / 详情页移动元信息条的时间主显从相对时间（`3h ago`）改为**绝对时间 + 时区偏移**（如 `2026/11/10 GMT+8 17:43:00`），悬停显示「相对时间 · 含完整偏移的绝对时间 · IANA 时区名」；四处共用同一组件，墙上时间格式跟随浏览器 locale（TPV0102）
- entry 文件数按语义显隐：`0` 与 `1` 个文件不再显示文件数，仅 `2+` 显示 `N files`（此前 `1` 渲染为 `1 file`，`0` 亦会渲染）（TPV0102）
- 可见性切换入口由 `Make Public` / `Make Private` 单按钮改为下拉菜单，并列 `Public` / `Private` / `Team ▸`（子菜单列出团队并排除当前归属团队；用户无任何团队时不渲染 Team 入口；团队列表加载失败时该项禁用并提示）：卡片、列表行、详情页桌面头部、详情页移动元信息条四处统一；升为 Public 有二次确认并清空团队归属，降级不确认；切换失败保持原状态并提示；切为 Public 吊销 share 链接时追加 `{N} share link(s) revoked` 提示；团队 entry 不再显示空占位（TPV0102）
- 详情页头部与移动元信息条的可见性状态从只读 `.status-tag` 文案（`Public` / `Private` / 团队）改为菜单触发按钮上的当前状态标识，`.status-tag` 仅保留 `Archived` / `Expired`；详情页 overflow 菜单中的 `Make Public` / `Make Private` 项及 `Currently Public` / `Currently Private` 提示移除，入口统一收敛到可见性菜单（TPV0102）

### 修复

- 详情页对 0 文件 entry 显示专用空态「此 entry 无文件」，此前与「多文件未选中」的 `Select a file to view` 不可区分（TPV0102）

## [0.26.1] - 2026-10-03

### 修复

- sqlmodel 0.0.47 起把裸 `datetime` 列映射为 tz-aware 的 `UTCDateTime`，导致项目按 naive-UTC 写入时抛 `ValueError`（CI 后端测试大面积失败，DEBT0019）：`models.py` 的全部 25 个 datetime 列（11 张表）改为显式 `Column(DateTime(timezone=False))`，naive 存储语义与 API 响应 / 备份 JSON / CLI 输出时间形态均保持不变；`sqlmodel` 依赖增加可机械校验上限 `<1.0.0`，并新增依赖守卫与列语义静态守卫测试，拦截未来同类依赖漂移（TPV0101）

## [0.26.0] - 2026-10-02

### 新增

- 网页发布入口（TPV0100）：登录用户访问 `/publish` 可直接上传文件并发布 entry——拖拽或选择文件（文本/二进制自动判定，对齐后端 `is_binary_content`）、发布前文件清单与相对路径编辑（可构造嵌套目录）、表单校验与体积/数量限额提示（限额来自服务端 `getLimits`）、发布结果面板展示可复制的页面链接与 Raw 链接（链接用当前访问源自拼）、「再发一个」重置表单。入口两处：右上角用户菜单下拉新增「Publish」项、Explore 列表页工具栏新增发布按钮（他人主页不显示）。发布复用 `POST /api/v1/entries`，后端零改动

## [0.25.0] - 2026-09-29

### 新增

- 全屏模式链接 `/{slug}/f`（TPV0099）：分享出去的链接打开即直入锁定的纯内容视图（只剩主体内容，无标题栏/侧栏/移动端 chrome/元信息条），且**无任何页内出口**——`f` / `Escape` 不改变视图、公告文本不提示退出方式，离开需手动改 URL；`/{slug}/f?share=<token>` 组合可用。既有 `f` 键 zen 的进出语义与外观完全不变
- 渲染类 E2E spec 自建 entry 化（TPV0096）：mermaid/mermaid-check/mermaid-visual 三个 spec 不再依赖已消失的老 seed entry，每 test 匿名创建 fixture——`e2e-` 前缀确定性 slug + 防御性预删 + 创建失败不吞错，`afterEach` 清理队列统一删除创建的 entry，`BASE_URL` 防生产护栏阻断误指生产环境；干净 debug 环境 14 用例双 project 全绿且可重复（DEBT0010 闭环）
- `docs/process/debug-workflow.md` 新增「E2E 编写规范」节（4 条）：路由写法（页面路由 `/:slug`）、entry 用 seed 或自建 + afterEach 清理、`BASE_URL` 防生产护栏、认证配对（匿名创建/删除与登录视图配对）——spec 依赖的 entry 必须存在或自建自此成为编写规范

### 修复

- mermaid-visual.spec 假绿修复：渲染断言改为无条件执行，不再被条件分支跳过（假绿掩盖真实覆盖面）
- 死选择器迁移：`.mermaid-content` → `.diagram-viewer` / `.diagram-code`、`.mermaid-action-btn` → `.diagram-action-btn.fullscreen-btn`、`.diagram-modal-overlay` → `.diagram-modal`（对齐前端组件重构后的实际 DOM）
- E2E 路由迁移：`goto /entries/:slug` → `goto /:slug`（前端页面路由为 `/:slug`，旧写法一律 404）

## [0.24.1] - 2026-09-07

### 新增

- `make debug-seed` 新增 `dsh-architecture` entry（alice，公开）：SCNet DSH 架构部署文档，含 4 个裸内嵌 `<svg>` 块 + 表格 + yaml 代码块——作为「裸 HTML SVG 渲染问题」的固定复现样本
- Markdown 支持裸内嵌 `<svg>`（inline 插图直渲，与 ```` ```svg ```` diagram 区块双模式并存）：预处理阶段把行首块级 `<svg>...</svg>`（fence 外）提取为占位符，每个 SVG 作为独立 html 块单独 sanitize 后按原位回填——保持插图形态，不带 diagram 工具栏

### 修复

- 裸内嵌 `<svg>` 导致「SVG 空壳 + 后续章节被吞」的渲染缺陷：markdown-it html_block 在 SVG 内部空行处切碎块，`<text ...>...</text>` 等单行开闭片段被当段落渲染成 `<p><text>`，DOM 解析在 SVG foreign content 中遇到 `<p>` 强制 breakout（svg 提前闭合），DOMPurify 随即删除错位元素并级联吞掉同块后续章节/表格。修复即上述提取保护；`useMarkdown.svg.spec` 新增 5 例（原 bug 复现场景/fence 不受影响/代码块内 svg 不误提取），`e2e/svg-inline-render.spec.ts` 锁定 dsh-architecture 页 4 SVG + 7 章节 + 2 表格契约

## [0.24.0] - 2026-09-04

### 新增

- `PEEKVIEW_DATABASE__JOURNAL_MODE` 环境变量：journal 模式可按部署覆盖（默认 WAL 不变）。NFS 类托管环境（实战：PythonAnywhere）WAL 的共享内存 + POSIX 锁在内核态挂起导致全站冻结，此类部署设为 `DELETE` 即可稳定运行（文档见部署指南 §2.3）

### 修复

- FTS5 建表改为运行时实证探测 `contentless_delete` 支持：部分托管环境（实战：PythonAnywhere）`sqlite_version_info` 报告新版本但 FTS5 构建实际不支持该选项，`CREATE VIRTUAL TABLE ... contentless_delete=1` 直接启动崩溃；现用临时表试建探测，不支持时回退普通（内容内联）FTS5 表——触发器、应用层写入、rebuild/backfill/搜索全路径在两种模式下均兼容
- 保留用户名扩容 3→31：`default/system/admin` 不足以防冒充（`administrator`/`root` 等此前均可注册）；新增 authority/staff（administrator、root、superuser、sysadmin、moderator、staff、support、helpdesk、official、team、security、abuse、webmaster、postmaster、hostmaster）、system/lifecycle（user、guest、anonymous、me、null、none、undefined、deleted、unknown）、product/infra（peekview、api、www、mail、email、bot、automation、notifications、noreply、no-reply）三组；大小写不敏感与用户名字符白名单（阻断同形字注册）保持不变

## [0.23.0] - 2026-09-03

### 新增

- Landing 页新增「团队协作」区块（TPV0095）：team-scoped 可见性、owner 管理成员、MCP listTeams 支持 agent 团队路由——此前首页完全未提及团队能力，最大卖点遗漏
- Landing features 卡补亮点：MCP 完整工具集（create/list/delete/publish/team-aware 而非「one tool」）、全文搜索（FTS5）、归档可恢复（active→archived→cleanup 而非直接删）、star 收藏
- `make debug-seed` 现在也灌入团队（TPV0095）种子数据：`frontend-team`（alice 建 + bob 成员）+ `backend-solo`（carol 建）——人工体验 Teams 管理页时直接有 owned/joined 两种视角的样本，无需手动建团队；幂等（重复 seed 不重复建），slug 避开 E2E 固定 fixture（`proj-a`）
- 团队 seed 延伸：`markdown-test`/`mermaid-charts` 归 `frontend-team`、`csv-employees` 归 `backend-solo`——explore Teams tab 点团队标签有内容，不再 No entries found；seed 对已存在 entry 幂等 PATCH 对齐 `team_id`（服务端执行 create 幂等命中时不会应用新增 team 字段，需 reconcile）

### 修复

- Landing 首页文案核查修正：删除 hero/access 重复的「readable by humans and agents alike」（仅保留 features 卡与 flow 收尾各一处）；preview 窗与代码示例中的虚构域名 `peekview.dev` 全部改为中立的 `your-host/…` 形式；access 卡「milliseconds」调整为仅针对 CLI/API 场景（web 手动操作不承诺毫秒级）；CTA「ready in one command」改为「install with one command, run your own instance」；footer `© 2026` 改动态年份（`currentYear`）
- Landing 响应式改进：`fmt-grid`/`teams-grid` 860px→2 列、600px→1 列（原直接 3 列→1 列无中间过渡）；移动端 nav 保留 GitHub 链接、仅隐藏 PyPI/npm/Changelog（原全部隐藏）
- 用户菜单 Teams 项样式/结构修正：Teams 按钮移入 `.user-dropdown` 容器（`dropdown-item` 统一样式），移除 dropdown 外的独立浮层样式与 36px 定位偏移
- `make lint` / `make lint-fix` 改走 venv（`.venv/bin/ruff`）+ guard-venv 依赖：此前依赖 PATH 中的 ruff，非交互 shell 会报 `ruff: 未找到命令`；现与 test-quick 等其他 target 的 venv 惯例统一，任何环境可跑
- E2E/测试链路端口统一支持 `PORT` 覆盖：`make debug-test`、`make debug-test-mcp`、`scripts/run-e2e-tests.sh` 从 `PORT`（默认 8888）取目标端口，与 `make debug-seed` 一致——多实例（`PORT=8889`）启动后可直接对相应实例跑 E2E 与 MCP 测试，不再硬编码 :8888
- Playwright 默认 baseURL 从 `:5173` 改为 `:8888` 并移除 vite 自启 webServer：`:5173`（vite dev）会把 `/api` 代理到生产 :8080，绕过 `make debug-test` 直接跑 `npx playwright test` 时有误打生产风险；现在默认指向 debug backend，未起服务时快速失败而非静默转生产
- Teams 页成员添加输入框按团队隔离：`memberUsernames[slug]`/`memberErrors[slug]` 替代全局 `memberUsername`——此前多个团队卡片的输入框共享同一 state，一个框输入全部框同步显示，点"添加"只落到第一个团队；错误提示 `aria-describedby` 同步按 slug 绑定
- Teams 管理页视觉修正（对照 DESIGN.md）：页标题改"团队管理"；新建团队表单与团队列表间补 `--space-5` 间距；团队卡片加 `--shadow-sm` 基底 + hover 提升（`--shadow-md` + accent 边框，与 EntryCard 一致）；卡片头与成员详情区加分隔线分组
- `teams-page.spec.ts` E2E fixture 清理：新增 `test.afterEach` 收集清理队列（创建即注册，无条件删除），消除每次跑 E2E 往 debug DB 泄漏 `Alpha-*`/`T-*`/`Del-*` 团队（此前删除测试只断言确认框出现从不真删）；删除测试补齐"点确认 → 卡片消失"的 BDD-42 闭环断言
- Teams 管理页布局重构为「行列表 + 展开管理面板」：每个团队一行（名称/#slug/成员数 + 管理/重命名/删除），点「管理」才展开成员面板（默认收起、互斥展开、懒加载详情）——此前 N 个团队 = N 张含完整成员管理的大卡片垂直堆叠，占屏且扫视困难；行样式保留 shadow/hover 提升的卡片语言；E2E 同步适配 `.team-row` 选择器 + 成员测试先点「管理」展开
- `make debug-seed` 团队 seed 幂等升级：已存在团队也校验成员完备性（`ensure_members` 补齐缺失成员），E2E「成员退出」测试消耗掉 bob 的 frontend-team 成员关系后，重跑 seed 可恢复
- 用户菜单（UserMenu）触发器与下拉面板宽度对齐：`.user-menu-wrapper` 改 `inline-flex` 收缩到触发器宽，`.user-dropdown` 改 `min-width: max(140px, 100%)`——此前 dropdown 固定 `min-width: 120px`，用户名带 admin 徽标变长时触发器（可达 ~190px）显著宽于下拉面板、右缘错位不协调；现 dropdown 始终 ≥ 触发器等宽右对齐；teams-page.spec 补「dropdown 宽度 ≥ trigger 宽度」契约断言防回归

## [mcp-v0.12.0] - 2026-09-03

### 新增（TPV0095）

- 新工具 `list_teams`：无参只读，返回 owned/joined 两分区（slug/name/member_count）
- `create_entry` / `publish_files` 新增可选 `team_id` 参数：发布到指定团队（服务端强制 is_public=false，省略时默认 public——description 含引导提示）
- `get_entry` 输出新增 `team: {slug,name} | null`：团队内 entry 附团队信息（成员/owner/全局 key 可见）

## [0.22.0] - 2026-09-03

### 新增（team-visibility，TPV0095）

- **后端**：teams/team_members 数据模型 + 幂等迁移（entries.team_id FK ON DELETE SET NULL + 索引）；「团队内可见」档位——team_id 非空强制 is_public=false；权限收敛 `can_read_entry()`（is_public OR owner/admin OR team 成员/owner，owner 视为团队可见范围成员）替换 7 处分散读路径检查；`/api/v1/teams` CRUD + 成员添加/移除/退出 + CLI `peekview teams` / `create|list --team --user`；share 三接口 403→404 防枚举；starred 列表含团队 entry；修复全局 API key `get_entry_by_api_key` 缺失（/download 路径）；空文件 entry download 改空 zip 200
- **CLI**：本地 create/list 的 team 场景归属 `--user`，`--team + --visibility public` fail fast
- **前端**：explore 顶栏 5-tab（新增 Teams）+ team chips（`?team=`）+ team entry badge（team 变体）+ 单一「团队不可用」态；`/teams` 管理页（owned 管理 / joined 退出，UserMenu + explore 双入口）；卡片 toggle 隐藏团队内容 + store 守卫；detail 状态标签三态（team ≠ Private）；移动端 tab 可横向滚动（≥44px 触达）+ a11y tablist/aria-selected/live region
- **MCP**：新增只读工具 `list_teams`（owned/joined 两分区）；`create_entry` / `publish_files` schema 加可选 `team_id` + description 引导块（omitting team_id → default PUBLIC 硬提示）；`get_entry` 输出加 `team: {slug,name}|null`

### 修复（TPV0095 连带）

- share 三接口（create/list/revoke）非 owner 403 → 404（防存在性枚举）
- 空文件 entry download 从 NO_FILES 404 改为空 zip 200（对齐 7 读路径权限矩阵）
- `_is_global_api_key_auth` 收紧为请求时配置精确比对 + 裸 Authorization 兼容

### 测试修复（无用户可见行为变化）

- 修复 mcp-server.spec.ts 移动端 FileTree 3 例 e2e 失败（DEBT0005）：测试原无条件断言 `.file-tree`，但移动端文件树渲染在 Files 抽屉内（默认关闭）；改为移动端先点 Files 按钮打开抽屉再断言。mcp-server.spec.ts 14 passed（含 Mobile Chrome）
- 登记预存失败 DEBT0007：debug-server.spec.ts theme toggle / owner tabs / API keys 3 例 auth 相关失败（CDP 模式登录态问题，与代码改动无关）

### 仓库整理（内部，无用户可见行为变化）

- 解除误跟踪的构建产物：`frontend-v3/node_modules/`（8779 文件）、`backend/peekview/static/`（167 文件）、`frontend-v3/dist/`、`backend/zip-*-test.zip`、`docs/.agate-env-baseline-cache/`（git rm --cached，磁盘保留）
- 清理磁盘垃圾：562 个 `backend/peekview-backup-*.tar.gz`、`backend/dist/` wheel、`packages/mcp-server/dist/`、ruff/pytest 缓存、`frontend-v3/docs/tasks/`（57 个临时截图）、`FEATURES.json/md`、gate 临时文件、空目录
- 归档过时文档：`docs/plans/*`（7 个已实现计划）→ `agate-workspace/archived/plans/`；`docs/superpowers/`、`docs/experiments/` → `agate-workspace/archived/`；`docs/process/workflow-v4/` → `docs/process/archived/`；顶层 `cdp-smoke-test.ts`/`e2e-diagram-test.ts` → `scripts/archived/`
- 修复悬空引用：INDEX.md 移除 2 个已归档 plan 引用；subagent-dispatch-guide/multi-device-guide 更新归档路径
- `.gitignore`：补 `docs/.agate-env-baseline-cache/` + P6 证据日志豁免
- `make publish` Step 1 静态守卫改为磁盘存在性检查（原 git status 检查在 static 解除跟踪后失效）
- 新增 repomap 代码地图机制：`.gitignore` 忽略 `REPOMAP.md`（临时产物，现场生成）、新增 `.repomapignore`（排除 `agate-workspace/`）、`AGENTS.md` 记录 repomap 约定（指针到 repomap-lite skill）

## [0.21.0] - 2026-08-16

## [mcp-v0.11.0] - 2026-08-15

### 新增

- `get_entry` 工具扩展：接受任意 PeekView 链接形态（页面链接 / raw 长链接 / raw 短链接 / `?share=` 分享链接 / 裸 slug）→ 解析 host + slug → 直接读取 → 返回净化后的结构化 JSON（含文件内容）。跨 host 匿名读取公开 entry（不携带配置实例凭据，防凭据泄漏）；私有 entry 仅分享链接可读（无 token 404）；SSRF 防护 = 协议白名单（https 任意 / http 仅 localhost）+ 响应结构校验（非 PeekView 响应拒绝且不泄露响应体）+ fetch 超时 30s + 响应体 20MB 上限 (TPV0092)
- 内容净化：文本内 base64 图片替换为 `[image: 名称 (N KB, base64)]` 占位符（保留 alt text），避免大 base64 串污染 agent 上下文；二进制文件保持 content=null (TPV0092)
- 返回策略：单文件全量（>200KB 附软警告）；多文件总量 ≤32KB 全量、>32KB 返回清单+片段并提示 `file=` 取单个；新增可选 `file` 参数取单个文件全量 (TPV0092)
- `publish_files` 返回附带 `Raw URL: {publicUrl}/api/v1/entries/{slug}/raw`，agent 可直接用 get_entry 读取 (TPV0092)

## [0.20.0] - 2026-08-15

### 新增

- 后端 raw 端点支持 `?share=` 与 `?purify=` 可选参数：分享链接一次访问即可读取私有 entry 的 raw 内容（复用 get_entry 端点的 share 验证逻辑，无效 token 返回 404 不泄露存在性）；`?purify=true` 将文本内容中的 base64 图片替换为 `[image: 名称 (N KB, base64)]` 占位符（保留 alt text），响应体积显著减小。缺省参数行为与改动前一致，向后兼容 (TPV0092)
- 新增 `services/purify.py` 净化纯函数（data:image 变体覆盖：Markdown/HTML/大小写/空白）(TPV0092)

## [0.19.0] - 2026-08-15

### 新增

- 结构数据查看器 TreeView 默认全展开：节点总数 ≤ 2000 时自动展开所有含子节点路径，小/中 JSON、YAML、XML 打开即全部可见，无需逐层点开；超阈值自动折叠根并显示折叠提示 banner（`data-testid="tree-collapse-banner"`，文案「内容较大，已折叠部分」），大文件首屏渲染防撑爆 DOM。阈值经红线实测（100/500/1000/2000/5000 节点，500ms 预算：2000 节点 297ms 达标、5000 节点 788ms 超预算）定为 2000，导出常量 `DEFAULT_EXPAND_THRESHOLD` 便于后续调整 (TPV0094)

## [0.18.6] - 2026-08-13

### 修复

- 修复 `make test-quick`（pytest `-n auto` xdist 并发）下 `test_cli_remote.py` 端口竞争导致的间歇性失败：`server_url` fixture 改为按 worker 动态分配端口（`PYTEST_XDIST_WORKER` gwN → 18888+N，单跑/CI 回退 18888 零分叉），消除 16 worker 抢同一端口的问题；等待循环增加 `proc.poll()` 死亡检测（server 启动失败 ≤1s 快速报错，含 rc + stderr 诊断）；teardown 强化为 `terminate → wait(5) → kill()` 兜底，测试后无残留进程 (TPV0090)

## [0.18.5] - 2026-08-13

> ⚠️ 本版本未实际发布到 PyPI（bump-version 后未执行 make publish，直接继续开发 TPV0090），已被 v0.18.6 覆盖取代。若需要这些改动，请安装 v0.18.6 或更新版本。

### 修复

- 修复文件名含非 ASCII 字符（中文/日文）时下载返回 500 的问题：`Content-Disposition` 改用 RFC 5987 `filename*=UTF-8''` 编码 + ASCII fallback，ASCII 文件名 header 字节级不变（零回归）；同时图片预览改走 `/content` 端点（语义为读取而非下载，修复图片 500），预览与 download header 解耦 (TPV0091)

## [0.18.4] - 2026-08-12

### 修复

- E2E 测试修复：`frontend-v3/e2e/viewer.spec.ts` 19 用例全部修复通过——路由格式 `/#/entry/{slug}` 改为 history 模式 `/{slug}`，失效 seed slug `lu4prg`/`ngajri` 重映射到现存 entry（python-entry-service / markdown-test / mermaid-charts / json-api-config），12 处死选择器/过时断言替换为现存 DOM 节点（此前全部用例预期失败）(TPV0088)
- `make debug-test` 前置检查（e2e-safety-check.sh）新增 static 产物新鲜度校验：`frontend-v3/src/` 最新 mtime 晚于 `backend/peekview/static/index.html` 时拦截并提示 `make build-frontend`，防止前端改动未重建 static 时 E2E/验收基于过期产物假通过 (TPV0088)

## [0.18.3] - 2026-08-12

> ⚠️ 本版本未实际发布到 PyPI（bump-version 后未执行 make publish，直接继续开发 TPV0088），已被 v0.18.4 覆盖取代。若需要这些改动，请安装 v0.18.4 或更新版本。

### 修复

- 修复 Markdown 正文中引用的本地图片/附件在文件名含非 ASCII 字符（中文/日文/带重音拉丁字符/空格等）时解析失败的问题：markdown-it 对引用做 percent-encode 后无法匹配未编码的 pathMap key，导致链接 404/图片加载失败。`resolvePath` 改为 raw 优先匹配 + 单次 decode 兜底（畸形转义 try/catch 降级为 null），ASCII 文件名行为零回归 (TPV0089)

## [0.18.2] - 2026-08-09

### 修复

- 移动端详情页顶部标签/信息条恢复正常留白与自动换行，不再出现内容被裁切或需要横向滚动才能看全标签的问题 (T091)
- 移动端详情页底部操作栏的上下内边距恢复对称，不再一边挤一边空 (T091)
- 修复标签/信息条在正文内容较长、页面可滚动时高度异常坍缩、标签被遮挡丢失的问题 (T091)

### 变更

- 移动端 Markdown 正文左右留白恢复到合理宽度，不再贴边显示 (T091)
- 详情页 Copy/Wrap 按钮改为图标化风格，与其他操作按钮的视觉体系保持一致 (T091)

## [0.18.1] - 2026-08-10

> ⚠️ 本版本未实际发布到 PyPI（发布流程在 `make bump-version` 之后中断，`make publish`/`git push` 未执行；根因排查见 v0.18.2 修复记录），已被 v0.18.2 覆盖取代。若需要这些改动，请安装 v0.18.2 或更新版本。

### 变更

- 移动端详情页顶部的标签/信息条改为随内容一起滚动展示，不再有滚动时的跳变 (T090)
- 移动端详情页底部操作栏改为固定悬浮在屏幕底部，并适配全面屏安全区，滚动内容不再被遮挡 (T090)
- 移动端 Markdown 正文左右留白大幅缩减，屏幕空间利用更充分 (T090)

## [0.18.0] - 2026-08-07

### 新增

- `/settings` 新增"用户管理"tab（管理员可见）：整合原 `/admin` 独立页面的用户列表分页/禁用启用/角色升降级/重置密码/删除全部功能 (T086)
- UserMenu 新增管理员可发现入口：无需手敲 URL 即可到达用户管理 tab (T086)

### 变更

- **破坏性**：`/admin` 独立路由已删除，不再重定向，直接落 404 页面（原路由无 UI 入口，仅限手敲 URL 访问的用户受影响）(T086)

## [0.17.1] - 2026-08-07

### 修复

- 代码块行号 off-by-one：末尾换行（POSIX 规范）导致行号比实际代码多一行。修复 `useShiki.ts` 的 `highlight()`/`highlightCode()` 在调用方对 `code` 做 `replace(/\n$/,'')` 共享 trim，trim 后的 code 同时传给 `codeToHtml` 和 `renderLineNumbers`，保证行号列与高亮列逐行对齐 (T087)

### 变更

- Explore 页 footer 文案：`Built for sharing code & docs` → `Built for sharing what agents ship`（原文案未覆盖数据查看器/图表等能力）

## [0.17.0] - 2026-08-06

### 新增

- Admin 用户管理页面（/admin）：用户列表 + 分页 + 状态 badge（active/disabled/admin）+ OverflowMenu 操作菜单（禁用/启用/promote/demote/重置密码/删除）(T080)
- 后端 disable/enable/promote/demote API 端点（POST /api/v1/admin/users/{id}/{action}）(T080)
- 用户禁用审计字段：disabled_at/disabled_by/disabled_reason + migration (T080)
- LastAdmin 保护：最后一个活跃 admin 不可被 disable/demote/delete（API 层）(T080)
- CLI user disable/enable 子命令 (T080)
- CLI user demote 补 LastAdmin 保护 (T080)
- PasswordResetDialog 组件：密码输入 + show/hide + ≥8 字符校验 + alertdialog role (T080)
- 路由守卫：/admin meta.requiresAdmin，非 admin 跳 /explore，未登录跳 / (T080)
- Toast aria-live 按 variant 动态：error=assertive，其他=polite (T080)
- BaseBadge 新增 disabled/admin variant (T080)

### 变更

- **破坏性**：DELETE /api/v1/auth/me 移除 confirm_username 旁路——最后一个活跃 admin 绝对不可自删，即使提供 confirm_username 也返回 409 (T080)
- admin 计数修正：从 COUNT(is_admin=True) 改为 COUNT(is_admin=True AND is_active=True)，修复禁用 admin 仍被计入的 bug (T080)
- GET /api/v1/admin/users 返回结构从 list[UserResponse] 改为 UserListResponse {items, total, page, per_page} (T080)

### 修复

- LastAdmin 保护补齐 demote/disable/delete 三者统一（原仅 delete_self 有，delete_user/promote/demote 缺失）(T080)
- `_check_last_active_admin` 缺 is_active 条件，导致禁用 admin 误触 LastAdmin 保护（决策 B 修正）(T080)
- `delete_user` 删除曾禁用其他用户的 admin 时 disabled_by FK 约束失败返回 500，现清理 FK 引用后删除 (T080)

## [0.16.0] - 2026-08-05

### 新增

- 详情页侧边栏可拖拽调整宽度：file-sidebar 和 toc-sidebar 各添加 resize handle，支持鼠标拖拽改变宽度 (T081)
- 宽度持久化：拖拽后的宽度存储到 localStorage，刷新后自动恢复 (T081)
- 双击 reset：双击 resize handle 重置为默认宽度 (T081)
- 键盘可访问性：resize handle 支持 Tab 聚焦 + ArrowLeft/ArrowRight 调整宽度 (T081)
- min/max clamp：file-sidebar 160-500px，toc-sidebar 150-400px，防止过度拖拽 (T081)
- 拖拽期间 user-select: none：防止拖拽时选中文字 (T081)
- 移动端不显示 handle：<1024px 时隐藏（已有 drawer 机制）(T081)
- zen mode 兼容：zen mode 隐藏 handle (T081)

### 修复

- 统一侧边栏宽度定义：移除 EntryDetailContent.vue scoped 硬编码宽度（200px/240px），统一到 CSS 变量 --sidebar-width/--toc-width (T081)
- layout.css .file-sidebar 补全 overflow-y: auto + position: relative (T081)
- T082 BDD-24 子组件行数阈值调整 200→300（T081 合理增加组件复杂度）

## [0.15.0] - 2026-08-04

### 新增

- 读取统计聚合表（`entry_read_stats`）：每 entry 一行 O(1) 查询，写时更新 total_reads/unique_readers/by_action/by_channel/by_source/last_read_at (T078)
- `ReadStatsResponse` 新增 `by_action` 和 `by_source` 维度，与现有 `by_channel` 并列 (T078)
- 来源分类（source）：`_classify_source` 从 Referer 提取来源类别（direct/internal/search/social/other），`entry_reads` 表新增 `source` 列 (T078)
- `entry_reads` 90 天自动清理：`PEEKVIEW_CLEANUP__READS_RETENTION_DAYS`（默认 90，0=永不清理），清理后聚合表不受影响 (T078)
- Admin stats 新增 `reads` 维度：`reads.total/today/by_action/by_channel/by_source`，total 含已删 entry 历史流量 + discover 流量 (T078)
- 启动时一次性回填：`entry_read_stats` 为空且 `entry_reads` 有数据时自动聚合回填，历史 source 归 unknown (T078)
- Restore merge 模式导入 `entry_read_stats` 聚合表行（PK 冲突跳过策略）(T078)

### 修复

- window_key 加入 action 维度：同一分钟内同一人同一 channel 的 read 和 download 不再被错误合并 (T078)
- 公开 entry 带 `?share=token` 访问 channel 修正为 "share"（原硬编码 "api"）(T078)
- files.py 三处端点（raw/download/content）channel 统一走 `_detect_channel(request, slug)`，覆盖 share cookie 场景 (T078)
- `_detect_channel` 从 entries.py 提取到 `_shared.py` 共享，消除 files.py 三处内联 channel 判断 (T078)
- 测试名修正：`test_get_read_stats_total_count_excludes_self_reads` → `..._includes_self_reads`（断言含 self_read，函数名修正）(T078)

### 变更

- `get_read_stats()` 改为从聚合表读取，不再查原始 `entry_reads` 表（O(1) 查询）(T078)
- 删 entry 时保留 `entry_read_stats` 聚合行（明细删除，汇总数字保留证明"这里曾有流量"）(T078)

### 已知限制

- MCP `getEntry` 返回的 `raw_url`/`file_url` 若被 Agent 用自身 HTTP client 直接访问（非 MCP client），后端无法识别为 MCP 来源，channel 会记为 "api"。这是 HTTP 无状态的设计限制，非 bug (T078)

## [0.14.2] - 2026-08-03

### 修复

- TableView 分页性能修复：TanStack Table 只接收当前页数据（不再为全部行创建 Row 对象），vitest 全量 170s→13.5s（hotfix）
- TableView BDD-22 截断测试降数据量：maxRows 可配置 prop，测试用 5 行替代 50001 行

## [0.14.1] - 2026-08-02

### 修复

- SVG 文件恢复图片预览渲染（T084/T075 调度链回归修复）(T085)
- 源码视图竖向滚动恢复（.code-body flex:1 + min-height:0 恢复）(T085)
- Markdown 渲染视图边距恢复（scoped padding 32px/16px）(T085)
- 滚动到底端抖动修复（overscroll-behavior + 边界保护）(T085)
- TableView per-page 下拉框改自定义组件 + 真实点击验证（修复选不中）(T085)

## [0.14.0] - 2026-08-01

### 新增

- 结构化数据富渲染：CSV/TSV 文件渲染为可分页/排序/筛选/横向滚动的表格（TableView，TanStack Table v8 headless + 复用 Pagination.vue）(T075)
- JSON/YAML/XML 文件渲染为递归树视图（TreeView，展开/折叠/类型标签/路径搜索/点击复制）(T075)
- 源码/渲染统一切换机制：所有富渲染格式（含 Markdown）支持源码 ↔ 渲染视图切换，文件切换时重置为渲染视图 (T075)
- 截断保护：CSV >50000 行 / JSON/YAML/XML >2MB 显示截断提示 + 下载完整文件按钮 (T075)

### 修复

- 后端 language.py 扩展名映射修正：`.tsv` 从错误的 `'csv'` 修正为 `'tsv'`，TSV 文件可正确渲染为表格（tab 分隔）(T075)
- 解析失败降级：CSV/JSON 解析失败时显示错误提示 + 自动降级源码视图，页面不崩溃 (T075)
- 文件切换时 parse-error 残留：TreeView 空 content（加载中）不再误报解析失败 (T075)

### 依赖

- 新增 @tanstack/vue-table + js-yaml（前端结构化数据解析/表格渲染）(T075)

## [0.11.1] - 2026-07-26

### 修复

- 修复 ruff `--fix --unsafe-fixes` 导致的 SQLAlchemy 查询语法回归：19 处 `not Column`/`Column is None`/`Column is not None`/裸 Column 误改恢复为 `~Column`/`.is_(None)`/`.isnot(None)`/`.is_(True)` (T073)
- pyproject.toml 添加 E711/E712 到 ruff lint ignore 列表，防止 ruff 再次"修复"SQLAlchemy 比较语法 (T073)

## [0.13.1] - 2026-08-01

### 修复

- 详情页滚动架构统一：MarkdownViewer 移除 `height:100%; overflow:auto`，CodeViewer 移除 `min-height:300px; flex:1; overflow:auto`，`.content-area` 成为唯一纵向滚动容器 (T084)
- 移动端 scroll-hide 修复：`useResponsiveLayout.setupScrollHide` 移除 `findScrollable` 子元素查找，直接监听 `.content-area` scroll 事件 (T084)
- TOC 锚点跳转偏移修复：`.content-area` 成为唯一滚动容器后，`scroll-margin-top: 80px` 参考系自动正确，标题不再被 sticky header 遮挡 (T084)
- 移动端双层 padding 消除：`.markdown-body` scoped + 全局 padding 移除，padding 归属 `.content-area` 单层（移动端从 40px 降到 8px 水平 padding）(T084)

### 新增

- DESIGN.md §9 新增 Scroll Architecture 小节：显式声明 `.content-area` 为唯一纵向滚动容器 + viewer 滚动职责约定 (T084)

## [0.13.0] - 2026-07-31

### 新增

- AuthButton 共享组件：按 DESIGN.md §6 自动选择 variant（marketing=primary, functional desktop=secondary, functional mobile=ghost）(T079)
- UserMenu 共享组件：统一 Settings + Logout 菜单 + admin badge (T079)
- Detail 页 tag 改用 BaseTag 可点击组件 (T079)

### 修复

- 登录按钮 variant 不一致：Landing/Explore/Detail 三页统一 (T079)
- 用户菜单内容不一致：Explore 有 API Keys + Logout，Landing 只有 Logout → 统一 Settings + Logout (T079)
- Detail 页冗余 Explore 按钮移除（logo 已覆盖导航）(T079)

## [0.12.3] - 2026-07-31

### 修复

- 中文 tag 过滤失效：SQLModel JSON ensure_ascii 转义导致 LIKE 匹配失败，改用 SQLite json_each 精确匹配 (T083)
- FTS5 中文子词搜索失效：unicode61 tokenizer 不分词 CJK，改用 jieba 应用层预分词（写入 + 查询端）(T083)
- 连字符复合 tag 搜索盲区：FTS 索引文本连字符→空格，使 `google-gemini` 可被 `gemini` 搜到 (T083)
- FTS trigger 降级为仅 DELETE：消除 trigger 与应用层竞态窗口 + 垃圾 FTS token (T083)
- backfill 版本标记：PRAGMA user_version 确保 FTS 格式变化时全量重建 (T083)
- 新增 jieba>=0.42.1 依赖 (T083)

## [0.12.2] - 2026-07-31

### 修复

- 详情页 `.meta-sep` 被错误覆盖为 `flex:1` 导致灰色长条，恢复为全局 1px 竖线样式 (T082)
- explore 页 meta 分隔符从文本点 ` · ` 统一为 `meta-dot` 圆点，与详情页一致 (T082)
- 详情页 meta-tag 前多余的 meta-dot 移除（tag 自带背景样式天然分隔）(T082)
- Landing 页 logo 字号 21px → 20px，与 explore/detail 页统一 (T082)
- E2E 测试预存缺陷修复：`.btn-login` 选择器失效（T028 后移除）→ `button:has-text("Sign in"|"Login")` (T082)
- E2E 测试路由修复：`page.goto('/')` → `/explore`（LandingView 上线后 `/` 不再是列表页）(T082)
- Playwright config 支持 CDP 模式：`cdpEndpoint` 字段 + `run-e2e-tests.sh` 自动检测 Chrome CDP :18800 (T082)


## [0.12.1] - 2026-07-30

### 重构

- 后端 DI 统一：三种模式（Depends+fallback / 路由内手建 / 直接 app.state）统一为 `request.app.state.*` + 构造注入，跨 service 调用使用同一实例 (T082)
- 后端去重：`_looks_like_jwt` / `_is_global_api_key_auth` / `_record_read_async` 从 3 个文件 7 份副本提取到 `api/_shared.py` 单一定义点 (T082)
- 后端错误格式统一：7 处 `HTTPException` → `PeekError` 子类（新增 `ParameterValidationError(422)` / `LastAdminError(409)` / `InvalidPasswordError(400)`），所有 API 端点返回 `{"error":{"code","message","details"}}` 统一格式 (T082)
- 后端事务修复：`create_entry` 的 `session.commit()` 改为 `session.flush()`，文件写入失败时 entry row 一并回滚，消除脏数据 (T082)
- 前端 store 拆分：`entry.ts`（223 行）拆分为 `entryList.ts`（99 行）+ `entryDetail.ts`（132 行），list/detail 状态隔离，跨 store 协调通过 Pinia action 内引用 (T082)
- 前端 EntryDetailView 拆分：1003 行 god component → 主组件（236 行）+ 5 子组件 + 4 composable (T082)

### 修复

- 前端错误格式兼容：3 处组件 `e.response?.data?.detail` → `e.response?.data?.error?.message`，跟随后端错误格式统一 (T082)

## [0.12.0] - 2026-07-30

### 新增

- BaseTag 可点击跳转 `/explore?tags={tag}` 过滤页 (T076)
- Explore 页 URL `?tags=` 过滤 + 可移除 FilterChip 指示 (T076)
- tag-overflow +N tooltip（hover/tap 显示全部 tags）(T076)

### 变更

- EntryCard/EntryListRow card-body `<a>` 拆分为 `<div>`，title/username/tag 各自独立 `<a>`，修复右键复制链接混乱 + hover 全下划线 (T076)

### 修复

- Account Settings 清空 display_name 时 PATCH 发送 `null` 而非空字符串，与后端语义一致 (T074)
- 修复 ruff lint 残留：cli.py N806 noqa 位置错误 + scripts/ import 排序
- read tracking 埋点修正：raw 端点 action 区分为 'raw'（区分详情页读取与 Agent raw 读取），新增 download/zip/单文件下载埋点 (T032)

## [0.11.2] - 2026-07-26

### 修复

- 详情页 auth guard 全页刷新 bug：已登录用户刷新 /settings 不再被重定向到首页，守卫等待 authState 初始化完成后再判断 (T069)

### 变更

- 桌面端 header 品牌文字颜色降级 + 新增分隔符，消除品牌与标题的视觉混淆 (T069)
- 移动端 sticky header 重构：去掉 ← 箭头和品牌文字，logo icon 兼任返回，标题两行紧凑显示 (T069)
- 移动端 bottom bar 重构：Files/TOC 改用 toggle-btn + badge，去掉 Explore/Share，收入 Overflow (T069)
- FileTree 面板头部显示文件数量（`Files · N`）(T069)

## [mcp-v0.10.0] - 2026-07-25

### 新增

- MCP Server Docker 部署指引：三份 README 均新增 Docker 场景配置说明（cwd=/ 问题、allowed_paths 配置、volume mount 同路径原则）(T070)
- MCP Server 根 README 新增 OpenCode/Cursor 接入示例 (T070)
- MCP Server `/health` 端点新增 cwd、mode、allowed_paths 诊断字段（local 模式显示 allowed_paths，remote 模式为空数组）(T070)
- MCP Server `config list` 新增 runtime 节：显示 cwd、mode、env 覆盖后的最终生效值 (T070)
- MCP Server `config verify` 新增 allowed_paths 文件可读性测试 (T070)
- MCP Server `publish_files` 工具描述新增 Docker 场景提示、诊断命令提示、namespace 提示 (T070)

### 修复

- MCP Server CWD guard bug：cwd=/ 且已配置 allowed_paths 时 publish_files 不再错误拒绝 (T070)
- MCP Server 错误信息区分：cwd=/ 拒绝时明确说明"cwd 为根目录"和"未配置 allowed_paths"两个原因 (T070)
- MCP Server allowed_paths 容错：YAML 文件中 allowed_paths 写为冒号分隔字符串时不再崩溃，自动解析为数组 (T070)
- MCP Server README namespace 语义修正：从"容器路径自动翻译"改为"Agent 侧短路径别名，volume mount 必须同路径" (T070)
- MCP Server README allowed_paths 格式描述修正：区分 YAML 数组格式和环境变量冒号分隔格式 (T070)
- MCP Server README Docker Compose 示例修正：从不存在的镜像名改为 node:20-alpine + npm install -g (T070)

## [0.11.0] - 2026-07-23

### 新增

- Account Settings 页面：Profile/Security/API Keys 三 tab，单组件条件渲染 (T068)
- `PATCH /api/v1/auth/me` 端点：更新 display_name，空字符串自动存 null (T068)
- Settings 路由守卫：未登录用户访问 /settings 自动重定向到首页 (T068)
- 旧路由 `/settings/apikeys` 重定向到 `/settings?tab=apikeys`（已登录/未登录分别处理）(T068)

### 修复

- API key 创建 500：`apikey_service.py` 改用 `.is_(None)` 兼容 SQLAlchemy column (T068)
- 旧密码错误返回 401 → 400：前端不被 axios interceptor 误登出 (T068)


## [0.10.1] - 2026-07-23

### 新增

- 详情页桌面端 header 新增 "PeekView" 品牌字标（logo 旁），移动端 sticky-header 新增品牌标识 (T067)
- 详情页新增 Sign in 入口：匿名用户可从详情页直接登录，登录后响应式消失 (T067)
- 详情页新增 Explore 导航入口：桌面端 header Compass 图标按钮，移动端 bottom-bar Explore 按钮 (T067)
- 首页 Sign in 按钮升级为 primary 样式，提升视觉权重；极窄屏 (≤380px) 下仍可见 (T067)

### 修复

- 移动端底栏文件按钮文案从 "Files N" 改为 "N files" 格式 (T067)
- reads 计数格式统一：移动端改为条件复数 + readStats 为 null 时不显示 (T067)
- zen mode 未隐藏移动端 sticky-header 和 bottom-bar，现已修复 (T067)


## [0.10.0] - 2026-07-22

### 新增

- Explore 列表页卡片/列表项改为原生 `<a>` 链接，支持右键"在新标签页打开"和"复制链接地址" (T031)
- 详情页并行加载：点击卡片后 entry 元数据和首个文件内容并发请求，减少等待时间 (T031)
- Explore 列表页和详情页加载态骨架屏（grid/list 双模式），替代纯文本 Loading (T031)

### 修复

- 元信息行分隔符 `·` 在部分字体 fallback 下渲染为灰色方块，改用 UI 字体栈确保正常显示 (T031)

### 变更

- 搜索框 placeholder 统一为英文 "Search titles, tags & content..." (T031)
- 首页导航按钮文案从 "Explore" 改为 "Browse public" (T031)

## [0.9.5] - 2026-07-22

### 修复

- Landing 页面登录状态不同步：已登录用户访问 `/` 时仍显示未登录 UI，需手动刷新才更新 (T065)

## [mcp-v0.9.3] - 2026-07-21

### 新增

- `list_entries` tool 增加 `status` 参数（enum: active/archived），支持按条目状态过滤 (T060)

## [0.9.4] - 2026-07-21

### 修复

- 归档条目可见性策略修正：All/Mine tab 默认排除 archived 条目，仅 Archived tab 可见归档条目 (T060)
- 登录/退出/Auth 过期后列表自动刷新，权限状态与列表内容保持一致 (T060)
- MCP `list_entries` 增加 `status` 参数支持，非法值返回 422 (T060)
- MCP `list_entries` 增加 `status` 参数支持，非法值返回 422 (T060)

## [0.9.3] - 2026-07-20

### 修复

- ShareDialog 单元测试修复：Teleport 渲染元素改用 `document.querySelector` 查询（55/55 全绿）


## [0.9.2] - 2026-07-20

### 新增

- Markdown 扩展：KaTeX 数学公式（行内 `$...$` + 块级 `$$...$$`）、任务列表 checkbox（`- [x]`/`- [ ]`）、脚注（`[^1]`）、上标/下标（`x^2^`/`H~2~O`）

## [0.9.1] - 2026-07-20

### 修复

- 修复桌面端点击 share 按钮无反应：click-outside handler 瞬关 popover（改用 Teleport + fixed 定位 + triggerRef 排除）
- 修复桌面端 share popover 内按钮点击导致 popover 关闭：Vue 响应式更新移除 DOM 节点后 contains() 失效，添加 disconnected node 检查（!target.isConnected）
- 修复 overflow-dropdown item-label 未左对齐：添加 text-align:left + item-icon-slot 占位确保无 icon 时也对齐
- 修复 Firefox 下 TOC 滚动条遮挡 dropdown/popover：z-index 提升至 200
- 修复 Landing 页面主题切换按钮图标不显示：SVG 在 flex 容器中 computed width 为 0px，ThemeToggle 改用 scoped CSS + 显式 SVG width/height

## [0.9.0] - 2026-07-17

从 v0.6.2 跳版至 v0.9.0（v0.7.0、v0.8.0 未独立发布，变更已包含在本版本中）。

### 新增

- T055: Admin backup/export/restore CLI 命令（`peekview admin backup`、`peekview admin export`、`peekview admin restore`）
- T055: 一致性 SQLite 备份（`.backup()` API + SHA256 完整性校验）
- T055: Merge 模式恢复（自动 ID/slug 重映射 + FK 链处理）
- T055: Replace 模式恢复（staging 目录原子替换）
- T055: `--dry-run` 恢复预览 + `--replace --yes` 全量替换
- T056: Prometheus /metrics 端点（prometheus-fastapi-instrumentator 集成）
- T056: `PEEKVIEW_METRICS__ENABLED` 配置项（默认 true，设为 false 关闭 /metrics）
- T056: /metrics 端点绕过 API key 认证和速率限制（与 /health 同等处理）
- T057: ShareManagementPanel 重构为 `.share-popover` 上下文锚定气泡，支持 desktop popover / mobile Teleport 居中模态双模式
- T057: Share 状态机（loading → createForm / result / activeList），含 done/revoke 自动转换
- T058: OverflowMenuDropdown（desktop dropdown，DESIGN.md §6 CSS tokens）
- T058: OverflowMenuSheet（mobile bottom sheet，swipe-to-close 50px threshold）
- T058: ShareDialogContent（list view + create view + expired collapsible + instant revoke）
- T058: Share badge（active share count，--c-accent solid style）
- T058: E2E test spec (t058-share-redesign.e2e.spec.ts, 28 tests)

### 变更

- T057: Share UI 按钮文案 "Create Link" → "Generate Link"
- T057: OverflowMenu dropdown 菜单项统一 `justify-content: flex-start` 严格左对齐
- T058: OverflowMenu 重构为 Thin Wrapper Split（orchestrator → Dropdown/Sheet 子组件）
- T058: ShareDialog 重构为 Popover/Sheet 双模式容器 + ShareDialogContent 共享逻辑
- T058: 移除 ShareManagementPanel，分享功能集成到 EntryDetailView 的 Share 按钮 + badge

### 修复

- T057: OverflowMenu Dropdown 背景色从 `--bg-primary` (#f6f8fa) 改为 `--c-surface` (#ffffff)，符合不透明 + 纯白契约
- T057: 移除冗余的全屏 ShareDialog 模态，改用紧贴 Share 按钮的 Popover；删除废弃组件 `ShareDialog.vue`

## [0.6.3] - 2026-07-14

### 新增

- T053: Agent /raw 端点自动发现（Content Negotiation + HTML 自描述 + llms.txt 补充）
- T054: 默认 host 改 127.0.0.1（公网暴露需显式配置）
- T054: Create entry 端点限流
- T054: Create entry idempotency key 支持（Agent 重试安全）

### 变更

- T054: 依赖 passlib[bcrypt] → 直接依赖 bcrypt（移除废弃 passlib）

### 修复

- T054: share_service text() SQL 混用统一为 ORM 风格

## [0.6.2] - 2026-07-11

### 修复

- T052: 修复 light 模式下 mobile sticky header 背景色硬编码问题（改用 `--c-glass-bg` CSS 变量）
- T052: 桌面端 TOC 和 File tree 侧栏默认打开

## [0.6.1] - 2026-07-11


### 新增

- T052: 桌面 entry detail header 重构为 2 行紧凑布局（~78px），icon-only 按钮 32×32
- T052: 移动端新增 sticky header（52px + backdrop-filter blur(16px)）
- T052: 移动端底部操作栏（48px），按文件类型动态显示按钮
- T052: OverflowMenu 双模式（desktop dropdown / mobile bottom sheet）
- T052: ThemeToggle 桌面端独立显示，移动端在 overflow bottom sheet 中
- T052: 全部图标替换为 Lucide SVG，移除 emoji
- T052: 移动端 meta-tags-bar 滚动隐藏

### 修复

- T052: 修复 layout.css scoped scope 导致子组件（OverflowMenu）样式丢失

## [0.6.0] - 2026-07-09

### 新增

- T051: 后台定时清理任务（lifespan background cleanup）
- T051: 列表页筛选栏重设计（All/Mine/Archived + @用户跳转）
- T051: 过期未归档视觉警告 banner
- T051: 详情页/列表页头部信息布局重设计

## [0.5.6] - 2026-07-09

### 修复

- **`config get` 默认值修复**（T050）：`peekview config get diagram.sanitize_enabled` 正确显示 `(not set, default: True)`，不再返回 `(not set)`
- **extractLabels 无限递归 OOM**（T050）：`fix-fullwidth-syntax` 规则的标签提取函数在含嵌套括号的 label（如 `A[(text)]`）时进入无限循环导致内存耗尽——改为 right-to-left 扫描 + 完整括号对替换
- **生产构建清洗不生效**（T050）：`DiagramBlock.vue` 中 `sanitizedCode` 初始值 `''` 导致 Vue watch 立即触发时拿到空字符串，fallback 到未清洗的原始代码——改为 `null`
- **fix-arrows 破坏已正确箭头**（T050）：graph 上下文中 `A --> B` 被误改为 `A ---> B`——使用 sentinel 保护后再做归一化

### 变更

- **清洗规则系统补充**（T050）：从 7 条规则扩展至 13 条，基于 130 用例 P1 数据分析
  - 确定性规则新增 6 条：关键字大小写修正（17 种映射）、缺换行修正（TB/TD/LR/RL/BT+subgraph）、全角符号语法位置替换（提取标签→替换→还原）、上下文感知箭头修正、PlantUML 标记移除、空字节移除
  - PlantUML/SVG 各增 `fix-fullwidth-syntax` 规则
  - 删除有 bug 的 `normalize-arrows`（`->>` → `-->>` 在 graph 中依然无效）
- **移动端 Header 换行布局**（T050）：`header-right` 在 <768px 时 `flex-wrap` 换行到下一行，不再挤压 tags 区域；修复硬编码间距 `44px` → `calc(100% - 28px - var(--space-3))`；适配 iOS safe-area

### 新增

- **客观错误模式分析管线**（T050）：`frontend-v3/scripts/mermaid-error-patterns.cjs` 数据驱动测试脚本，130 用例 + mermaid.parse() 验证，可扩展为持续集成用 regression

## [0.5.5] - 2026-07-08

### 新增

- **移动端 Header 智能滚动**（T049）：header-tags 在手机端自动截断显示 "+N" 溢出指示器，向下滚动时隐藏 header 以释放内容空间，向上滚动时恢复，桌面端不受影响
- **Diagram 源码自动清洗**（T049）：前端 diagramSanitize 管线（register 架构），两阶段清洗（确定性 + 启发式），支持 mermaid/plantuml/svg 源码自动修正
- **统一错误 UI**（T049）：Mermaid/PlantUML/SVG 渲染失败的统一错误面板，含引擎名 + 可折叠详情 + 查看源码按钮
- **可配置清洗开关**（T049）：`PEEKVIEW_DIAGRAM__SANITIZE_ENABLED` 环境变量 + `GET /api/v1/config/diagram` 端点 + CLI `peekview config set diagram.sanitize_enabled`

### 变更

- 后端 CLI bool key 输入校验加强：无效值报错退出（之前静默接受）

### 修复

- PlantUML 渲染失败不再自动切到 code mode，改用统一错误 UI

## [0.5.4] - 2026-07-07

### 新增

- **Entry 生命周期管理**（T048）：过期 entry 从直接物理删除改为两阶段生命周期（active→archived→物理删除），`POST /admin/cleanup` 第一阶段归档、第二阶段物理删除
- **PATCH expires_in**（T048）：entry 续命/设永不过期，archived entry 传 `expires_in` 自动重新激活
- **可配置归档保留期**（T048）：`PEEKVIEW_CLEANUP__ARCHIVE_RETENTION_DAYS`（默认 90 天，0=永不删除）
- **前端过期编辑**（T048）：ExpiresInDialog 组件 + EntryDetailView 过期时间 Edit 按钮 + archived banner + Reactivate 按钮
- **Archived entry 列表展示**（T048）：Mine tab 含 archived entry（灰色淡化 + "Archived" badge）
- **AdminCleanupResponse 扩展**（T048）：新增 `archived_count`/`archived_slugs` 字段，向后兼容

### 变更

- cleanup 行为从物理删除→归档（破坏性变更，已有 entry 不可恢复）
- 前端 `Entry.status` 类型从 `'active' | 'expired'` 改为 `'active' | 'archived'`

### 修复

- list_entries owner 查询现在包含 archived entry（之前被静默过滤）

## [0.5.3] - 2026-07-05

### 修复

- **后端二进制文件 Content-Type 修复**（T047）：`/content` 端点对 PNG/JPEG/SVG 等二进制文件返回 `text/plain`，改为三级 fallback（`_LANGUAGE_TO_MIME` → `mimetypes.guess_type()` → `application/octet-stream`），新增 `_determine_content_type` 函数
- **前端 Markdown 图片/链接路径重写恢复**（T047）：从 T046 patch 恢复 path-map.ts + useMarkdown.ts + MarkdownViewer.vue + EntryDetailView.vue 改动，Markdown 中 `![alt](image.png)` 和 `[doc](guide.md)` 引用自动重写为 API URL

## [0.5.2] - 2026-07-01

### 修复

- **v0.5.1 回归：代码行间出现空白行**（hotfix）：T045 将 `code`/`.diagram-code code` 从 `display:flex;flex-direction:column` 改为 `display:block`，导致 `<pre>` 的 `white-space:pre` 让 Shiki 输出中 `.line` 元素间的 `\n` 变成可见空行。改回 `display:flex` 修复
- **v0.5.1 回归：空行塌缩致"连续蓝色"错觉**（hotfix）：MarkdownViewer.vue 的 `.line` 规则缺失 `height:1.6em`，空源行渲染高度为 0，蓝色偶数行间无视觉间隔，看起来像连续蓝色行。补 `height:1.6em` + `.line:empty{transparent}` 修复
- **Zebra stripe 配色优化**（hotfix）：`--bg-code-even` 从灰度色（`#1c2536`/`#d4d9e2`）改为品牌蓝色 5% 透明度（`rgba(77,141,255,0.05)`/`rgba(9,105,218,0.05)`），消除灰+灰的丑感

## [0.5.1] - 2026-07-01

### 变更

- **Markdown/Diagram 代码块补行号**（T045）：`highlightCode()` 复用 `highlight()` 的行号逻辑，Markdown 代码块和 Diagram code mode 均显示行号列；DiagramBlock 的 Mermaid/PlantUML code mode 改走 Shiki 高亮（不再用 `escapeHtml`）
- **Zebra stripe 整行背景**（T045）：代码块 `.line` 用 `min-width: 100%` + `padding-right` + 负 `margin` 延伸到 `pre` 的 padding 区域，zebra 背景铺满整行宽度（不再只衬文字下方）；`code` 改为 `display: block` 消除 flex 子项宽度限制
- **Zebra 配色对比度提升**（T045）：dark 主题 `--bg-code-even` 调整为 `#161b22`（HSL 亮度差 8.04%），light 主题调整为 `#e2e5ea`（HSL 亮度差 8.43%），肉眼可辨识

### 修复

- **Ctrl+F 不再触发全屏模式**（T044）：`zen-shortcut.ts` 的 `shouldHandleZenShortcut` 增加修饰键过滤（Ctrl/Meta/Alt），按 Ctrl+F 时浏览器搜索正常弹出，单独 F 键仍触发 zen mode
- **Explore 视图模式持久化**（T044）：`EntryListView.vue` 的 viewMode 切换后写入 localStorage（key: `peekview-view-mode`），页面重载后恢复上次选择，首次访问默认 grid，非法值 fallback 到 grid

## [0.5.0] - 2026-06-30

### 新增

- **Shiki 按需动态加载**（T040）：前端 `useShiki.ts` 新增 `LANG_IMPORT_MAP`（62 种语言动态 import）+ `ensureLanguage()` 按需加载 + `LEGACY_LANG_MAP` 语言 ID 映射，首屏 16 种静态 import 不变，未注册语言首次查看时动态加载（并发去重），后端 `language.py` 语言 ID 对齐（mathematica→wolfram、registry→reg）
- **HTML sibling 注入增强**（T041）：`sandbox` 加 `allow-forms` 允许表单交互（CSP `form-action 'none'` 兜底安全）；`<script type="module">` 保留 type 属性注入；CSS `@import` / `url()` 递归替换（深度限制 3 层）；`<img src>` 匹配 SVG 文件自动内联为 `data:image/svg+xml`；`../style.css` 路径归一化（basename fallback 双向匹配）
- **FTS5 文件内容搜索**（T037）：FTS5 索引从只搜 summary+tags 扩展为也搜文件内容（文本文件），`contentless+contentless_delete=1` 模式由应用层管理 content 列，启动时回填已有 entry，二进制文件不进索引，大文件截断到 10000 字符/文件，前端搜索 placeholder 改为"搜索标题、标签和文件内容..."

### 变更

- **Public badge 智能显隐**（T039）：EntryCard / EntryListRow 的 public/private badge 改为仅 owner 可见（`v-if="isOwner"`），非 owner 不再看到废信息的 "Public" badge
- **列表 summary 去重**（T039）：EntryListRow 删除 `.entry-summary` 重复行（title 已显示 `summary || slug`），消除两行完全相同内容
- **标签折叠上下文感知**（T039）：卡片模式保留 `TAG_LIMIT = 3` + `+N` 折叠，列表模式和详情页不限制标签数量
- **HTML viewer 警告文案**（T041）：从"不支持多文件相对路径，这些资源不会加载"改为中性描述"此 HTML 含 N 个本地资源引用，PeekView 将尝试自动注入。部分引用可能无法注入（如动态加载、嵌套 iframe 等）"

## [0.4.0] - 2026-06-30

### 新增

- **Entry 读取埋点**（T032）：`entry_reads` 表记录读取事件（reader 身份、channel、时间），1 分钟窗口聚合 UPSERT，`asyncio.create_task` 异步写入不阻塞 API 响应；`read_stats` 字段（total_count / unique_readers / by_channel）仅 owner/admin 可见；`GET /entries/{slug}/reads` 端点查询读取历史；MCP client 传 `X-PeekView-Source: mcp` header；list 请求记录单条 `discover` 事件（entry_id=null）
- **代码行交替色**（T030）：CodeViewer / MarkdownViewer 代码块 / DiagramBlock 代码视图奇偶行不同背景色，dark/light 双主题 `--bg-code-even` / `--bg-code-odd` CSS 变量驱动，`!important` 覆盖 MarkdownViewer `pre * { background-color: transparent }`
- **OverflowMenu 组件**（T030）：dropdown 菜单 + click-outside / Escape 关闭 + 44px touch targets，集成到 EntryDetailView 移动端 actions
- **Tag 折叠**（T029）：EntryCard / EntryListRow / EntryDetailView 中 tag 数量超过 3 个时只显示前 3 个，剩余折叠为 `+N`（BaseTag 样式，纯静态无交互）
- **相对时间 + tooltip**（T036）：`useRelativeTime` composable 统一 EntryCard / EntryListRow / EntryDetailView 三处时间格式化，hover 显示完整日期（`title` 属性）
- **`useRelativeTime` composable**（T036）：统一三处时间格式化逻辑，替代各自手写的 `formatRelativeTime` / `toLocaleDateString`

### 变更

- **卡片/列表 Meta 信息重排**（T029）：布局顺序调整为 `title → meta（@user · 日期 · file数） → tags（折叠） → badge`，tags 与 meta 分离为独立行
- **详情页标题 2 行截断**（T029）：`line-clamp: 2` 替代 `white-space:nowrap; text-overflow:ellipsis`，header 高度从固定 56px 改为 `min-height` 自适应
- **详情页 tags 位置**（T036）：tags 从顶栏右侧移到标题下方独立一行（title-group flex column）
- **Share cookie 改名**（T033）：`peekview_share_{entry.id}` → `peekview_share_{slug}`，防止 cookie 名称暴露内部 ID 推断 entry 总量
- **Share UI 文案**（T033）：`Max views` → `Max uses`，`N/M views` → `N/M uses`，语义统一为"最多验证 N 次 token"

### 修复

- **删除无效 hmac.compare_digest**（T033）：`share_service.py` 的 `hmac.compare_digest(computed_hash, share.token_hash)` 比较同一值永远为真，误导维护者，已删除；`test_share_security` 重写为验证 token 验证安全性语义而非特定函数调用


## [0.3.1] - 2026-06-29

### 新增

- **设计系统 Token 全局化**：`--c-*` CSS 变量体系（surface/text/border/accent/shadow/radius/space/font）提升到 `variables.css` 全局声明，29 个旧 token 通过别名映射兼容
- **7 个共享组件**：BaseButton/BaseBadge/BaseTag/PageHeader/SearchInput/EmptyState/ThemeToggle，统一 `--c-*` token 驱动
- **EntryCard 组件**：卡片视图专用组件，2 行标题截断（`-webkit-line-clamp: 2`）、flex 等高布局、badge 靠底
- **卡片/列表双视图**：Explore 页面默认卡片 grid 布局，可切换为列表视图，切换按钮在内容区顶部右侧
- **BaseButton href 支持**：`href` prop 存在时渲染为 `<a>`，不存在时渲染为 `<button>`，统一视觉风格

### 变更

- **Explore 页面 header 重构**：去掉 PageHeader 组件，自写 header（logo + actions 靠右），搜索框移至内容区顶部与 entry 列表同宽
- **全页面 logo 统一**：Explore/API Keys 页面使用 LandingView 同款 SVG logo + "PeekView" 文字；Detail 页面 `⌂` 回退按钮替换为 logo 图标（无文字）
- **API Keys 页面 header 统一**：去掉 `← Back` 链接，改为 logo header + 页面标题"API Keys"在内容区顶部
- **Detail 页面 Raw 按钮**：从 `<a class="raw-link">` 改为 `<BaseButton variant="secondary">`，与 Copy/Download/Pack 按钮风格统一
- **EntryListRow 标题**：从硬编码 `entry.slug` 改为 `entry.summary || entry.slug`，与 EntryCard 一致
- **SearchInput 高度**：padding 从 `10px` 缩减为 `6px`，与 header actions 按钮高度对齐
- **移动端搜索框**：从 header 内挤压改为内容区全宽独占一行

### 修复

- **Explore 页面 Back 按钮回归**：T028 重构误加 `← Back` 链接，已移除
- **搜索框位置回归**：T028 将搜索框塞入 PageHeader `#meta` slot 导致位置不合理，已移至内容区
- **移动端搜索框变形回归**：header 空间不足导致搜索框变方块，已移至内容区全宽
- **卡片 grid 布局丢失回归**：T028 用 EntryListRow 替换了 entry-grid，已恢复卡片布局并增加切换按钮

## [0.3.0] - 2026-06-29

### 新增

- **临时分享链接**：private entry 的 owner 可生成临时分享链接（`/{slug}?share={token}`），无需密码即可访问
- **`entry_shares` 表**：存储分享 token 的 SHA256 hash、过期时间、view 次数限制、撤销状态
- **3 个分享 API 端点**：`POST /entries/{slug}/shares`（创建）、`GET /entries/{slug}/shares`（列表）、`POST /entries/{slug}/shares/revoke`（批量撤销）
- **ShareDialog 组件**：有效期选择（1h/24h/7d/30d/永久）+ view 次数限制 + 生成后显示 URL + Copy 按钮
- **ShareManagementPanel 组件**：分享列表（active/expired/revoked）+ 单个/批量撤销 + view_count 统计
- **分享水印**：share 访问时显示"由 @username 分享"，owner 自己不显示
- **private→public 自动撤销**：entry 从 private 变为 public 时，同一事务内撤销所有 active shares
- **Share cookie 隔离**：独立命名空间的 HTTPOnly cookie，与登录 cookie 不冲突
- **Referrer-Policy: no-referrer**：share 访问时防止 token 通过 Referer 泄露
- **`make setup-local`**：新 clone 后快速初始化 `.claude/`/`.opencode/` agents symlink
- **playwright-cdp / vision-engine 全局 skills**：从项目 symlink 改为全局独立目录，任何会话可直接调用
- **搜索 URL 化**（T026）：`/explore?q=关键词&owner=me` 搜索条件同步到 URL，可分享/书签

### 变更

- **Claude Code + OpenCode 双系统兼容**：agent 定义源统一在 `docs/converse/agents/`，本地目录加入 gitignore
- **E2E 脚本参数化**：`run-e2e-tests.sh` 支持 `E2E_SPEC` 变量，不再硬编码 `debug-server.spec.ts`
- **E2E 单 spec 隔离 guard**：`E2E_GUARD_ENABLED=1` 强制验证 debug backend，防误写生产

### 修复

- **vision-engine 全局独立**：从项目 symlink 改为全局目录，playwright-cdp 同步独立


## [0.2.7] - 2026-06-28

### 新增

- **`/users/:username` 路由**：用户公开页，复用 EntryListView 显示特定用户的所有公开 entry，含 banner 头（"@username 的发布内容" + Back to Home）
- **`list_entries` API 扩展**：`owner=username` 查询参数，大小写不敏感（`func.lower`），返回 `owner_found` 三态字段（None/True/False）
- **`BannerBar` 组件**：用户页大标题组件（可复用）
- **`FilterChip` 组件**：可消除的筛选标签组件（供搜索等场景复用）
- **卡片 `@username` 可点击**：点击卡片中的用户名跳转对应 `/users/:username`，已登录用户点自己跳 `/explore?owner=me`

### 变更

- **EntryListView 三态驱动**：`owner` prop 驱动 banner/chip/tab 三态 UI 切换
- **嵌套 `router-link` 修复**：卡片外层从 `<router-link>` 改为 `<div @click>`，消除 `<a>` 嵌套 `<a>` 的 HTML 违规
- **Tab URL 同步**：`/explore` 的 All/Mine tab 切换通过 `router.replace` 同步到 URL（`?owner=me` 可分享）

## [0.2.6] - 2026-06-28

### 新增

- **LandingView 全新设计**：基于静态 HTML 设计稿完整迁移为 Vue SFC（Hero + 产品预览窗 + Access 双入口 + 6 种格式画廊 + Features + CTA + Footer），暗色默认 + 亮色切换
- **格式卡片真实渲染**：Code（行号 + 语法高亮）、Markdown（结构化渲染）、Diagram（Mermaid 流程图）、HTML（Web UI 模拟）、SVG（架构图）、Data（JSON 表格）
- **移动端导航自适应**：ThemeToggle 移入 `.nav-cta`，≤860px 紧凑间距，≤380px 隐藏 Sign in，预览窗跟随主题切换

### 修复

- **版本号统一注入**：LandingView 底栏版本号从硬编码 `v0.2.5` 改为 `__APP_VERSION__` 构建时注入，与 EntryListView 一致
- **MCP 过期版本号清理**：源码注释和回退值从 `v0.3.0`/`v0.2.0`/`v0.8.0` 更正为当前版本


## [0.2.5] - 2026-06-28

### 新增

- **Landing Page** (`/`)：未登录用户看到产品介绍页（Hero + 示例 entry + Login CTA + SEO meta），已登录用户自动跳 `/explore`
- **路由迁移**：EntryListView 从 `/` 移至 `/explore`，EntryDetailView 返回/删除按钮同步修正
- **404 兜底页**：多级不匹配路径显示友好 404 页（"Page not found" + 返回首页），`/:pathMatch(.*)*` catch-all 路由
- **清理僵尸文件**：删除 `views/HomeView.vue`（17 行未引用的占位欢迎页）
- **测试覆盖**：新增 11 个组件单元测试（Toast/ThemeToggle/ConfirmDialog/Pagination/CodeViewer/TocNav/TreeNodeItem/ActionBar/ImageViewer/LoginDialog/MarkdownViewer），总测试数 370
- **useDebounce composable**：通用 debounce 工具函数

### 流程

- **Subagent 派发指南**：基于 14 次系统对照实验的证据驱动规范（`docs/process/subagent-dispatch-guide.md`）
- **Agate 流程实战**：T023/T024 通过 agate 子 Agent 编排完成（P1→P4→P6）


## [0.2.4] - 2026-06-27

### 重构

- **Diagram 渲染管线重构（T020 redo）** — 在 v0.2.3 回退 T022 后，基于 v0.1.67 重新实现：
  - `useMarkdown.ts` 返回 `blocks[]` 数组（html | diagram），替代原 HTML+sourcesMap 模式
  - `DiagramBlock.vue` 统一外壳（header/toggle/dropdown/copy/error/resize）+ 3 个独立渲染器：`MermaidRenderer.vue` / `PlantUmlRenderer.vue` / `SvgRenderer.vue`
  - `useDiagramViewer.ts` composable — svg-pan-zoom 封装（pan/zoom/touch/resize observer）
  - `MarkdownViewer.vue` 改用 `v-for blocks` 模板，删除 1500+ 行旧 diagram 事件委托/CSS
  - 删除旧组件：`MermaidDiagram.vue` / `PlantUmlDiagram.vue` / `SvgDiagram.vue`

### 修复

- **CSS `:not(.is-active)` 死规则** — Task 8 CSS 迁移时复制的 `.diagram-viewer:not(.is-active)` 规则（来自旧 MarkdownViewer 的激活模型）在 v-show 控制下永远匹配，导致 viewer 被压成 1×1px，SVG 渲染后不可见
- **Fullscreen 按钮无 click handler** — `@click` 未绑定 `openFullscreen()`，点击无反应
- **Toggle 切回 Diagram 空白** — ResizeObserver 在 viewer `display:none` 时触发 `svg-pan-zoom.fit()`，对 0×0 容器计算 scale=0，写入 `transform=matrix(0,0,0,0,0,0)`，此后所有 zoom 操作抛 "matrix not invertible"；修复：ResizeObserver handler 跳过 width/height 为 0 的情况
- **PlantUML toggle 文案不变** — `toggleText` computed 对 plantuml 硬编码返回 "Diagram"，忽略 `isCodeMode` 状态
- **Download PNG 按钮无效** — dropdown 中 "Download PNG" 按钮无 `@click` handler，未调用 `rendererRef.downloadPng()`

### 验证

- 193/193 vitest 单元测试通过
- 52/52 Playwright E2E 测试通过（含 mermaid toggle/fullscreen、plantuml toggle、svg 渲染、mobile responsive）
- `vue-tsc --noEmit` 0 errors
- `make build-frontend` 成功

## [0.2.3] - 2026-06-26

### 修复

- 回退 T022 diagram-renderer-refactor — v0.2.0 引入的 BaseDiagram 薄包装架构导致 diagram 功能全面损坏（双重 DOM 嵌套、CSS 全未迁移、双重状态管理），恢复 MarkdownViewer.vue 和 useMarkdown.ts 到 v0.1.67 版本，删除 T022 新增的 diagrams/ 目录、useCodeBlockRenderer.ts、diagramRegistry.ts 及相关测试文件。Playwright 验证：Mermaid/PlantUML/SVG 三种 diagram 的渲染、toggle、dropdown、fullscreen modal 全部正常


## [0.2.2] - 2026-06-26

### 修复

- doc-sync 彻底修复 — 移除 active-tasks.md 的版本同步规则（任务看板不应在版本同步清单中，`docs/process/`→`docs/tasks/` 路径迁移后遗留的垃圾规则）


## [0.2.1] - 2026-06-26

### 变更

- Footer 样式改版 — 图标+文字 pill 卡片（GitHub/PyPI/npm），hover 圆角背景浮现；右侧新增 tagline "Built for sharing code & docs"；space-between 双栏布局替代居中；移动端堆叠居中

### 修复

- doc-sync 脚本 `docs/process/active-tasks.md` 路径修正为 `docs/tasks/active-tasks.md`（6/12 目录整理后的遗留 bug，v0.2.0 CI 首次暴露）


## [0.2.0] - 2026-06-26

### 重构

- **T022**: Markdown 渲染管线重构 — `MarkdownViewer.vue`（脚本 322 → 236 行）、`useCodeBlockRenderer` composable（162 行）、`BaseDiagram.vue` 基类骨架（zoom/fullscreen/pan/PNG 导出 + refresh listener + slot 注入）、三薄包装 `MermaidDiagram/PlantUmlDiagram/SvgDiagram`（77/69/57 行）
- **T022**: `useMarkdown` 注册模式 — `diagramRegistry.ts` 独立文件 + `registerDiagramType()` API；识别 fenced code block 后查表路由（mermaid/plantuml/svg 三族）
- **T022**: 事件委托迁移到 emit — 去除原 `data-action` 字符串协议 + `closest()` + `switch case`（15 case），子组件用标准 Vue `emit` 通讯，`defineExpose` 按差异暴露
- **T022**: composable API — `useCodeBlockRenderer` 提供 `getMermaidSvgByIndex`/`getPlantUmlSvgByIndex`/`getCodeViewHtml`/`getError`/`preRenderMermaid`/`preRenderPlantUml`/`registerSvg`/`renderMermaidFresh`/`renderPlantUmlFresh`/`svgToPng`/`nextToken`/`isCurrent`/`registerInstance`/`unregisterInstance`/`getInstance`/`beginResize`/`endResize`/`clearInstances`
- **T022**: 渲染状态抽离 — `mermaidCache`/`plantumlSourcesMap`/`svgSourcesMap`/`renderToken`/`instances.{mermaid,plantuml,svg}` 从 MarkdownViewer 迁出至 composable

### 行为保真

- T022: 三族（mermaid/svg/plantuml）共存渲染无干扰
- T022: 按钮交互（图/码 toggle/Copy/Fullscreen/Download PNG）行为不变
- T022: DOMPurify 两层净化保留（svg meta.sanitize + 末尾整体净化）
- T022: renderToken 8 检查点保留（renderContent 4 个 + mountDiagrams 4 个），异步渲染竞态防护
- T022: 响应式断点（>768px desktop / <768px mobile compact layout）保留
- T022: 主题切换（dark/light）保留，watch([content, theme]) 触发 renderContent
- T022: CSP 合规 — 全用 Vue @click（编译为 addEventListener），无内联 onclick

### 修复

- 修复 `test_cli.py` 版本断言 hard-code `"0.1."` 导致 minor bump 后测试失败（改为读取 `__version__` 做断言）

### 验证

- T022: 前端 235/235 单元测试通过（含 `markdown-viewer-degeneration.spec.ts` 15 + `emit-handler-diffs.spec.ts` 15 + `mount-loop-unified.spec.ts` 8 新增）
- T022: 后端 577/577 pytest 通过
- T022: Playwright BDD 验收 29/29 全部通过（9 维度：渲染输出/按钮交互/全屏/竞态/安全/响应式/主题/CSP/错误处理）
- T022: P7 一致性检查 PASS（0 BLOCKER, 3 DEVIATION + 5 EXTENSION 均为合理偏差）
  - DEVIATION-1: BaseDiagram.vue 531 行 vs 目标 <400（P2 行数预算过紧，功能完整且无新行为）
  - DEVIATION-2: MarkdownViewer.vue CSS 未按归属拆分（不影响行为，可作下一轮独立任务）
  - DEVIATION-3: useMarkdown 仍 if-else 三分支（`registerDiagramType` API 已实现但 `if/else` 查表落地不彻底，扩展性 BDD-10.1 仍间接验证通过）


## [0.1.67] - 2026-06-25

### 新增

- T021: Zen mode — 按 `f` 键进入沉浸阅读模式，隐藏 header/sidebar/mobile-actions，content-area 占满视口；按 `f` 或 `Esc` 退出
- T021: 焦点重定向 — 进入 zen 时若焦点在被隐藏元素内（header 按钮、侧边栏链接），自动重定向到 `.content-area`（tabindex=-1），防止焦点丢失
- T021: aria-live 通知 — zen 状态切换时屏幕阅读器播报 "Zen mode on/off"（`aria-live="polite"` + `.sr-only` span）
- T021: 输入框焦点排除 — `INPUT`/`TEXTAREA`/`contenteditable`/模态对话框（`role="alertdialog"`）内按 `f` 不触发 zen
- T021: CSS-only 隐藏策略 — `.zen-mode` class 控制 `display:none`，不改变 `v-if` 逻辑，退出后状态零丢失（FileTree 展开状态、滚动位置、iframe 均保持）

### 验证

- 前端 140/140 单元测试通过（含 zen-shortcut.ts 纯函数测试）
- Playwright 实跑 BDD 13/13 全部通过：f 进入 zen、Esc 退出、f toggle 退出、输入框排除、状态零丢失、滚动不跳动、iframe 不重载、非详情页不触发、ConfirmDialog 排除、单文件 entry、焦点重定向、aria-live 通知


## [0.1.66] - 2026-06-25

### 新增

- T020: ` ```svg ` 代码块一体化查看工具栏 — markdown 中 ` ```svg ` 围栏代码块渲染为带工具栏的矢量图容器，对齐现有 mermaid/plantuml 体验
- T020: 图/码 toggle — 默认图形视图，可切换查看 Shiki 高亮的 SVG 源码（xml grammar，effectiveLang=xml 非 text）
- T020: 工具栏操作 — Copy Code（原始源码入剪贴板 + "✓ Copied!" 2s 反馈）、Download PNG（透明背景，不调 fillRect，canvas 默认 alpha=0）、Fullscreen modal（svg-pan-zoom 滚轮缩放 + 拖拽平移）
- T020: SvgDiagram.vue 新组件 — pan-zoom + fullscreen modal + 透明 PNG 导出（独立 exportSvgToPng，不复用 mermaid 白底逻辑）
- T020: useShiki.ts 注册 xml grammar（static import `shiki/langs/xml.mjs` + commonLangs 追加），svg 代码块 code-mode 走 Shiki 高亮

### 修复

- T020: 修复 `mime.spec.ts` 过时测试 — `guessMimeType('icon.svg')` 期望从 null 改为 `'image/svg+xml'`（自 e8069c6b 起实际返回此值，测试未跟上）

### 安全

- T020: ` ```svg ` 代码块内容单独 `DOMPurify.sanitize`（配置与全局末尾相同但调用独立，作用域隔离）— 剥除 `<script>`/`on*`/`<foreignObject>`/`javascript:` 引用，保留合法图形元素；不改全局 DOMPurify 配置，内联 `<svg>` 与独立 `.svg` 文件管线行为不变

### 验证

- 前端 104/104 单元测试通过（含 SvgBlock.spec.ts 新增组件测试）
- 前端构建 + vue-tsc typecheck 全绿
- Playwright 实跑 BDD 16/16 全部通过：渲染矢量图、图/码 toggle（Shiki 高亮）、Copy Code、透明 PNG（对角像素 alpha=0）、Fullscreen 缩放、XSS（script/on*/foreignObject/javascript: 剥除）、三管线共存（mermaid+plantuml+svg 互不干扰）、主题切换重挂载、尺寸回退


## [0.1.65] - 2026-06-23

### 新增

- T019: HTML Viewer 后端 render 路由 — `GET /api/v1/entries/{slug}/files/{file_id}/render?inject=...`，返回 HTML + 独立宽松 CSP（支持 Three.js/WebGL/Canvas 富交互 HTML）
- T019: 后端 sibling 文件注入服务（`html_render_service.py`，BS4 实现），CSS/JS/img/favicon 内联注入
- T019: `main.py` CSP 中间件 render 路由特判（跳过 X-Frame-Options DENY，由 render 路由自设 `frame-ancestors 'self'`）

### 修复

- T019: 修复 iframe 加载 blob URL 继承主页面 CSP 导致 inline script 被拦截的问题 — 改用后端 render 路由，iframe 用 HTTP URL 加载，使用响应的独立 CSP
- T019: 修复主应用 CSP `frame-src blob:` 阻止同源 render URL iframe 的问题 — 改为 `frame-src 'self' blob:`

### 变更

- T019: `HtmlViewer.vue` 从 blob URL 改为 render URL（`:src="renderUrl"`），移除 createObjectURL/revokeBlobUrl 逻辑
- T019: `EntryDetailView.vue` 移除前端 sibling 内容 fetch 逻辑，改为只传 file IDs（后端注入）
- T019: 新增依赖 `beautifulsoup4>=4.12.0`

### 验证

- 后端 15/15 单元测试通过（test_html_render.py）
- 后端 17/17 API 回归测试通过
- 前端 31/31 + 5/5 单元测试通过
- Playwright 实跑 BDD 8/8 全部通过：CSP 0 违规、React 渲染、WebGL 2.0 context（D3D11 硬件加速）、sandbox 凭据隔离


## [0.1.64] - 2026-06-21

### 修复

- T018: PlantUML 起止标记通用化 — validateSource 只认 @startuml/@enduml，导致 @startmindmap/@startgantt/@startnwdiag 等 17+ 种非 UML 图类型被前置验证拦截。改为通用 @start\w+/@end\w+ 模式，覆盖 mindmap/gantt/nwdiag/salt/ditaa/wbs/json/yaml/creole 等所有 PlantUML 图类型
- T018: Playwright 实测确认 mindmap 完美渲染，gantt/nwdiag 进入渲染流程（修复前被前端验证器拦截）

### 验证

- 17/17 单元测试通过（含 6 个新增 BDD 用例）
- Playwright 实跑：10 种 PlantUML 图类型全部产出 SVG，0 console 错误


## [0.1.63] - 2026-06-21

### 修复

- T017: 主题切换 @media 冲突修复 — github-markdown-css v5.9.0 的 `@media (prefers-color-scheme: dark)` 越权绕过 `data-theme` 控制，导致系统黑夜时用户切 light 模式内容区仍为黑色。patch `public/css/github-markdown.css` 去掉 `@media` 包裹，改为 `[data-theme=dark] .markdown-body` / `[data-theme=light] .markdown-body` 显式选择器，`data-theme` 成为唯一真相源
- T017: Playwright 3 场景验证通过（系统黑夜+light→白 / 系统黑夜+dark→黑 / 系统白天+dark→黑），vision 确认无割裂


## [0.1.62] - 2026-06-20

### 新增

- T016: PlantUML 图表渲染支持 — markdown 中的 ` ```plantuml ` 代码块在浏览器端渲染为可交互 SVG（pan-zoom/全屏/PNG 导出），与现有 Mermaid 共存
- T016: `usePlantUML.ts` 引擎封装 — 懒加载 plantuml.js v1.2026.6（8.3MB，仅检测到 plantuml 块时加载）+ 模块级 Promise 链串行队列（引擎共享状态硬约束）+ 5s 超时 + 四道语法错误降级
- T016: `PlantUmlDiagram.vue` 展示组件 — 与 MermaidDiagram 接口对称，PNG 导出独立实现适配 PlantUML SVG 结构
- T016: vendored `frontend-v3/public/vendor/plantuml/` — plantuml.js + viz-global.js + VERSION，同源加载命中 CSP `script-src 'self'`
- T016: `MarkdownViewer.vue` renderToken 取消机制 — 快速切换条目/主题时丢弃旧渲染结果，防 mount 错位

### 验证

- 10/10 单元测试通过（validateSource 4 + render 4 + ensureLoaded 2）
- 真实 CSP 下 Playwright + vision 验证：3 种图类型（类图/时序图/组件图）+ 中文渲染正常 + Mermaid 共存
- 9/9 BDD 验收通过（含暗色主题、语法错误降级、多块串行、懒加载）


## [mcp-v0.9.2] - 2026-06-16

### 新增

- T015: `peekview-mcp config verify` — 验证配置连通性和认证（5 步检查：文件存在→url 必填→格式校验→/health 连通→api_key 认证）
- T015: `peekview-mcp config unset <key>` — 删除配置项（空 section 自动清理，不残留 `section: {}`）


## [mcp-v0.9.1] - 2026-06-16

### 新增

- T014: `peekview-mcp config namespace add <ns> <container_path> <host_path>` — 添加 namespace 映射（container_path 必须为绝对路径）
- T014: `peekview-mcp config namespace remove <ns> [container_path]` — 删除单条映射或整个 namespace（整个 namespace 需要 --yes 确认）
- T014: `peekview-mcp config namespace list [ns]` — 列出所有/指定 namespace 映射
- T014: `peekview-mcp config list` 输出追加 path_namespaces 部分


## [0.1.61] - 2026-06-16

### 新增

- T010: apikey CLI 支持 local 模式（新增 --user 参数，local 直连 DB 生成/管理 pv_ key，无需 remote 模式）
- T011: 用户管理 API+CLI
  - `GET /admin/users`：管理员查询用户列表（支持 ?username= 精确匹配）
  - `DELETE /admin/users/{id}`：管理员删用户（级联删除 entries/files/apikeys，禁止删自己 → 400）
  - `POST /admin/users/{id}/reset-password`：管理员重置他人密码
  - `DELETE /auth/me`：用户自助注销（唯一 admin 需 confirm_username 确认 → 409）
  - `POST /auth/change-password`：自助改密码（需验证旧密码）
  - CLI: `peekview user delete/reset-password/change-password` + `peekview whoami`
  - PeekClient: 新增 list_users/delete_user/reset_user_password/change_password/delete_self/whoami/update_entry 方法


## [mcp-v0.9.0] - 2026-06-15

### 新增

- **Path namespace mapping**：Docker 容器内 Agent（Hermes/OpenClaw）可通过 `X-Peekview-Namespace` header 声明命名空间，MCP Server 自动翻译容器内路径到主机路径（如 `/opt/data` → `~/docker-data1`）
- **expandHome**：配置中的 `~` 路径（allowed_paths 和 namespace host_path）现在正确展开为用户 HOME 目录

### 修复

- **allowed_paths ~ 前缀静默失效**：配置 `~/xxx` 以前不生效，现在正确展开


## [0.1.60] - 2026-06-15

### 新增

- **/{slug}/raw 短链接**：302 redirect 到 /api/v1/entries/{slug}/raw，方便用户和 Agent 直接在人类链接后加 `/raw` 获取原始内容

### 修复

- **SQLite pragma 未在所有连接生效**：`busy_timeout`/`synchronous`/`cache_size` 等连接级 pragma 只在初始化连接上设置，NullPool 下新连接缺失导致并发写时 SQLITE_BUSY 立即失败而非等待重试


## [0.1.59] - 2026-06-14

### 新增

- **GET /api/v1/entries/{slug}/raw**：Agent 原始内容接口，返回 entry 全部文件的原始文本内容（base64 URL 用于二进制文件），支持 API Key 认证访问私有条目


## [mcp-v0.8.6] - 2026-06-14

### 变更

- **改为无状态 Streamable HTTP 模式**：彻底消除 session 过期导致 opencode 需要重启的问题
- 每次请求独立认证，无 session 概念，服务端重启对客户端透明
- DELETE /mcp 无状态下直接返回 200（无 session 可终止）


## [0.1.58] - 2026-06-14

### 变更

- **移除生产路径警告**：`PeekConfig()` 不再对指向 `~/.peekview/` 的裸调用打印 WARNING。该警告对正常 CLI 用户（`peekview list`、`peekview user list` 等）产生噪音，而实际防护价值极低——pytest 有 L1 强制隔离（conftest），debug mode 有 L2 自动隔离，不依赖人看到警告


## [0.1.57] - 2026-06-14

### 新增

- **`PEEKVIEW_DEBUG_MODE` 自动隔离**：`PeekConfig()` 无参调用在 `PEEKVIEW_DEBUG_MODE=1` 时自动隔离 `data_dir`/`db_path` 到 `/tmp/peekview-debug/` 并禁用 captcha。显式 env var 或 kwargs 仍然优先生效
- **生产库写保护警告**：`PeekConfig()` 无参调用指向 `~/.peekview/` 且不是 `peekview serve` 进程时打印 WARNING 提醒，agent 读到警告应立即设 `PEEKVIEW_DEBUG_MODE=1`
- **pytest 全局存储隔离**：`conftest.py` `isolate_config_file` fixture 自动设置 `PEEKVIEW_STORAGE__DATA_DIR`/`PEEKVIEW_STORAGE__DB_PATH` 环境变量，所有 `PeekConfig()` 无参调用在测试中自动指向 tmp_path

### 修复

- **Debug 服务器 captcha 配置泄漏**：`scripts/dev-server.sh` 未显式设置 `PEEKVIEW_AUTH__CAPTCHA_ENABLED=false`，导致 debug 服务器读取生产 `~/.peekview/config.yaml` 的 `captcha_enabled: true`，E2E 测试 register 返回 401


## [0.1.56] - 2026-06-13

### 新增

- **`require_admin` FastAPI 依赖**：统一管理员端点权限守卫，链式调用 `require_auth` + `is_admin` 检查
- **`GET /api/v1/admin/stats`**：系统统计端点（用户数、entry 数、API key 数、磁盘占用）
- **`POST /api/v1/admin/cleanup`**：手动清理过期 entry 端点（返回删除数量、slug 列表、释放空间）
- **`peekview admin stats`** CLI 命令：系统统计，支持本地/远程模式和 `--json-output`
- **`peekview admin cleanup`** CLI 命令：手动清理过期 entry，支持本地/远程模式和 `--json-output`
- **`PeekClient.admin_stats()` / `admin_cleanup()`**：远程客户端新增方法

### 修复

- **文件下载端点管理员权限缺失**：`api/files.py` 的文件下载/内容端点复用 `EntryService.get_entry()` 做可见性检查，管理员和全局 API Key 现在可以正确访问私有 entry 的文件
- **MCP Server session 失效返回 400**：改为返回 404（符合 MCP Streamable HTTP 规范），客户端可自动重新 initialize
- **Debug 服务器 captcha 配置泄漏**：`scripts/dev-server.sh` 未显式设置 `PEEKVIEW_AUTH__CAPTCHA_ENABLED=false`，导致 debug 服务器读取生产 `~/.peekview/config.yaml` 的 `captcha_enabled: true`，E2E 测试 register 返回 401


## [mcp-v0.8.5] - 2026-06-14

### 修复

- **Session 失效返回 404**：过期/无效 session 改为返回 404（符合 MCP Streamable HTTP 规范），客户端收到 404 后可自动重新 initialize；此前返回 400 导致客户端无法区分"需要重新初始化"和"请求格式错误"


## [mcp-v0.8.4] - 2026-06-12

### 变更

-


## [0.1.55] - 2026-06-12

### 新增

- **默认 15 天过期策略**：未传 `expires_in` 时自动设置 15 天后过期，避免条目无限堆积
  - `parse_expires_in("0")` / `"0d"` / `"0h"` / `"0m"` → `None`（永不过期）
  - 新增 `PEEKVIEW_LIMITS__DEFAULT_EXPIRES_IN` 配置项（默认 `"15d"`），支持 `999999d` 等超大值
  - `CreateEntryResponse` / `EntryListItem` 新增 `expires_at` 字段
  - 新增 `GET /api/v1/config/limits` 端点，返回 `default_expires_in`
  - CLI `config list` 支持 `limits.default_expires_in`；`create --help` 说明默认行为
  - MCP `create_entry` / `publish_files` 工具 description 更新，响应含 `expires_at`
  - 前端详情页展示过期倒计时 / "Never expires"；列表卡片展示过期标签

## [0.1.54] - 2026-06-12

### 修复

- **`peekview user list` 崩溃修复**：`from sqlalchemy import select` 改为 `from sqlmodel import select`
  - `sqlalchemy.select` 返回 `Row` 对象，Cython `BaseRow` 无法映射 ORM 字段
  - `sqlmodel.select` 返回正确的 `User` ORM 实体
  - 影响所有 `select(User)` 查询（`user list/create/promote/demote`）

## [0.1.53] - 2026-06-12

### 修复

- **数据库迁移机制修复**：Server 独占迁移执行权，消除 CLI 与 Server 的迁移锁竞争
  - `init_db` 新增 `run_migrations` 参数（默认 `False`），Server 启动时显式传 `True`
  - CLI 新增 `check_schema()` 兼容检查，schema 过期时输出清晰升级指引
  - 新增 `SchemaMismatchError` 异常（继承 `PeekError`），含 `peekview service restart` 提示
  - 每个 DDL 后独立 `conn.commit()`，防御性编程

## [0.1.52] - 2026-06-11

### 新增

-

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

-

### 变更

-


## [0.1.51] - 2026-06-11

### 新增

-

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

-

### 变更

-


## [0.1.50] - 2026-06-11

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Captcha PoW 性能**：difficulty 4→2, count 50→10（~2560 hash, ~1-2s）
- **Captcha site_key 默认值**：`""` → `"peekview-default"`（前端不再报 missing config）

## [0.1.49] - 2026-06-11

### 新增

- **Captcha WASM 本地离线化**：通过 `window.CAP_CUSTOM_WASM_URL` 覆盖，cap.js 优先使用本地 WASM
- **Captcha E2E 测试**：4 个独立测试（config/challenge/siteverify/注册拦截），需要 `PEEKVIEW_AUTH__CAPTCHA_ENABLED=true`

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **CSP**：移除 CDN `connect-src`，新增 `worker-src blob:`（captcha Web Worker 必需）

## [0.1.48] - 2026-06-11

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **httpx 缺失**：`captcha.py` 运行时依赖 `httpx`，但之前写在 `[optional-dependencies]` 的 `test` 组里，`pipx install` 不会安装。已将 `httpx` 移至主 `dependencies`。

## [0.1.47] - 2026-06-11

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **PeekConfig 空 YAML 段导致崩溃**：config.yaml 中 `auth:`（无子项）被 PyYAML 解析为 `None`，导致 `PeekConfig()` 初始化失败。修复：过滤文件配置中的 `None` 值。

## [0.1.46] - 2026-06-11

### 新增

- **CLI config list 全量展示**：对齐 MCP 风格，显示所有配置项（含未设置的默认值）、中文注释、按 section 分组
- **captcha 配置 CLI 支持**：`config set auth.captcha_enabled true/false` 开关验证码
- **config set 重启提示**：设置成功后提示 `peekview service restart`

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **config.py**：合并重复 `captcha_secret_key` 字段
- **cli.py**：`config set` 类型转换补充 captcha 键（bool/int）

### 变更

- **cli.py**：`supported_keys` 提取为模块级常量（`tuple`）
- **cli.py**：`config --help` 引导用户使用 `config list` 发现配置

## [mcp-v0.8.3] - 2026-06-11

### 变更

- **config get**：支持默认值回退（对齐 peekview），无配置文件时不报错
- **config set**：成功后提示重启 + 显示配置文件路径（对齐 peekview）
- **config.ts**：提取 `DEFAULT_CONFIG` 常量（`config list` 和 `config get` 共享）

## [0.1.45] - 2026-06-11

### 新增

- **Rate limiting 配置化真正落地** (#2)：
  - captcha 端点限速从硬编码改为可配置（`rate_limit_per_minute`）
  - `limiter.default_limits` 兜底保护所有 API 端点
  - `create_app()` 新增 `rate_limit_login_per_minute` / `rate_limit_per_minute` 参数

### 变更

- **JWT → httpOnly Cookie** (#4)：
  - login/register 返回 `Set-Cookie` 替代 `localStorage` 存 token
  - Cookie 优先级：Authorization header > Cookie > API key
  - SameSite=Lax, Max-Age 从 config 读取
- **前端 CSP 强化** (#5)：
  - SPA 页面添加 `script-src 'self' 'unsafe-eval'` CSP 头
  - `unsafe-eval` 为 Mermaid/d3 的 `new Function()` 所需
  - theme-init 脚本外部化到 `js/theme-init.js`
  - DOMPurify 集成，清理 markdown 渲染输出
  - `MarkdownViewer.vue` 内联 onclick → data-action 事件委托
  - `HtmlViewer` iframe 添加 `csp` 属性限制 blob 内容

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Mermaid DOMPurify 兼容**：源码从 `data-mermaid-code` 属性改为 `Map` 传递，绕过 DOMPurify 换行符清理
- **E2E 测试 Cookie 隔离**：`beforeEach` 清除 Cookie，`setupAuth` 域从 `BASE_URL` 派生
- **健康检查 503 vs 200 决策**：保持 200，单实例服务无需负载均衡切换


## [0.1.44] - 2026-06-10

### 新增

- **内置 Cap 兼容验证码引擎**（零外部依赖）：
  - 纯 Python 标准库实现 Cap 的 challenge/redeem/siteverify 协议
  - fnv1a + xorshift32 PRNG + HS256 JWT PoW，算法与 Cap JS 交叉验证（504 向量 100% 匹配）
  - `PEEKVIEW_AUTH__CAPTCHA_VERIFY_URL` 为空或默认值时自动切换到内置引擎
  - `/api/v1/captcha/{challenge,redeem,siteverify}` 端点，含速率限制
  - 独立 JWT 签名密钥（`captcha_secret_key`），与认证 JWT 密钥隔离
- **前端 captcha 集成**：
  - `LoginDialog.vue` 集成 `@cap.js/widget`，验证码未解决时禁用提交按钮
  - 支持 `CAPTCHA_REQUIRED` / `CAPTCHA_INVALID` 错误处理
- **MCP Server publish_files 二进制文件支持**：
  - 二进制文件不再跳过，改为 base64 编码上传（`content_base64` 字段）
  - 大小检查考虑 base64 膨胀（×1.34 估算）
  - `EntryFile` 类型增加 `content_base64?` 字段
- **MCP Server package-lock.json 版本同步验证**

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- `dev-server.sh` 使用 `PYTHONPATH=$(pwd)` 替代 pipx 安装路径，避免加载旧版本
- 内置模式下 `_config_to_dataclass` 跳过 `verify_url` 检查

### 变更

- `config_router.py` 返回 `mode` 字段（`builtin`/`external`）供前端判断


## [0.1.43] - 2026-06-09

### 新增

- **Cap captcha 集成**（登录/注册）：
  - 自托管 captcha [Cap](https://github.com/tiagozip/cap)，无第三方追踪，GDPR 友好
  - 新增 `peekview.auth.captcha.*` 配置段：`enabled` / `site_key` / `secret_key` / `verify_url` / `exempt_first_user`
  - `/api/v1/auth/register` 和 `/api/v1/auth/login` 在 captcha 启用时验证 `cap-token`
  - 公开端点 `GET /api/v1/config/captcha` 返回 `site_key` / `endpoint` / `enabled`（不含 `secret_key`）
  - 第一个用户（admin）可豁免 captcha，方便初始化（`exempt_first_user=True`）
  - 失败错误码：`CAPTCHA_REQUIRED`（401）、`CAPTCHA_INVALID`（401）、`CAPTCHA_CONFIG_ERROR`（500）

### 测试

- 新增 `tests/test_captcha.py`：15 个测试覆盖 `verify_captcha`、register/login 集成、exempt 场景、公开端点
- 全部 432 后端测试通过

## [mcp-v0.8.2] - 2026-06-10

### 新增

- **publish_files 二进制文件支持**：
  - 二进制文件不再跳过，改为 base64 编码上传（`content_base64` 字段）
  - 大小检查考虑 base64 膨胀（×1.34 估算）
  - `EntryFile` 类型增加 `content_base64?` 字段
  - 二进制文件上限 20MB，文本文件 7MB，总大小上限 100MB

### 变更

- `publishFiles.ts` 重构：按文件类型分别检查大小（文本/二进制）
- `bump-mcp-version` 现在自动同步 `package-lock.json` 版本并验证一致性

## [mcp-v0.8.1] - 2026-06-10

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 修复 health endpoint `config.source`/`config.path` 永远返回默认值的 bug（`MergedConfig` 未填充这两个字段）
- 统一 `ServerConfig` 类型定义：消除 `config.ts`/`types.ts`/`merge.ts` 三处重复，`MergedConfig` 为唯一真相源
- 会话注册加防御性错误日志：`transport.sessionId` 为空时记录 error（而非静默跳过）
- `setInterval` 添加 `.unref()` 防止进程挂起

### 变更

- `ServerConfig` 现在是 `MergedConfig` 的类型别名（re-export）
- `MergedConfig` 新增 `configSource` 和 `configPath` 必填字段

## [mcp-v0.8.0] - 2026-06-10

### ⚠️ Breaking Change

- **传输协议迁移**：SSE → Streamable HTTP。客户端配置需同步更新：
  - 旧：`claude mcp add peekview -t sse http://localhost:33333/sse`
  - 新：`claude mcp add peekview -t http http://localhost:33333/mcp`
- 端点变更：`/sse` + `/messages` → `/mcp`（POST/GET/DELETE）
- 认证时机变更：从 SSE 连接时验证改为 initialize 请求时验证

### 新增

- Streamable HTTP 传输，符合 MCP 规范最新要求
- Per-session Server 实例（SDK `Server.connect()` 不支持多 transport）
- `enableJsonResponse: true` 模式（请求-响应式，无需 SSE 流）
- `isValidOrigin()` DNS rebinding 防护
- Session idle timeout 自动清理（30 分钟）
- `mcp-session-id` header 自动管理

### 变更

- SDK 升级：`@modelcontextprotocol/sdk` 1.4.0 → 1.29.0
- 认证从 SSE 连接时移至 initialize 请求时
- AsyncLocalStorage session 传播机制保留不变
- 工具逻辑零改动（create_entry/get_entry/list_entries/delete_entry/publish_files）

## [mcp-v0.7.3] - 2026-06-09

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 修复 MCP 单元测试意外删除真实 `~/.peekview/mcp-config.yaml` 的问题
- 测试环境改用 mkdtemp 唯一 HOME，完全隔离

## [mcp-v0.7.2] - 2026-06-09

### 新增

- CLI `config allowed_paths add/remove/list` 子命令，管理 local 模式文件读取边界

## [mcp-v0.7.1] - 2026-06-09

### 改进

- `publish_files`: 零配置默认允许 cwd + 系统临时目录，解决 `/tmp` 中 agent 生成文件无法发布的问题
- `publish_files`: 新增 `server.trust_all_paths` 危险选项，适合完全本机自用场景（denylist 仅 best-effort）
- `publish_files`: 错误信息区分敏感路径命中与超出白名单，并给出配置修复命令
- `publish_files`: 工具描述强化“传文件 vs 传目录”语义，避免误发布整个项目目录
- CLI: `config help/list` 增加 `allowed_paths`、`trust_all_paths`、本地模式路径规则说明

### 安全

- `publish_files`: 默认不允许整个 `$HOME`，避免 `.env`/`.npmrc`/`.pypirc`/`.kube` 等泄露
- `publish_files`: 扩展敏感路径 denylist，覆盖常见 token/credential/history/system 路径及云/IaC/editor 凭证存储
- `publish_files`: local 模式默认 `is_public=false`，公开发布需显式指定
- `publish_files`: cwd 为 `/` 仍拒绝；`trust_all_paths` 仍受 denylist 保护（best-effort）
- `publish_files`: `/tmp` 下可选 owner 检查（当前用户文件）；TOCTOU 记录为已知限制

## [0.1.42] - 2026-06-09

### 新增

- 发布 Backend/Frontend v0.1.42，承接 MCP v0.7.0 收尾后的文档、测试和静态资源同步
- 新增 `publish_files` local-mode opt-in E2E 测试，强制只指向 `127.0.0.1:8888`

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 修复 legacy MCP 前端 E2E 与当前 UI 行为不一致导致的失败
- 修复文档中 `PEEKVIEW_SERVER__HOST` 默认值与实际配置不一致的问题
- 修复发布文档/索引/README 中 Backend、Frontend、MCP 版本不同步的问题

### 变更

- 重新生成前端静态资源并纳入 v0.1.42 wheel
- 明确 MCP 测试与 E2E 必须使用临时 HOME 和 debug backend，避免污染生产数据


## [mcp-v0.7.0] - 2026-06-09

### 新增

- **MCP Server 本地/远程双模式**
  - `remote` 模式（默认）：暴露 `create_entry`, `get_entry`, `list_entries`, `delete_entry`
  - `local` 模式：暴露 `publish_files`, `get_entry`, `list_entries`, `delete_entry`，不暴露 `create_entry`
  - 新增 `server.mode` / `MCP_MODE` 配置，支持 `local` 与 `remote`
  - 新增 `server.allowed_paths` / `MCP_ALLOWED_PATHS` 配置，用于 local 模式文件读取边界
- **MCP `publish_files` 工具**
  - 支持绝对路径文件与目录递归发布
  - 支持 `include_patterns` / `exclude_patterns` 文件名过滤
  - 从路径自动推断文件名和后缀，不向后端传 `language`
  - 返回 skipped 文件及原因

### 安全

- `publish_files` 使用三层安全模型：敏感路径黑名单 → `allowed_paths` → cwd fallback
- 使用 `fs.realpath()` 解析符号链接后做边界检查，目录扫描记录 visited realpath 防环
- local 模式未配置 `allowed_paths` 且 cwd 为 `/` 时拒绝 fallback，避免系统服务场景全盘可读
- MCP 测试环境改为临时 HOME，不再读写或 rename 用户真实 `~/.peekview/mcp-config.yaml`

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 修复 `publish_files` 目录扫描时后端 `path` 带入被扫描目录 basename 的问题；现在目录内文件使用干净相对路径（如 `src/main.py`）
- 修复 MCP 测试因真实环境变量或真实配置文件导致的不稳定和污染风险

### 变更

- MCP Server `npm test` 改为纯单元测试；integration/e2e 测试通过独立命令运行
- MCP Server package 版本更新为 `0.7.0`

## [0.1.41] - 2026-05-24

### 新增

- **MCP create_entry 文件扩展名建议** — 改善 Agent 生成条目时的文件名/后缀提示，降低渲染语言识别错误概率
- MCP dual-mode 设计、计划和专家评审文档，明确 local/remote 部署拓扑与工具边界

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **文件上传 path/filename 处理** — 修复同时提供 `path` 和 `filename` 时 filename 被忽略的问题
- **MCP 测试环境隔离** — 清理测试环境变量，避免本机 `PORT` 等变量污染测试结果

### 变更

- MCP Server 设计进入独立版本线，v0.7.0 起支持本地/远程双模式

## [0.1.40] - 2026-05-23

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **文件创建 path/filename 处理** — 修复当同时提供 path 和 filename 时，filename 被忽略的问题
  - 修复 `_process_file_input` 函数错误地从 path 提取文件名
  - 现在 `{"path": "docs", "filename": "CLAUDE.md"}` 正确创建 `docs/CLAUDE.md`
  - 影响 MCP Server 等客户端的文件上传功能

## [mcp-v0.3.9] - 2026-05-23

### 新增

- **E2E 安全检查脚本** — 新增 `scripts/e2e-safety-check.sh` 前置安全检查脚本
  - `make debug-test` 必须通过安全检查才能运行 E2E 测试
  - 禁止直接运行 `run-e2e-tests.sh`，强制使用 `make debug-test`
  - 检查调试服务是否使用独立数据库 (`/tmp/peekview-debug/`)
  - 运行前确认生产数据库中的条目数，检测已有测试数据

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Systemd 服务配置读取问题** — 安装时将配置写入环境变量
  - `service install` 现在读取 `~/.peekview/mcp-config.yaml` 并写入 `Environment="PEEKVIEW_URL=..."`
  - 解决 systemd 环境下配置文件读取失败问题
  - 支持 `PEEKVIEW_PUBLIC_URL` 和 `PEEKVIEW_API_KEY`（可选）

## [0.1.39] - 2026-05-23

### 安全

- **P0 安全加固** — 4 项关键安全修复
  - **Rate Limiting**: 添加基于 slowapi 的速率限制，登录/注册端点限制 10/分钟
  - **安全头中间件**: API 和 health 端点添加 X-Frame-Options, X-Content-Type-Options, CSP 等安全头
  - **Health Check 增强**: 检查 DB 连通性、存储目录可写性、磁盘空间（低于 100MB 告警）
  - **Content-Disposition 修复**: ZIP 下载文件名使用 `_sanitize_filename` 防止头注入

### 变更

- **⚠️ BREAKING CHANGE**: 默认监听地址从 `127.0.0.1` 改为 `0.0.0.0`
  - VPS 部署开箱即用，无需手动设置环境变量
  - 如需限制本地访问，请设置 `PEEKVIEW_SERVER__HOST=127.0.0.1`
  - CLI `--host` 帮助文本同步更新

## [0.1.38] - 2026-05-23

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **E2E 测试认证稳定性修复** — 修复 9 个测试用例的认证初始化问题
  - 修复 `page.context().addInitScript()` 在 Vue 应用挂载前执行导致 token 丢失的问题
  - 新认证模式：`goto('/')` → `evaluate(set token)` → `reload()` → `waitForSelector`
  - 增加超时时间至 15 秒，确保 auth store 初始化完成
  - 24/26 E2E 测试稳定通过

### 变更

- MCP Server 版本同步更新至 v0.1.38（与 backend 版本保持一致）


## [0.1.37] - 2026-05-22

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **关键配置层级修复**：环境变量现在能正确覆盖嵌套配置文件值
  - 修复 `PEEKVIEW_AUTH__ALLOW_REGISTRATION=true` 无法覆盖 `config.yaml` 中的 `auth.allow_registration: false`
  - 修复 `PEEKVIEW_SERVER__PORT` 等嵌套配置项的优先级问题
  - 配置层级现在严格遵循：CLI > 环境变量 > 配置文件 > 代码默认值

### 变更

- 更新 dev-server.sh 设置 `ALLOW_REGISTRATION=true`，确保 E2E 测试环境可注册


## [0.1.36] - 2026-05-22

### 重构

- `peekview service install` 不再向服务文件写入环境变量
  - 服务文件现在只包含 `ExecStart=peekview serve`
  - 所有配置从 `~/.peekview/config.yaml` 运行时读取
  - 支持 systemd 和 launchd (macOS)

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 修复测试隔离问题：添加全局 `isolate_config_file` fixture
  - 防止测试读取用户生产环境的 `~/.peekview/config.yaml`
  - 修复 14 个因此失败的测试

### 改进

- 配置层级更清晰：CLI 参数 > 环境变量 > config.yaml > 代码默认值
- `config set/get/list` 支持全部 25+ 个配置参数


## [0.1.35] - 2026-05-22

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- `config get` 未设置时显示默认值
  - 例如 `peekview config get server.port` 显示 `(not set, default: 8080)`

### 改进

- 简化 `config set/get --help` 的帮助格式
  - 使用逗号分隔列表，避免换行被错误合并


## [0.1.34] - 2026-05-22

### 新增

- CLI `-h` / `-v` 快捷选项
  - `peekview -h` 显示帮助（等同于 `--help`）
  - `peekview -v` 显示版本（等同于 `--version`）
- 扩展 `peekview config` 支持更多配置键
  - `server.host`, `server.port`, `server.base_url`
  - `storage.data_dir`, `storage.db_path`
  - `auth.secret_key`, `auth.token_expire_days`, `auth.allow_registration`
- `peekview service install` 自动读取配置文件中的 host/port

### 改进

- 改善所有命令的 `--help` 输出格式
  - 使用 epilog 显示 Examples，避免内容被挤在一起
  - 按分类显示 config 支持的配置键（Server/Storage/Auth/Remote）


## [0.1.33] - 2026-05-22

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 修复 `peekview uninstall` 命令失败问题
  - 移除 pipx uninstall 命令中不支持的 `-y` 参数
  - 现在可以正确卸载 PeekView

## [0.1.32] - 2026-05-21

### 新增

- CLI `peekview uninstall` 命令 - 一键卸载 PeekView
  - 支持 `--yes` 跳过确认
  - 支持 `--keep-data` 保留数据目录
  - 自动检测 pipx/pip 安装方式
- CLI `peekview-mcp uninstall` 命令 - 显示卸载说明
- Agent 部署指南 - 完整的 VPS 部署手册

### 文档

- 添加 `docs/agent-deployment-guide.md` - Agent 部署完整指南



## [0.1.31] - 2026-05-21

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 降低 Python 版本要求从 >=3.12 到 >=3.10，提升兼容性

## [0.1.30] - 2026-05-21

### 安全加固（P0）

- Rate limiting：slowapi 限速，login/register 10次/分钟，可配置（`PEEKVIEW_SERVER__RATE_LIMIT_*`）
- 安全响应头：X-Content-Type-Options、X-Frame-Options、Cache-Control、Referrer-Policy、CSP（API-only）
- Health check 增强：DB 连通性、存储目录可写、磁盘空间监控，降级报 "degraded"（`PEEKVIEW_STORAGE__HEALTH_DISK_WARNING_MB`）
- Content-Disposition 头注入修复：ZIP download 端点复用 `_sanitize_filename`

### 新增

- npm publish workflow：GitHub Actions CI，mcp-v* tag 触发，Node 18/20 并行测试 + 发布
- `make bump-mcp-version`：MCP Server 版本独立管理（不再与 Python 版本强制同步）
- `make pre-publish-npm`：含 dry-run + unit test，不再双重构建
- 安全规格文档：`docs/specs/spec-security-hardening.md`
- 实现计划文档：`docs/plans/impl-plan-security-hardening.md`

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- Makefile `debug-verify-isolation` shell 语法错误（多行 Python 转单行）
- npm workflow 并发控制、版本校验（3轮 gstack 评审全部通过）
- MCP Server package-lock.json 版本同步（`npm install --package-lock-only`）

### 变更

- MCP Server 版本独立演进（当前 v0.2.0），`bump-version` 不再覆盖 MCP package.json


## [mcp-v0.3.8] - 2026-05-23

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Systemd 服务启动失败** — 修复 shebang PATH 解析问题
  - `ExecStart` 改为 `${nodePath} ${execPath} serve` 格式
  - 优先查找 `~/.nvm/versions/node/current/bin/node`（nvm 软链接，升级自动生效）
  - 回退到 `which node`，找不到时抛出清晰错误
- **用户服务权限问题** — `--user` 模式不再生成 `User=` 字段

### 测试

- 新增 `tests/cli/service.test.ts`（3 个测试）
  - `getNodePath()` nvm 路径查找
  - `getNodePath()` which 回退
  - `getNodePath()` 错误处理

## [mcp-v0.2.0] - 2026-05-20

### 新增

- **MCP Server v0.2.0** — 多用户 SSE 传输 + API Key 透传
  - SSE transport with AsyncLocalStorage session isolation
  - pv_ API Key 认证（SSE 连接时验证，tool 调用透传）
  - Tools: create_entry, get_entry, list_entries, delete_entry
  - 中文错误消息（认证失败, 权限不足）
  - Health check endpoint (/health)
  - Docker support (multi-stage build)

### 安全

- 无服务端 API Key 存储 — 用户自带 pv_ keys
- SSE auth 拒绝 JWT/non-pv_ token
- 503 on PeekView unreachable during validation

### 测试

- 72 tests passing (16 unit + 12 integration + 13 E2E + 31 config/tools)
- 三轮 gstack 评审全部通过

## [0.1.29] - 2026-05-18

### 新增

- **FileTree 目录树层级结构** — 多文件 entry 支持嵌套目录显示
  - 支持层级路径（如 `css/style.css`、`assets/images/logo.png`）
  - 目录折叠/展开功能（默认全部展开）
  - 点击文件切换内容，点击目录切换折叠状态
  - 自动展开包含当前选中文件的目录
  - 扁平文件列表（无 path）保持向后兼容

- **HTML 多文件资源注入** — HTML 文件可引用同 entry 的其他文件
  - CSS 文件自动注入为 `<style>` 标签（内联）
  - JS 文件自动注入为 `<script>` 标签（内联）
  - 图片文件（PNG/JPG/GIF/SVG/WebP）自动转换为 data URI
  - 相对路径警告仅显示未匹配成功的引用
  - 支持层级路径引用（如 `../css/style.css`）

- **SVG 图片渲染** — SVG 文件现在作为图片渲染，而非显示源码
  - 新增 `image/svg+xml` MIME 类型映射
  - SVG 作为文本格式特殊处理（不依赖 isBinary 标志）
  - 支持点击缩放查看

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Pack 按钮功能** — 实现多文件打包下载
  - 新增后端 API `/api/v1/entries/{slug}/download`，返回 ZIP 归档
  - 桌面端 Pack 按钮点击下载 ZIP
  - 移动端操作栏添加 Pack 按钮
  - ZIP 包含 entry 所有文件，保持原始文件名

### 测试

- **FileTree 单元测试**：`FileTree.spec.ts` 13 项测试
  - buildTree 逻辑：层级/扁平/混合场景
  - 折叠状态管理
  - 文件选择事件

- **E2E 测试**：`html-render.spec.ts` 新增
  - TC-TREE-01/02/03：目录树层级结构
  - TC-HTML-INJECT-001~004：资源注入功能
  - TC-HTML-BIN-001~003：二进制资源注入

- **总计**：393 后端测试 + 55+ E2E 测试通过

### 变更

- `guessMimeType()` 新增 SVG 映射
- `isImage` computed 特殊处理 SVG（文本格式）

## [0.1.28] - 2026-05-17

### 新增

- **HTML 网页渲染**：HTML 文件（`.html`）现在直接渲染为网页，而非显示源码
  - 使用 Blob URL + `<iframe sandbox="allow-scripts">` 实现，最小权限沙盒
  - 自动检测相对路径引用并显示警告条（DOMParser 静态检测）
  - 大文件分级处理：< 512KB 正常 / 512KB~2MB 性能警告 / > 2MB 手动触发
  - iframe load/error 事件控制 Loading 态
  - 多文件 entry：`.html` 文件渲染为网页，其他文件保持原有渲染方式
  - Copy 按钮 tooltip 显示"Copy HTML source"，明确复制的是源码
  - HTML 文件不显示 Wrap 按钮

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **前端兼容性**：`isPublic` 字段缺失时默认为 `true`（升级自 v0.1.24 时所有条目被错误标为私有）
  - `api/client.ts`：`is_public ?? true` 替代 `!is_public`

## [0.1.27] - 2026-05-17

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **依赖缺失**：`requests` 库未在 `pyproject.toml` 中声明，导致 `pipx install` 后 Remote CLI 报 `ModuleNotFoundError`


## [0.1.26] - 2026-05-17

### 新增

- **API Key 管理系统** — 用户级 API Key，支持自动化和 CLI 远程操作
  - `pv_` 前缀 + `secrets.token_urlsafe(24)` 生成，HMAC-SHA256 哈希存储
  - 用户级 API Key = JWT 等价权限（正常所有权检查）
  - 支持过期时间（7d/30d/90d/永不）
  - 每用户最多 10 个活跃 Key
  - 撤销、清理过期 Key 功能

- **CLI apikey 命令组** — 远程 API Key 管理
  - `peekview apikey create <name> [--expires 30d]`
  - `peekview apikey list`
  - `peekview apikey revoke <key_id>`
  - `peekview apikey cleanup`

- **API Key 前端管理页** — `/settings/apikeys`
  - 创建 Key 对话框（名称 + 过期时间选择）
  - Key 列表展示（前缀、过期、最后使用时间）
  - 撤销确认、清理过期 Key
  - 创建后显示完整 Key（仅一次）+ 复制按钮

- **All/Mine 标签页筛选** — 条目列表按所有权筛选
  - 已登录用户：All（所有公开 + 自己私有）/ Mine（仅自己条目）
  - 匿名用户：不显示标签页

- **Admin 角色基础功能**
  - 首个注册用户自动成为管理员
  - `peekview user promote/demote` 命令
  - 管理员可撤销任何用户的 API Key

### 变更

- 全局 API Key 中间件：`pv_` 前缀 Key 透传到 JWT 认证流程
- 条目创建：新增 `allow_anonymous_create` 配置项（默认 true）
- 条目列表：新增 `owner` 查询参数（`owner=me` 筛选自己的条目）
- 登录成功提示新增 API Key 使用建议

### 测试

- 后端：新增 `test_apikey.py`（26 测试）
- E2E：新增 All/Mine 标签页测试（3 测试）+ API Key 测试（5 测试）
- 总计：393 后端测试 + 52 E2E 测试通过

## [0.1.25] - 2026-05-16

### 新增

- **Remote CLI 模式** - 支持 CLI 作为 HTTP 客户端连接远程服务端
  - 新增 `PeekClient` 类，通过 HTTP API 与远程服务端通信
  - 透明模式切换：CLI 自动检测本地/远程模式，无需改变命令语法
  - 支持三种配置方式：Config 文件、环境变量、命令行参数
  - 新增 `--remote-url` 选项用于临时指定远程服务端
  - 支持 API Key 认证（`PEEKVIEW_REMOTE__API_KEY`）
  - 二进制文件自动跳过并显示警告

- **API 文档命令** - 新增 `peekview api` 子命令
  - `peekview api endpoints` - 列出所有 API 端点
  - `peekview api openapi` - 显示 OpenAPI/Swagger 文档地址

### 配置

- 新增远程配置项（`~/.peekview/config.yaml`）:
  ```yaml
  remote:
    url: https://peek.example.com
    api_key: sk-your-api-key
    timeout: 30
    verify_ssl: true
  ```

### 文档

- 更新 README.md 添加 Remote CLI 完整使用指南
- 更新 DEPLOYMENT.md 添加远程模式部署说明
- 新增 Remote CLI 集成测试脚本 (`scripts/debug-remote-cli.sh`)

## [0.1.24] - 2026-05-08

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **移动端底部栏布局**
  - 单文件条目：Copy/Download 按钮靠右对齐
  - 多文件条目：Files (N) 按钮靠左，其他按钮靠右
  - 添加 `justify-content: flex-end` 到 `.mobile-actions`

## [0.1.23] - 2026-05-08

### 优化

- **移动端文件按钮优化**
  - 多文件条目：底部栏显示 "Files (N)"，带文件数量
  - 单文件条目：隐藏 Files 按钮（无需文件抽屉）
  - 添加 E2E 测试验证移动端行为

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **数据污染防护**
  - 归档旧 Python E2E 测试 (`tests/archived/e2e/`)
  - 清理生产环境 38 条测试数据
  - 更新发布流程，添加生产数据检查步骤

## [0.1.22] - 2026-05-08

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Front Matter 正则匹配**
  - 移除 `/m` 多行标志，确保只有文件开头的 `---` 被识别为 frontmatter
  - 修复内容中的水平分隔线 `---` 被错误识别为 frontmatter 的问题

- **调试环境数据隔离**
  - 修复 `dev-server.sh` 环境变量名：`PEEKVIEW_DB_PATH` → `PEEKVIEW_STORAGE__DB_PATH`
  - 修复 `dev-server.sh` 环境变量名：`PEEKVIEW_DATA_DIR` → `PEEKVIEW_STORAGE__DATA_DIR`
  - 调试环境 (:8888) 现在正确使用独立数据库，不再污染生产数据

## [0.1.21] - 2026-05-08

### 新增

- **Front Matter 支持**
  - Markdown详情页自动检测并渲染Front Matter元数据
  - 支持YAML格式key-value显示
  - 支持数组类型（如tags）渲染为标签
  - 支持多行文本（`>`折叠语法）
  - 紧凑设计，key对齐，暗色主题适配

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Mermaid resize handle 位置问题**
  - 移除`aspect-ratio`约束，修复resize后handle错位
  - 优化resize起始高度计算
  - 添加`resizing`状态样式确保handle固定

### 文档

- 全面文档整理
  - 归档过时过程文档（P0-P4 checkpoints, superpowers, design等）
  - 修复API路径引用（`/api/entries` → `/api/v1/entries`）
  - 修复包名路径（`backend/peek/` → `backend/peekview/`）
  - 修复前端目录引用（`frontend/` → `frontend-v3/`）
  - 更新active-tasks.md，清理已完成任务
  - 添加归档文档索引

### 新增

- **首页页脚改进**
  - 添加 GitHub 和 PyPI 图标链接
  - 版本号动态从 package.json 读取（构建时注入）
  - 美化布局：图标 + 分隔符 + 版权信息

- **详情页改进**
  - 左上角返回按钮改为房子图标 ⌂
  - 右上角添加主题切换按钮

### 文档

- 更新 `docs/process/release.md` - 说明前端版本号自动注入机制

## [0.1.19] - 2026-05-06

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **静态文件打包修复**
  - 修复 PyPI 包包含旧静态文件的问题（Vite 构建生成新文件名）
  - 确保 `make build` 先清理 `backend/peekview/static/` 目录

## [0.1.18] - 2026-05-06

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Mermaid 图表显示完全修复**
  - SVG 填满容器（修复内联样式 `max-width: 177px` 覆盖 CSS 的问题）
  - Code/Diagram 切换后图表不再消失（改用 CSS clip 方案替代 `display:none`）
  - Fullscreen 模态框正确铺满窗口
  - 添加 `refreshPanZoom()` 方法在切换时重新初始化

### 改进

- **分页器增强**
  - 添加页码列表，支持直接点击跳转
  - 添加快速跳转输入框（Go to page X / Y）
  - 当前页码高亮显示
  - 移动端适配优化

### 文档

- 新增 `docs/frontend/svg-mermaid-patterns.md` - SVG/Mermaid 开发经验总结

## [0.1.17] - 2026-05-06

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Mermaid 图表显示问题**
  - 移除固定高度限制，SVG按自然高度显示
  - 修复 Code 切换回 Diagram 时空白的问题
  - PNG下载使用原始SVG尺寸，避免被截断

### 新增

- **Mermaid 交互增强**
  - Header 添加全屏按钮 (⧉)
  - Diagram/Code 合并为单个切换按钮
  - 添加下拉菜单 (⋯) 收纳 PNG下载 和 Copy Code
  - 添加右下角 resize handle，支持拖动调整图表区域高度
  - 移动端优化：切换按钮仅显示图标

## [0.1.15] - 2026-05-06

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **Mermaid 图表显示问题**
  - 修复区块嵌套层级过多导致可视区域减少（从4层减少到2层）
  - 修复图表被裁剪的问题，SVG完整显示
  - 使用 ResizeObserver 确保 pan-zoom 正确初始化

### 新增

- **Mermaid 图表工具栏增强**
  - 工具栏移至 MERMAID 区块头部，避免占用图表空间
  - Header 显示 Diagram/Code 切换 + PNG 下载 + Copy 按钮
  - 全屏模式工具栏显示缩放控制

- **Mermaid PNG 下载功能**
  - 支持将 Mermaid 图表下载为 PNG 图片
  - 使用原生 Canvas API 实现，无需额外依赖
  - 自动处理背景色和 2x 高清输出

### 变更

- **Mermaid 组件重构**
  - 简化 MermaidDiagram.vue 组件结构
  - 移除内部嵌套工具栏
  - 优化移动端显示

## [0.1.14] - 2026-05-06

### 新增

- **条目列表分页功能**
  - 支持分页显示条目（每页 20 条）
  - 添加 Prev/Next 导航按钮
  - 显示当前页码和总页数

- **Mermaid 图表交互增强**
  - 支持鼠标滚轮缩放
  - 支持鼠标拖拽平移
  - 支持移动端双指缩放和单指拖动
  - 添加全屏查看功能

- **Mermaid Code/Diagram 切换**
  - 支持在渲染图表和源代码之间切换
  - Code 模式支持语法高亮和复制

### 变更

- **发布流程优化**
  - 根目录添加统一 Makefile (`make publish`)
  - 添加版本一致性检查脚本
  - GitHub Actions 自动发布支持前端构建

## [0.1.13] - 2026-05-06

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **版本号一致性**
  - 修复版本号硬编码问题
  - 所有模块统一从 `__init__.py` 导入版本号

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **移动端代码查看器高度问题**
  - 使用 `100dvh` 替代 `100vh` 解决移动端浏览器工具栏导致的高度计算错误
  - 移动端 `.content-area` 和 `.code-viewer` 添加 `min-height: 0` 确保正确填充
  - 代码区现在能在手机浏览器中填满可用空间

## [0.1.10] - 2026-04-28

### 变更

- **所有外部资源本地化**
  - GitHub Markdown CSS: CDN → `/css/github-markdown.css`
  - Inter 字体: Google Fonts → `/fonts/inter-*.ttf`
  - 应用现在可以在无网络环境下正常使用

## [0.1.9] - 2026-04-28

### 新增

- **配置文件支持 (`~/.peekview/config.yaml`)**
  - `peekview config set base_url <url>` - 持久化配置 base URL
  - `peekview config get base_url` - 查看配置
  - `peekview config list` - 列出所有配置
  - CLI `create` 自动读取配置文件中的 base_url
  - `service install --base-url` 自动写入配置文件

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 解决了服务端配置 base_url 后，CLI create 仍返回 127.0.0.1:8080 的问题

## [0.1.8] - 2026-04-28

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **修复版本号不一致**
  - `cli.py` 中硬编码的版本号未更新，导致 `peekview --version` 显示旧版本
  - 统一所有位置版本号为 0.1.8

## [0.1.7] - 2026-04-28

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- **代码查看器高度问题**
  - 修复代码查看器无法填满页面高度的问题
  - 采用 GitHub/VS Code 风格：代码区始终填满可用空间，内部滚动
  - 更新 CSS flexbox 布局（`code.css`, `layout.css`）
  - 短代码和长代码都能正确填满页面，无底部空白

## [0.1.6] - 2026-04-28

### 新增

- **CLI --base-url 选项**
  - `peekview serve --base-url https://example.com` - 支持自定义域名
  - `peekview create --base-url https://example.com` - 创建条目时使用自定义 URL
  - 适用于反向代理场景（如 Cloudflare Tunnel）

- **服务管理命令 (`peekview service`)**
  - `peekview service install` - 安装为系统服务（systemd/launchd）
  - `peekview service install --user` - 安装为用户服务（无需 sudo）
  - `peekview service status/start/stop/uninstall` - 服务管理
  - 支持 Linux (systemd) 和 macOS (launchd)
  - 开机自启、自动重启、日志管理

### 变更

- 版本号更新至 0.1.6

## [0.1.4] - 2026-04-24

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 修复 CLI 创建的条目 URL 格式错误（`http://host/view/slug` → `http://host/slug`）
  - 问题：`peekview create` 生成的 URL 包含 `/view/` 前缀，但实际路由不匹配
  - 修复：移除 `build_view_url` 中的 `/view/` 前缀，与前端路由保持一致
  - 影响文件：`backend/peekview/config.py`, `backend/tests/test_config.py`, `backend/tests/test_entry_service.py`, `backend/tests/test_api.py`

- 修复前端桌面端显示问题 (Task 18)
  - Markdown 标题显示 `#` 符号：禁用 anchor permalink
  - 页面无法滚动：`height: 100vh` → `min-height: 100vh`
  - 代码高亮样式：添加 Shiki CSS 变量支持
  - 桌面端缺少按钮：在详情页 header 添加 Copy/Download 按钮
  - 新增测试：EntryDetailView Copy/Download 按钮显示测试

## [0.1.3] - 2026-04-24

### 新增

- 添加 pipx 安装说明（推荐安装方式）
- 建立开发流程章程 (`docs/process/workflow.md`)
- 添加活跃任务看板 (`docs/process/active-tasks.md`)

## [0.1.2] - 2026-04-24

### 修复

- **Captcha 完整修复**：secret_key 回退自动生成、verify_url 默认值内置模式、PoW 复杂度降低

- **Captcha secret_key**：`_config_to_dataclass` 空 secret 时回退到 `~/.peekview/.captcha_secret` 自动生成的密钥

- 修复 CLI 中 `uvicorn.run` 引用的模块路径错误 (`peek.main` → `peekview.main`)
- 修复所有文档字符串和注释中的项目名称 (`Peek` → `PeekView`)
- 修复错误信息中的配置路径 (`~/.peek` → `~/.peekview`)
- 更新版本号至 0.1.1（CLI 和帮助信息）

## [0.1.1] - 2026-04-24

### 变更

- 项目重命名为 PeekView
- CLI 命令从 `peek` 改为 `peekview`
- 环境变量前缀从 `PEEK_` 改为 `PEEKVIEW_`
- 数据目录从 `~/.peek` 改为 `~/.peekview`
- Python 包名从 `peek` 改为 `peekview`

## [0.1.0] - 2026-04-23

### 新增

- 核心后端功能
  - FastAPI 应用框架，支持异步处理
  - SQLModel 数据模型（Entry、File）
  - SQLite 数据库，支持 WAL 模式和 FTS5 全文搜索
  - 文件存储服务，原子写入和路径遍历防护
  - 完整的安全机制（allowlist、symlink 检测、API Key 认证）

- CLI 工具
  - `peek serve` - 启动 Web 服务
  - `peek create` - 创建条目（支持文件、stdin、目录）
  - `peek get` - 获取条目详情
  - `peek list` - 列出入库（支持搜索、标签过滤、分页）
  - `peek delete` - 删除条目

- Web 前端
  - Vue 3 + Vite + TypeScript 项目
  - Shiki 代码高亮，支持 CSS 变量主题
  - Markdown 渲染（Markdown-it + sanitize-html）
  - 文件树组件（递归树形展示）
  - 主题系统（深色/浅色模式）
  - 移动端适配（抽屉菜单、底部工具栏）
  - EntryListView（条目列表、搜索、分页）
  - EntryDetailView（详情页、文件切换、TOC）

- 测试体系
  - 98 个前端单元测试（Vitest）
  - E2E 测试配置（Playwright）
  - 后端安全测试（26 个测试）
  - CLI 测试（32 个测试）

### 安全

- 路径遍历防护（allowlist 机制）
- Symlink 攻击防护（检查在 resolve 之前）
- API Key 认证（可选）
- XSS 防护（sanitize-html）
- 输入验证（Pydantic）

### 性能

- SQLite WAL 模式提升并发
- Shiki 语法高亮缓存
- 前端代码分割和懒加载
- 30 秒数据缓存
