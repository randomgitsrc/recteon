# Recteon 活体工程手册（PLAYBOOK.md）

> 本文件随开发轮次持续演进（硬上限 <= 200 行）：记录当前有效的技术栈命令、架构红线、环境踩坑与经验教训。每轮新发现的稳定约束须及时补充于此，专项长篇协议按需沉淀至 `.agents/skills/` 并在下方登记索引；持久仓级规则同步至根目录 `AGENTS.md`。

## 1. 技术栈与标准验证命令
- **协议与卫生基线自检**：`sh .agents/scripts/init.sh`（运行 `proto.py check` 与 `hygiene_check.py`；Python 虚拟环境手工初始化见下行）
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

## 3. 多平台沙盒约束、零拉取锁预检与 Git Ref CAS 协议
- **双平台沙盒差异**：
  - **Gemini Task（Account_A/B/C）**：所有终端与 `git` 命令必须**单条独立执行**，严禁 `&&`/`;`/`||`/管道/heredoc（防沙箱弹窗）；查 CI 仅用无鉴权公开 GET；每轮克隆至 `$(pwd)/project_work/run_<ts>`。
  - **DSH（AgentD_dsh）**：支持 `&&`/`|`/`workdir` 与 `timeout 300s`（文本读写用 `read`/`write`/`edit` 工具，禁 heredoc 与请求 `sandbox_permissions`）。`workspace-write` 下 `/tmp` 为**每次 `bash` 调用独立 tmpfs**，跨调用持久工作区必须复用 `.agate-tmp/autodev-repo`（`git reset --hard && git clean -fd` 复位且保留 `.venv`/`node_modules` 缓存，严禁建 `run_*` 堆积）；每次调用按需带 `GIT_TERMINAL_PROMPT=0 GH_PROMPT_DISABLED=1 XDG_CACHE_HOME=/tmp/xdg-cache XDG_STATE_HOME=/tmp/xdg-state PIP_CACHE_DIR=/tmp/pip-cache npm_config_cache=/tmp/npm-cache TMPDIR=/tmp/work-tmp`（保留原 `HOME` 让 `~/.config/gh` 只读可用）；支持只读 `gh api` / `gh run list`。**严禁触碰 `:8080` 生产服务、`~/.recteon/`、`~/.dsh/` 或系统 Python**。
- **公共禁用命令**：`git push --force`、`git push origin main`、`git branch -D`、`rm -rf`、`git credential fill` 及任何 GitHub 写 API；严禁在定时回合内创建子定时器或 `create_goal`。
- **零拉取锁预检 + Git Ref CAS 抢锁铁律**：
  1. 拉库前先直连 GitHub Contents API 读取实时 `.agents/lock.json`（`Accept: application/vnd.github.raw`，禁用有 CDN 缓存的 `raw.githubusercontent.com`；Gemini 匿名 `curl` 遇 403 限流可回退克隆复核，DSH 用只读 `gh api`）。未过期 `locked` 直接 `SKIP` 退出，零磁盘写入。
  2. 仅当 `unlocked` 或过期时同步仓库并**抢锁前置**（未持锁前绝不跑 `init.sh`/构建/测试）。抢占过期锁时，仅当原 `task_id` 为具体任务编号（非空且非 `"acquiring"`）才将其 `fail_count + 1`。
  3. 唯一持锁真源是非强推 `git push origin dev/auto-forge` 返回 `0`：冲突时严禁 `git pull`/`rebase`/`merge`/重提交，立刻 `reset` 并 `SKIP`；若遇 TLS 瞬断模糊态，先 `git fetch` 确认远端是否已落盘本轮 `owner + new_token`，否则 `SKIP`。
- **防僵尸守卫与优雅退出**：终推前 `git fetch origin dev/auto-forge` 核对远端 `fencing_token` 与 `owner` 未被接管；解锁时保留 `fencing_token` 不归零。

