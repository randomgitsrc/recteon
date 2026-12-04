# HANDOFF.md

## 1. 当前进度摘要
- **最新切片**：`AgentD_dsh`（epoch `46`）认领 **`T017`**（全仓文档与目录治理）并推进至 **`IN_REVIEW`**。
- 新建 `docs/archive/`，`git mv` 归档 4 份过时文档：`multi-device-guide.md`（引用的 `docs/process/workflow.md`、`checkpoints/`、`agate-workspace/*` 均已不存在）、`plantuml-rendering-feasibility.md`（预研已成事实，`usePlantUML.ts`/`PlantUmlRenderer.vue` 早已落地）、`recteon-star-function-20260812.md`、`recteon-web-publish-20261001.md`（已实施完的历史需求稿）。
- 文档纠偏：`INDEX.md` 删掉指向不存在目录的归档说明（原称 `agate-workspace/archived/`+`docs/process/archived/`，实测均无）与已归档条目；`DESIGN.md` 「blue radial glow」→「accent radial glow」（`--c-glow` 实为橙色）；`agent-design-guide.md` 语义令牌名与强调色对齐 `variables.css`（`#FF4F00` 双主题）；`DEPLOYMENT.md` 补 GHCR 预构建镜像与根 `Dockerfile` 唯一入口说明；`doc-sync-pipeline.md` 版本权威源更正为 `VERSIONS.json`。
- `README.zh-CN.md` badge `0.29.0`→`0.1.0`，并登记进 `scripts/sync_versions.py` 的 `DOC_SLOTS`（此前只覆盖英文 README，中文版静默漂移）。
- 验证：`sync_versions.py --check` 退出码 `0`；`check_doc_consistency.sh` 通过；`ruff check scripts/sync_versions.py` 3 项告警经 `git stash` 对拍确认为预存（I001/B023/FURB136），非本轮引入。
- 因触及 `scripts/sync_versions.py`（非纯文档），按白名单规则置 `IN_REVIEW`。
- **任务进度**：17 DONE（`T000`–`T016`），1 IN_REVIEW（`T017`），1 TODO（`T018`）。

## 2. 下轮指令
- **下轮唯一切入**：独立评审 **`T017`**——核查 `sync_versions.py` 新增槽位是否只扩面不弱化（中英 README 槽位互不干扰、`max_replace=0` 语义一致）；确认 4 份归档是 `git mv` 保留历史而非重写；复核新描述与代码一致；重跑 `python3 scripts/sync_versions.py --check` 与 `bash scripts/check_doc_consistency.sh`；核对云端 CI。通过则置 `DONE`，之后 `T018` 是唯一剩余任务（L3 最终总体实际验证）。
