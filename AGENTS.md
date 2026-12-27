# Recteon

Agent 写，人看，Agent 也能读。

## 架构

| 组件 | 路径 | 栈 |
|------|------|----|
| Backend | `backend/recteon/` | FastAPI + SQLite (WAL+FTS5), Python ≥3.10 |
| Frontend | `frontend/` | Vue 3 + Vite + TypeScript |
| MCP Server | `packages/mcp-server/` (+ `packages/recteon-mcp/`) | Node.js ≥20/TS + Streamable HTTP |

```
backend/recteon/
├── main.py           # App factory (create_app/get_app), DI via app.state（挂载全部路由）
├── models.py         # SQLModel 表 + Pydantic schemas
├── config.py         # Pydantic Settings（RECTEON_* env vars, __ nested）
├── database.py       # SQLite init, WAL, FTS5, 幂等 migrations
├── auth.py           # JWT + bcrypt + API key verification
├── storage.py        # Filesystem operations (atomic writes)
├── cli/              # Click CLI 包（各子命令模块见目录源码）
├── api/              # REST 路由模块（新增路由仿照既有模块）
├── oauth/            # OAuth 2.1 Authorization Server（DCR/CIMD/PKCE/Token Exchange）
├── security/         # 统一 4 层授权判定 decide()、Credential、Grant 模型
└── services/         # 业务逻辑域（含 entry/ 模块与薄门面 entry_service.py）

frontend/src/
├── router.ts         # ⚠️ 不是 src/router/index.ts；页面路由在此注册
├── views/            # 页面组件（与 router.ts 路由对应）
├── components/       # 可复用 UI 与渲染器组件
├── stores/           # Pinia stores
├── composables/      # UI 逻辑 composables
├── api/              # Axios HTTP client wrappers
└── types/            # TypeScript interfaces

packages/mcp-server/src/
├── server.ts         # MCP Server setup, Streamable HTTP transport & OAuth 2.1 middleware
├── client.ts         # Recteon API client
├── oauth-provider.ts # RFC 9728 PRM & OAuth Token Exchange adapter
├── resources.ts      # recteon://entry/{slug} MCP resources
├── tools/            # MCP 工具实现（工具清单以目录源码为准）
├── config/           # 配置解析：CLI > Env > file > default
└── cli/              # 服务安装/配置验证 CLI
```

**版本源与文档纪律（代码即事实）**：
- `VERSIONS.json` 是唯一版本源，由 `scripts/sync_versions.py` 同步到各包清单（`recteon` 与 `mcp_server` 独立维护）。
- 严禁在 `AGENTS.md`、`README*` 或指南中硬编码版本号、测试数量、路由/工具穷举等易漂移信息；统一指向权威代码、配置或 workflow 文件。

## 铁律（违反必出事）

1. **严禁** `uvicorn` 直接启动调试服务。用 `make debug` / `make debug-quick`（`127.0.0.1:8888`，独立数据目录 `/tmp/recteon-debug/`）
2. **严禁** 停止/触碰本机正在运行的 pipx 正式服务（`:8080`）
3. **严禁** 跑会触碰真实 `~/.recteon/` 的测试；MCP/E2E 测试必须用临时 HOME 或 debug backend
4. **严禁** `pip3 install --break-system-packages -e .` 或向系统 Python 安装 recteon（会覆盖 pipx 的 `~/.local/bin/recteon`）。开发用 `make dev`（venv 隔离）或 `make debug-start`
5. **严禁** 直接用 sqlite3 操作生产数据库（`~/.recteon/recteon.db`）。如发现测试数据误入，报告用户决定清理方式；必须清理时用 `recteon delete <slug>` 走应用逻辑，清理后验证 `PRAGMA integrity_check` + `foreign_key_check`
6. **严禁** 用 CLI（`recteon create`）创建测试 entry——CLI 可能加载非 debug 配置导致误写生产 DB。测试 entry 只通过 debug backend HTTP API：`curl -X POST http://127.0.0.1:8888/api/v1/entries ...`
7. **前端 URL 路径是 `/:slug`，不是 `/entries/:slug`**。API 是 `/api/v1/entries`，页面路由是 `/{slug}`
8. **CHANGELOG 及时记录**：用户可见改动完成后，立刻写入 `CHANGELOG.md` 的 `[Unreleased]` 区域
9. **提交前必跑门禁**：`make lint && make typecheck`（ruff 走 venv `backend/.venv/bin/ruff`；完整 CI 门禁以 `.github/workflows/ci.yml` 为准）
10. 长耗时命令（`make bump-version`、`make build`、`make publish`、`make debug`）设充足超时（≥5 分钟），超时后先查实际状态再决定下一步

## 环境隔离

