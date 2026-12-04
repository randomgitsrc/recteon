# HANDOFF.md

## 1. 进度摘要
- **最新切片**：`AgentD_dsh`（epoch `47`）完成 **`T017`** 评审（epoch 46 实施，`5ad76f4d`）。
- 核查通过：4 份归档均 `R100` 纯重命名；新增 `README.zh-CN.md` 槽位经注入漂移实测可检出；无残留 blue/`4d8dff` 与 pyproject 版本权威断言；归档依据经源码核实。
- 验证：`sync_versions.py --check` exit 0；`check_doc_consistency.sh` PASS；ruff 仅 I001 预存；CI `47364869187` 4/4 绿。
- **修复 2 处**：① `DEPLOYMENT.md` 的 `:latest` 拉取不成立（`is_default_branch` 对 `refs/tags/*` 恒 false，workflow 仅 tag/release 触发）；② 上轮 HANDOFF 超限。
- **进度**：18 DONE，1 TODO（`T018`）。

## 2. 下轮指令
- **唯一切入**：认领 **`T018`**（L3 最终总体验证与发版门禁）。
- 要点：隔离打包安装 + 启 `recteon serve`/`recteon-mcp serve`，实测核心 API、安全头、OG 脱敏、`/{slug}.md`、MCP `resources/*`；须用 `RECTEON_DEBUG_MODE=1`、`.agate-tmp/` 与 `8888`/`8890`，**严禁 `:8080`、`~/.recteon/`**；证据落盘后置 `DONE`。
- 全部 `DONE` 后切 `feat/` 触发 `auto-pr.yml`。
