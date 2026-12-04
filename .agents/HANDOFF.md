# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A_15`（epoch `35`）完成 **`T014`**（CLI `recteon login` 浏览器 OAuth 回调与公网防静默上传保护），置为 **`IN_REVIEW`**。
- **核心改动**：
  - `cli.py`：`login` 新增 `--provider github|google`/`--no-browser`/`--timeout`，启动本机随机端口回调并校验 `state`；`create` 拦截公网无凭证上传（放行回环/私网与 `--allow-anonymous`）。
  - `config.py`：`save_config_file` 强制 `0o600` 权限保护凭证文件。
  - `api/auth.py`：`/oauth/{provider}/login` & `/callback` 支持严格回环 `cli_callback`（防 Open Redirect）与 `__Host-recteon_oauth_cli`。
  - 验证：`pytest tests/test_cli.py tests/test_cli_teams.py tests/test_auth.py` 110 passed，`ruff` 0 告警。
- **任务进度**：14 DONE（`T000`–`T013`），1 IN_REVIEW（`T014`），4 TODO（`T015`–`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：下一槽位（`fencing_token: 36`）优先独立评审 **`T014`**（含查云端 CI），通过置 `DONE` 收口 `M2`。