## 4. 已验证环境踩坑与经验教训（持续追加）
- **PYTHONPATH 冲突**：容器全局 `/opt/spark/...` 带有旧版 `typing_extensions`，未 `unset PYTHONPATH` 会导致 FastAPI 导入崩溃。
- **SPA 测试前提**：后端 32 个 SPA catch-all 测试依赖 `frontend/dist/index.html`（仅需包含 `<head><title>Recteon</title></head>` 的最小 HTML 桩或完整构建产物），可用 `pytest -n auto` 并发提速。
- **沙盒 SQLite 版本**：Debian 沙盒自带 SQLite < 3.43，`TestFTS5ContentlessProbe.test_probe_true_on_modern_sqlite` 仅在本地失败，CI Ubuntu Python 3.12 正常通过。
- **CI 防锁空跑与 Forge 门禁**：`.github/workflows/ci.yml` 已配置 `paths-ignore: [".agents/lock.json", ".agents/archive/**"]`、`concurrency: cancel-in-progress` 与 `protocol-gate`（`proto.py check`），修改 CI 时不可误删。
- **新增 HTTP 端点注意**：`backend/tests/test_tpv0107_oauth_lifecycle.py` 对 OAuth 关闭时的 OpenAPI operation 总数有断言（当前 61），新增非 OAuth 路由后需同步更新该基准值。
- **HTTPS Cookie 测试前提**：全站 Cookie 已强制 `__Host-` 与 `Secure`，凡依赖 `httpx.AsyncClient` 自动回传 Cookie 的测试须使用 `base_url="https://test"`。

- **沙盒 Node 版本与 Vitest**：本地沙盒 Node 为 v18.20.4（`jsdom@29` 依赖 Node >= 20），纯文件/令牌 Vitest 单测可在文件顶加 `// @vitest-environment node` 或用 `npx vitest run --environment node` 运行，CI Node 20 全量通过。

