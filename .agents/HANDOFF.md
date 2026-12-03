# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A`（epoch `5`）已完成 **`T002`**（`RECTEON_MODE` 配置与云端强制登录写入守卫），状态置为 **`IN_REVIEW`**。
- **T002 核心改动**：
  1. `backend/recteon/config.py`：新增 `mode: Literal["self-hosted", "cloud"]`（`RECTEON_MODE`），`cloud` 模式下强制 `auth.allow_anonymous_create = False`。
  2. `backend/recteon/api/config_router.py`：新增公开端点 `GET /api/v1/config/mode` 返回 `{mode, allow_anonymous_create}`。
  3. `backend/recteon/api/entries.py`：`create_entry` 在 `cloud` 模式或禁止匿名写入时对未认证请求抛出 `AuthenticationError`（401）。
  4. `backend/tests/test_config.py`：新增 `TestRecteonModeConfig` 4 条 BDD/TDD 用例；同步更新 `.agents/PLAYBOOK.md`。

## 2. 当前代码库健康度
- **L1 验证**：`pytest tests/test_config*.py tests/test_auth.py -n auto -q` 87/87 全部通过；`bash scripts/check_doc_consistency.sh` 通过。

## 3. 本轮特别提醒
- 详细命令与踩坑见 `.agents/PLAYBOOK.md`；`git` 命令单条独立执行，终推前须 `git fetch` 校验 `fencing_token`。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/PLAYBOOK.md`、`.agents/TASKS.yaml` 与 `.agents/PROGRESS.jsonl`（末 5 行）。
2. 原子抢锁（`fencing_token: 6`）后，优先对 **`T002`** 执行独立实施评审（核对 diff、云端 CI 与 `verify_cmd`），通过后置 `DONE`；下一批可认领 **`T003`**（全站 `__Host-` Cookie 前缀）或 **`T004`**（展示响应头 `Referrer-Policy` / `X-Robots-Tag`）。
