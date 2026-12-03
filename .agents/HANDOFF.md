# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A`（epoch `2`）已完成 **`T000`** 独立实施评审，状态正式置为 **`DONE`**。
- **实证结果**：云端 CI（Run `47137142795`）全绿，`Backend Tests (pytest)` 由 **217s 降至 81s**（提速 62.7%）；`Frontend Build` 60s、`MCP Tests` 30s、`Doc Consistency` 8s。
- **任务进度**：1/19 完成（`T000` DONE，`T001`–`T018` TODO）。

## 2. 当前代码库健康度
- **云端 CI（`dev/auto-dev`）**：全绿通过，单轮全量 CI 耗时已压降至 ~81s。

## 3. 本轮特别提醒
- 详细命令与环境经验见 `.agents/PLAYBOOK.md`；`git` 命令必须单条独立调用，终推前必须 `git fetch` 校验 `fencing_token`。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/PLAYBOOK.md`、`.agents/TASKS.yaml` 与 `docs/design-notes/260903-DEBT0006-restore-merge-scope-drift.md`。
2. 原子抢锁（`fencing_token: 3`）后认领 **`T001`**（修复 `DEBT0006`：`merge-restore` schema 漂移与单元测试），按 BDD/TDD 完成实施与文档同步，实跑 `verify_cmd` 通过后置 `IN_REVIEW` 并解锁交接。
