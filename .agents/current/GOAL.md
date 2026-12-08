# Goal G2: Cloud Production Hardening, Security Tightening & CI/Restore Quality Gates

## Authority Refs

- [`AGENTS.md`](../../AGENTS.md)
- [`docs/roadmap/improvement-backlog.md`](../../docs/roadmap/improvement-backlog.md)
- [`docs/design-notes/260903-DEBT0006-restore-merge-scope-drift.md`](../../docs/design-notes/260903-DEBT0006-restore-merge-scope-drift.md)

## Acceptance Clauses

- **G2-C1**: Unify container and cloud healthcheck endpoints (/health) across Dockerfile, deploy/docker-compose.cloud.yml, and scripts/smoke-cloud.sh, add mcp-server healthcheck and Compose log rotation, backed by automated tests.
- **G2-C2**: Block public unauthenticated access to Prometheus /metrics in Cloud deployment (deploy/Caddyfile denies /metrics and deploy/.env.cloud.example defaults RECTEON_METRICS__ENABLED=false), backed by automated tests.
- **G2-C3**: Harden global master api_key_auth middleware in backend/recteon/main.py with hmac.compare_digest and reject arbitrary 3-segment Bearer token bypasses on anonymous endpoints, backed by BDD security tests.
- **G2-C4**: Wire all frontend Vitest unit tests into .github/workflows/ci.yml (add non-watch test:unit script in frontend/package.json and move @vue/test-utils to devDependencies) with green CI.
- **G2-C5**: Zero out pre-existing backend ruff warnings, enforce ruff in CI, and establish deterministic backend dependency locking/guardrails against upstream minor breakage.
- **G2-C6**: Resolve DEBT0006 by completing admin_service merge-restore coverage for stars, tombstones, teams, team_members, and entries.team_id with end-to-end backup/restore verification tests.

## Anti-Goals

- Do not introduce breaking HTTP API or URL contract changes.
- Do not refactor large monolithic modules (cli.py, entry_service.py) in G2; defer structural splits to a dedicated Goal.
- Do not modify archived history under .agents/archive/G1/.
