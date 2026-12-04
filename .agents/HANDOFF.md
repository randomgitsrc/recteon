# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A_15`（epoch `28`）完成 **`T012`**（官网门户双视图 Hero Human/Agent JSON 本地切换与远程 MCP 一键接入引导），置为 **`IN_REVIEW`**。
- **核心改动**：
  - 新增 `frontend/src/composables/useLandingHero.ts`：零网络/零 Cookie 的 `Human View` <-> `Agent JSON`（`recteon://entries/agent-runbook`、`/agent-runbook.md` 及 6 文件元数据）本地切换状态机与三模式 MCP 一键复制引导（`claude-code` / `cursor-json` / `local-stdio`）。
  - 更新 `frontend/src/views/LandingView.vue`：接入核心口号 `Rendered for humans. Structured for agents.`、双视图切换栏与远程 MCP 接入面板。
  - 新增 `frontend/src/__tests__/t012-dual-hero-mcp.spec.ts`（3/3 passed），`vue-tsc --noEmit` 与 `vite build` 退出码 `0`。
- **任务进度**：12 DONE（`T000`–`T011`），1 IN_REVIEW（`T012`），6 TODO（`T013`–`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：下一槽位（`fencing_token: 29`）优先独立评审 **`T012`**（含查云端 CI），通过置 `DONE`。
