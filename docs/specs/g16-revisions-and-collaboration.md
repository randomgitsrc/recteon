# G16 Specification: Single-Link Revisions, Annotations & Review Collaboration

- **Source Task Spec**: Recteon `r2jh3a` (2027-01-01) & Product/Tech Decision `pikgog`
- **Target Versions**: `recteon` `0.1.20` (`alpha` -> `beta` -> `rc`), `@recteon/mcp-server` / `recteon-mcp` `0.1.12` (`alpha` -> `beta` -> `rc`)
- **Base Main SHA**: `20bc69b2f85f372a0a60c00aef7a435488e1c7fa`

## 1. Objective

Enable a single ordinary Recteon link (`/{slug}`) to carry a multi-file deliverable through its full lifecycle: initial publish, parallel human + multi-Agent review with anchored feedback (entry, file, UTF-8 line range, single-image rectangle), safe atomic revision publishing (replace, rename, remove, inherit, switch primary, restore), and per-thread resolution/reopen verification — plus external-observation screenshot capture using the exact same auth, versioning, and discussion primitives.

## 2. Phase A — Write Safety & Single Revision Commit Core (Alpha)

1. **Failure Regressions First**: Reproducible failure tests on `lifecycle.py`, `append_core.py`, `helpers.py`, and `upload_session_service.py` (remove old + add oversize, fault-injected disk write failure, DB commit failure) verifying zero data loss or partial writes.
2. **Schema & Re-entrant Migration**:
   - `entries`: `entry_uid` (non-reusable public instance ID), `head_version`, `audience_generation`, `team_history_start_version`.
   - `entry_blobs`: entry-scoped immutable byte objects keyed by `(entry_id, sha256)` with server-generated disk storage key (decoupled from user paths). Same bytes reused within an entry; cross-entry copies remain isolated.
   - `entry_revisions`: unique `(entry_id, version)`, `parent_version`, `primary_path`, `manifest_sha256`, `created_at`, `created_by`, `credential_id`, `credential_auth_type`, `change_summary`, `restored_from_version`.
   - `revision_members`: `(revision_id, path, blob_id, file_id, filename, mime_type, size, sha256, line_count, is_binary, is_primary)`.
   - `revision_idempotency_receipts`: scoped to `(actor_key, entry_uid, operation, idempotency_key)` with `request_fingerprint` and cached response receipt.
   - Re-entrant migration maps existing non-empty entries to logical `v1` (backfilling missing `sha256`, isolating missing/corrupt files without fabricating history).
3. **Single Atomic Commit Kernel (`revision_service.py`)**:
   - Stage new bytes, verify integrity, and durably flush to disk outside the SQLite write lock.
   - Short `BEGIN IMMEDIATE` transaction re-verifies auth, idempotency replay/conflict, baseline (`expected_version`, `entry_uid`, `audience_generation`), and quota (sum of unique `entry_blobs` per entry across all retained versions).
   - Atomically commits `entry_revisions`, `revision_members`, compat `files` current-head index, FTS index (current head only), audit event, idempotency receipt, and `head_version`.
   - Never unlinks old files on failure; cleans up staged temp files on abort.
   - Routes all write paths (create, Web, CLI, legacy PATCH, `/files`, upload sessions, `copy_files_from`, REST, MCP) through this kernel.

## 3. Phase B — Safe Revisions & Consistent Reading (Beta Part 1)

1. **Unified Version Resolver (`revision_resolver.py`)**:
   - Resolves `(principal, entry_ref, optional version, share/session context)` once into an authorized manifest snapshot.
   - Used by `GET /api/v1/entries/{slug}`, `/raw`, `/files/{id}/content|download|render|report`, ZIP archive, download sessions (locked to issued version + permission re-check on every use), shares (new shares pinned to version; legacy dynamic shares follow current consistently), MCP resources, and SPA routes (`/{slug}`, `/r/{entry_uid}/{n}`, `?v=n`).
   - File IDs never cross versions; HTML sibling assets bind to the same version; missing files fail explicitly.
2. **Revision REST API (`POST /api/v1/entries/{slug}/revisions`, `GET /api/v1/entries/{slug}/revisions`)**:
   - JSON or single-request multipart (oversize fails cleanly; no multi-batch staged protocol in G16).
   - Fields: `expected_version`, `entry_uid`, `audience_generation`, `idempotency_key`, `upsert_files`, `remove_paths`, `primary_path`, `change_summary`, mutually exclusive `restore_from`.
   - Conflict codes: `428` missing required baseline, `409` stale version / duplicate append / idempotency conflict (distinct error codes), `412` explicit `If-Match` mismatch. Unauthorized callers get uniform `404` without object details. No-op content produces `unchanged` without bumping version.
   - Legacy PATCH: metadata-only does not bump content version; mixed permission+content change rejected with actionable error; visibility/team widening or restore requires exposure confirmation bound to `head_version` + `audience_generation`.
3. **Web UI**: Version switcher (`第 N 版 ▾`), pinned link copy, historical banner (`正在查看第 X 版 · 查看最新版`), "发布新版" dialog (replace/rename/remove/inherit/primary preview + conflict draft preservation), restore as new version.

## 4. Phase C — Minimal Collaboration & External Observation (Beta Part 2)

1. **`comment` Capability**: Explicit `read+comment` scope on API keys and OAuth grants without granting `write`; existing pure `read` credentials unchanged.
2. **Threads & Events (`thread_service.py`, `api/threads.py`)**:
   - `GET/POST /api/v1/entries/{slug}/threads`, `POST /api/v1/entries/{slug}/threads/{id}/events`.
   - Actions: `open`, `reply`, `resolve`, `reopen` with idempotency, state validation, and untrusted-data sanitization/limits.
   - Anchors: entry-level, file-level (`path`, `sha256`), UTF-8 1-indexed inclusive line range (CRLF counts as 1 newline, quote cross-checked), PNG/static JPEG normalized `xywh` rect on EXIF-corrected dimensions (reject out-of-bounds). Original anchors never mutate; unchanged `(path, sha256)` shows unchanged badge; modified/deleted shows "查看原版" without guessing or auto-closing.
   - Audience generation isolation: team-set change bumps `audience_generation` and sets `team_history_start_version = head_version`; public readers see only current content (no history/threads); incremental cursor pagination deduplicates by event ID, never drops close/reopen events, and invalidates on permission change.
3. **MCP Tools (`local` & `remote`)**:
   - Extended `get_entry` (pinned link, `version`, history summary, versioned manifest/slices, returns `entry_uid`/`version`/`audience_generation`).
   - New `update_entry` (content-only revisions; remote UTF-8 & authorized refs only; structured conflict errors).
   - New `list_threads` (default unresolved summary, filters, cursor pagination) and `post_feedback` (`open`/`reply`/`resolve`/`reopen`).
4. **Web UI**: Collapsible sidebar (desktop) / bottom sheet (mobile), text line selection, image rect drag box + keyboard fallback, screenshot paste/drag/upload (default private + non-redaction notice + optional Markdown observation note + link-only "仅引用" badge).

## 5. Phase D — Acceptance Matrix (01–10), Operations & Docs (RC)

All 10 acceptance matrix scenarios from `r2jh3a` verified on an isolated instance with reproducible tests, plus backup/restore drill, re-entrant migration verification, quota enforcement, and updated install/upgrade/legacy-client/tool-inventory/rollback documentation.
