@AGENTS.md

## Claude Code 专属
- 大改动前用 plan mode
- mypy strict 配置在 pyproject.toml 但未进 venv，不是门禁。`make lint`（ruff）是唯一本地 lint gate。前端 typecheck（vue-tsc）CI 强制。

<!-- FORGE:BEGIN -->
# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering (unified state under `.agents/coordination.json` and `.agents/goals/<gid>/`; see `.agents/forge-install.json` for installed version).

- **Natural entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json` (or `python3 .agents/scripts/proto.py status --json` and follow `next_action.recommended_command`), or drive externally via `sh .agents/scripts/forge-loop.sh --driver-managed`, and follow `.agents/skills/autodev-protocol/SKILL.md`.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
<!-- FORGE:END -->
