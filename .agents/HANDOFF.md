# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`AgentD_dsh`（epoch `41`）实施 **`T015`**（`M3-Agent-Release` 首个任务）：`GET /{slug}.md` 零摩擦直链 + MCP `recteon://entry/{slug}` 资源（`resources/list` / `resources/read`）。
- **实现要点**：
  - 后端 `api/files.py` 新增 `select_markdown_file()` / `resolve_entry_markdown()`，选取顺序根 `README.md` → 根 `index.md` → 契约序首个 markdown；无 markdown 或无权限一律 404；响应固定 `text/markdown; charset=utf-8` + `X-Robots-Tag: noindex, nofollow` + `Referrer-Policy: no-referrer`；读取埋点 action=`md`。
  - `main.py` 在 SPA catch-all 之前注册 `/{slug}.md`，并把 `.md` 短链加入全局 API key 中间件豁免（否则 master key 会把公开短链打成 401）。
  - MCP 新增 `src/resources.ts`：`resources/list` 分页 100/页上限 200；`read` 对 markdown 返回 `text/markdown`，否则返回结构化 JSON；未知/私有 slug 抛 `McpError`，非法 URI 抛 `-32602`。`createMCPServer` 新增可选 `client` 参数，缺省时 capabilities 不声明 `resources`（向后兼容）。
- **验证结论**：
  - 新增后端 BDD `test_entry_md_direct.py` 9/9 通过；全量后端 `pytest backend/tests`（`HOME=/tmp/testhome` 隔离）退出码 `0`。
  - `verify_cmd`（`cd packages/mcp-server && npm run build && npm run test:unit`）退出码 `0`：342 passed / 6 skipped。
  - L3 真实服务实测（隔离 `:8893` + `/tmp/recteon-l3`，未触碰 `:8080`/`~/.recteon/`）：9 项全过——`.md` 200/`text/markdown`/正文逐字节等于源文件、隐私头齐全、未知 slug 404、无 markdown 条目 404、私有条目匿名 404 而 `?share=` 200、`/raw` 与 `/{slug}/raw` 302 与 HTML 页面均不受影响。
- **任务进度**：15 DONE（`T000`–`T014`），1 IN_REVIEW（`T015`），3 TODO（`T016`–`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：下一槽位（`fencing_token: 42`）对 **`T015`** 做独立对抗性评审（本槽位实施，按协议不得自审）：复核 `select_markdown_file` 的选取边界（`path` 非空子目录文件不得冒充根 README）、`.md` 中间件豁免是否只放行无斜杠单段路径、`resolve_entry_markdown` 是否复用既有 `_resolve_entry_access` 决策而非另造授权、`resources/list` 的登录态可见性与 200 条上限、`publishFiles.test.ts` 的 `/var/tmp` 只读跳过是否只降级环境依赖而非削弱断言；随后重跑 `verify_cmd` 与云端 CI，全过置 `DONE`。
