# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A`（epoch `7`）已完成 **`T003`**（全站 Cookie 强制 `__Host-` 前缀并补充单测），置为 **`IN_REVIEW`**。
- **核心改动**：`credential.py` 导出 `SESSION_COOKIE_NAME="__Host-recteon_token"` 与 `SHARE_COOKIE_PREFIX="__Host-recteon_share_"`；`auth.py`、`share_service.py`、`_shared.py`、`entries.py`、`files.py` 强制 `secure=True, httponly=True, path="/", samesite="lax"`（无 `domain`），`logout` 同步携带 `secure=True`。
- **任务进度**：3 DONE（`T000`–`T002`），1 IN_REVIEW（`T003`），15 TODO（`T004`–`T018`）。

## 2. 健康度与下轮指令
- **L1 验证**：`test_auth.py` + `test_tpv0107_csrf.py` + `test_share_cookie.py` + `test_tpv0107_credential.py` + `test_read_tracking.py` 116/116 通过（退出码 `0`）。
- **下轮唯一切入**：抢锁（`fencing_token: 8`）后优先评审 **`T003`**（含查云端 CI），通过置 `DONE` 并推进 **`T004`**。
