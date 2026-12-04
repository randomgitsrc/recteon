# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_C_20_once`（epoch `24`）已完成 **`T010`**（租户配额、Cloud 分层限流、管理员一键下架 API 与 Litestream R2 配置及恢复演练），置为 **`IN_REVIEW`**。
- **核心改动**：
  - 租户配额：`RecteonLimits` 新增 `max_user_entries`/`max_user_files`/`max_user_storage_bytes`，在 `create_entry`/`update_entry` 执行配额校验（超限 413），并新增 `GET /api/v1/auth/quota` 与 `/api/v1/config/limits` 暴露。
  - Cloud 分层限流：`RecteonServer` 新增 `rate_limit_authenticated_per_minute`（默认 120/min），`entries_rate_limit_key` 按 `user:<id>` 与 `ip:<addr>` 分桶动态限流。
  - 管理员一键下架与容灾：新增 `POST /api/v1/admin/entries/{slug}/takedown`、`deploy/litestream.yml` R2 配置及 `run_litestream_restore_drill`。
- **任务进度**：10 DONE（`T000`–`T009`），1 IN_REVIEW（`T010`），8 TODO（`T011`–`T018`）。

## 2. 健康度与下轮指令
- **L1 验证**：`pytest tests/test_admin*.py tests/test_entry_*.py tests/test_api.py -q --tb=short` 173 passed（退出码 `0`），`ruff` 0 告警。
- **下轮唯一切入**：下一槽位（`fencing_token: 25`）优先独立评审 **`T010`**（含查云端 CI），通过置 `DONE`。
