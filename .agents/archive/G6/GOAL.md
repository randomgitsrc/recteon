# Goal G6: Recteon v0.1.6 — Security Boundary Final Closure

- **Goal Obligation Digest**: `54158b7919f76d5ab6c334818041bc1a9ec4d97ddc64d57a8539d82eb4d18bfc`

## Acceptance Clauses

- **G6-C1**: User IDs are strictly monotonic and never reused across deletion/re-registration on fresh and legacy upgraded SQLite DBs; account self-deletion and admin deletion immediately invalidate session JWTs, OAuth grants/access/refresh tokens, pending consent requests, and API keys without re-attaching old credentials or historical audit events to new users; pre-upgrade legacy tokens issued before a user's created_at are rejected conservatively without disrupting valid sessions.
- **G6-C2**: Credential default visibility resolution follows a single fail-closed truth table across EntryService, get_profile, OAuth consent-context, OAuth grants, and API keys: dangling team visibility or deleted/inaccessible default_team_id resolves safely to private (never public or another team); Team IDs are strictly monotonic and never reused; deleting a team (directly or via user deletion) or removing membership invalidates stale default_team_id references; unconfigured credentials keep established global defaults and explicit publish parameters keep established precedence.
- **G6-C3**: Entry access/delete decisions evaluate resource access (L4, 404) before credential scope/delete_policy (L2, 403) so unauthorized callers probing another user's private entry with restricted credentials receive 404 identical to nonexistent slugs, while legitimate owners still receive exact 403 scope/delete_policy reasons and audit visibility.
- **G6-C4**: Release Recteon v0.1.6 bound to a full green CI candidate on main (mcp_server unchanged at 0.1.2, preserving historical v0.1.2-v0.1.5 tags), publish to PyPI/GHCR/GitHub Releases, sync main and dev/auto-dev, and archive G6 cleanly.
