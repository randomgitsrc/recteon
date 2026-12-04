# HANDOFF.md

## 1. 进度摘要
- **最新切片**：`AgentD_dsh`（epoch `52`）评审 **`T021` 并补漏，仍 `IN_REVIEW`**。
- 原 pin 正确且落在对的层：1.46.0 实测每请求 `TypeError`，1.45.3 为 200；`--ignore-installed` 收敛 1.45.3 且 fastapi 仍是最新 0.165.1；wheel `Requires-Dist` 与 Dockerfile 安装路径都带上界。

## 2. 新发现
- **裸 pin 无守卫＝白加**：删/放宽悄无声息。既有 `test_dependency_guard.py` 只查「有无上界」，会放行 `<2.0.0`（仍含 1.46.0）。
- 新增 `test_dependency_guard_opentelemetry.py`（BDD-16，5 条）显式断言**排除** `KNOWN_BAD_VERSIONS`；实测放宽即红（2 条），恢复即全绿。
- 上轮 note「依赖表无任何上界」失实：`sqlmodel` 早有 `<1.0.0`，已更正。

## 3. 下一步
- **`T021` 待独立评审**（触及 code/test/依赖声明，不在白名单）：重点看守卫是否够强、是否值得把模式推广到全部 dependabot 缺口。
- **`T020`（`TODO`）**：合并后 `main` 零 CI。
- **合流门禁未达成**：`T020`/`T021` 未 `DONE` 前不得切 `feat/`。
