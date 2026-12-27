# Recteon 活体工程手册（PLAYBOOK.md）

> 本文件随开发轮次持续演进（硬上限 <= 200 行）：记录当前有效的技术栈命令、架构红线、环境踩坑与经验教训。每轮新发现的稳定约束须及时补充于此，持久仓级规则同步至根目录 `AGENTS.md`。

## 1. 技术栈与标准验证命令
- **协议与卫生基线自检**：`python3 .agents/scripts/proto.py check && python3 .agents/scripts/hygiene_check.py`（或 `sh .agents/scripts/init.sh`）
- **Backend**（Python 3.10+ / CI 3.12 / FastAPI / SQLModel / SQLite WAL+FTS5 / Click / Authlib）
  - 虚拟环境初始化：`unset PYTHONPATH && python3 -m venv .venv && .venv/bin/pip install -c backend/requirements.lock -e './backend[test,dev]'`
  - 单测：`cd backend && ../.venv/bin/python -m pytest tests/ -n auto -q --tb=short`
  - 风格 / Lint：`cd backend && ../.venv/bin/ruff check recteon tests`
- **Frontend**（Vue 3 / TypeScript / Vite / Pinia / Shiki / DOMPurify / KaTeX / Mermaid）
  - 类型、单测与构建：`cd frontend && npx vue-tsc --noEmit && npm run test:unit && npm run build`
- **MCP Server**（Node.js >= 20 / TypeScript / Vitest，`packages/mcp-server` + `packages/recteon-mcp`）
  - 构建与单测：`cd packages/mcp-server && npm run build && npm run test:unit`
- **文档与版本一致性**：`python3 scripts/sync_versions.py --check && bash scripts/check_doc_consistency.sh`
- **生产等价 Cloud 栈验收**：`bash scripts/verify-cloud-stack.sh`

## 2. 安全与架构硬红线
- **Cookie 防降级**：全站 Cookie（含 Session 与 OAuth `state`）强制 `__Host-` 前缀（无 `Domain`、`Secure; HttpOnly; SameSite=Lax; Path=/`）。注：若需支持纯 HTTP 局域网自托管，须按协议/模式分级策略实现，不可破坏 HTTPS 与 `cloud` 模式的 `__Host-` + `Secure` 约束。
- **私密与声誉隔离**：展示页强制 `Referrer-Policy: no-referrer` 与 `X-Robots-Tag: noindex, nofollow`；HTML 渲染返回 HTTP `Content-Security-Policy: sandbox allow-scripts allow-forms; form-action 'none'; base-uri 'none'; object-src 'none';`；非公开条目 OG 脱敏。
- **运行模式守卫**：`RECTEON_MODE=cloud`（默认 `self-hosted`）强制关闭匿名写入（`allow_anonymous_create=False`）并拒绝未认证 `POST /api/v1/entries`（401），前端可通过 `GET /api/v1/config/mode` 读取模式。
- **零旧名残留**：纯 `recteon` / `RECTEON_*` / `~/.recteon/` / `rc_live_`，不兼容历史旧品牌前缀。

## 3. 多平台沙盒约束、零拉取锁预检与 Git Ref CAS 协议
- **双平台沙盒差异**：
  - **Gemini Task**：所有 `git` 命令必须**单条独立执行**，严禁 `&&`/`;`/`||`/管道/heredoc（防沙箱弹窗）；查 CI 仅用无鉴权公开 GET；每轮克隆至 `$(pwd)/project_work/run_<ts>`。
  - **DSH**：支持 `&&`/`|`/`workdir`；`workspace-write` 下 `/tmp` 为**每次 `bash` 调用独立 tmpfs**，跨调用持久工作区复用 `.agate-tmp/autodev-repo`；严禁触碰 `:8080` 生产服务、`~/.recteon/` 或系统 Python。
- **公共禁用命令**：`git push --force`、`git push origin main`、`git branch -D`、`rm -rf`、`git credential fill` 及任何 GitHub 写 API；严禁在定时回合内创建子定时器或 `create_goal`。
- **零拉取锁预检 + Git Ref CAS 抢锁铁律**：
  1. 拉库前先读远端 `.agents/coordination.json`（禁用带缓存的 raw URL）；未过期 `locked` 直接 `SKIP`。
  2. 仅当 `unlocked` 或过期时同步仓库并抢锁前置（未持锁前不跑构建/测试）。
  3. 唯一持锁真源是非强推 `git push origin dev/auto-dev` 返回 `0`：冲突时严禁 `git pull`/`rebase`/`merge`/重提交，立刻放弃并 `SKIP`。
