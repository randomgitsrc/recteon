# Recteon

Agent 写，人看，Agent 也能读。

## 架构

| 组件 | 路径 | 栈 |
|------|------|----|
| Backend | `backend/recteon/` | FastAPI + SQLite (WAL+FTS5), Python ≥3.10 |
| Frontend | `frontend/` | Vue 3 + Vite + TypeScript + Shiki |
| MCP Server | `packages/mcp-server/` (+ `packages/recteon-mcp/`) | Node.js ≥20/TS + Streamable HTTP |

```
backend/recteon/
├── main.py           # App factory (create_app/get_app), DI via app.state（挂载全部路由）
├── models.py         # SQLModel 表 + Pydantic schemas（请求/响应模型）
├── config.py         # Pydantic Settings（RECTEON_* env vars, __ nested）
├── database.py       # SQLite init, WAL, FTS5, migrations（幂等 _run_migrations）
├── auth.py           # JWT + bcrypt + API key verification
├── storage.py        # Filesystem operations (atomic writes)
├── cli.py            # Click CLI（全部子命令）
├── api/              # 路由模块——与 API 端点一一对应，新增路由仿照既有模块
├── oauth/            # OAuth 2.1 Authorization Server（DCR/CIMD/PKCE/Token Exchange）
├── security/         # 统一 4 层授权判定 decide()、Credential、Grant 模型
└── services/         # 业务逻辑域——entry/file/apikey/admin/share/star/team/read_tracking/html_render

frontend/src/
├── router.ts         # ⚠️ 不是 src/router/index.ts；页面路由在此注册
├── views/            # 页面组件——按 router 路径对应（Landing/EntryList/EntryDetail/Publish/OAuthConsent/Settings/Teams/...）
├── components/       # 可复用组件（CodeViewer/MarkdownViewer/HtmlViewer/FileTree/LoginDialog/...）
├── stores/           # Pinia stores（auth/entry/entryList/entryDetail/share/star/team/theme）
├── composables/      # UI 逻辑 hooks（useShiki/useMarkdown/useMermaid/usePlantUML/useToast/...）
├── api/              # Axios HTTP client wrappers
└── types/            # TypeScript interfaces

packages/mcp-server/src/
├── server.ts         # MCP Server setup, Streamable HTTP transport & OAuth 2.1 middleware
├── client.ts         # Recteon API client
├── oauth-provider.ts # RFC 9728 PRM & OAuth Token Exchange adapter
├── resources.ts      # recteon://entry/{slug} MCP resources
├── tools/            # MCP 工具（create_entry/publish_files/get_entry/list_entries/delete_entry/get_profile/list_teams）
├── config/           # 配置解析：CLI > Env > file > default
└── cli/              # 服务安装/配置验证 CLI
```

**版本源**：`VERSIONS.json` 是唯一版本源，`bump-version`/`bump-mcp-version` 通过 `scripts/sync_versions.py` 同步到所有文件。两个包版本独立管理。

## 铁律（违反必出事）

1. **严禁** `uvicorn` 直接启动调试服务。用 `make debug` / `make debug-quick`（`127.0.0.1:8888`，独立数据目录 `/tmp/recteon-debug/`）
2. **严禁** 停止/触碰本机正在运行的 pipx 正式服务（`:8080`）
3. **严禁** 跑会触碰真实 `~/.recteon/` 的测试；MCP/E2E 测试必须用临时 HOME 或 debug backend
4. **严禁** `pip3 install --break-system-packages -e .` 或向系统 Python 安装 recteon（会覆盖 pipx 的 `~/.local/bin/recteon`）。开发用 `make dev`（venv 隔离）或 `make debug-start`
5. **严禁** 直接用 sqlite3 操作生产数据库（`~/.recteon/recteon.db`）。如发现测试数据误入，报告用户决定清理方式；必须清理时用 `recteon delete <slug>` 走应用逻辑，清理后验证 `PRAGMA integrity_check` + `foreign_key_check`
6. **严禁** 用 CLI（`recteon create`）创建测试 entry——CLI 可能加载非 debug 配置导致误写生产 DB。测试 entry 只通过 debug backend HTTP API：`curl -X POST http://127.0.0.1:8888/api/v1/entries ...`
7. **前端 URL 路径是 `/:slug`，不是 `/entries/:slug`**。API 是 `/api/v1/entries`，页面路由是 `/{slug}`
8. **CHANGELOG 及时记录**：用户可见改动完成后，立刻写入 `CHANGELOG.md` 的 `[Unreleased]` 区域
9. **提交前必跑门禁**：`make lint && make typecheck`（ruff 走 venv `backend/.venv/bin/ruff`；CI 强制后端 ruff + 前端 vue-tsc + Vitest）
10. 长耗时命令（`make bump-version`、`make build`、`make publish`、`make debug`）设充足超时（≥5 分钟），超时后先查实际状态再决定下一步