- **测试写穿 `~/.recteon` 的根因与修复（T019）**：`auth.SECRET_KEY_FILE` 在**模块导入期**就 `Path.home() / ".recteon" / ".secret_key"` 定值，而 `tests/conftest.py` 的 autouse 隔离只 monkeypatch 了 `CONFIG_FILE` 与 `RECTEON_STORAGE__*`，**没有隔离 HOME**——于是凡触发密钥落盘的用例（OAuth/captcha/admin backup 共 15 个）都会真实写入用户 `~/.recteon/`，在只读 HOME 下报 `OSError: [Errno 30]`。现由 conftest 的 session 级 `isolate_user_home` 兜底：`setenv("HOME", tmp)` 覆盖惰性 `Path.home()` 调用，并显式重绑 `recteon.auth.SECRET_KEY_FILE` 与 `recteon.services.admin_service.SECRET_KEY_FILE`（导入期常量不会被 `setenv` 影响）。**新代码若新增 `Path.home()` 模块级常量，必须同时在此 fixture 重绑**；写测试请用 `real_user_home` fixture 取真实家目录，勿再依赖 `HOME=/tmp/...` 手工绕行。
- **`init.sh` 只装 `[test]` extra，不含 ruff**：`init.sh` 用 `pip install -e backend[test]` 建 venv，而 `ruff` 在 `dev` extra 里，因此**全新** venv 没有 `ruff`、`make lint` 报 `没有那个文件或目录`；需要用 lint 时 `.venv/bin/pip install "ruff>=0.2.0"`（或装 `-e backend[dev]`）。注意唯一工作区 `.agate-tmp/autodev-repo` 是长期复用目录，其 `.venv` 可能已残留 ruff——**先 `ls .venv/bin/ruff` 实测再断言有没有**。CI 已强制执行 `ruff check recteon tests` 零告警门禁，且安装依赖强制使用 `backend/requirements.lock`（含根目录 `Dockerfile`）。
- **全局 API key 中间件会吞掉新的短链路由**：`main.py` 的 `api_key_auth` 只对 `/health`、`/metrics`、`/assets`、`/api/v1/auth*`、`/api/v1/apikeys`、`/{slug}/raw` 放行，其余全部要求 key。新增任何**免认证短链**（如 T015 的 `/{slug}.md`）必须同时加入该豁免，否则线上配了 `RECTEON_SERVER__API_KEY` 时公开短链直接 401——单测里若不带 key 环境不会暴露，务必补一条带 `RECTEON_SERVER__API_KEY` 的 BDD。
- **`from X import CONST` 会复制一份导入期快照，`setenv`/改原模块都够不到（T019 复评补漏）**：`admin_service` 顶部 `from recteon.config import CONFIG_FILE` 把真实 `~/.recteon/config.yaml` 的路径**按值**复制了一份。`isolate_config_file` 只 patch `recteon.config.CONFIG_FILE`、`isolate_user_home` 只 setenv `HOME` 并重绑 `SECRET_KEY_FILE`，两份都没碰到 `admin_service.CONFIG_FILE`——于是 `create_backup` 经 `_read_config_file_for_backup` 的 fallback 仍会读到**开发者真实配置**。**判据**：凡模块级 `Path.home()` 派生常量，必须逐个模块重绑，别只改源模块；新增此类常量时同步补进 `test_home_isolation.py` 的 `checked` 表。**注意**：这类守护测试极易写成「假绿」——若断言只在该模块尚未被导入时成立，就会因 import 顺序偶然通过；务必在测试文件顶部显式 `import` 目标模块（collection 期即绑定），并做「删掉修复必红」的验证。
- **在测试文件顶部 `import` 目标模块会让守护用例脱离 import 顺序的偶然性**：反之，若守护用例只 import 单个常量而该模块实际由其它测试文件先导入，结果取决于 `-k`/文件顺序，删除修复后仍可能全绿（本轮实测踩中：删掉 `CONFIG_FILE` 重绑后 6 条仍全过，加大收集范围才暴露）。守护用例必须自证「去掉修复就红」。
- **DSH `bash` 的 `/tmp` 是每次调用独立 tmpfs**：跨调用备份/探针文件放 `/tmp` 会**凭空消失**（本轮 `cp conftest.py /tmp/...` 后下一条命令即 `没有那个文件或目录`）。临时备份要么放 `.agate-tmp/`，要么直接用 `git checkout --` 回滚。同理，`/tmp/xdg-*`、`/tmp/work-tmp` 必须**每条命令**重建。
- **`/var/tmp` 在 DSH 沙盒只读**：`packages/mcp-server/tests/publishFiles.test.ts` 的「拒绝 cwd/tmpdir 外文件」用 `fs.mkdtemp('/var/tmp/...')` 搭白名单外路径，沙盒下 `EROFS` 必然失败（非代码回归）。已改为捕获 `EROFS/EACCES/ENOENT` 后跳过（断言不变），评审时不要把它当成"弱化断言"。
- **多数依赖只设下界 ⇒ 上游一个 minor 就能让 CI 全红（T021）**：`backend/pyproject.toml` 除 `sqlmodel>=0.0.14,<1.0.0` 与 `opentelemetry-api>=1.44.0,<1.46.0` 外均只写下界、且**无 lock 文件**，CI 每次 `pip install -e ".[test]"` 都会拉到最新版。实测 `opentelemetry-api` 1.46.0（2026-12-04T17:20Z 发布）把 `opentelemetry.logs.get_logger` 的 `instrumenting_library_version`/`logger_provider` 改成 **keyword-only**，而 `fastapi` 0.165.1 的 `_native_telemetry` 仍按**位置**传参（`_asgi.py` `_logs.get_logger("fastapi", __version__, config["logger_provider"], schema_url=...)`），于是**每一个 HTTP 请求**都 `TypeError: get_logger() takes 1 positional argument but 3 were given`。**判据**：报错栈停在 `site-packages/fastapi/...` 而非本仓库代码时，先怀疑依赖漂移，别改业务代码；用 `.venv/bin/pip install "包==新版本"` 本地复现即可定性。已加 `opentelemetry-api>=1.44.0,<1.46.0` 上界。**注意级联假象**：`test_cli_remote` 的 `RuntimeError: Server failed to start` 是**同一根因**的次生现象（子进程起服务时每个请求都 TypeError，健康检查永远不过），不要当成端口/沙盒问题去查。
- **加依赖上界必须同时加"排除已知坏版本"的机械守卫，别只加 pin**：删/放宽一个裸 pin 不会有任何测试变红。既有 `test_dependency_guard.py` 只检查「有没有上界」，会放行 `<2.0.0` 这种仍然包含 1.46.0 的宽界；新守卫 `test_dependency_guard_opentelemetry.py` 用 `KNOWN_BAD_VERSIONS` 显式断言 `specifier.contains(bad) is False`。**判据**：守卫必须自证「注入放宽即红」——本轮实测把 `<1.46.0` 改成 `<2.0.0` 后有 2 条变红，恢复即全绿。
- **DSH 沙盒里做「换版本复现」必须用 `.agate-tmp/` 下的持久 `--target` 目录**：`/tmp` 是每次 `bash` 调用独立 tmpfs，上一条命令装进 `/tmp/xxx` 的包在下一条就消失，`PYTHONPATH` 指向空目录会**静默回落到 venv 原版本**——于是「装了新版却测出旧行为」（本轮先得到假 200，实为 1.45.3）。同理 `cp ... /tmp/*.bak` 这类备份必丢。**另注**：`opentelemetry` 是 namespace package（无 `__init__.py`），跨版本隔离要确认 `opentelemetry.__file__`/`opentelemetry.version.__version__` 真的换过去了再下结论。
- **依赖上界要验证"全新解析"而非"当前 venv"**：本地 venv 已装旧版时 `pip install --dry-run` 会显示 `Requirement already satisfied`，看不出上界是否生效。必须 `pip install --dry-run --ignore-installed -e './backend[test]'` 看 `Would install ... opentelemetry-api-1.45.3` 才算证明收敛。
- **依赖守卫的评审要落在「产物 + 变异」两端，不能只读 pyproject**：声明里有上界 ≠ 装出来的包受约束。**产物端**用 `pip wheel ./backend -w <dir> --no-deps` 后直接读 wheel 内 `METADATA` 的 `Requires-Dist`（实测得 `opentelemetry-api<1.46.0,>=1.44.0`），这才能证明 Dockerfile 的 `pip install ./backend` 与发布出的包同样受限。**变异端**：把守卫测试拷到临时目录、用 `sed` 改掉 `BACKEND_DIR` 指向临时 `pyproject.toml`，再逐个喂漂移样本（删依赖/无上界/`<2.0.0`/`<=1.46.0`/`==1.46.0`/换成同族别的包名），确认每种都红、正确 pin 全绿——一次调用内完成（`/tmp` 跨调用不保留）。只读 pyproject 会把「有上界但过宽」和「守卫根本没生效」都误判成通过。
- **`TASKS.yaml` 的 `verify_cmd` 用裸 `python3`，DSH 下必须自行换成 venv 解释器**：`python3` 解析到 `/usr/bin/python3`（无 authlib 等依赖），照抄 `cd backend && python3 -m pytest tests/` 会 `collection error: No module named 'authlib'` 而 exit 2——**这是环境不匹配，不是代码回归**。判据：`which python3` 不在 `.venv/bin` 下时，一律用 `../.venv/bin/python -m pytest ...`（与第 1 节标准命令一致）跑 L1，并在汇报里注明「verify_cmd 等价物（venv）」。
- **OAuth CLI 交接必须在 `social_oauth_callback` 分流**：`__Host-recteon_oauth_cli` cookie 只由 `/oauth/{provider}/login?cli_callback=...` 种下，因此读取它的分支必须放在**该回调处理器**里；仅放在 `register` 会让 `recteon login --provider github` 永远拿到 JSON 而非 302 回跳（T014 实测踩中）。共用逻辑抽 `_build_cli_redirect()` 供 register/callback 复用。
- **`GITHUB_TOKEN` 合并的 push 不触发 CI（T020）**：`auto-pr.yml` 用 `secrets.GITHUB_TOKEN` 执行 `gh pr merge`，GitHub 的防递归机制会**抑制该 merge 产生的 `main` push 事件**，导致合流后 `main` 上没有任何 CI 运行（PR #2/#3/#4 均如此，`main` 至今只有 2026-12-03 那次 `push` 结论 `failure`）。因此「云端 CI 全绿」只能证明**合流前**的分支状态，不能证明 `main` 本身可构建。现由 `ci.yml` 的 `workflow_dispatch` + `auto-pr.yml` 合并后按 `mergeCommit.oid` 派发并等待 `main` 的 run 兜底。**判据**：核对 `main` 时用 `gh api "/repos/<owner>/<repo>/actions/runs?branch=main"` 看它自己最近一次 `push`/`workflow_dispatch` 结论，别用 PR 的运行推断。
- **`completed + success + jobs == 0` 是「运行被回收」的空信号，不是绿灯（T020）**：分支被 `gh pr merge --delete-branch` 删除后，其 `pull_request` 运行会变成 0 job 且 `conclusion` 可能为 `failure`（PR #4 实测 `47374196331`：`jobs: []`、`failure`、`pull_requests: []`）。网关必须先 `gh run view <id> --json jobs --jq '.jobs | length'` 验 0 再判红，任何「只看 conclusion」的门禁都可能把空运行当通过。
- **workflow YAML 的断言守卫必须做变异验证，光「文件里有这串字符」不算（T020 实测）**：本轮 7 个变异里有 3 个（`mergeCommit` 拼错、删掉 `main` 非绿即 `exit 1`、把 `--commit "$MERGE_SHA"` 换成 `--branch main`）在初版断言下**仍然全绿**——因为断言只检查了整段文本里存在 `mergeCommit` / `exit 1`。改为「按位置切片 + 校验该分支体内含 `exit 1`」后才变红。**判据**：每条 YAML 守卫都要能通过「注入一个语义等价的破坏」验证，且切片范围要精确到子句。
- **变异脚本里禁用 `git checkout -- <file>` 回滚（T020 惨痛）**：它会把**尚未提交**的正向实现一并丢弃，导致后续「恢复后基线应为绿」变成红、误判守卫失效。备份/回滚一律 `cp` 到 `.agate-tmp/` 下（`/tmp` 跨调用不保留），或在变异前先提交/`git stash`。
- **「文本里存在某串字符」的断言会在语义被破坏时假绿（T020 复评实测）**：按位置切片仍不够——`echo` 后紧跟 `exit 1` 的切片会把「只 echo 不退出」判成通过；`case` 校验被整体删掉时若断言只查 `if` 体内的 `exit 1` 也照样绿。**判据**：每条断言都要绑定到「该子句自己是否生效」的最小切片（如 `if [ "$JOBS" -eq 0 ]` 到首个 `fi`、`case` 到 `esac`），并用**语义等价破坏**（不是换字符串）验证。
- **`[ "$X" -eq 0 ]` 对空值/非数字是 fail-open（T020 实测）**：`bash -e` 下 `[ "" -eq 0 ]` 只往 stderr 写「需要整数表达式」并返回 2，`if` 条件返回 2 视为假且**不触发 errexit**，于是「读不到 job 数」会被当成「job 数非 0」直接放行合并。凡用整数比较做门禁，必须先 `case "$X" in '' | *[!0-9]*) exit 1 ;; esac` 显式拒绝不可解析值。
- **Actions 的 `run:` 默认 `bash -e`，失败的命令替换本身就会让步骤失败**：给 `VAR=$(cmd)` 再加 `|| echo unknown` 属于**不是承重**的防御（删掉它没有测试会红，等于给守卫增加噪音）；要防的是「命令成功但输出不可用」，那由上面的显式数值校验覆盖。
- **`gh workflow run --ref` 只接受分支/标签，不接受 SHA（T020 复核）**：想在 `main` 的**合流提交**上跑 CI，只能 `--ref main`，再按 `head_sha == mergeCommit.oid` 回捞 run。代价是：若期间又有别的合流把 `main` 推走，派发就落在新 HEAD 上，按旧 SHA 永远回捞不到，只能等超时（当前 90×10s）失败——**行为是 fail-closed 但不 fail-fast**，属已知局限而非缺陷；要 fail-fast 得在读 HEAD 后先比对 `MERGE_SHA`。

