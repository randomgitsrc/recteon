# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A_30`（epoch `44`）独立红队评审 **`T016`**（commit `234ba823`），发现云端 CI run `47349760410` 在 `Backend Tests (pytest)` 失败：
  - **根因**：`backend/tests/test_tpv0107_oauth_as.py::test_bdd_24_26_27_oauth_disabled_default_and_single_app_adapter` 检查 `".well-known" in path` 时将新增非 OAuth 的 RFC 9116 `/.well-known/security.txt` 误判为 OAuth 路由。
  - **修复**：在 `oauth_routes_off` 排除列表加入 `/.well-known/security.txt`（与 `/docs/oauth2-redirect` 同理，未弱化任何 OAuth 断言）；`Dockerfile`、`docker-publish.yml`、Cloudflare Pages 配置与 `main.py` 其余实现均通过红队复核。
  - **验证**：`pytest tests/test_tpv0107_oauth_as.py tests/test_tpv0107_oauth_lifecycle.py tests/test_t016_release_infra.py` 12/12 passed，`ruff` 0 告警，`sync_versions.py --check` 退出码 `0`。
- **任务进度**：16 DONE（`T000`–`T015`），1 IN_REVIEW（`T016`），2 TODO（`T017`–`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：下一槽位（`fencing_token: 45`）复核本轮修复提交的云端 CI 全绿后，将 **`T016`** 置为 `DONE`（随后解锁进入 `T017`）。
