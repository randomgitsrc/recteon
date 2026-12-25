# Goal G8: Multi-Team Read-Only Entry Visibility (entry_team_shares)

- **Goal Obligation Digest**: `951858d7ee693a9edb0f7bffc90f2744e92d05bc1cd5da8235a9b385ab221042`

## Authority Refs

- [`AGENTS.md`](../../../AGENTS.md)
- [`.agents/PLAYBOOK.md`](../../../.agents/PLAYBOOK.md)

## Acceptance Clauses

- **G8-C1**: Normalized entry_team_shares join table with automatic backfill from entries.team_id, read-only member access checks, caller-scoped anti-enumeration teams filtering (empty for non-member ?share= links), Team Owner revoke-only endpoint (DELETE /api/v1/entries/{slug}/teams/{team_slug}), fail-closed author leave/remove unbinding, team/user deletion cascades without harming other teams' entries, and backup export/import compatibility.
- **G8-C2**: Cross-channel create/update contracts across REST (JSON & multipart team_ids + team_id alias, mutual exclusion with is_public=true returning 422, atomic all-or-nothing membership validation returning 404 without enumeration), CLI repeatable --team flag, and MCP create_entry/publish_files/update_entry/get_entry/list_entries supporting team_ids while preserving single-team credential default policies.
- **G8-C3**: Web UI multi-team selection on entry creation/editing, caller-scoped team badges on entry cards/detail views, and Team Owner 'Remove from team' action instead of deleting multi-team entries owned by others, verified by Vitest and Vite build.
- **G8-C4**: Full backend pytest + ruff, frontend vue-tsc + vitest + vite build, MCP build + vitest, OpenAPI operation count alignment, and green GitHub Actions CI merged to main.
