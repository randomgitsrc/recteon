# HANDOFF.md

## 1. 当前进度摘要
- **基线状态**：`v0.1.0` 品牌改造完成，`dev/auto-dev` 基于 `main`（`28bcbf8d`）推进，已升级为 **v3 协作体系**（单调递增 `fencing_token` 租约锁 + 防僵尸校验 + `PROGRESS.jsonl` 追加账本 + 独立双评审）。
- **任务进度**：`TASKS.yaml` 共 **19 个微任务**（`T000`–`T018`），当前全部 `TODO`。

## 2. 当前代码库健康度
- **云端 CI（`main`）**：全绿，但全量 CI 耗时约 3 分钟（`backend-test` 重复构建前端且 `pytest` 未开并发），待 `T000` 提速。`ci.yml` 已配置 `paths-ignore: [".agents/**"]` 与 `concurrency`。
- **本地环境差异**：沙盒 SQLite < 3.43，`TestFTS5ContentlessProbe` 仅在本地失败（CI Ubuntu Python 3.12 正常通过）。

## 3. 关键架构约定与踩坑
- **虚拟环境隔离**：先 `unset PYTHONPATH`，再 `python3 -m venv .venv && .venv/bin/pip install -e './backend[test]'`。
- **SPA 测试前提**：后端 32 个 SPA 测试依赖 `frontend/dist/index.html`，跑全量 pytest 前先 `cd frontend && npm run build`。
- **防弹窗 & 锁红线**：所有 `git` 命令单条独立调用；终推前必须 `git fetch` 校验远端 `fencing_token` 未变化，严禁僵尸覆盖。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/TASKS.yaml`、`.agents/PROGRESS.jsonl`（末 5 行）与 `.github/workflows/ci.yml`。
2. 原子抢锁（`fencing_token: 1`）后认领 **`T000`**（优化全局 CI 效率：前端 build artifact 跨 Job 复用、`pytest -n auto` 并发、缓存收敛），实跑验证通过后置 `IN_REVIEW`、追加 `PROGRESS.jsonl` 并解锁交接。
