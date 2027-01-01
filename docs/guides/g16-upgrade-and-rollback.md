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

## 5. 正式备份与恢复检查清单

升级前与变更窗口内使用正式备份/恢复入口（`AdminService.backup` / `AdminService.restore(replace=True)` 及对应 CLI/API），不再手工混拷目录：

1. **同一一致性时间点**：正式备份通过 SQLite 在线备份 API 快照 `recteon.db`，随后复制 `data/default` 与不可变历史字节目录 `data/.blobs`（及 `config.yaml` / 密钥文件）并生成逐文件 SHA-256 `metadata.json`。
2. **恢复模式约束**：包含历史版本（`entry_revisions`）、不可变对象（`entry_blobs`）、讨论线程（`entry_threads`）或 `data/.blobs` 的备份仅允许 `replace=True`（`--replace`）完整恢复；`merge` 模式会在修改目标数据前显式拒绝，禁止静默部分恢复。
3. **删除与清理**：删除条目会同时清理 `data/default/<entry_id>` 与条目级 `data/.blobs/<entry_id>`（含 `.staging`），不会影响其他条目仍被引用的历史字节；孤儿 `.staging` 文件由既有清理流程回收。
4. **恢复演练核验**：在干净隔离实例通过正式备份/恢复入口还原后，校验：
   - `/api/v1/health` 返回正常；
   - 多版本条目 `GET /api/v1/entries/{slug}/revisions` 可读取全部历史版本；
   - 逐版本文件清单与 `sha256` 一致；
   - 权限边界（未授权 / 公开 / 团队 / 固定版分享 / 下载会话）与讨论线程完整一致。

## 6. 回滚与应急策略

- **尚未发生新写入**：可停止新版本服务，使用正式 `--replace` 恢复升级前同时间点备份并切回上一版本。
- **已发生新写入（严格禁止旧写回滚）**：一旦新版本产生新写入（新修订、新讨论或新权限代次），**不得直接使用旧版写程序回滚，也不得用升级前备份覆盖当前数据以掩盖新写丢失**。应按以下顺序处理：
  1. **停写保读**：阻断写入口（或切为只读维护窗口），保留完整 `recteon.db`、`data/default`、`data/.blobs` 现场与日志；
  2. **前向修复**：针对问题发布前向补丁，保持数据与历史版本不丢失；
  3. **显式数据恢复**：仅在负责人明确批准可接受的 RPO 时，使用同时间点正式备份以 `--replace` 模式执行受控恢复，并在恢复后复核版本清单、SHA-256、权限与讨论。
