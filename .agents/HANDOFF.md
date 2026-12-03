# HANDOFF.md

## 1. 当前进度摘要
- **基线状态**：已完成 Peekview → Recteon 全面改名（`v0.1.0`），基于 `main`（`28bcbf8d`）切出多 Agent 集成分支 `dev/auto-dev`。
- **技术栈**：Backend（Python 3.10+ / FastAPI / SQLModel / SQLite WAL+FTS5）、Frontend（Vue 3 + Vite + TS）、MCP（Node >= 20 + TS）。
- **任务进度**：`TASKS.yaml` 共拆解 16 个微任务（`T001`–`T016`，覆盖 M1 Cloud 安全底座、M2 品牌门户与激活漏斗、M3 Agent 生态与镜像发版），当前全部为 `TODO`。

## 2. 当前代码库健康度
- **云端 CI（`main`）**：`Backend Tests (pytest)`、`Frontend Build & Type Check`、`MCP Server Tests (vitest)`、`Doc & Version Consistency` 四项全部 `success`。
- **本地安装与联调**：`recteon 0.1.0` 与 `@recteon/mcp-server@0.1.0` + `recteon-mcp@0.1.0` 安装、启服与 `/health` 联调均已验证通过。
- **已知本地环境差异**：沙盒容器 SQLite 版本低于 3.43，`TestFTS5ContentlessProbe.test_probe_true_on_modern_sqlite` 仅在本地跳过/失败（GitHub Actions Ubuntu Python 3.12 环境正常通过）。

## 3. 关键架构约定与踩坑
- **虚拟环境隔离**：容器内若带全局 `PYTHONPATH=/opt/spark/...`，请先 `unset PYTHONPATH` 再使用虚拟环境，避免旧版 `typing_extensions` 冲突。
- **测试前先建前端**：后端有 32 个 SPA catch-all 测试依赖 `frontend/dist/index.html`（`.gitignore` 忽略），跑全量后端测试前需先 `cd frontend && npm run build`。
- **零弹窗 Git 约束**：所有 `git` 命令必须单条独立调用（禁用 `&&` / `;` / heredoc / `git branch -D`）。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/TASKS.yaml` 与 `docs/design-notes/260903-DEBT0006-restore-merge-scope-drift.md`。
2. 抢占 `.agents/lock.json` 租约锁后，认领 `T001`（修复 `DEBT0006`：`merge-restore` schema 漂移与单元测试），排查 `backend/recteon/cli.py` 与 `backend/recteon/database.py` 中的 restore 合并逻辑，补齐测试并跑通 `T001` 的 `verify_cmd` 后更新状态交接。
