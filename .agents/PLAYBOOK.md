# Recteon 活体工程手册（PLAYBOOK.md）

> 本文件随开发轮次持续演进（硬上限 <= 200 行）：记录当前有效的技术栈命令、架构红线、环境踩坑与经验教训。每轮新发现的稳定约束须及时补充于此，专项长篇协议按需沉淀至 `.agents/skills/` 并在下方登记索引；持久仓级规则同步至根目录 `AGENTS.md`。

## 1. 技术栈与标准验证命令
- **一键环境自举与基线冒烟**：`bash .agents/scripts/init.sh`（自动 `unset PYTHONPATH`、校验/初始化 `.venv`、生成最小 SPA 测试桩并执行版本与导入冒烟）
- **Backend**（Python 3.10+ / CI 3.12 / FastAPI / SQLModel / SQLite WAL+FTS5 / Click / Authlib）
  - 虚拟环境初始化（手工回退）：先 `unset PYTHONPATH`，再 `python3 -m venv .venv && .venv/bin/pip install -e './backend[test]'`
  - 单测：`cd backend && ../.venv/bin/python -m pytest tests/ -q --tb=short`
  - 风格 / `hygiene_cmd`：`cd backend && ruff check recteon tests && mypy recteon`
- **Frontend**（Vue 3 / TypeScript / Vite / Pinia / Shiki / DOMPurify / KaTeX / Mermaid）
  - 类型与构建：`cd frontend && npx vue-tsc --noEmit && npm run build`
  - 单测：`cd frontend && npm test`
- **MCP Server**（Node.js >= 20 / TypeScript / Vitest，`packages/mcp-server` + `packages/recteon-mcp`）
  - 构建与单测：`cd packages/mcp-server && npm run build && npm run test:unit`
- **版本一致性校验**：`python3 scripts/sync_versions.py --check`

## 2. 安全与架构硬红线
- **Cookie 防降级**：全站 Cookie（含 Session 与 OAuth `state`）强制 `__Host-` 前缀（无 `Domain`、`Secure; HttpOnly; SameSite=Lax; Path=/`）。
- **私密与声誉隔离**：展示页强制 `Referrer-Policy: no-referrer` 与 `X-Robots-Tag: noindex, nofollow`；HTML 渲染返回 HTTP `Content-Security-Policy: sandbox allow-scripts allow-forms; form-action 'none'; base-uri 'none'; object-src 'none';`；非公开条目 OG 脱敏。
- **运行模式守卫**：`RECTEON_MODE=cloud`（默认 `self-hosted`）强制关闭匿名写入（`allow_anonymous_create=False`）并拒绝未认证 `POST /api/v1/entries`（401），前端可通过 `GET /api/v1/config/mode` 读取模式。
- **零旧名残留**：纯 `recteon` / `RECTEON_*` / `~/.recteon/` / `rc_live_`，不兼容历史 `peekview`/`pv_`。

## 3. 沙盒零弹窗、多槽位错峰接力与无条件防冲突锁规范
- **所有 `git` 命令必须单条独立执行**（`clone`/`fetch`/`checkout`/`add`/`commit`/`pull`/`push`），严禁 `&&`、`;`、`||`、管道或 heredoc 拼接。
- **禁用命令**：`git push --force`、`git push origin main`、`git branch -D`、`rm -rf`、`git credential fill` 及终端调 GitHub 写 API；严禁在定时回合内创建子定时器。
- **无条件防自冲突锁校验**：读 `.agents/lock.json` 若 `status == "locked"` 且当前 UTC 时间早于 `expire_at`，**无论 `owner` 是谁（含同账号不同槽位）均无条件 `SKIP` 退出**。
- **防僵尸覆盖校验与优雅退场**：最终业务提交与解锁前，必须先单独执行 `git fetch origin dev/auto-dev`，核对远端 `lock.json` 的 `fencing_token` 与 `owner` 未被接管；解锁时保留 `fencing_token` 数值不归零，推送后优雅退出，交由下一个 15 分钟错峰定时槽位自动接管。

## 4. 已验证环境踩坑与经验教训（持续追加）
- **PYTHONPATH 冲突**：容器全局 `/opt/spark/...` 带有旧版 `typing_extensions`，未 `unset PYTHONPATH` 会导致 FastAPI 导入崩溃。
- **SPA 测试前提**：后端 32 个 SPA catch-all 测试依赖 `frontend/dist/index.html`（仅需包含 `<head><title>Recteon</title></head>` 的最小 HTML 桩或完整构建产物），可用 `pytest -n auto` 并发提速。
- **沙盒 SQLite 版本**：Debian 沙盒自带 SQLite < 3.43，`TestFTS5ContentlessProbe.test_probe_true_on_modern_sqlite` 仅在本地失败，CI Ubuntu Python 3.12 正常通过。
- **CI 防锁空跑**：`.github/workflows/ci.yml` 已配置 `paths-ignore: [".agents/**"]` 与 `concurrency: cancel-in-progress`，修改 CI 时不可误删。
- **新增 HTTP 端点注意**：`backend/tests/test_tpv0107_oauth_lifecycle.py` 对 OAuth 关闭时的 OpenAPI operation 总数有断言（当前 61），新增非 OAuth 路由后需同步更新该基准值。
- **HTTPS Cookie 测试前提**：全站 Cookie 已强制 `__Host-` 与 `Secure`，凡依赖 `httpx.AsyncClient` 自动回传 Cookie 的测试须使用 `base_url="https://test"`。

- **沙盒 Node 版本与 Vitest**：本地沙盒 Node 为 v18.20.4（`jsdom@29` 依赖 Node >= 20），纯文件/令牌 Vitest 单测可在文件顶加 `// @vitest-environment node` 或用 `npx vitest run --environment node` 运行，CI Node 20 全量通过。

## 5. 领域技能索引（`.agents/skills/`）
- **`.agents/skills/goal-protocol-v6.md`**：《分布式多 Agent 自主研发（Goal）通用标准规范与运行指南（v6.0）》全文归档（多槽位错峰接力、45 分钟固定租约、毒丸熔断、确定性评审白名单、L1/L2/L3 与零弹窗红线）。
