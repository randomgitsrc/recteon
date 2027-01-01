# G16 升级、运维与回滚指南（Single-Link Revisions & Collaboration）

> 版本真相源见 [`VERSIONS.json`](../../VERSIONS.json)，功能与契约规格见 [`docs/specs/g16-revisions-and-collaboration.md`](../specs/g16-revisions-and-collaboration.md)。
> 通用部署方式见 [`docs/guides/DEPLOYMENT.md`](DEPLOYMENT.md)，历史破坏性变更见 [`docs/process/upgrading.md`](../process/upgrading.md)。

## 1. 安装与部署

- **版本同步**：后端（`backend/pyproject.toml`、`backend/recteon/__init__.py`）、前端（`frontend/package.json`）与 MCP 包（`packages/mcp-server/package.json`、`packages/recteon-mcp/package.json`）均由 [`VERSIONS.json`](../../VERSIONS.json) 统一驱动，可通过以下命令校验：

  ```bash
  python3 scripts/sync_versions.py --check
  ```

- **单机 / 自托管**：按 [`docs/guides/DEPLOYMENT.md`](DEPLOYMENT.md) 升级后端包（含 CLI）与 MCP Server 并重启服务。
- **Docker Compose（云端双镜像）**：同时更新 `RECTEON_IMAGE_TAG` 与 `MCP_IMAGE_TAG` 后执行 `pull` 与 `up -d`。
- **OAuth / 远程 MCP**：若启用 OAuth，见 [`docs/guides/oauth-deployment.md`](oauth-deployment.md)。G16 引入显式 `read+comment` scope，可在不授予 `write` 的情况下开放审阅讨论能力；存量纯 `read` 凭证权限保持不变。

## 2. 升级与可重入 `v1` 迁移

G16 启动时自动执行数据库 schema 增量演进与可重入 `v1` 历史迁移：

1. **新增结构**（权威定义见 `backend/recteon/models.py` 与 `backend/recteon/services/revision_service.py`）：
   - `entries` 新增 `entry_uid`、`head_version`、`audience_generation`、`team_history_start_version`。
   - 新增 `entry_blobs`（条目级不可变字节对象，按 `(entry_id, sha256)` 复用）、`entry_revisions`、`revision_members`、`revision_idempotency_receipts`。
   - 新增审阅讨论相关线程与事件表（见 `backend/recteon/services/thread_service.py` 与 `backend/recteon/api/threads.py`）。
2. **存量 `v1` 映射**：
   - 将既有非空条目幂等映射为逻辑 `v1`，补齐缺失的 `sha256`；缺失或损坏文件会被隔离记录，不会伪造历史内容。
   - **可重入性**：重复启动或重跑迁移不会产生重复修订记录或覆盖已有版本。
3. **存储与配额**：
   - 文件字节写入改为条目级不可变 `entry_blobs`，在 SQLite 写锁外完成落盘与校验，再经短 `BEGIN IMMEDIATE` 事务原子提交。
   - 用户存储配额按每条目跨保留版本的唯一 `entry_blobs` 之和计算；提交失败不会删除旧文件，仅清理暂存临时文件。

## 3. 旧版客户端兼容性

| 场景 | 行为 |
| --- | --- |
| 存量 `/{slug}` 与 `?v=n` / `/r/{entry_uid}/{n}` | 由统一解析器 `backend/recteon/services/revision_resolver.py` 处理；未指定版本时返回授权范围内最新版本，指定版本时返回固定快照。 |
| 旧版 `PATCH /api/v1/entries/{slug}` | 仅元数据更新不递增内容版本；混合权限与内容修改会被拒绝并给出明确错误；扩大可见性/团队或恢复旧版本需绑定 `head_version` + `audience_generation` 的暴露确认。 |
| 并发冲突状态码 | 缺少基线返回 `428`（`PRECONDITION_REQUIRED`），版本陈旧/重复追加/幂等冲突返回 `409`，显式 `If-Match` 不匹配返回 `412`。 |
| 未授权访问 | 统一返回 `404`，不泄漏对象存在性或历史细节。 |
| 旧版动态分享 vs 新版固定分享 | 新建分享默认固定到具体版本；既有动态分享仍保持一致读取当前版本。 |
| 下载会话（`dl_`） | 锁定到签发时的版本，每次请求重新校验权限；跨版本 `file_id` 不互通。 |
| 公开读者 | 仅可见当前版本内容，不可见历史版本与讨论线程。 |

