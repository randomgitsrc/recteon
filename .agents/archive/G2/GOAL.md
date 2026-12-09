# Goal G2: Production Readiness & Engineering Reliability

## Authority Refs

- [`AGENTS.md`](../../AGENTS.md)
- [`docs/guides/DEPLOYMENT.md`](../../docs/guides/DEPLOYMENT.md)
- [`docs/roadmap/improvement-backlog.md`](../../docs/roadmap/improvement-backlog.md)
- [`docs/design-notes/260903-DEBT0006-restore-merge-scope-drift.md`](../../docs/design-notes/260903-DEBT0006-restore-merge-scope-drift.md)

## Acceptance Clauses

- **G2-C1**: [Production Operational Reliability] Unify container/compose/smoke healthcheck paths to /health (Dockerfile, docker-compose.yml, deploy/docker-compose.cloud.yml, scripts/smoke-cloud.sh), fix root docker-compose.yml build context, and add mcp-server healthcheck plus Compose log rotation.
- **G2-C2**: [Production Operational Reliability — Deployment Boundary] Publish an executable Cloud deployment plan and external resource checklist in docs/guides/DEPLOYMENT.md that separates isolated/production-equivalent R&D acceptance from real public/third-party go-live prerequisites (VPS, DNS/TLS, OAuth credentials, Cloudflare R2, registry/package auth) without faking public verification.
- **G2-C3**: [Security & Access Boundaries] Block public unauthenticated /metrics exposure in Cloud deployment (deploy/Caddyfile denies /metrics, deploy/.env.cloud.example sets RECTEON_METRICS__ENABLED=false) and harden backend/recteon/main.py global api_key_auth with hmac.compare_digest and strict Bearer validation (rejecting arbitrary 3-segment bypasses).
- **G2-C4**: [Data Reliability] Inherit and verify existing DEBT0006 merge-restore and backup/Litestream drill behavior in isolated environments, add a mechanical schema-table coverage guard preventing future restore-merge table drift across all SQLModel tables, and sync stale DEBT0006 status in docs/roadmap/improvement-backlog.md.
- **G2-C5**: [Continuous Delivery Reliability — Automated Quality Gates] Wire frontend Vitest unit tests (fix @vue/test-utils devDependency placement and non-watch test:unit script) and zero-warning backend ruff linting into .github/workflows/ci.yml.
- **G2-C6**: [Continuous Delivery Reliability — Dependency Governance] Resolve G1 deferred dependency drift risk (backlog #59 / former T022) with deterministic backend dependency locking and guardrail tests so CI and container builds cannot break silently on upstream minor releases.

## Anti-Goals

- Do not expand product scope or add new user-facing features beyond production readiness and reliability.
- Do not re-implement already resolved DEBT0006 merge-restore logic; inherit, verify, and guard against future drift only.
- Do not refactor Forge protocol itself or modify archived history under .agents/archive/G1/.
- Do not fake or claim real public-internet/third-party go-live verification from local or simulated checks, and never touch live production without authorization.
