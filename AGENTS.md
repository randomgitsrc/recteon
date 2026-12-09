# Recteon

Agent 写，人看，Agent 也能读。

## 架构

| 组件 | 路径 | 栈 |
|------|------|----|
| Backend | `backend/recteon/` | FastAPI + SQLite (WAL+FTS5), Python ≥3.10 |
| Frontend | `frontend/` | Vue 3 + Vite + TypeScript + Shiki |
| MCP Server | `packages/mcp-server/` | Node.js ≥18/TS + Streamable HTTP |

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
└── services/         # 业务逻辑域——entry/file/apikey/admin/share/read_tracking/html_render 各自独立模块

frontend/src/
├── router.ts         # ⚠️ 不是 src/router/index.ts；页面路由在此注册
├── views/            # 页面组件——按 router 路径对应（Landing/EntryList/EntryDetail/Settings/Teams/...）
├── components/       # 可复用组件（CodeViewer/MarkdownViewer/FileTree/LoginDialog/...）
├── stores/           # Pinia stores（auth/entry/share/theme）
├── composables/      # UI 逻辑 hooks（useShiki/useMarkdown/useMermaid/useToast/...）
├── api/              # Axios HTTP client wrappers
└── types/            # TypeScript interfaces

packages/mcp-server/src/
├── server.ts         # MCP Server setup, Streamable HTTP transport
├── client.ts         # Recteon API client
├── tools/            # MCP 工具——每个工具一个文件，新增工具仿照既有实现
├── config/           # 配置解析：Env > file > default
└── cli/              # 服务安装/验证 CLI（service install/verify）
```

**版本源**：`VERSIONS.json` 是唯一版本源，`bump-version`/`bump-mcp-version` 通过 `scripts/sync_versions.py` 同步到所有文件。两个包版本独立管理。

## 铁律（违反必出事）

1. **严禁** `uvicorn` 直接启动。用 `make debug`（`127.0.0.1:8888`，独立数据目录 `/tmp/recteon-debug/`）
2. **严禁** 停止/触碰用户的 pipx 正式服务（`:8080`）
3. **严禁** 跑会触碰真实 `~/.recteon/` 的测试；MCP/E2E 测试必须用临时 HOME 或 debug backend
4. **严禁** `pip3 install --break-system-packages -e .` 或任何向系统 Python 安装 recteon 的操作——会覆盖 pipx 的 `/home/kity/.local/bin/recteon` 符号链接。开发用 `make dev`（venv 隔离）或 `make debug-start`
5. **严禁** 直接用 sqlite3 操作生产数据库（`~/.recteon/recteon.db`）。如发现测试数据误入，报告用户决定清理方式。如必须清理，用 `recteon delete <slug>`（走应用逻辑），清理后验证 `PRAGMA integrity_check` + `foreign_key_check`
6. **严禁** 用 CLI（`recteon create`）创建测试 entry——CLI 可能加载非 debug 配置导致误写生产 DB。测试 entry 只通过 debug backend HTTP API：`curl -X POST http://127.0.0.1:8888/api/v1/entries ...`
7. **前端 URL 路径是 `/:slug`，不是 `/entries/:slug`**。API 是 `/api/v1/entries`，页面路由是 `/{slug}`。此错误反复导致 Playwright 验证失败
8. **CHANGELOG 及时记录**：用户可见改动完成后，立刻写入 `CHANGELOG.md` 的 `[Unreleased]` 区域，不可延后
9. 不加注释（除非被要求）
10. 完成任务后必须跑 lint/typecheck：`make lint && make typecheck`（ruff 走 venv `backend/.venv/bin/ruff`；CI 强制 typecheck）
11. 长耗时命令（`make bump-version`、`make build`、`make publish`、`make debug`）必须设 `timeout: 300000`（5 分钟）。超时后检查实际执行状态，不盲目重试

## 环境隔离

- **`RECTEON_DEBUG_MODE=1`**：`RecteonConfig()` 无参调用且无 `RECTEON_STORAGE__*` env 时，自动隔离到 `/tmp/recteon-debug/`，captcha 自动禁用
- **pytest 全局隔离**：`conftest.py` 的 `isolate_config_file` 是 `autouse=True`，每个测试自动设 `RECTEON_STORAGE__DATA_DIR`/`DB_PATH` 指向 tmp_path
- **生产数据库**：`~/.recteon/recteon.db`，**调试数据库**：`/tmp/recteon-debug/recteon.db`
- **发布 token**：PyPI 在 `~/.bash_env`，npm 在 `~/.npmrc`，`make publish` 自动读取

