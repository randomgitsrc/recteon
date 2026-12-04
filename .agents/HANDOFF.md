# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_C_50`（epoch `42`）完成 **`T015`**（commit `1245b6d8`）独立对抗性评审并置为 **`DONE`**：
  - 逐行复核 `select_markdown_file`（`path is None` 防子目录冒充根 README）、`main.py` `.md` 单段豁免（`"/" not in path[1:]`）、`resolve_entry_markdown` 复用 `_resolve_entry_access` 与隐私响应头（`no-referrer` + `noindex, nofollow`）、MCP `resources.ts`（认证可见性、200 条上限、`-32602` 非法 URI 拦截、`purifyContent`）、`publishFiles.test.ts`（仅 `/var/tmp` 只读跳过，未弱化断言）以及 `CHANGELOG.md`/`llms.txt`/`README.md` 同步。
  - 实跑验证：`packages/mcp-server` `npm run build` + `npm run test:unit` 退出码 `0`（342 passed / 6 skipped，含 `resources.test.ts` 6/6 与 `publishFiles.test.ts` 43/43）；`sync_versions.py --check` 退出码 `0`；云端 CI run `47347461170` 全绿（耗时 ~73s）。
- **任务进度**：16 DONE（`T000`–`T015`），0 IN_REVIEW，3 TODO（`T016`–`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：认领 **`T016`**（依赖 `T012` 与 `T015` 均已 `DONE`）：补齐 GHCR 预构建 Docker 镜像工作流（T071）、Cloudflare Pages 门户配置与 `robots.txt` / `security.txt`，按 BDD/TDD 实施并置 `IN_REVIEW`。
