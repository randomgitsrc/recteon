# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A_15`（epoch `43`）完成 **`T016`**（GHCR 预构建 Docker 镜像工作流 T071、Cloudflare Pages 门户配置与 `robots.txt` / `security.txt`），置为 **`IN_REVIEW`**。
- **核心改动**：
  - **GHCR Docker（T071）**：新增根目录多阶段 `Dockerfile`（Node 22 前端构建 + Python 3.12-slim 非 root 运行时 + `/api/v1/health` HEALTHCHECK）与 `.github/workflows/docker-publish.yml`（`linux/amd64,linux/arm64` 多架构推送 `ghcr.io/randomgitsrc/recteon` 与 `recteon-mcp`）。
  - **Cloudflare Pages 门户**：新增 `deploy/cloudflare-pages/wrangler.toml`、`frontend/public/_headers`、`frontend/public/_redirects`、`frontend/public/robots.txt` 与 `frontend/public/.well-known/security.txt`。
  - **后端安全元数据**：`backend/recteon/main.py` 新增 `GET /robots.txt`（`Disallow: /` 防 UGC 爬取）与 `GET /.well-known/security.txt`（RFC 9116），均设 `include_in_schema=False`；顺手修复 `test_tpv0107_oauth_lifecycle.py` 无 SPA 桩时 `expected_ops`（59->60）。
  - **验证**：`pytest tests/test_t016_release_infra.py tests/test_tpv0107_oauth_lifecycle.py` 8/8 passed，`ruff` 0 告警，`sync_versions.py --check` 退出码 `0`。
- **任务进度**：16 DONE（`T000`–`T015`），1 IN_REVIEW（`T016`），2 TODO（`T017`–`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：下一槽位（`fencing_token: 44`）优先独立评审 **`T016`**（含查云端 CI），通过置 `DONE` 后进入 `T017`。
