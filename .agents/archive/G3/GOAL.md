# Goal G3: Product Experience, Zero-Friction Self-Hosting & Full-Stack E2E Quality Baseline (v0.2.0 Ready)

- **Goal Obligation Digest**: `e630515b76b14fb53fa896f32955b17c956600248ffbaa4044c02fd2c2b60a85`

## Authority Refs

- [`docs/strategy/product-positioning.md`](../../docs/strategy/product-positioning.md)
- [`docs/roadmap/improvement-backlog.md`](../../docs/roadmap/improvement-backlog.md)
- [`docs/guides/DEPLOYMENT.md`](../../docs/guides/DEPLOYMENT.md)
- [`docs/guides/oauth-deployment.md`](../../docs/guides/oauth-deployment.md)

## Acceptance Clauses

- **G3-C1**: Self-hosted pure HTTP and LAN IP deployments work out of the box (login, logout, private entries, private share sub-resources) via a unified protocol/mode-aware cookie policy, while strictly preserving __Host- + Secure cookie enforcement on HTTPS and RECTEON_MODE=cloud.
- **G3-C2**: recteon serve --host/--port/--base-url CLI flags propagate reliably into the factory-created app config (no silent fallback to :8080); root docker-compose.yml supports local build fallback and complete MCP CORS origins; frontend/package.json declares engines.node >= 20.19.0.
- **G3-C3**: Keyboard scrolling (PageUp, PageDown, ArrowUp, ArrowDown, Space, Home, End, plus ArrowLeft/ArrowRight for horizontally overflowing code blocks) works reliably across EntryDetailView and main views when not focused in inputs/modals/iframes; EntryListView preserves scroll position on back navigation; MermaidRenderer replaces native alert() with unified toast notifications.
- **G3-C4**: Multi-file entries support persisted primary-file semantics (File.is_primary with idempotent migration and _restore_merge coverage), configurable via API, CLI (recteon create --primary), and MCP (publish_files / create_entry primary_path), while preserving README.md auto-fallback.
- **G3-C5**: Cloud stack OAuth/MCP defaults are aligned (MCP_OAUTH_SCOPES=read,write, MCP_CORS_ORIGINS includes https://gemini.google.com, .env.cloud.example includes RECTEON_OAUTH__REFRESH_TOKEN_ROTATION=persistent, plus dedicated non-admin mcp-service bootstrap script), and scripts/verify-cloud-stack.sh verifies the complete valid OAuth 2.1 (DCR + PKCE S256 + RFC 8707/9207) -> Token Exchange -> MCP tool write/read/scope-denial -> Grant revocation immediate 401 loop.
- **G3-C6**: MCP publish_files emits MCP progress notifications during large directory scans, and dual-side purify behavior stays contract-aligned with backend ?purify= without silent regex drift.
- **G3-C7**: Broken/stale Playwright E2E specs and debug-seed 422 gaps are repaired, critical fixed waits are replaced with deterministic waits, a unified local/GHA E2E entrypoint is established, and Playwright E2E (including real keyboard scrolling and HTTP self-hosted auth) runs in .github/workflows/ci.yml.
- **G3-C8**: Local make publish / make publish-npm are downgraded to pre-publish verification only (actual uploads happen exclusively via Git tag + CI), and .github/dependabot.yml monitors Python, npm, and GitHub Actions dependencies.

## Anti-Goals

- Do not add online collaborative editing, comments, or approval workflows.
- Do not add live streaming / real-time push updates (Recteon is a persistent snapshot surface).
- Do not touch real public production servers or purchase cloud infrastructure during G3.
- Do not weaken HTTPS or RECTEON_MODE=cloud __Host- + Secure cookie invariants.
