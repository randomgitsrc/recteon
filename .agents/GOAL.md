# Recteon 分布式多 Agent 协作总纲（v3 · 工业级可迭代契约）

## 1. 北极星目标
将 **Recteon** 升级为**“面向人类与 AI Agent 的双面交付层（Human-Readable, Agent-Recallable Artifact Layer）”**，保持 **MIT 开源自托管版** 与 **官方公共云（`recteon.com` + `hub.recteon.com`）** 100% 路径同构。

- **核心口号**：`Rendered for humans. Structured for agents.`（人眼所见即成品，机读所取即结构）
- **极简双站点拓扑**：
  - `recteon.com`：Cloudflare Pages 静态门户与文档站（零 Cookie、零后端状态、零用户 UGC）
  - `hub.recteon.com`：官方公共单体主实例（`recteon serve`，同源承载控制台、`/mcp`、`/oauth/*`、展示页与 `/raw`）
- **Anti-Goals（明确不做）**：免登录匿名公网托管、全栈动态 Web/数据库托管、多人实时协同编辑器。

---

## 2. 工业级质量闭环与迭代治理（借鉴 Anthropic Harness & Ralph Loop 实践）

1. **单轮单切片原则（One-Task-Per-Run）**：
   - 每次定时唤醒只推进 **1 个任务实施** 或 **1 个 `IN_REVIEW` 独立评审**，严禁贪多导致上下文耗尽或半成品提交。
2. **默认失败与证据契约（Default-FAIL Evidence Contract）**：
   - 每个任务默认未通过；实施者必须实跑 `verify_cmd` 拿到退出码 `0` 的实证，并在 `.agents/PROGRESS.jsonl` 追加 1 行执行记录后，才可将状态置为 `IN_REVIEW`。
3. **全新上下文独立双评审（Plan & Fresh-Context Evaluator）**：
   - **计划修订评审**：发现架构缺口、依赖冲突或 CI 瓶颈时，允许修订 `GOAL.md`（递增版本）与 `TASKS.yaml`，但须先完成独立专家视角核查（架构/安全/CI/可测性）并在 `PROGRESS.jsonl` 记录 `plan_update`。
   - **独立实施评审**：状态流转 `TODO -> IN_PROGRESS -> IN_REVIEW -> DONE`（异常 `BLOCKED`）。严禁在同一轮实施会话中自审标 `DONE`；须由**下一轮全新无状态会话**（多账号时优先异节点）审查 `git diff`、重跑 `verify_cmd`、核对安全红线与文档同步，有问题退回 `IN_PROGRESS` 迭代改好，全过才标 `DONE`。
4. **全局 CI 效率红线**：
   - 凡涉及 CI 或构建流程的轮次，必须审视**全局流水线耗时**（artifact 跨 Job 复用、`pytest -n auto` 并发、依赖缓存、`paths-ignore` 与 `concurrency`），并将 CI 耗时变化记入 `PROGRESS.jsonl`。
5. **每轮文档与文件治理红线**：
   - 每轮切片必须同步盘点关联文档、设计笔记与目录：该更新的更新，过时文件统一归入 `docs/archive/`，严禁代码与文档长期漂移。

---

## 3. 多账号并发与单调递增 Fencing Token 锁协议

在多账号（`Account_A/B/C/D`）并发接力同一仓库时，采用**单写者租约锁 + 单调递增代际令牌（Monotonic Fencing Token）+ Git CAS 原子提交**：

1. **锁结构（`.agents/lock.json`）**：包含 `status`、`owner`、`task_id`、`fencing_token`（单调递增整数，每次抢锁 `+1`）、`acquired_at`、`heartbeat_at`、`expire_at`（25 分钟短租约）。
2. **原子抢锁（Git CAS）**：
   - 若远端 `status == "locked"` 且 `now_utc < expire_at` 且 `owner != 当前节点`：立即输出 `SKIP` 静默退出。
   - 若 `unlocked` 或租约已过期：令 `new_token = old_token + 1` 写入 `lock.json`，独立执行 `git add` / `git commit` / `git push origin dev/auto-dev`。若 `push` 报 non-fast-forward 冲突，说明并发节点抢先上锁，**严禁强推或盲目 rebase，立即静默退出**。
3. **防僵尸覆盖（Fencing Pre-Push Guard）**：
   - 在提交最终业务代码与解锁前，必须先独立执行 `git fetch origin dev/auto-dev`，核对 `origin/dev/auto-dev:.agents/lock.json` 中的 `fencing_token` 与 `owner` 是否仍等于本轮持有值。
   - 若远端 `fencing_token` 已大于本轮持有值（说明本轮超时、新节点已接管），**立即放弃推送且严禁修改 `lock.json`**，防止僵尸进程覆盖新节点状态。

---

## 4. 技术栈与标准验证命令
- **Backend**：Python 3.10+（CI 3.12）、FastAPI、SQLModel、SQLite (WAL + FTS5)、Click、Authlib
  - 测试：`cd backend && python3 -m pytest tests/ -q --tb=short`
  - 风格：`cd backend && ruff check recteon tests && mypy recteon`
- **Frontend**：Vue 3、TypeScript、Vite、Pinia、Shiki、DOMPurify、KaTeX、Mermaid
  - 构建/类型：`cd frontend && npx vue-tsc --noEmit && npm run build`
  - 单测：`cd frontend && npm test`
- **MCP Server**：Node.js >= 20、TypeScript、`@modelcontextprotocol/sdk`、Vitest
  - 构建/单测：`cd packages/mcp-server && npm run build && npm run test:unit`
- **版本校验**：`python3 scripts/sync_versions.py --check`

---

## 5. 分支与零弹窗沙盒红线
- **禁止** `--force` 强推、**禁止**直推 `main`、**禁止**在全部任务完成前删除 `dev/auto-dev`。
- 仅当 `TASKS.yaml` 全部 `DONE` 且全量 CI 绿灯后，才切出 `feat/` 分支推送以触发云端 `auto-pr.yml` 自动建 PR 合入 `main`。
- **零弹窗 Git 约束**：所有 `git` 命令（`clone`/`fetch`/`checkout`/`add`/`commit`/`pull`/`push`）必须单条独立调用，严禁 `&&`、`;`、`||` 或 heredoc 拼接；严禁读取 `git credential`、调用 GitHub 写 API 或执行 `git branch -D` / `rm -rf`。
