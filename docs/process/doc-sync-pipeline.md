# 文档同步自动化体系

> 确保代码变更后文档始终保持同步

## 三层防护

| 层级 | 触发时机 | 工具 | 阻断提交 |
|------|---------|------|---------|
| 本地 pre-commit | `git commit` | `scripts/git-hooks/pre-commit.sh` | 版本不一致时是 |
| CI | `git push` | `.github/workflows/ci.yml` | 检查失败时是 |
| 手动 | 随时 | `make doc-checklist` | 否（仅提示）|

## 常用命令

```bash
make doc-checklist        # 查看当前变更需要更新哪些文档
make sync-version-docs    # 修复版本号不一致
make bump-version NEW_VERSION=x.y.z  # bump 版本并自动同步所有文档
```

## 变更类型 → 文档映射

由 `scripts/doc-sync/doc_checklist.py` 自动维护，覆盖 8 种变更类型：

| 变更类型 | 触发文件 | 必须更新的文档 |
|---------|---------|-------------|
| 版本号 | `VERSIONS.json` / `pyproject.toml` / `__init__.py` / `package.json` | README / README.zh-CN.md / INDEX.md / CHANGELOG / backend/README.md |
| API 端点 | `backend/recteon/api/*.py` | backend/README.md / CHANGELOG |
| CLI 命令 | `backend/recteon/cli.py` | README / CLAUDE.md / backend/README.md |
| 配置/环境变量 | `backend/recteon/config.py` | README / DEPLOYMENT.md / DEBUGGING.md |
| 前端功能 | `frontend/src/**` | CHANGELOG |
| 依赖 | `pyproject.toml` / `package.json` | DEPLOYMENT.md |
| 认证/安全 | `backend/recteon/auth.py` | DEPLOYMENT.md / CHANGELOG |
| 发布流程 | `Makefile` / `scripts/` | docs/process/release.md |

## 版本号单一真相

`VERSIONS.json` 是版本号的唯一权威来源（`recteon` 与 `mcp_server` 两个键独立维护），由 `scripts/sync_versions.py` 同步到下列文件：

```
VERSIONS.json (权威)
  ├── backend/pyproject.toml / backend/recteon/__init__.py  (源码版本)
  ├── frontend/package.json                                 (前端版本)
  ├── packages/mcp-server/package.json / packages/recteon-mcp/package.json (MCP 版本)
  ├── README.md / README.zh-CN.md                            (badge)
  ├── INDEX.md                                              (当前版本)
  ├── docs/roadmap/improvement-backlog.md                    (版本引用)
  ├── backend/README.md                                      (health 示例)
  └── CHANGELOG.md                                           (版本记录)
```

校验入口：`make check-version`（CI 的 `doc-consistency` job 与 `.agents/scripts/init.sh` 均调用它）。新增文档若要携带版本号，须同时登记进 `scripts/sync_versions.py` 的 `DOC_SLOTS`，否则会静默漂移。

## 安装本地 hook

```bash
make setup-hooks
```

新 clone 后需运行一次，之后每次 commit 自动检查。