## 4. MCP 工具清单（权威入口）

为避免文档与代码数量漂移，本文不硬编码工具总数；工具注册与模式差异（`local` vs `remote`）以下列源文件为准：

- 工具注册与模式开关：[`packages/mcp-server/src/tools/index.ts`](../../packages/mcp-server/src/tools/index.ts)
- G16 新增/扩展工具实现：
  - [`packages/mcp-server/src/tools/getEntry.ts`](../../packages/mcp-server/src/tools/getEntry.ts)（返回 `entry_uid`、`version`、`audience_generation`、固定链接与历史摘要）
  - [`packages/mcp-server/src/tools/updateEntry.ts`](../../packages/mcp-server/src/tools/updateEntry.ts)（仅内容修订；`remote` 模式禁用 `local_path`）
  - [`packages/mcp-server/src/tools/listThreads.ts`](../../packages/mcp-server/src/tools/listThreads.ts)（未解决摘要、过滤与游标分页）
  - [`packages/mcp-server/src/tools/postFeedback.ts`](../../packages/mcp-server/src/tools/postFeedback.ts)（`open` / `reply` / `resolve` / `reopen`）
- 其余工具定义目录：[`packages/mcp-server/src/tools/`](../../packages/mcp-server/src/tools/)
- 后端对应路由：[`backend/recteon/api/revisions.py`](../../backend/recteon/api/revisions.py) 与 [`backend/recteon/api/threads.py`](../../backend/recteon/api/threads.py)

## 5. 备份与恢复检查清单

升级前与变更窗口内建议完成以下核查：

1. **停写或静默窗口**：停止写入流量（或确认无并发 `POST /revisions` / 上传会话），避免备份跨事务边界。
2. **成对备份**：同时备份 SQLite 数据库（含 `-wal` / `-shm`，建议使用 SQLite 在线 `.backup` 命令）与数据目录下的全部文件/blob 目录。
3. **记录基线**：记录升级前的镜像 tag 或包版本（`VERSIONS.json` / `pipx list` / `npm list`）与关键条目 `head_version`、`file_count`、`sha256` 抽样值。
4. **恢复演练核验**：在隔离目录恢复数据库与 blob 目录后，启动服务并校验：
   - `/api/v1/health` 返回正常；
   - 抽样旧条目 `GET /api/v1/entries/{slug}` 与 `GET /api/v1/entries/{slug}/revisions` 可读取 `v1` 及历史版本；
   - 抽样文件下载字节与 `sha256` 一致；
   - 权限边界（未授权/公开/团队）符合预期。

## 6. 回滚步骤

如升级后出现异常，优先按以下顺序回滚：

1. **停止新版本服务**，保留当前现场数据目录与日志用于排查。
2. **恢复升级前成对备份**（SQLite 数据库与文件/blob 存储目录必须来自同一备份时间点，切勿混用新库旧文件或旧库新文件）。
3. **切回升级前版本**：
   - 自托管：将后端包与 MCP 包切回上一版本（参见 `git` / `VERSIONS.json` 记录），重启服务；
   - Docker Compose：将 `deploy/.env.cloud` 中的 `RECTEON_IMAGE_TAG` 与 `MCP_IMAGE_TAG` 改回上一版本并执行 `docker compose up -d`。
4. **验证可用性**：检查健康探针、登录态、旧条目读取与文件下载完整性。
5. **说明**：G16 升级后的新表与 `entry_blobs` 目录为增量结构；若在无新写入的前提下仅做应用层回滚，仍建议优先使用成对备份恢复以消除状态不一致风险。
