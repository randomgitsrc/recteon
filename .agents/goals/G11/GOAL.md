# Goal G11: Code & Engineering Health Audit Remediation (ISS-01~ISS-06)

- **Goal Obligation Digest**: `b43a54a54d3c71a75bf3f51cbed662a3d725cebbc1b80f50c00b48baa89ec34c`

## Authority Refs

- [`README.md`](../../../README.md)
- [`VERSIONS.json`](../../../VERSIONS.json)
- [`docs/roadmap/improvement-backlog.md`](../../../docs/roadmap/improvement-backlog.md)

## Acceptance Clauses

- **G11-C1**: ISS-01 (P0): backend/recteon/main.py FRONTEND_ROUTES matches all top-level static routes in frontend/src/router.ts (adds publish, stars, teams, admin; removes obsolete login), reserved slug creation rejects them with InvalidSlugError, SPA catchall avoids DB lookup and Private Artifact OG injection for them, and an automated contract test parses frontend/src/router.ts to prevent future drift.
- **G11-C2**: ISS-02 (P1): Landing route '/' is removed from AUTH_GUARDED_PATHS in frontend/src/router.ts so anonymous visitors render immediately without waiting on waitForAuthInit while LandingView.vue redirects authenticated users to /explore, verified by router unit tests.
- **G11-C3**: ISS-03 (P1): scripts/run-e2e-tests.sh replaces hardcoded domain blacklists with a strict local loopback whitelist (^http://(127\.0\.0\.1|localhost):[0-9]+$ excluding port 8080), redundant/debug specs in frontend/e2e/ are cleaned up, and .github/workflows/ci.yml expands Playwright E2E coverage to detail cold-start, publish, multi-team visibility, OAuth, and Mobile Chrome.
- **G11-C4**: ISS-04 (P1): deploy/docker-compose.cloud.yml replaces :-0.1.1 image tag fallback with fail-fast ${RECTEON_IMAGE_TAG:?RECTEON_IMAGE_TAG must be set}, and scripts/verify-cloud-stack.sh and scripts/init-cloud-env.sh explicitly provide RECTEON_IMAGE_TAG.
- **G11-C5**: ISS-05 (P2): Decompose backend/recteon/cli.py into backend/recteon/cli/, backend/recteon/services/entry_service.py into backend/recteon/services/entry/, and frontend/src/views/EntryListView.vue into focused composables/subcomponents while maintaining 100% backward-compatible imports, CLI/API/UI behavior, and passing tests.
- **G11-C6**: ISS-06 (P2): Clean up legacy version drift in docs/roadmap/improvement-backlog.md pointing to VERSIONS.json, downgrade local Makefile publish target (#6) to local validation/dry-run without direct PyPI push, and remove duplicate MCP purify.ts fallback (#53) relying on backend ?purify=.
