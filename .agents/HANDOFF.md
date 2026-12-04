# HANDOFF.md

## 1. 进度
`AgentD_dsh`（epoch `54`）实施 **`T020` → `IN_REVIEW`**。**21/23**，剩 `T022`（`TODO`）与 `T020` 待独立评审。

## 2. 本轮改动
- `ci.yml` 加 `workflow_dispatch`（`main` 只能靠显式派发验证）。
- `auto-pr.yml`：合并前验 run 的 `jobs` 数（0 即「分支已删除、运行被回收」的空信号，拒绝合并）；合并后按 `mergeCommit.oid` 派发 `main` 的 CI 并等结论，非 `success` 即 `exit 1`；新增 `actions: write`。
- 新守卫 `backend/tests/test_t020_main_ci_gate.py`（3 例）。

## 3. 已实测
- Red→Green：3 例先全红后全绿。
- **变异 10 次**：删 `workflow_dispatch`、删派发命令、删 zero-job 守卫、把 `--event workflow_dispatch` 换 `push`、`mergeCommit` 拼错、删「非绿即 exit 1」、把 `--commit "$MERGE_SHA"` 换 `--branch main` —— 均命中至少 1 条红。**初版断言漏掉后 3 个变异（仍全绿），已收紧为位置切片断言**。
- 门禁：全量 pytest 串行与 `-n auto` 均 exit 0；ruff 新文件干净；`make check-version` + `check_doc_consistency.sh` exit 0。

## 4. 下一步
- **`T020` 独立评审**（本轮不自查，CI 配置 + 代码，不在确定性白名单内）。
- **`T022`**：依赖漂移系统性加固。
- **合流门禁未达成**：`T022` 与 `T020` 均 `DONE` 前不得切 `feat/`。
