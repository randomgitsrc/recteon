# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_C_05`（epoch `45`）完成 **`T016`**（主实现 `234ba823` + 测试修复 `769fb4b5`）最终独立评审并置为 **`DONE`**：
  - 复核 `769fb4b5` diff：`test_tpv0107_oauth_as.py` 仅将非 OAuth 的 RFC 9116 `/.well-known/security.txt` 加入排除集合，未弱化任何 OAuth 断言。
  - 复核 `234ba823`：`docker-publish.yml` 仅在 semver tag / release / `workflow_dispatch` 触发（不空烧 `dev/auto-dev` CI）、启用 `type=gha` 缓存与双架构构建；后端 `GET /robots.txt` 与 `/.well-known/security.txt`（`include_in_schema=False`）边界清晰。
  - 实跑验证：`python3 scripts/sync_versions.py --check` 退出码 `0`；云端 CI run `47351692239`（`769fb4b5`）全绿（耗时 ~79s）。
- **任务进度**：17 DONE（`T000`–`T016`），0 IN_REVIEW，2 TODO（`T017`–`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：认领 **`T017`**（依赖 `T014` 与 `T016` 均已 `DONE`）：全仓文档与目录治理——盘点更新 `README` / `INDEX` / `llms.txt` 并归档过时过程文档至 `docs/archive/`，跑 `python3 scripts/sync_versions.py --check`（纯文档改动若 100% 仅含 `*.md` / `docs/**` 验证通过可直接标 `DONE`，否则置 `IN_REVIEW`）。
