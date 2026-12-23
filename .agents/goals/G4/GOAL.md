# Goal G4: v0.1.2 — Multi-Agent Origin Provenance, Credential Governance & MCP Polish

- **Goal Obligation Digest**: `06b72effcc13c11612bedcbaede4c453ef44b111eb8e0ad50ba9df60f33bccb5`

## Authority Refs

- [`docs/plans/multi-agent-origin-and-credential-governance.md`](../../../docs/plans/multi-agent-origin-and-credential-governance.md)
- [`docs/guides/oauth-deployment.md`](../../../docs/guides/oauth-deployment.md)

## Acceptance Clauses

- **G4-C1**: MCP create_entry returns a valid Title/summary (never Title: undefined) with unit test coverage, and docs/guides/oauth-deployment.md records the 0.1.1 public Gemini Connected Apps OAuth read/write/delete live verification.
- **G4-C2**: Idempotent DB migrations extend oauth_grants and api_keys with credential governance metadata (display_label, agent_key, client_type, notes, default_team_id, default_visibility, delete_policy, last_used_at, last_tool_name), extend entries with unforgeable provenance fields (created_by_auth_type, created_by_credential_id, created_by_snapshot, updated_by_auth_type, updated_by_credential_id, updated_by_snapshot, declared_context), and add entry_audit_events with full backward compatibility for legacy entries.
- **G4-C3**: OAuth token exchange (POST /api/v1/auth/oauth/exchange) and API key auth propagate credential identity (cid/ctype); entry create/update/delete enforce unforgeable server-derived origin snapshots, audit events, and credential activity tracking (with trusted X-Recteon-MCP-Tool), preserve first-write origin on idempotency retries, and apply create_entry default policy precedence (explicit param > credential default_team_id/default_visibility > global default).
- **G4-C4**: Credential governance APIs expose OAuth grant and API key listing, metadata/policy updates, and 7d/30d activity stats; access_decision.py enforces delete_policy (any | own_only | disabled) returning HTTP 403 with exact reason 'Credential may only delete entries it created' on own_only mismatch; public is_public=true reads hide credential_id, agent_key, display_label, and audit events by default.
- **G4-C5**: MCP Server enhances get_profile (credential introspection), list_entries (created_by_agent/client_type/auth_type filters and origin summary), get_entry (origin snapshot and optional include_audit), create_entry (optional client_ref and effective Created By/Visibility/Team echo), adds list_audit_events (read scope), and forwards X-Recteon-MCP-Tool.
- **G4-C6**: Frontend adds optional connection naming and default policy configuration in OAuthConsentView.vue, unified Connected Apps & API Keys governance in Settings (inline edit, policy controls, activity stats, filter jump, revoke), and origin badges, multi-dimensional origin filters, and an Origin & Audit timeline in Entries views.

## Anti-Goals

- Do not multiply User accounts to distinguish AI agents; preserve User / Credential / Client separation.
- Never allow client-supplied declared_context or untrusted headers to forge or override server-derived origin snapshots.
- Never expose agent_key, display_label, credential_id, or entry_audit_events to anonymous public visitors by default, and never log or persist raw tokens, client secrets, or API keys.
- Do not break backward compatibility for legacy entries (null origin renders cleanly as Legacy / Unknown) or existing API/MCP callers.
