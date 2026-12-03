# HANDOFF.md

## 1. 当前进度摘要
- **基线状态**：`v0.1.0` 品牌改造完成，`dev/auto-dev` 已升级为 **v4 六件套体系**（`GOAL.md` 稳态北极星 + `PLAYBOOK.md` 活体手册 + BDD/TDD + L1/L2/L3 三层验证 + 单调递增 `fencing_token` + `PROGRESS.jsonl`）。
- **任务进度**：`TASKS.yaml` 共 **19 个微任务**（`T000`–`T018`），当前全部 `TODO`。

## 2. 当前代码库健康度
- **云端 CI（`main`）**：全绿，单轮耗时约 3 分钟（`backend-test` 重复构建前端且 `pytest` 未开并发），待 `T000` 优化。

## 3. 本轮特别提醒
- 详细命令与踩坑已移至 **`.agents/PLAYBOOK.md`**（含 `unset PYTHONPATH`、SPA 测试前置、`git` 单条独立调用与防僵尸覆盖校验）；本轮若有新经验或新命令，务必同步更新 `PLAYBOOK.md`。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/PLAYBOOK.md`、`.agents/TASKS.yaml`、`.agents/PROGRESS.jsonl`（末 5 行）与 `.github/workflows/ci.yml`。
2. 原子抢锁（`fencing_token: 1`）后认领 **`T000`**（全局 CI 提速：前端 build artifact 跨 Job 复用、`pytest -n auto` 并发、缓存收敛），先写/明确 BDD 验收预期，验证通过后置 `IN_REVIEW`、追加 `PROGRESS.jsonl` 并解锁交接。