- **防僵尸守卫与优雅退出**：终推前 `git fetch origin dev/auto-dev` 核对远端 `fencing_token` 与 `owner` 未被接管；解锁时保留 `fencing_token` 不归零。

## 4. 已验证环境踩坑与经验教训（精简保留高价值项）
- **PYTHONPATH 冲突**：容器全局 `/opt/spark/...` 带有旧版 `typing_extensions`，未 `unset PYTHONPATH` 会导致 FastAPI 导入崩溃。
- **SPA 测试前提**：后端 SPA catch-all 测试依赖 `frontend/dist/index.html`（最小 HTML 桩或完整构建产物）。
- **沙盒 SQLite / Node 版本**：Debian 沙盒自带 SQLite < 3.43，`TestFTS5ContentlessProbe.test_probe_true_on_modern_sqlite` 仅本地失败，CI Ubuntu 正常；Node 18 环境下 `jsdom@29` 需 Node >= 20（CI 使用 Node 22）。
- **CI 防锁空跑与 Forge 门禁**：`.github/workflows/ci.yml` 配置了 `paths-ignore: [".agents/lock.json", ".agents/archive/**"]`、`concurrency: cancel-in-progress` 与 `protocol-gate`，修改 CI 时不可误删。
- **新增 HTTP 端点注意**：`backend/tests/test_tpv0107_oauth_lifecycle.py` 对 OAuth 关闭时的 OpenAPI operation 总数有断言（具体基线见该测试文件），新增非 OAuth 路由后需同步更新。
- **HTTPS Cookie 测试前提**：全站 Cookie 强制 `__Host-` 与 `Secure`，依赖 `httpx.AsyncClient` 自动回传 Cookie 的测试须使用 `base_url="https://test"`。
- **模块级 `Path.home()` 常量隔离（T019）**：`from X import CONST` 会复制导入期快照；新增模块级 `Path.home()` 派生常量时必须同步在 `tests/conftest.py`（`isolate_user_home`）与 `test_home_isolation.py` 中逐模块重绑。
- **全局 API key 中间件豁免**：`main.py` 的 `api_key_auth` 只放行白名单路径，新增免认证短链（如 `/{slug}.md`）必须加入豁免并补带 `RECTEON_SERVER__API_KEY` 的测试。
- **依赖锁定与上界守卫（T021 / G2）**：CI 与 `Dockerfile` 均强制使用 `backend/requirements.lock`（含 `opentelemetry-api>=1.44.0,<1.46.0` 等兼容上界），变更依赖须同步刷新锁文件并过 `test_g2_dependency_lock.py`。
- **`GITHUB_TOKEN` 合并与 `auto-pr.yml` 门禁（T020 / G2）**：`GITHUB_TOKEN` 合并会抑制 `main` push 事件，因此 `auto-pr.yml` 在合流后按 `mergeCommit.oid` 显式派发并等待 `ci.yml`（`workflow_dispatch`）全部命名 Job 全绿（清单以 `.github/workflows/auto-pr.yml` 为准）；校验 job 数前必须先拒绝非数字/0 值防 fail-open。
- **G2 复盘铁律**：合并恢复（`_restore_merge`）须由 AST 与端到端测试校验关键安全字段（`ApiKey.scopes`、`EntryShare.revoked_at`、`Entry.team_id`）及文件字节级 SHA-256；`/health` 对 `database_error`/`storage_error` 必须返回 HTTP `503`；官方 Cloud 栈由 `scripts/verify-cloud-stack.sh` 持续守卫。

## 5. 领域技能索引（`.agents/skills/`）
- **`.agents/PROTOCOL.md`**：《AutoDev Protocol》（当前版本见 `.agents/forge-install.json`，配合 `.agents/RELEASE-ACCEPTANCE.md`、`.agents/TEMPLATES.md`、`.agents/adapters/`、`.agents/config.json` 与 `.agents/scripts/{proto.py,hygiene_check.py,forge-loop.sh,connector_turn.py,init.sh,forge_lib/}`）。
- **`.agents/skills/autodev-protocol/SKILL.md`**：AAIF 渐进披露执行入口（所有兼容 Harness 按需加载）。
