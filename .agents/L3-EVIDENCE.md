# L3 最终总体实际验证报告（T018 · Epoch 48）

- **执行节点**：`Account_C_35`（`dev/auto-dev`，UTC `2026-12-04T16:13Z`）
- **隔离边界**：全新隔离虚拟环境（`l3_venv3`）、独立数据目录（`l3_data3`）、独立 `HOME`、端口 `127.0.0.1:18888`（`recteon serve`）与 `127.0.0.1:18890`（`recteon-mcp serve`），未触碰 `:8080` 与 `~/.recteon/`。

## 实测验收清单（29/29 PASS）

| 维度 | 检查项 | 实测结果 |
| :--- | :--- | :--- |
| 打包与安装 | `backend` 隔离安装 + `recteon --version` | PASS（`recteon, version 0.1.0`） |
| MCP 构建与单测 | `packages/mcp-server` `npm ci` + `npm run build` + `npm run test:unit` | PASS（exit 0，342 passed / 6 skipped） |
| 服务与基础设施 | `GET /health`、`/api/v1/config/mode`、`/robots.txt`、`/.well-known/security.txt` | PASS（全 200，`Disallow: /`、`Contact:` 齐全） |
| 鉴权与条目写入 | 注册用户、签发 `rc_live_` API key、创建公开/私有 Markdown 与 HTML 条目 | PASS（全 201） |
| Markdown 直链 | `GET /l3-pub-md.md`（200/`text/markdown`/字节一致/`no-referrer`/`noindex, nofollow`）、私有匿名 404、带 `?share=` 200 | PASS |
| Raw JSON | `GET /l3-pub-md/raw`（302）→ `/api/v1/entries/l3-pub-md/raw`（200 JSON） | PASS |
| OG 脱敏与安全头 | 私有条目 SPA 页含 `Private Artifact on Recteon` 且不泄露摘要、带 `no-referrer` + `noindex, nofollow`；公开条目正常含摘要 | PASS |
| HTML 沙箱 CSP | `GET /api/v1/entries/l3-pub-html/files/{id}/render` 返回 `sandbox allow-scripts allow-forms` CSP | PASS |
| 真实 MCP 联调 | `recteon-mcp serve` `:18890` 连 `:18888`：`/health` 200、无鉴权 `/mcp` 401、`resources/list` 含 `recteon://entry/l3-pub-md`、`resources/read` 返回 `text/markdown`、`tools/call get_entry` 返回 200 | PASS |
| 全量回归与一致性 | `pytest backend/tests/`（排除旧版 SQLite 探针）+ `scripts/sync_versions.py --check` | PASS（exit 0） |
| 云端 CI | `dev/auto-dev` 最新 CI run `47370784337` | PASS（4/4 jobs green） |