## 环境隔离

- **`RECTEON_DEBUG_MODE=1`**：`RecteonConfig()` 无参调用且无 `RECTEON_STORAGE__*` env 时，自动隔离到 `/tmp/recteon-debug/`，captcha 自动禁用
- **pytest 全局隔离**：`conftest.py` 的 `isolate_config_file` 与 `isolate_user_home` 自动隔离 `HOME`、`CONFIG_FILE`、`SECRET_KEY_FILE` 与 `RECTEON_STORAGE__*`
- **生产数据库**：`~/.recteon/recteon.db`；**调试数据库**：`/tmp/recteon-debug/recteon.db`

## 常用命令

```bash
# 开发环境
make dev                  # 创建/更新 backend/.venv（不影响 pipx）

# 后端
make test-quick           # 后端单元测试（venv）
make lint                 # ruff lint（CI 强制零告警）
make lint-fix             # ruff 自动修复

# 前端
make build-frontend       # 构建 + 复制到 backend/recteon/static/
make test-frontend        # Vitest 单测（非 watch 模式）
make typecheck            # vue-tsc 类型检查（CI 强制）

# MCP
make build-mcp            # 编译 TypeScript
make test-mcp-unit        # Vitest 单元测试（独立临时 HOME）

# 文档与版本一致性
make check-version        # 校验 VERSIONS.json 与各包/文档一致
bash scripts/check_doc_consistency.sh
```

## 调试流程

**开发迭代（看效果，~20s）**：
```bash
make debug-quick          # build-fast + start + seed
# 浏览器访问 http://127.0.0.1:8888
make debug-stop
```

**发布前完整验证（~5min）**：
```bash
make debug                # clean + build + start + verify-isolation + E2E + MCP
make debug-stop
```

**分步与多实例隔离**：
```bash
make debug-start                                 # 启动 :8888（用已有 static）
make debug-seed                                  # 灌入 scripts/seed-data/ 测试数据（alice/bob/carol, testpass123）
make debug-test                                  # 单独跑 E2E（支持 E2E_SPEC=e2e/search.spec.ts）
make debug-extra PORT=8889                       # 额外隔离实例（/tmp/recteon-debug-8889/）
make debug-extra-stop PORT=8889                  # 停止并清理额外实例
```

改了前端后必须 `make build-frontend` 重建 `backend/recteon/static/`（或直接 `make debug-quick`）。后台长驻服务一律通过 `make` → `scripts/dev-server.sh` 启动，避免裸起 `uvicorn` 阻塞工具 fd。

## 发布流程

```bash
make ship DRY=1                  # 预览将发布的产品（按目录改动判定）
make ship                        # bump 版本并提示后续步骤
git push && git push --tags      # 推 tag → CI 自动发布：v* → PyPI & GHCR；mcp-v* → npm
```

> 两个产品版本独立、渠道不同：Recteon → PyPI & GHCR（tag `v*`，`publish.yml` / `docker-publish.yml`）；MCP Server → npm（tag `mcp-v*`，`publish-npm.yml`）。细节见 `docs/process/release.md`。

## 技术与安全要点

