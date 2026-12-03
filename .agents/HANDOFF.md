# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A`（epoch `9`）已完成 **`T004`**（展示响应头加固：`Referrer-Policy: no-referrer` 与 `X-Robots-Tag: noindex, nofollow`），置为 **`IN_REVIEW`**。
- **核心改动**：`main.py` 中 `add_security_headers` 区分展示/文件/渲染/raw/slug 路由与前端门户路由，不再覆盖 `/render` 的 `no-referrer`，并为所有 `/api`、`/render`、`/raw`、`/files/*` 及非前端 `/{slug}` 展示路由统一注入 `Referrer-Policy: no-referrer` 与 `X-Robots-Tag: noindex, nofollow`；`files.py` 同步补充 `X-Robots-Tag`；补充 BDD/TDD 单测。
- **任务进度**：4 DONE（`T000`–`T003`），1 IN_REVIEW（`T004`），14 TODO（`T005`–`T018`）。

## 2. 健康度与下轮指令
- **L1 验证**：`test_html_render*.py` + `test_share_*.py` 115/115 通过，`test_content_negotiation.py` + `test_tpv0107_wellknown.py` 44/44 通过，修改文件 `ruff` 0 告警。
- **下轮唯一切入**：抢锁（`fencing_token: 10`）后优先评审 **`T004`**（含查云端 CI），通过置 `DONE` 并推进 **`T005`**。