- **G2 复盘教训（表级覆盖 ≠ 列级安全、配置一致 ≠ 真实容器联调、静态通过 ≠ L3 实测）**：
  - 合并恢复（`_restore_merge`）不仅要覆盖全部 SQLModel 表，还必须用 AST 与端到端 HTTP 守卫校验关键安全字段（`ApiKey.scopes`、`EntryShare.revoked_at`、`Entry.team_id`）及实际成果文件字节级 SHA-256 恢复完整性。
  - `/health` 对 `database_error` / `storage_error` 必须返回 HTTP `503`（`unhealthy`），否则 Docker healthcheck、`curl -fsS` 与 MCP `ping()` 会将故障实例误判为健康。
  - 官方云栈（`deploy/docker-compose.cloud.yml` + `deploy/Caddyfile` + `Dockerfile` + `packages/mcp-server/Dockerfile`）必须由 `scripts/verify-cloud-stack.sh` 在生产等价隔离环境（零公网凭证）下真实构建并拉起联调，由 CI `Cloud Stack & Docker Build` 门禁持续守卫。

## 5. 领域技能索引（`.agents/skills/`）
- **`.agents/PROTOCOL.md`**：《AutoDev Protocol》（来自 `agateon/forge@v0.2.2`，配合 `.agents/RELEASE-ACCEPTANCE.md`、`.agents/TEMPLATES.md`、`.agents/adapters/README.md`、`.agents/config.json` 与 `.agents/scripts/{proto.py,hygiene_check.py,forge-loop.sh,connector_turn.py,init.sh}`）。
- **`.agents/skills/autodev-protocol/SKILL.md`**：AAIF 渐进披露 5 步执行剧本（所有兼容 Harness 按需加载入口）。