## 常用命令

```bash
# 开发环境
make dev                  # 创建/更新 backend/.venv（不影响 pipx）

# 后端
make test-quick                                                          # 测试（用 venv，自动检查 venv 是否过期）
make lint                                                                # lint（走 venv .venv/bin/ruff）
make lint-fix                                                            # lint 自动修复

# 前端
make build-frontend                                                      # 构建 + 复制到 static/
make test-frontend                                                       # 单测（非 watch 模式，失败会报错）
make typecheck                                                           # 类型检查（CI 强制）

# MCP
make build-mcp            # 构建
make test-mcp-unit        # 单元测试

# Playwright CDP 截图 + vision 分析（Chrome :18800, Windows GPU）
NODE_PATH=/home/kity/.nvm/versions/node/v24.15.0/lib/node_modules npx tsx script.ts
# Vision 分析：vision-engine skill（skill 工具加载后按 SKILL.md 使用）
```

## 代码地图（REPOMAP.md）

- `REPOMAP.md` 是 repomap-lite skill（零依赖正则版）生成的符号索引（顶层函数/类/嵌套），**不提交**（已加入 .gitignore），需要时现场生成，不要手动维护
- 排除范围由 `.repomapignore` 控制（**已提交**）；调整后需重跑全量生成
- 用法：加载 `repomap-lite` skill，按 SKILL.md 执行（`python3 .../repomap_lite.py -o REPOMAP.md`，单文件增量用 `--update-file`）

## 调试流程

**开发迭代（看效果，~20s）**：
```
make debug-quick    # build-fast + start + seed，跳过 E2E/MCP/clean
# 浏览器访问 http://127.0.0.1:8888
make debug-stop
```

**发布前验证（CI 级，~5min）**：
```
make debug          # clean + build + start + verify-isolation + E2E + MCP
make debug-stop
```

**分步操作**：
```
make debug-start              # 启动 :8888（用已有 static）
make debug-seed               # 灌入测试数据
make debug-stop               # 停止 + 清理 /tmp/recteon-debug/
make debug-test               # 单独跑 E2E（需先 debug-start）
E2E_SPEC=e2e/search.spec.ts make debug-test   # 只跑一个 spec
make debug-verify-isolation   # 验证数据隔离（依赖 :8080 在线）
```

**跨调用起服务的正确姿势（DSH 沙箱）**：服务存活取决于**起它的那条调用是否仍在运行**——前台调用一结束，其进程树（含 `setsid`/`nohup` detach 的）即被回收。要跨调用复用，把它挂在**持续 running 的后台 job** 下托底：`( make debug-start; sleep 3600 )`（`run_in_background` 提交）。否则下一条调用必然连不上（seed `ConnectTimeout` / `debug-test` `✗ FATAL: 调试服务未运行`）；查证：PID 文件有值但 `ss -ltn` 无监听。机制见 `~/.dsh/env.md`。

改了前端后必须 `make build-frontend` 重建 static（或用 `make debug-quick` 一步到位）。

**多实例（跨 host 测试，TPV0092 引入）**：
```
make debug-extra PORT=8889          # 启动额外实例（:8889，数据独立 /tmp/recteon-debug-8889/）
make debug-seed PORT=8889           # 给指定实例灌测试数据（默认 :8888）
make debug-extra-status PORT=8889   # 查实例状态
make debug-extra-stop PORT=8889     # 停止 + 清理该实例数据（⚠️ PORT=8888 会被拒绝——主 debug 用 debug-stop）
```
- **端口 + 数据双隔离**：`PORT` → `DATA_DIR=/tmp/recteon-debug-${PORT}` → `DB_PATH=.../recteon.db` 三级独立，各实例 DB/data 零共享；`RECTEON_STORAGE__DATA_DIR`/`DB_PATH`/`PORT` 三个 env 按实例独立传递
- **后台长驻服务一律走 make → scripts/dev-server.sh**（`debug-extra` 等），**禁止在 bash 工具里裸启动 uvicorn/setsid/nohup/Popen**——后台进程继承工具 fd 会导致 shell 卡死（TPV0092 P6 教训）。dev-server.sh 的 `&` + PID 文件 + 健康检查等待解决的是"防 shell 卡死"
- **⚠️ 但 dev-server.sh 的 detach 只防 shell 卡死，不解决跨调用保活**：服务存活跟随"起它的那条调用"——前台 `make debug-start` 返回后其进程树即被回收（PID 文件残留、端口无监听）。跨调用要用 :8890 等实例，同样要挂在持续 running 的后台 job 下托底（见上「跨调用起服务的正确姿势」）
- 静态文件（`backend/recteon/static/`）所有实例共享（构建产物非数据，合理）；生产隔离检查（`.recteon` 路径拦截 + `RECTEON_DEBUG_MODE=1`）对 extra 实例同样生效

