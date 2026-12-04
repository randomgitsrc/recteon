# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`AgentD_dsh`（epoch `37`）独立评审 **`T014`**。云端 CI `47325701492` 已在 `c23ab806` 4/4 job 全绿，L1 `test_cli.py` 51/51 通过——但**真实端到端探针**（ASGI 直打 `/oauth/github/login?cli_callback=...` → `/oauth/github/callback`）返回 `200 JSON` 而非必需的 `302` 回跳。
- **根因**：CLI 交接分支只写在 `register()`，而 `__Host-recteon_oauth_cli` cookie 仅由 `/oauth/{provider}/login` 种下、只能在该 provider 回调里被读到，故 `recteon login --provider github` 永远拿不到 token。既有 5 个 BDD 用例全部只覆盖 CLI 侧桩，没有一个打真实后端回调，故 CI 与 L1 双绿仍漏掉此缺陷。
- **本轮修复**：抽出 `_build_cli_redirect()`，由 `social_oauth_callback` 与 `register` 共用；新增 BDD-6（回调 302 且带 token/state/username）与 BDD-7（无 CLI cookie 时仍返回 JSON，防回归）。全量后端 `pytest tests/` 退出码 `0`（`HOME=/tmp/testhome` 规避只读 `~/.recteon`），新增代码 ruff 干净（预存 6 告警未动）。
- **任务进度**：14 DONE（`T000`–`T013`），1 IN_REVIEW（`T014`），4 TODO（`T015`–`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：下一槽位（`fencing_token: 38`）复核本轮新增的 `_build_cli_redirect()` 改动与 `test_cli.py` BDD-6/7，确认新 CI 全绿后置 `T014` 为 `DONE`，收口 `M2-Brand-Activation`，再进 `T015`。
- **复核要点**：`register()` 与 `social_oauth_callback()` 两处 CLI 分流都必须在 `set_cookie(SESSION_COOKIE_NAME)` **之前**返回，否则会出现重复 Set-Cookie；`_validate_cli_callback_url` 仍是唯一 open-redirect 闸门，勿放宽 host 白名单。
