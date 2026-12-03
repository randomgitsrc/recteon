# Recteon 分布式多 Agent 协作总纲（v2 · 可迭代契约）

## 1. 北极星目标
将 **Recteon** 升级为**“面向人类与 AI Agent 的双面交付层（Human-Readable, Agent-Recallable Artifact Layer）”**，保持 **MIT 开源自托管版** 与 **官方公共云（`recteon.com` + `hub.recteon.com`）** 100% 路径同构。

- **核心口号**：`Rendered for humans. Structured for agents.`（人眼所见即成品，机读所取即结构）
- **极简双站点拓扑**：
  - `recteon.com`：Cloudflare Pages 静态门户与文档站（零 Cookie、零后端状态、零用户 UGC）
  - `hub.recteon.com`：官方公共单体主实例（`recteon serve`，同源承载控制台、`/mcp`、`/oauth/*`、展示页与 `/raw`）
- **Anti-Goals（明确不做）**：免登录匿名公网托管、全栈动态 Web/数据库托管、多人实时协同编辑器。

---

## 2. 迭代治理与独立双评审机制（Plan & Implementation Gates）
本总纲与 `TASKS.yaml` **允许随轮次迭代修订**，但必须遵守以下硬门禁：

1. **计划修订与独立专家评审（Plan Review）**：
   - 当发现架构缺陷、依赖冲突、遗漏边界或 CI 瓶颈时，允许更新 `GOAL.md`（递增版本号）与 `TASKS.yaml`。
   - 任何计划新增/拆改，必须经过**独立专家评审**（从架构、安全、CI 效率、可测试性四个维度核查无误）后，方可进入执行态。
2. **任务独立实施评审（Implementation Review）**：
   - `TASKS.yaml` 状态流转：`TODO -> IN_PROGRESS -> IN_REVIEW -> DONE`（异常进入 `BLOCKED`）。
   - 实施者跑通 `verify_cmd` 后**只能将状态置为 `IN_REVIEW`**，禁止自写自审直接标 `DONE`。
   - 须由**下一轮全新无状态会话（多账号时优先异节点，严禁在实施同一轮内自审）**复核代码 diff、边界与安全单测、全局 CI 耗时影响及文档同步情况；发现问题退回 `IN_PROGRESS` 迭代改好，全部通过后才标 `DONE`。
3. **全局 CI 效率红线**：
   - 凡涉及 CI 或构建流程的轮次，禁止只看局部增量，必须审视**全局流水线效率**（缓存命中、artifact 复用、避免前端重复构建、`pytest-xdist` 并发、`concurrency` 取消冗余运行），持续压降单轮全量 CI 耗时。
4. **每轮文档与文件治理红线**：
   - 每轮完成代码切片时，必须同步盘点关联文档、设计笔记、目录结构与配置样例：**该更新的更新，该存档的统一归入 `docs/archive/`，该清理/移动的就地整理**，严禁代码与文档长期漂移。

---

## 3. 技术栈与验证命令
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

## 4. 分支与零弹窗沙盒红线
- **禁止** `--force` 强推、**禁止**直推 `main`、**禁止**在所有切片完成前删除集成分支 `dev/auto-dev`。
- 仅当 `TASKS.yaml` 全部 `DONE` 且全量 CI 绿灯后，才通过特性分支合入 `main`。
- **零弹窗 Git 约束**：所有 `git` 命令必须单条独立调用，严禁 `&&`、`;`、`||` 或 heredoc 拼接；严禁读取 `git credential` 或调用 GitHub 写 API；严禁 `git branch -D`。
