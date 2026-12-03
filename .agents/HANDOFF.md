# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A`（epoch `6`）已完成 **`T002`** 独立实施评审并修复 OpenAPI 计数回归，状态置为 **`DONE`**。
- **评审发现与修复**：云端 CI（`47161308283`）检出 `test_tpv0107_oauth_lifecycle.py` 硬编码 OpenAPI operation 数为 `58`（未计入新增 `GET /api/v1/config/mode`）；已兼容修正为 `59`（有 SPA）/ `57`（无 SPA）并加零 OAuth 路径断言，同时沉淀至 `.agents/PLAYBOOK.md`。
- **任务进度**：3/19 完成（`T000`、`T001`、`T002` DONE；`T003`–`T018` TODO）。

## 2. 当前代码库健康度
- **L1 验证**：`pytest tests/test_tpv0107_oauth_lifecycle.py tests/test_config*.py tests/test_auth.py -n auto` 92/92 全部通过（退出码 `0`）。

## 3. 本轮特别提醒
- 详细命令与踩坑见 `.agents/PLAYBOOK.md`；`git` 命令必须单条独立执行，终推前须 `git fetch` 校验 `fencing_token`。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/PLAYBOOK.md`、`.agents/TASKS.yaml` 与 `.agents/PROGRESS.jsonl`（末 5 行）。
2. 原子抢锁（`fencing_token: 7`）后认领 **`T003`**（全站 Cookie 强制 `__Host-` 前缀并补充单测验证），按 BDD/TDD 实施并实跑 `verify_cmd` 后置 `IN_REVIEW` 解锁交接。
