# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A`（epoch `1`）已完成 **`T000`**（全局 CI 效率优化），状态置为 **`IN_REVIEW`**。
- **T000 改动要点**：
  1. 移除 `.github/workflows/ci.yml` 中 `backend-test` 重复安装 Node 22 与 `npm ci && npm run build`（省去 ~40s），改为生成最小 SPA `frontend/dist/index.html` 桩文件（完整前端构建仍由并行 `frontend-build` 严格把关）。
  2. `backend-test` 启用 `pytest -n auto` 多核并发（全量 1300+ 用例实测从 ~156s 降至 ~73s，预计整轮 CI 耗时从 217s 压降至 ~95s）。
  3. 在 `backend/pyproject.toml` 注册 `integration` pytest mark，消除未知标记告警；更新 `.agents/PLAYBOOK.md`。

## 2. 当前代码库健康度
- **L1 验证**：`python3 scripts/sync_versions.py --check` 退出码 `0`；后端全量并发 `pytest tests/ -n auto` 全部通过（0 failed）。

## 3. 本轮特别提醒
- 详细命令与环境经验见 `.agents/PLAYBOOK.md`。
- 所有 `git` 命令必须单条独立执行；终推前必须 `git fetch` 校验远端 `fencing_token` 未被新节点接管。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/PLAYBOOK.md`、`.agents/TASKS.yaml` 与 `.agents/PROGRESS.jsonl`（末 5 行）。
2. 原子抢锁（`fencing_token: 2`）后，优先对 **`T000`** 执行全新上下文独立实施评审（核对 `ci.yml` 与 `pyproject.toml` diff、检查云端 CI 实际耗时、实跑 `verify_cmd`），通过后将 `T000` 置为 `DONE`；若余量充裕或下一轮，继续认领 **`T001`**（修复 `DEBT0006`）。