测试数据：`make debug-seed` 从 `scripts/seed-data/` 目录加载（每子目录一个 entry，含 meta.json + 内容文件），用户 alice/bob/carol（密码 testpass123）。新增/修改数据只需编辑 seed-data/ 下的文件，不改 Python 代码。

## 发布流程

```
make ship DRY=1                        # 先看会发哪个产品（按各自产品目录的改动判定）
make ship                              # bump + 提示后续步骤；CI 负责实际上传
# 填 CHANGELOG（bump 后必须做）：git add CHANGELOG.md && git commit --amend --no-edit
#                                 git tag -f vx.y.z HEAD   ← amend 后必须重指（DEBT0021）
git push && git push --tags            # 推 tag → CI 自动发对应渠道（PyPI / npm）
# 升级生产（⚠️ 必须人工）：pipx upgrade recteon && sudo systemctl restart recteon
```

> 两个产品版本独立、渠道不同：Recteon → PyPI（tag `v*`，`publish.yml`）；MCP Server → npm（tag `mcp-v*`，`publish-npm.yml`）。**不要再手动 `make publish` / `make publish-npm`**——CI 会做，重复会因版本已存在而失败。

> 上传链路细节（twine / metadata 版本 / 受限沙箱 `PIPX_HOME` / 发布路径对比）见 `docs/process/release.md`「发布工具链」与「`make ship`」。

MCP 手工兜底（CI 不可用时）：`make pre-publish-npm` → `make publish-npm`（正常走 `make ship` + push tag）

## 技术要点

- **静态文件双路径**：`main.py:_setup_static_files` 优先 serve `frontend/dist/`（开发），其次 `recteon/static/`（pipx 安装包）。但 `make debug-start` 启动前强制检查 `backend/recteon/static/index.html`，缺失直接退出——所以改前端后必须 `make build-frontend`（不是只 `npm run build`）
- **vite dev 代理陷阱**：`npm run dev`（vite :5173）把 `/api` 代理到 `localhost:8080`（**生产** backend），会读写生产数据会被读写。前端开发走 `make debug`（:8888 隔离数据）
- **DI 模式**：`request.app.state.entry_service`（非模块级全局变量）
- **认证三层**：JWT httpOnly Cookie（全站 `__Host-` 前缀，如 `__Host-recteon_token`，`Secure; HttpOnly; SameSite=Lax; Path=/`）+ Bearer header + `rc_live_` API key；`RECTEON_MODE=cloud` 强制关闭匿名写入。优先级：`Authorization` header > Cookie > API key
- **权限模型**：Anonymous→仅公开；Authenticated→公开+自己私有；Admin→全部可见。私有 entry 对非 owner 返回 404（非 403），防 slug 枚举
- **配置**：`RECTEON_*` 环境变量，`__` 分隔嵌套（如 `RECTEON_STORAGE__DATA_DIR`）
- **CSP**：主应用 `script-src 'self' 'unsafe-eval'`（Mermaid/d3 的 `new Function()` 必需，不可移除）。HTML render 路由返回 HTTP `Content-Security-Policy: sandbox allow-scripts allow-forms; form-action 'none'; base-uri 'none'; object-src 'none';`；展示页强制 `Referrer-Policy: no-referrer` 与 `X-Robots-Tag: noindex, nofollow`；非公开条目 OG 脱敏为 `Private Artifact on Recteon`
- **sibling 注入**：后端 BS4 实现（`html_render_service.py`），CSS/JS/img/favicon 内联注入。前端只传 file IDs，不 fetch 内容
- **DOMPurify**：清理 markdown 输出。Mermaid 源码不走 DOM（用 `Map` 传递）。含 `-->` 的属性会被 DOMPurify 删除
- **MCP 双模式**：`remote`（A→B→C，暴露 create_entry/get/list/delete）| `local`（A=B→C，暴露 publish_files/get/list/delete）
- **MCP 不暴露 updateEntry 的理由**：Recteon 定位是"发布记录"而非"协作编辑"。entry 代表一个已发布快照，语义上应该是创建或覆盖（publish），而非原地修改。`publish_files` 在+已有 entry 时走覆盖路径，相当于 immutable update（新快照替换旧快照），不需要单独的 partial update 能力。如果未来出现"多 Agent 协作编辑同一 entry"的真实场景，再重新评估。
- **数据库**：SQLite WAL + FTS5，时间戳 timezone-aware UTC（`datetime.now(timezone.utc)`）
- **Agent 读路径**：`GET /api/v1/entries/{slug}/raw` 返回结构化 JSON（文本文件含 content；二进制 content=null + file_url）。公开免认证，私有需 API key。短链接 `/{slug}/raw` → 302 重定向；零摩擦 Markdown 直链 `GET /{slug}.md`（根 `README.md` → `index.md` → 首个 markdown，无则 404）；MCP 暴露 `recteon://entry/{slug}` 资源（`resources/list` + `resources/read`）
- **Playwright/Vision**：Chrome CDP `localhost:18800`，`connectOverCDP` 模式。脚本必须 `try/finally { page.close() }` + `process.exit(0)`。不要 `browser.close()`（会杀 Chrome）。截图后用 vision-helper subagent 分析
- **`make debug-verify-isolation`**：依赖生产 :8080 在线——不在线就用 `sqlite3 /tmp/recteon-debug/recteon.db "SELECT COUNT(*) FROM entries"` 手动验证
- **`make debug` E2E**：完整 E2E suite 在 CDP 模式下可能超时（>5min）。优先用自定义 Playwright 脚本逐项验证

