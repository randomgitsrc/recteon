# Goal G16: Single-Link Revisions, Anchored Annotations & Review Collaboration (v0.1.20 / MCP v0.1.12)

- **Goal Obligation Digest**: `ac4e15b25133009680413dadbd8bd288e62094dd85bada06d662a4b0a5dab863`

## Authority Refs

- [`docs/specs/g16-revisions-and-collaboration.md`](../../../docs/specs/g16-revisions-and-collaboration.md)
- [`VERSIONS.json`](../../../VERSIONS.json)

## Acceptance Clauses

- **G16-C1**: All entry write paths route through a single atomic revision commit service with entry-scoped immutable blobs, durable pre-commit staging, short BEGIN IMMEDIATE DB transactions, quota enforcement across retained unique blobs, idempotent receipts, re-entrant v1 migration, and zero data loss on fault-injected disk/DB/oversize failures.
- **G16-C2**: Unified version resolver enforces consistent versioned reading across GET entry, /raw, file content/download/render/report, ZIP, version-locked download sessions, pinned vs legacy shares, and /r/{entry_uid}/{n}; POST/GET /api/v1/entries/{slug}/revisions enforce 428/409/412 conflict contracts, metadata-only PATCH separation, audience_generation tracking, and exposure confirmation.
- **G16-C3**: Explicit read+comment capability (without granting write), entry/file/line-range/image-rect anchored threads and events REST API, audience_generation isolation (zero history/threads for public or post-change boundary leaks), cursor-based incremental consumption without dropping resolve/reopen events, and untrusted-data sanitization.
- **G16-C4**: MCP server (both local and remote modes) extends get_entry with pinned links, versioned manifests/history/slices and adds update_entry, list_threads, and post_feedback with structured conflict errors and remote safety boundaries (UTF-8 & authorized refs only).
- **G16-C5**: Web UI delivers version switcher, pinned link copy, historical banner, safe revision publish/replace/rename/restore with conflict draft preservation, collapsible thread sidebar/mobile sheet, text line & image rect annotation with keyboard fallback, and private screenshot paste/external observation UX.
- **G16-C6**: All 10 r2jh3a acceptance matrix scenarios (01-10), re-entrant migration, backup/restore drill, version manifests (0.1.20-rc.1 / mcp 0.1.12-rc.1 or target pre-release), documentation updates, and full cross-layer CI gates pass cleanly.