- **静态文件双路径**：`main.py:_setup_static_files` 优先 serve `frontend/dist/`，其次 `recteon/static/`。`npm run dev`（vite `:5173`）默认代理 `/api` 到 `:8080`，开发请走 `make debug-quick`（`:8888`）
- **DI 模式**：通过 `request.app.state.*` 注入服务，不使用模块级全局可变状态
- **认证与权限**：JWT httpOnly Cookie（`__Host-` 前缀、`Secure; HttpOnly; SameSite=Lax; Path=/`）+ Bearer header + `rc_live_` API key + OAuth 2.1（可选，Token Exchange 换取短时下游令牌）；`RECTEON_MODE=cloud` 强制关闭匿名写入；私有 entry 对非 owner 返回 404 防 slug 枚举
- **HTML / CSP 隔离**：HTML render 路由返回 `Content-Security-Policy: sandbox allow-scripts allow-forms; form-action 'none'; base-uri 'none'; object-src 'none';`；展示页强制 `Referrer-Policy: no-referrer` 与 `X-Robots-Tag: noindex, nofollow`
- **MCP 双模式**：`remote`（暴露 `create_entry`）| `local`（暴露 `publish_files`），共用 `get_entry`/`list_entries`/`delete_entry`/`get_profile`/`list_teams` 与 `recteon://entry/{slug}` 资源
- **Agent 读路径**：`GET /api/v1/entries/{slug}/raw`、`GET /{slug}/raw`、`GET /{slug}.md`、`Accept: application/json` 内容协商
- **CI 门禁**（`.github/workflows/ci.yml`）：Forge Protocol Gate（`proto.py check` / `verify-history` / `hygiene_check.py`）+ 后端 `ruff check recteon tests` & pytest（`requirements.lock`）+ 前端 `vue-tsc` / Vitest / `npm run build` + MCP Vitest + 文档版本一致性 + 生产等价隔离 `Cloud Stack & Docker Build`（`scripts/verify-cloud-stack.sh`）

## 自动化研发接力（Agateon Forge）

非平凡的批量研发走 `.agents/` 状态机（集成策略见 `.agents/config.json`，当前协议版本见 `.agents/forge-install.json`）。

| 文件 | 作用 |
|------|------|
| `.agents/config.json` | 项目策略与协议配置（`default_branch: main`、`integration_branch: dev/auto-dev`） |
| `.agents/PLAYBOOK.md` | 活体工程手册（≤200 行：验证命令、红线、环境踩坑） |
| `.agents/current/` / `.agents/goals/` | 当前目标 `GOAL.md`、`ACCEPTANCE.json`、`TASKS.yaml`、`HANDOFF.md`、`DECISIONS.md`、`PROGRESS.jsonl` |
| `.agents/lock.json` / `.agents/coordination.json` | 45 分钟租约 + 单调 `fencing_token` 防冲突锁与多目标协调状态 |
| `.agents/PROTOCOL.md` | Agateon Forge 协议全文（含全生命周期、适配器与发布验收） |

- **持锁唯一判据**：非强推 `git push origin dev/auto-dev` 返回 `0`。push 失败后严禁 `pull`/`rebase`/`merge`/`--force` 绕过 CAS
- **合流门禁**：`TASKS.yaml` 全部 `DONE`（含独立 `T999` 验收与 `RELEASE.json`）且云端 CI 全绿，通过特性分支触发 `auto-pr.yml` 合入 `main`

## 详细参考

- 总导航：`INDEX.md`
- Claude Code 补充说明：`CLAUDE.md`
- 前端设计系统：`DESIGN.md`
- 部署与 OAuth 指南：`docs/guides/DEPLOYMENT.md`、`docs/guides/oauth-deployment.md`
- 调试、发布与升级：`docs/process/debug-workflow.md`、`docs/process/release.md`、`docs/process/upgrading.md`
- 改进路线：`docs/roadmap/improvement-backlog.md`

<!-- FORGE:BEGIN -->
# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering (unified state under `.agents/coordination.json` and `.agents/goals/<gid>/`; see `.agents/forge-install.json` for installed version).

- **Natural entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json` (or `python3 .agents/scripts/proto.py status --json` and follow `next_action.recommended_command`), or drive externally via `sh .agents/scripts/forge-loop.sh --driver-managed`, and follow `.agents/skills/autodev-protocol/SKILL.md`.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
<!-- FORGE:END -->
