# G15 研发任务单：MCP 并发稳定性、大条目渐进式消费、短时效下载会话与服务端零拷贝复用

- **计划版本**：`recteon v0.1.19-beta.1` / `@recteon/mcp-server v0.1.11-beta.1`
- **问题单依据**：`https://hub.recteon.com/blasof`、`https://hub.recteon.com/zygtmy`
- **基线提交**：`main@60b40278`（`v0.1.18` / `mcp-v0.1.10`）

## 目标与非目标

### 目标
1. **并发稳定性（P0）**：解除单 worker Uvicorn 事件循环中的同步 SQLite / 磁盘 / 进程锁阻塞；为 `/api/v1/entries/{slug}/raw` 增加按需 `?file=` 与 `?metadata_only=true`；为 MCP `RecteonClient` 的 OAuth 入站 token 换取与内省增加按 token 维度的 singleflight 并发合并，消除 `get_entry` 冗余串行往返。
2. **大条目渐进式消费（P1）**：`get_entry` 支持 `mode`（`auto` | `manifest` | `preview`）、顶层文件统计与单文本文件按行切片（`start_line` / `end_line`）。
3. **短时效只读下载会话（P1）**：与 `upload_sessions` 对称，新增单条目绑定、短时效、限次、可吊销的 `dl_` 下载会话（后端 API + MCP `create_download_session`），打通远程 Agent 处理私有/团队大二进制文件的闭环。
4. **服务端零拷贝复用 + 远程文本追加 + 上传限额自发现（P1）**：在 `POST /api/v1/entries`、`POST /api/v1/entries/{slug}/files` 及 MCP 工具中支持 `copy_files_from: { source_slug, files? }`；远程模式开放 append-only inline UTF-8 文本追加；`CreateUploadSessionResponse` 返回当前限额与剩余容量。

### 非目标
- 不迁移 SQLite、不引入 Redis 或外部队列。
- 不改变公开/私有/团队/分享链接防枚举权限边界。
- 追加与下载会话严格保持 append-only / read-only，不支持覆盖或删除已有文件。

## 任务分解与验收边界

- **T101**：后端同步 SQLite/磁盘路由线程池卸载 + `/raw` 支持 `?file=` 与 `?metadata_only=true` + 并发压测回归测试（`test_g15_concurrency_and_raw.py`）。
- **T102**：后端短时效只读下载会话（`dl_` token、单文件与 ZIP 流式下载、权限/过期/超次/吊销校验与审计）+ `CreateUploadSessionResponse` 限额自发现字段（`test_g15_download_sessions.py`）。
- **T103**：后端 `copy_files_from` 服务端零拷贝复用（覆盖 `POST /api/v1/entries` 与 `POST /api/v1/entries/{slug}/files`，严格校验源条目读权限、配额、SHA-256 字节保真、FTS 索引与审计，覆盖 `test_g15_copy_files_from.py`）。
- **T104**：MCP Server 改造（OAuth singleflight、`get_entry` `mode`/行切片/按需拉取、`create_download_session`、`create_entry` `copy_files_from`、remote/local 通用 inline UTF-8 文本追加与完整单测）。
- **T105**：版本升级至 `0.1.19-beta.1` / `mcp-v0.1.11-beta.1`、`CHANGELOG.md` 更新及跨层回归验证。
