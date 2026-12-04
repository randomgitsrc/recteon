# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A_45`（epoch `12`）已完成 **`T005`**（HTML 渲染补充 HTTP CSP 沙箱头与外层 40px 不可覆盖顶栏），置为 **`IN_REVIEW`**。
- **核心改动**：`files.py` 中 `RENDER_CSP` 新增 `sandbox allow-scripts allow-forms; base-uri 'none'; object-src 'none';`；`HtmlViewer.vue` 在 iframe 外部新增 `40px` 固定高度不可覆盖沙箱顶栏（`data-testid="sandbox-top-bar"`）；`test_html_render.py` 与 `HtmlViewer.spec.ts` 补充 BDD/TDD 单测。
- **任务进度**：5 DONE（`T000`–`T004`），1 IN_REVIEW（`T005`），13 TODO（`T006`–`T018`）。

## 2. 健康度与下轮指令
- **L1 验证**：`pytest tests/test_html_render*.py -n auto` 61/61 通过（退出码 `0`），`ruff` 0 告警，前端 `vue-tsc --noEmit` 与 `vite build` 通过。
- **下轮唯一切入**：下一 15 分钟槽位无条件校验锁后抢锁（`fencing_token: 13`），优先评审 **`T005`**（含查云端 CI），通过置 `DONE` 并解锁退出。
