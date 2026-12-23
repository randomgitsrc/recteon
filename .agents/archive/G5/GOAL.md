# Goal G5: v0.1.4 — Multi-Agent Governance Hardening, Audit Privacy & OAuth Re-Auth UX

- **Goal Obligation Digest**: `62cf97cf3553350a036ab13db567690c72d4ab43594ef431e842e98b84c7b676`

## Authority Refs

- [`docs/plans/multi-agent-origin-and-credential-governance.md`](../../../docs/plans/multi-agent-origin-and-credential-governance.md)

## Acceptance Clauses

- **G5-C1**: Harden OAuth consent (/api/v1/oauth/consent-context, /api/v1/oauth/authorize/consent) and high-impact account management endpoints (PATCH/DELETE /api/v1/auth/me, POST /api/v1/auth/change-password) with require_trusted_management_auth so OAuth tokens and user API keys cannot self-elevate or bypass governance, while preserving trusted service-to-service MCP token introspect/exchange.
- **G5-C2**: Eliminate cross-user existence and metadata leaks on permission_denied audit events (entries and non-member teams) in GET /api/v1/entries/audit-events and entry_service while preserving owner-side and self-owned credential audit visibility and all prior ID non-reuse, read-scope, and default-private invariants.
- **G5-C3**: Echo existing grant governance in OAuth consent-context with explicit keep/modify/clear semantics on re-authorization, enforce backend/UI consistency between default_visibility and default_team_id (clearing stale hidden teams and using team dropdowns), clearly distinguish Recommended vs Current default options without altering global defaults, enrich concise connection/effective-policy display in Settings and get_profile, and keep revoked agent_key reusable without identity/snapshot confusion.
- **G5-C4**: Release Recteon v0.1.4 bound to a full green CI candidate on main (incorporating the private-share 404 race fix and G5 fixes), add automated GitHub Release publishing in publish.yml, keep existing v0.1.2/v0.1.3 tags unchanged, publish v0.1.4 to PyPI/GHCR/GitHub Releases, and sync main with dev/auto-dev.

## Anti-Goals

- Do not reopen G4 or expand the OAuth architecture or introduce enterprise IAM.
- Do not break trusted service-to-service MCP token exchange/introspect or existing Gemini/ChatGPT Connector read/write workflows.
- Do not silently change global default visibility or delete_policy values.
- Do not mutate previously published Git tags (v0.1.2, v0.1.3) or bump mcp_server unless MCP code changes.