## 测试注意事项

- **后端**：pytest 用 venv Python（`make test-quick`），conftest autouse 隔离，`factories.py` 提供测试数据构建器
- **前端单测**：vitest + jsdom 环境（`make test-frontend`）。`npm run test` 是 watch 模式会挂住 agent，禁止使用
- **前端 E2E**：Playwright（`make debug-test` 或 `E2E_SPEC=e2e/<spec>.ts make debug-test`）
- **MCP 单测**：vitest + node 环境，`fileParallelism: false`（config 测试会 mutate process.env/HOME，串行避免竞态）。`npm test` = `npm run test:unit`
- **MCP 集成/E2E**：需要 debug backend 在 `127.0.0.1:8888`，绝不能指向生产 `:8080`
- **CI 门禁**（`.github/workflows/ci.yml`）：Forge Protocol Gate（`proto.py check` / PR 历史与发布门禁 / `hygiene_check.py`）+ 后端 `ruff check recteon tests` & pytest（`requirements.lock` 约束）+ 前端 `vue-tsc --noEmit` / Vitest `npm run test:unit` / `npm run build` + MCP Vitest + 文档版本一致性 + 生产等价隔离 `Cloud Stack & Docker Build`（`scripts/verify-cloud-stack.sh`）

## 安全要点

- local_path 必须 allowlist + symlink 先检查再 resolve（后端拒绝 symlink，MCP 用 realpath 跟随后检查）
- `rc_live_` API key：HMAC-SHA256 hash 存储，最多 10 个/用户
- Entry 私有访问对非 owner 返回 404（非 403），防止 slug 枚举
- Global API key 中间件跳过 auth 端点及单段短链 `/{slug}/raw`、`/{slug}.md`（路由内执行条目级鉴权），数据端点受保护
- FTS5 查询净化仅转义引号，复杂语法错误被 try/except 静默吞掉返回空结果

## 走 agate 工作流（非平凡任务）

