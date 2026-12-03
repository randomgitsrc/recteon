# Recteon Distributed Multi-Agent Development Goal (v0.1.0 -> Cloud-Ready)

## 1. 北极星目标
将 **Recteon** 从本地/自托管代码文档工具，改造为**“面向人类与 AI Agent 的双面交付层（Human-Readable, Agent-Recallable Artifact Layer）”**，同时保持 **MIT 开源自托管版** 与 **官方公共云（`recteon.com` + `hub.recteon.com`）** 100% 路径同构。

- **核心口号**：`Rendered for humans. Structured for agents.`（人眼所见即成品，机读所取即结构）
- **极简双站点拓扑**：
  - `recteon.com`：边缘静态门户与文档站（零 Cookie、零后端状态、零用户 UGC）
  - `hub.recteon.com`：官方公共单体主实例（`recteon serve`，同源承载控制台、`/mcp`、`/oauth/*`、展示页与 `/raw`）
- **Anti-Goals（明确不做）**：免登录匿名公网托管、全栈动态 Web/数据库托管、多人实时协同编辑器。

---

## 2. 最终验收标准
1. **Cloud Mode 与安全隔离**：支持 `RECTEON_MODE`（`self-hosted` / `cloud`）、GitHub/Google OAuth 登录、`__Host-` Cookie 前缀、`Referrer-Policy: no-referrer`、`X-Robots-Tag: noindex, nofollow`、HTML 渲染 HTTP `Content-Security-Policy` 沙箱响应头、非公开条目 OG 脱敏、管理员下架与租户配额。
2. **存储与 1 秒容灾**：薄层 `StorageBackend` 抽象、SQLite `busy_timeout=5000`、`entry_reads` 异步聚合刷盘、`asyncio.to_thread()` ZIP 打包、修复 `DEBT0006`、Litestream R2 WAL 配置就绪。
3. **2026 生态与品牌焕新**：Editorial Tech 视觉体系（`#FAF9F6` / `#0E0F11` / `#FF4F00`）、静态门户交互式双视图 Hero、Quick Publish、`recteon login`、`GET /{slug}.md`、MCP `resources/list` + `resources/read`、GHCR Docker 镜像发布。
4. **全量门禁**：后端 `pytest`、前端 `vue-tsc && vite build && vitest`、MCP `tsc && vitest`、`python3 scripts/sync_versions.py --check` 全部绿灯。

---

## 3. 项目技术栈与标准命令
- **Backend**：Python 3.10+（CI 3.12）、FastAPI、SQLModel、SQLite (WAL + FTS5)、Click、Authlib
  - 测试：`cd backend && python3 -m pytest tests/ -q --tb=short`
  - 风格：`cd backend && ruff check recteon tests && mypy recteon`
- **Frontend**：Vue 3、TypeScript、Vite、Pinia、Shiki、DOMPurify、KaTeX、Mermaid
  - 构建/类型：`cd frontend && npx vue-tsc --noEmit && npm run build`
  - 单测：`cd frontend && npm test`
- **MCP Server**：Node.js >= 20、TypeScript、`@modelcontextprotocol/sdk`、Vitest（`packages/mcp-server` + `packages/recteon-mcp`）
  - 构建/单测：`cd packages/mcp-server && npm run build && npm test`
- **版本校验**：`python3 scripts/sync_versions.py --check`

---

## 4. 安全与协作红线（只读契约）
- **禁止** `--force` 强推、**禁止**删除远程分支、**禁止**直推 `main`。
- 所有切片均在集成分支 `dev/auto-dev` 推进；仅当 `TASKS.yaml` 全部完成且全量测试通过后，才切 `feat/` 分支合入 `main`。
- **零弹窗沙盒规范**：所有 `git` 命令（`checkout` / `add` / `commit` / `status` / `pull` / `push`）必须单条独立调用，严禁 `&&`、`;`、`||` 或 heredoc 拼接；严禁读取 `git credential` 或调用 GitHub 写 API。
