# Handoff

- Goal: `G2` — Production Readiness & Engineering Reliability (**REOPENED FOR TARGETED REMEDIATION**)
- Context: Independent post-merge review flagged 4 concrete gaps (merge-restore `ApiKey.scopes` privilege escalation & artifact file integrity, Cloud Compose/Caddy/OAuth/MCP integration & `/health` 503 failure detection, Dockerfile `-c requirements.lock`, and Forge upstream CI/Auto-PR delivery gates + stale `dev/auto-dev` references) plus execution root-cause audit (`T001`/`T998`/`T999`).
- Preserved: All previously merged `T000`–`T007` outcomes and evidence remain intact.
- Added Backfill Queue:
  - `T008`: Refine `ACCEPTANCE.json` (`G2-C1.1`, `G2-C4.1`, `G2-C5.1`, `G2-C6.1`) & record root-cause execution audit in `DECISIONS.md`
  - `T009`: Fix merge-restore `ApiKey.scopes` + verify actual artifact file recovery integrity
  - `T010`: Fix `/health` 503 on DB/storage failure + wire official Cloud Compose/Caddy/OAuth/MCP + isolated `scripts/verify-cloud-stack.sh`
  - `T011`: Lock `Dockerfile` build path with `-c ./backend/requirements.lock`
  - `T012`: Align `ci.yml` & `auto-pr.yml` with Forge upstream delivery gates, wire isolated Cloud stack CI job, and clean stale `dev/auto-dev` references in `AGENTS.md` / `PLAYBOOK.md`
  - `T998` & `T999`: Reset to `TODO` for full convergence & independent L3 candidate verification + re-release to `main`.
- Next Entrypoint: Claim `T008` (`IMPLEMENT`).