规则权威源：[agate](https://github.com/randomgitsrc/agateon) 的 `~/.agate/current/agate/WORKFLOW.md`——P0–P8 阶段定义、裁剪规则、gate 判据、派发协议均以该文件为准，本节只记本项目的增量约定。

- **任务编号**：新任务用 `TPV{编号}`（项目代号 PV，agate v0.40.0 起强制 `^T[A-Z]{2}\d+$`）；已完成任务保留旧 `Txxx` 编号不变
- **启动前**：完成 `docs/process/env-check-protocol.md` 的 5 项环境自检，全 PASS 才进 P1；并读 `{AGATE_WORKSPACE}/tasks/active-tasks.md` 确认无进行中任务
- **主 Agent 职责**：只做四件事——写 P0-brief、派发 subagent、验 gate、更新状态；不亲自写代码或产出
- **派发**：每个角色写独立 `P{N}-dispatch-context-{role}.md`，AGATE_CARD 用 `agate-inject-card.py P{N} TASK_DIR` 注入，禁止手写
- **gate 判定**：主 Agent 亲自跑命令，绝不信 subagent 自我报告
- **gate_commands 引用 Makefile**：用 `make test-quick` / `make debug-test` 等 target，不手写裸命令——Makefile 是测试命令的唯一真相源
- **dispatch-context 必含 `## 未验证断言` 节**：列出派发时非源码直读、非实测的推断（含待验证命令），无则写「无」（TPV0104 教训：把推演当事实一路传到 P6.5 才被 judge 拦下）
- **orchestrator-log 必写**：派发前写 NEXT、gate 失败写 GATE FAIL + DIAGNOSIS、subagent 失败写 SUBAGENT FAIL、流程决策写 DECISION——缺任一条视为不合规
- **裁剪红线**：涉及 schema 变更/安全/多端 → P6 不可跳；「任务简单」不是合法裁剪理由；≥2 个子系统交互/时序依赖/跨层影响的改动必须走完整流程
- **P4/P7 交叉核对**：P4 的 `[DESIGN_GAP:]` 必须在 P7 被转抄并配对 `[DESIGN_GAP_REVIEWED:]`
- **`[SCOPE+]` 贯穿反馈**：任何阶段发现新隐含需求 → 翻译成 BDD 增补进 P1 基线，按「定向回补」决定哪些已完成阶段需局部更新

## 自动化研发接力（`.agents/`）

非平凡的批量推进走 `.agents/` 状态机（集成分支 `dev/auto-forge`，多平台槽位错峰接力）。

| 文件 | 作用 |
|------|------|
| `.agents/current/GOAL.md` | 北极星目标、Anti-Goals、L1/L2/L3 验收标准 |
| `.agents/current/ACCEPTANCE.json` | 义务基线与工程级 `refines` 细化项 |
| `.agents/current/TASKS.yaml` | 微任务状态机（`TODO → IN_PROGRESS → IN_REVIEW → DONE`，异常 `BLOCKED`） |
| `.agents/PLAYBOOK.md` | 活体工程手册（≤200 行：命令、红线、环境踩坑） |
| `.agents/current/HANDOFF.md` | 交接快照（≤800 字，每轮覆盖重写不追加） |
| `.agents/lock.json` | 45 分钟固定租约 + 单调 `fencing_token` 防冲突锁 |
| `.agents/current/PROGRESS.jsonl` | 追加式审计账本（每轮 1 行） |
| `.agents/PROTOCOL.md` | 协议全文（Agateon Forge v0.2.2，含全生命周期、`current/` 隔离盒、`.agents/adapters/`、`.agents/TEMPLATES.md` 与 `RELEASE-ACCEPTANCE.md`） |

- **持锁唯一判据**：非强推 `git push origin dev/auto-forge` 返回 `0`。push 失败后**严禁** `pull`／`rebase`／`merge`／`--force` 或重新提交——那是唯一能绕过 Git CAS 造出双锁的路径
- **零拉取预检**：拉库前先用 GitHub Contents API 读远端 `lock.json`，未过期 `locked` 则零 clone 直接退出
- **开始前必读** `.agents/current/HANDOFF.md`（下轮唯一入口）与 `.agents/lock.json`
- **合流门禁**：`TASKS.yaml` 全部 `DONE`（含独立 `T999` 候选实测与 `RELEASE.json`）且云端 CI 全绿，才切 `feat/release-*` 分支触发 `auto-pr.yml`

## 详细参考

- 完整配置和规范：`CLAUDE.md`
- 前端设计系统：`DESIGN.md`
- agate 开发流程：`~/.agate/current/agate/WORKFLOW.md`
- 预存失败登记模板：`~/.agate/current/agate/assets/templates/known-failures-template.md`（P5 发现预存失败时拷贝到 `{AGATE_WORKSPACE}/tasks/{TPVxxxx}/known-failures.md`）
- 调试流程：`docs/process/debug-workflow.md`
- 发布流程：`docs/process/release.md`
- 升级指南：`docs/process/upgrading.md`（破坏性变更 / 升级顺序，按版本追加）
- 改善清单：`docs/roadmap/improvement-backlog.md`
