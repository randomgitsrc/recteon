# HANDOFF.md

## 1. 当前进度摘要
- **基线状态**：`v0.1.0` 品牌改造完成，`dev/auto-dev` 基于 `main`（`28bcbf8d`）创建，已清理冗余远程分支 `chore/rename-to-recteon`。
- **治理升级（v2）**：确立计划可迭代 + 独立双评审门禁（`IN_REVIEW -> DONE`）、全局 CI 效率红线、每轮文档/文件治理红线；`ci.yml` 已接入 `dev/**` 触发与 `concurrency` 取消。
- **任务进度**：`TASKS.yaml` 共 **19 个微任务**（`T000`–`T018`），当前全部 `TODO`。

## 2. 当前代码库健康度
- **云端 CI（`main`）**：全绿通过，但单轮全量 CI 耗时约 3 分钟（`backend-test` 重复构建前端且 `pytest` 未开并发），待 `T000` 优化。
- **本地环境差异**：沙盒 SQLite < 3.43，`TestFTS5ContentlessProbe` 仅在本地失败（CI Ubuntu Python 3.12 正常通过）。

## 3. 关键架构约定与踩坑
- **虚拟环境隔离**：先 `unset PYTHONPATH`，再 `python3 -m venv .venv && .venv/bin/pip install -e './backend[test]'`（避免容器全局旧版 `typing_extensions` 冲突）。
- **测试前提**：后端 32 个 SPA 测试依赖 `frontend/dist/index.html`，本地跑全量 pytest 前需先 `cd frontend && npm run build`。
- **防弹窗 & 双评审**：所有 `git` 命令必须单条独立调用；任务做完先置 `IN_REVIEW` 并完成关联文档更新/归档，经独立评审通过后再置 `DONE`。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/TASKS.yaml` 与 `.github/workflows/ci.yml`。
2. 抢占 `.agents/lock.json` 后优先认领 **`T000`**（全局 CI 效率优化：复用前端 build artifact、开启 `pytest -n auto` 并发、审视缓存与构建耗时），完成后置 `IN_REVIEW` 等待独立实施评审，或同步推进 `T001`。
