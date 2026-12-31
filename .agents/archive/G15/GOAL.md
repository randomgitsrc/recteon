# Goal G15: Recteon v0.1.19-beta.1: MCP Concurrency Stability, Large-Entry Progressive Consumption, Scoped Download Sessions & Zero-Copy Reuse

- **Goal Obligation Digest**: `9cd6fb4aad7d0b72aa0fb93f776c906d79bba16dddc81c2adc5e647b4e503616`

## Authority Refs

- [`docs/specs/g15-mcp-concurrency-and-large-entry.md`](../../../docs/specs/g15-mcp-concurrency-and-large-entry.md)
- [`VERSIONS.json`](../../../VERSIONS.json)

## Acceptance Clauses

- **G15-C1**: Backend synchronous SQLite/disk/lock routes no longer block the single-worker Uvicorn event loop; GET /api/v1/entries/{slug}/raw supports ?file= and ?metadata_only=true; MCP RecteonClient deduplicates in-flight OAuth token exchange/introspection per token hash and eliminates redundant serial get_entry round-trips; 10-way concurrent mixed get_entry + create_upload_session + cold-cache OAuth tests pass with zero timeouts or database lock errors.
- **G15-C2**: MCP get_entry supports mode (auto | manifest | preview) with top-level file_count, text_file_count, binary_file_count, total_size_bytes (manifest skips disk content reads; auto avoids 2000-char snippet spam across all attachments on large entries) and single-file line slicing (start_line, end_line) returning total_lines, returned_range, truncated, and next_start_line.
- **G15-C3**: Backend provides POST /api/v1/entries/{slug}/download-sessions and GET /api/v1/download-sessions/files/{file_id}/content plus GET /api/v1/download-sessions/archive.zip using dl_ single-entry read-only tokens enforcing source read authorization, TTL, max_requests, revocation, and audit logging; MCP exposes create_download_session in both local and remote modes and updates private binary download_note guidance.
- **G15-C4**: Backend POST /api/v1/entries and POST /api/v1/entries/{slug}/files plus MCP create_entry and append tools support copy_files_from ({ source_slug, files? }) enforcing source read authorization (404 anti-enumeration), quota/size limits, exact raw-byte copy preserving sha256 for both text and binary files, FTS indexing, and audit logging.
- **G15-C5**: MCP remote and local modes support append-only inline UTF-8 text appending to existing active entries without overwriting existing files or changing primary file or visibility; CreateUploadSessionResponse exposes max_file_size_bytes, max_entry_size_bytes, current_entry_size_bytes, and remaining_entry_size_bytes; create_entry and append receipts report authoritative file sha256.
- **G15-C6**: Version manifests and CHANGELOG.md are updated for v0.1.19-beta.1 and mcp-v0.1.11-beta.1; backend pytest + ruff, MCP tsc + vitest, and frontend vue-tsc pass cleanly with full backward compatibility.
