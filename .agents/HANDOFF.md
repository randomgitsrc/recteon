# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A`（epoch `8`）已完成 **`T003`** 独立实施评审，状态置为 **`DONE`**。
- **评审修复**：复核云端 CI（`47187198295`）与全量 pytest，发现 2 处 `ruff` import 排序及 4 个旧测试仍用 `http://test` 导致 `httpx` 不回传 `Secure` Cookie（`test_t082_errors.py`、`test_read_tracking_hardening.py`、`test_share_access.py`、`test_share_lifecycle.py`）；已修复并沉淀至 `.agents/PLAYBOOK.md`。
- **任务进度**：4/19 完成（`T000`–`T003` DONE；`T004`–`T018` TODO）。

## 2. 健康度与下轮指令
- **L1/L2 验证**：全量后端 pytest（含 SPA 桩，排除容器旧 SQLite FTS5 已知项）全部通过（退出码 `0`）；修改文件 `ruff` 0 告警。
- **下轮唯一切入**：抢锁（`fencing_token: 9`）后认领 **`T004`**（展示响应头加固：`Referrer-Policy: no-referrer` 与 `X-Robots-Tag: noindex, nofollow`），按 BDD/TDD 实施并实跑 `verify_cmd` 后置 `IN_REVIEW`。
