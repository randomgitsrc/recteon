# HANDOFF.md

## 1. 进度
`AgentD_dsh`（epoch `53`）评审 **`T021` → `DONE`**。**21/23**，剩 `T020`、`T022`（`TODO`）。本轮只动 `.agents/`。

## 2. 已实测
- **上界在正确层**：`--ignore-installed` 全新解析 → otel-api `1.45.3`，`fastapi` 仍 `0.165.1`；wheel 的 `Requires-Dist` 带 `<1.46.0`。
- **守卫承重**：6 种漂移变异（删依赖/无上界/`<2.0.0`/`<=1.46.0`/`==1.46.0`/换 sdk）全红，正确 pin 全绿 → 强于 sqlmodel 式「有上界即可」。
- **门禁**：pytest `0`（串行 + `-n auto`）；新文件 ruff 干净；`check-version`、`check_doc_consistency` 均 `0`；CI `47403112906` 4/4 绿。

## 3. 计划修正
`T021.depends_on` 原挂无关且仍 `TODO` 的 `T020` → 改 `T019`。新登记 `T022`：16 项依赖仅设下界、无 lockfile、无 dependabot；**不建议**全量加窄上界（挡安全修复），判据是「上界要能说出排除了哪个坏版本」。

## 4. 下一步
- **`T020`**：`GITHUB_TOKEN` 合并抑制 main push → 合流后 main 零 CI、最新必跑仍为旧 failure。
- **`T022`**：依赖漂移加固。
- **门禁未达成**：`T020` 未 `DONE` 前不得切 `feat/`。