- **`RECTEON_DEBUG_MODE=1`**：`RecteonConfig()` 无参调用且无 `RECTEON_STORAGE__*` env 时，自动隔离到 `/tmp/recteon-debug/`，captcha 自动禁用
- **pytest 全局隔离**：`backend/tests/conftest.py` 的 `isolate_config_file` 与 `isolate_user_home` 自动隔离 `HOME`、`CONFIG_FILE`、`SECRET_KEY_FILE` 与 `RECTEON_STORAGE__*`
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
make check-version        # 校验 VERSIONS.json 与各包清单一致
bash scripts/check_doc_consistency.sh
```

## 调试流程

**开发迭代**：
```bash
make debug-quick          # build-fast + start + seed（http://127.0.0.1:8888）
make debug-stop
```

**发布前完整验证**：
```bash
make debug                # clean + build + start + verify-isolation + E2E + MCP
make debug-stop
```

**分步与多实例隔离**：
```bash
make debug-start                                 # 启动 :8888（用已有 static）
make debug-seed                                  # 灌入 scripts/seed-data/ 测试数据
make debug-test                                  # 单独跑 E2E（支持 E2E_SPEC=e2e/search.spec.ts）
make debug-extra PORT=8889                       # 额外隔离实例（/tmp/recteon-debug-8889/）
make debug-extra-stop PORT=8889                  # 停止并清理额外实例
```

改了前端后必须 `make build-frontend` 重建 `backend/recteon/static/`（或直接 `make debug-quick`）。后台长驻服务一律通过 `make` → `scripts/dev-server.sh` 启动，避免裸起 `uvicorn` 阻塞工具 fd。

## 发布流程

```bash
make ship DRY=1                  # 预览将发布的产品（按目录改动判定）
make ship                        # bump 版本并提示后续步骤
git push && git push --tags      # 推 tag → CI 按组件自动发布
```

- 两个组件版本独立、包仓库与 GHCR 镜像按组件严格同号（触发条件与校验以 `.github/workflows/` 源码为权威）：
  - **Recteon**（`v*` tag）：`.github/workflows/publish.yml`（PyPI + GitHub Release）+ `.github/workflows/docker-publish.yml`（`publish-recteon` → GHCR `recteon`，云端部署对应 `RECTEON_IMAGE_TAG`）。
  - **MCP Server**（`mcp-v*` tag）：`.github/workflows/publish-npm.yml`（npm）+ `.github/workflows/docker-publish.yml`（`publish-mcp-server` → GHCR `recteon-mcp`，云端部署对应 `MCP_IMAGE_TAG`）。
- 详细步骤见 `docs/process/release.md`，云端部署编排见 `deploy/docker-compose.cloud.yml` 与 `docs/guides/DEPLOYMENT.md`。

## 技术与安全要点

- **静态文件双路径**：`main.py:_setup_static_files` 优先 serve `frontend/dist/`，其次 `recteon/static/`。`npm run dev`（vite `:5173`）默认代理 `/api` 到 `:8080`，开发请走 `make debug-quick`（`:8888`）
- **DI 模式**：通过 `request.app.state.*` 注入服务，不使用模块级全局可变状态
- **认证与权限**：JWT httpOnly Cookie（`__Host-` 前缀、`Secure; HttpOnly; SameSite=Lax; Path=/`）+ Bearer header + `rc_live_` API key + OAuth 2.1（Token Exchange）；`RECTEON_MODE=cloud` 强制关闭匿名写入；私有 entry 对非 owner 返回 404 防 slug 枚举
- **HTML / CSP 隔离**：详见 `backend/recteon/main.py` 与 `docs/architecture/html-preview-security-modes.md`
- **MCP 双模式**：`remote` / `local` 模式与工具注册以 `packages/mcp-server/src/server.ts` 及 `packages/mcp-server/src/tools/` 为准
- **Agent 读路径**：`GET /api/v1/entries/{slug}/raw`、`GET /{slug}/raw`、`GET /{slug}.md`、`Accept: application/json` 内容协商
- **CI 门禁**：以 `.github/workflows/ci.yml` 为权威（含 Forge Protocol Gate、前后端与 MCP 测试、文档版本一致性及 `scripts/verify-cloud-stack.sh` 生产等价云栈验证）

## 自动化研发接力（Agateon Forge）

非平凡的批量研发走 `.agents/` 状态机（分支策略与租约配置见 `.agents/config.json`，当前协议版本见 `.agents/forge-install.json`）。

| 文件 | 作用 |
|------|------|
| `.agents/config.json` | 项目策略与协议配置 |
| `.agents/PLAYBOOK.md` | 活体工程手册（验证命令、红线、环境踩坑） |
| `.agents/goals/` | 活跃目标契约与状态文件（历史归档见 `.agents/archive/`） |
| `.agents/coordination.json` | 分布式租约、单调 `fencing_token` 与多目标协调状态 |
| `.agents/PROTOCOL.md` | Agateon Forge 协议全文（含全生命周期、适配器与发布验收） |

- **持锁唯一判据**：非强推 `git push origin dev/auto-dev` 返回 `0`。push 失败后严禁 `pull`/`rebase`/`merge`/`--force` 绕过 CAS
- **合流门禁**：`TASKS.yaml` 全部 `DONE`（含独立 `T999` 验收与 `RELEASE.json`）且云端 CI 全绿，通过特性分支触发 `.github/workflows/auto-pr.yml` 合入 `main`

## 详细参考

- 总导航：`INDEX.md`
- Claude Code 补充说明：`CLAUDE.md`
- 前端设计系统：`DESIGN.md`
- 部署与 OAuth 指南：`docs/guides/DEPLOYMENT.md`、`docs/guides/oauth-deployment.md`
- 调试、发布与升级：`docs/process/debug-workflow.md`、`docs/process/release.md`、`docs/process/upgrading.md`
- 改进路线：`docs/roadmap/improvement-backlog.md`

<!-- FORGE:BEGIN -->
# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering (unified state under `.agents/coordination.json` and `.agents/goals/<gid>/`).

- **Single deterministic entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json`, and execute the returned `next_action.driver_command` (or `next_action.recommended_command` / `runtime_resolution`) directly. Do **not** bypass Forge by ad-hoc planning, editing product code, or hand-maintaining task state outside a Forge Goal/lease.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
<!-- FORGE:END -->
