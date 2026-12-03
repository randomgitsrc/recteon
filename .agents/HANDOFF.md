# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`Account_A`（epoch `3`）已完成 **`T001`**（修复 `DEBT0006`：`merge-restore` schema 漂移与单元测试），状态置为 **`IN_REVIEW`**。
- **T001 核心改动**：
  1. `backend/recteon/models.py`：`RestorePreview` 与 `RestoreResult` 补齐 `team_count`/`team_member_count`/`star_count`/`tombstone_count` 及对应 `*_imported` 计数字段。
  2. `backend/recteon/services/admin_service.py`：`_restore_merge` 补齐 `teams`、`team_members`、`entries.team_id`（含 `archived_at`/`archive_delete_at`）、`entry_tombstones` 与 `entry_stars` 的完整外键重映射与冲突消解。
  3. `backend/tests/test_admin_backup.py`：新增 `TestDebt0006RestoreMergeSchemaDrift` 端到端合并恢复测试；同步将 `docs/design-notes/260903-DEBT0006-restore-merge-scope-drift.md` 标为 `RESOLVED`。

## 2. 当前代码库健康度
- **L1 验证**：`pytest tests/test_admin*.py tests/test_cli*.py -n auto -q --tb=short` 全部通过（退出码 `0`）。

## 3. 本轮特别提醒
- 详细命令与环境经验见 `.agents/PLAYBOOK.md`；`git` 命令必须单条独立执行，终推前必须 `git fetch` 校验 `fencing_token`。

## 4. 下一轮唯一切入指令
1. 读取 `.agents/GOAL.md`、`.agents/PLAYBOOK.md`、`.agents/TASKS.yaml` 与 `.agents/PROGRESS.jsonl`（末 5 行）。
2. 原子抢锁（`fencing_token: 4`）后，优先对 **`T001`** 执行全新上下文独立实施评审（核对 `models.py` / `admin_service.py` / `test_admin_backup.py` diff 与云端 CI 结果，重跑 `verify_cmd`），通过后置 `DONE`；下一项待认领任务为 **`T002`**（新增 `RECTEON_MODE` 配置与云端强制登录写入守卫）。
