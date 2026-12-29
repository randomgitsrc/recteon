# Goal G12: Existing-entry file append, MCP auth-before-body 413 fix, honest delivery contract, and CI bundle-budget gate

- **Goal Obligation Digest**: `a853185e2bec4d3251d9f68ee62af1c0b2c6fd42061eedfdad24288e246cbc63`

## Authority Refs

- [`AGENTS.md`](../../../AGENTS.md)
- [`docs/guides/DEPLOYMENT.md`](../../../docs/guides/DEPLOYMENT.md)
- [`packages/mcp-server/README.md`](../../../packages/mcp-server/README.md)

## Delivery & Release Intent

- **Delivery Intent**: `source_delivery`
- **Release Authorization**: `Deliver verified source changes to main without bumping Recteon or MCP package versions or publishing external releases.`

## Acceptance Clauses

- **G12-C1**: Harden backend/recteon/services/entry/lifecycle.py update_entry(add_files) to enforce max_entry_files (50) and max_entry_size (100 MB), roll back newly written disk files with zero residue on batch error, reject appending to ARCHIVED or expired entries, preserve concurrent quota consistency, unique/anti-traversal paths, non-overwrite of is_primary, share safety, and audit logging; expose owner-only POST /api/v1/entries/{slug}/files (multipart/form-data, entries_write rate limit, optional Idempotency-Key) reusing update_entry.
- **G12-C2**: Add owner-only AddFilesDialog (reusing FileDropZone) to EntryDetailView for active non-expired entries supporting multi-image/binary drag-and-drop, optional subdirectory prefix, upload progress & error retry, real-time file tree/preview refresh without page reload, and /{slug}?action=upload deep-link with query cleanup (silently ignored for non-owners).
- **G12-C3**: Remove global unauthenticated app.use(express.json()) in packages/mcp-server/src/server.ts; enforce isValidOrigin and authenticate() on /mcp before parsing JSON with configurable MCP_JSON_BODY_LIMIT, return structured JSON 413 without leaking stack traces, and document full-chain body/timeout limits across client, deploy/Caddyfile, client.ts 30s timeout, and FastAPI backend.
- **G12-C4**: Keep MCP tool surface minimal (no update_entry tool); return fallback upload link <publicUrl>/<slug>?action=upload in create_entry output and codify the UTF-8-only honest-delivery redline in createEntry.ts description forbidding fake/placeholder/low-fidelity HTML or SVG stand-ins for missing binary assets.
- **G12-C5**: Restore frontend check-bundle-budget.mjs gate in .github/workflows/ci.yml (frontend-build and e2e jobs), add Desktop & Mobile Playwright E2E coverage for Add Files / ?action=upload, and verify full pytest, ruff, vitest, frontend build+budget, MCP tests, Playwright E2E, and cloud-stack-verify green.
