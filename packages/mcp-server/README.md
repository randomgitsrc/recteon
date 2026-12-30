# Recteon MCP Server

> MCP bridge for Recteon — lets agents publish and, crucially, **read back** any Recteon link. Streamable HTTP transport, multi-user auth.

Recteon: Agent writes, humans read, agents read too. This server powers the "agent" side — publish content and read it back as clean structured JSON, even across hosts.

## Core Concept: Dual Mode

The toolset depends on deployment topology:

| Mode | Topology | Tools | Use case |
|------|----------|-------|----------|
| `remote` (default) | Agent → MCP Server → Recteon | `create_entry`, `create_upload_session`, `get_entry`, `list_entries`, `list_audit_events`, `delete_entry`, `get_profile`, `list_teams` | Cloud/remote agents; publish text directly or mint short-lived upload sessions for sandbox binaries |
| `local` | Agent + MCP Server → Recteon | `publish_files`, `append_files`, `create_entry`, `create_upload_session`, `get_entry`, `list_entries`, `list_audit_events`, `delete_entry`, `get_profile`, `list_teams` | Local workstation/CI agents sharing the filesystem; read/append local files directly plus full remote tool parity |

`get_entry` works in both modes and accepts **any Recteon link** (see below).

**local-mode path rules:**

- `cwd` and the system temp dir (e.g. Linux `/tmp`) are allowed by default
- `$HOME` is not allowed by default; configure `server.allowed_paths` to publish from there
- `server.trust_all_paths=true` skips directory boundaries entirely (dangerous; denylist is best-effort only)

## Tools

### `get_entry` — read any Recteon link

The star of the show. Pass any Recteon link and get clean structured JSON back — no more "I can't read this link" friction:

- **Link forms**: page link `https://host/{slug}` · raw long link `.../api/v1/entries/{slug}/raw` · raw short link `https://host/{slug}/raw` · share link `...?share={token}` · bare slug (config instance)
- **Cross-host**: not limited to the configured instance — read any reachable Recteon host. Public entries are read anonymously; private entries require a share link (no token → clear error)
- **SSRF protection**: protocol allowlist (`https` any host, `http` only localhost) + response structure validation (non-Recteon responses rejected without leaking the body) + 30s timeout + 20 MB response body cap; **cross-host requests never carry the configured instance's credentials**
- **Purification**: base64 images inside text become `[image: name (N KB, base64)]` placeholders (alt text preserved); binary files stay `content=null`
- **Return policy**: single file full content (>200 KB gets a soft warning); multi-file entries return all files when total ≤32 KB, otherwise a manifest + snippets with a `file=` hint; optional `file` param fetches one file in full
- `publish_files` also returns a `Raw URL: {public_url}/api/v1/entries/{slug}/raw` you can hand straight back to `get_entry`

### Resources — `recteon://entry/{slug}`

Besides tools, the server exposes every visible entry as an MCP **resource**, which is the right primitive for "read this document" rather than "call this action":

- `resources/list` → one `recteon://entry/{slug}` per visible entry (URI, name, summary, `text/markdown`), paginated 100 per page up to 200 entries; no file contents are inlined
- `resources/read` on a markdown entry → a single `text/markdown` content block (root `README.md`, else root `index.md`, else the first markdown file)
- `resources/read` on an entry without markdown → one `application/json` content block with every file (`content` purified, binaries as `file_url`)
- Unknown/private slug → JSON-RPC error (never an empty success); malformed URI → `-32602 InvalidParams`

### Other tools

| Tool | Description |
|------|-------------|
| `create_entry` (local & remote) | Create an entry from UTF-8 text in LLM context (or empty binary-only shell with `request_upload_session: true`) |
| `create_upload_session` (local & remote) | Issue a short-lived, single-entry, append-only upload token for uploading binary/large files from a networked sandbox |
| `publish_files` (local only) | Publish local files/directories (respects `allowed_paths`, `preserve_paths`/`base_dir`, `idempotency_key`, honest failure) |
| `append_files` (local only) | Append local files/directories to an existing entry via authenticated multipart upload (append-only; never overwrites or changes primary/visibility) |
| `list_entries` | List/search entries (optional project/team/origin filter) |
| `list_audit_events` | Inspect entry provenance and audit history |
| `list_teams` | List teams accessible to the authenticated user |
| `get_profile` | Return stable authenticated user profile (supports ChatGPT multi-account identification) |
| `delete_entry` | Delete an entry (requires `delete` scope under OAuth) |

## First Delivery Playbook (Choose the Right Entrypoint)

| Scenario | Recommended Tool | Binary / Nested Paths |
|---|---|---|
| **Local workstation / CI agent** with files on disk (HTML + CSS/JS/SVG + binaries) | Local MCP `publish_files` / `append_files` (`MCP_MODE=local`) or CLI `recteon create <dir> --primary index.html` | Native raw bytes & directory structure preserved (pass a directory, or set `preserve_paths: true` / `base_dir` for explicit multi-dir file lists) |
| **Remote cloud agent with networked sandbox** (text + binaries on sandbox disk) | `create_entry(..., request_upload_session: true)` (allows `files: []` for binary-only entries) or `create_upload_session(slug)`, then `curl` multipart upload | Raw binary bytes uploaded directly to `api_upload_url` with short-lived `ru_` token; call `complete_url` or `-F "finalize=true"` |
| **Remote cloud agent without egress** | `create_entry` for text files + hand user `<public_url>/<slug>?action=upload` for binaries | Honest delivery: never fabricate placeholder images; report undelivered binaries explicitly |
| **REST API metadata-only entry** | `POST /api/v1/entries` with `files: []` (REST supports 0-file entries; MCP `create_entry` requires `>=1` file unless `request_upload_session: true`) | Append files later via `POST /api/v1/entries/{slug}/files` or an upload session |

### Copy-Pasteable Local MCP (`publish_files` / `append_files`) Startup

```bash
# 1. Start local MCP server scoped to your workspace
#    (For remote/public deployments, set RECTEON_PUBLIC_URL to your public domain, e.g. https://hub.recteon.com)
RECTEON_URL=http://127.0.0.1:8080 \
RECTEON_PUBLIC_URL=http://127.0.0.1:8080 \
MCP_MODE=local \
MCP_ALLOWED_PATHS="$PWD" \
npx -y recteon-mcp serve

# 2. Point your MCP HTTP client at http://127.0.0.1:33333/mcp
#    and authenticate with a Recteon API Key (Authorization: Bearer rc_live_...)
# 3. Call publish_files with ABSOLUTE paths (directories preserve nested assets; for explicit files across dirs, set preserve_paths: true):
#    publish_files({ summary: "Demo bundle", paths: ["/abs/path/to/workspace/sample"], primary_path: "index.html" })
# 4. Append additional local files later without overwriting existing files or changing primary/visibility:
#    append_files({ slug: "<slug>", paths: ["/abs/path/to/workspace/assets/chart.png"], path_prefix: "assets" })
```

### Reading Back, `sha256` Verification & Failure Recovery

- `get_entry` returns structured JSON with `view_url`, `raw_url`, `zip_url`, `primary_file`, `visibility`, `auth_required`, and per-file `sha256` (raw original-byte SHA-256; `null` only for legacy pre-hash rows).
- `create_entry`, `publish_files`, and `append_files` receipts all return per-file size + `sha256` alongside `Add Files URL` (`<public_url>/<slug>?action=upload`).
- Binary files stay `content: null` in text context and include `download_url` (authenticated `/api/v1/entries/{slug}/files/{id}/content` or `/download` ZIP) plus `download_note`. Private/team entries never expose unauthenticated download links.
- **Failure & retry recovery**: pass `idempotency_key` on `create_entry`, `publish_files`, or `append_files` for safe retries (reusing the same key with a different payload returns `409 Conflict`). In `publish_files` / `append_files`, any missing, relative, blocked, or oversized explicit path aborts the entire call (`isError: true`) rather than silently dropping files. If a remote upload session expires or is revoked, call `create_upload_session(slug)` to mint a fresh token.

### Full-Chain Body & Timeout Limits

| Layer | File / Config | Default Limit / Behavior |
|---|---|---|
| **Reverse proxy** | `deploy/Caddyfile` | No explicit `request_body` cap by default (streams directly to upstream) |
| **MCP HTTP Server** | `packages/mcp-server/src/server.ts` (`MCP_JSON_BODY_LIMIT`) | `10mb` JSON body limit on `POST /mcp`, parsed **after** Origin (403) and auth (401); oversize returns structured JSON `413` (`PAYLOAD_TOO_LARGE`) with no stack trace |
| **MCP → Backend client** | `packages/mcp-server/src/client.ts` | `AbortController` fetch timeout (`30s` / `30000ms` on backend HTTP requests at `src/client.ts:629`; `3000ms` on OAuth metadata discovery) |
| **FastAPI Backend** | `POST /api/v1/entries` & `POST /api/v1/entries/{slug}/files` | Per-entry `max_entry_files` (default `50`), `max_entry_size` (default `100 MB`), `max_file_size` enforced before disk/DB mutation; binary/nested files supported via multipart upload or `<publicUrl>/<slug>?action=upload` |

## Quick Start

> **Install choice**: Use **npm** (`@recteon/mcp-server` / `npx -y recteon-mcp`) on your workstation when running `local` mode (`publish_files` reads host files directly). Use **Docker Compose** (`docker-compose.yml` or `deploy/docker-compose.cloud.yml`) on servers running `remote` mode / OAuth 2.1.

### 1. Configure

```bash
# Internal Recteon API address (used by MCP Server)
recteon-mcp config set recteon.url http://localhost:8080

# Public address (used to build links for humans)
recteon-mcp config set recteon.public_url https://hub.recteon.com

# Optional
recteon-mcp config set server.port 33334
recteon-mcp config set server.mode local
recteon-mcp config list
```

### 2. Install & serve

```bash
npm install -g @recteon/mcp-server
recteon-mcp service install --user
recteon-mcp service start
```

### 3. Connect a client (Claude Code example)

```bash
recteon apikey create "Claude Code"    # on the Recteon server

claude mcp add recteon \
  --transport http http://localhost:33333/mcp \
  --header "Authorization: Bearer rc_live_xxxxxxxx..."
```

Docker container agents declare a namespace:

```bash
claude mcp add recteon \
  --transport http http://host.docker.internal:33333/mcp \
  --header "Authorization: Bearer rc_live_xxxxxxxx..." \
  --header "X-Recteon-Namespace: docker-a"
```

## Configuration

| Key | Env var | Default | Description |
|-----|---------|---------|-------------|
| `recteon.url` | `RECTEON_URL` | — | **Required.** Recteon API address (internal/private network OK) |
| `recteon.public_url` | `RECTEON_PUBLIC_URL` | — | **Required.** Public address for generated links (must be reachable by the user's browser) |
| `server.port` | `MCP_PORT` | `33333` | MCP Server listen port |
| `server.host` | `MCP_HOST` | `0.0.0.0` | Bind address (`127.0.0.1` for local-only) |
| `server.cors_origins` | `MCP_CORS_ORIGINS` | `*` | CORS origins, comma-separated |
| `server.mode` | `MCP_MODE` | `remote` | `remote` (default) or `local` |
| `server.allowed_paths` | `MCP_ALLOWED_PATHS` | — | local-mode allowlist (colon-separated in env, YAML array in file; supports `~` expansion) |
| `server.path_namespaces` | — | — | Docker container path aliases (config file only) |
| `server.trust_all_paths` | `MCP_TRUST_ALL_PATHS` | `false` | Dangerous: skip path allowlist |
| `logging.level` | `MCP_LOG_LEVEL` | `info` | `debug`, `info`, `warn`, `error` |
| `server.public_url` | `MCP_PUBLIC_URL` | `RECTEON_PUBLIC_URL` | Public base URL of MCP Server (used for RFC 9728 PRM `resource` & OAuth audience in dual-origin setups) |
| `oauth.enabled` | `MCP_OAUTH_ENABLED` | `false` | Enable OAuth 2.1 remote multi-user authentication (default `false`: `rc_live_` API key mode) |
| `oauth.issuer_url` | `MCP_OAUTH_ISSUER_URL` | `RECTEON_URL` | Recteon OAuth Authorization Server issuer URL |
| — | `MCP_OAUTH_SCOPES` | `read,write,delete` | PRM `scopes_supported` list (align with backend `RECTEON_OAUTH__ALLOWED_SCOPES`) |
| `recteon.api_key` | `RECTEON_API_KEY` | — | Required when `MCP_OAUTH_ENABLED=true`: first-party service `rc_live_` key for `/oauth/introspect` & `/exchange` |

Precedence: **CLI options > env vars > config file** (`~/.recteon/mcp-config.yaml`).

### `recteon.url` vs `recteon.public_url`

```
┌───────────────────────────────────────────────────────────────┐
│                       Network layout                          │
│                                                               │
│  Agent (Claude Code)                                          │
│     │                                                         │
│     │ HTTP                                                     │
│     ▼                                                         │
│  ┌─────────────┐   recteon.url   ┌─────────────┐            │
│  │ MCP Server  │ ───────────────► │  Recteon   │            │
│  │   :33333    │    (internal)    │   :8080     │            │
│  └──────┬──────┘                  └──────┬──────┘            │
│         │                               │ recteon.public_url │
│         │                               ▼                    │
│         │                         Human browser              │
│         └────────── view_url ──────────►  (rendered page)    │
└───────────────────────────────────────────────────────────────┘
```

| Key | Used by | Who needs access | Typical value |
|-----|---------|------------------|---------------|
| `recteon.url` | MCP Server → Recteon API | MCP Server only | `http://localhost:8080` / `http://10.0.0.5:8080` |
| `recteon.public_url` | link generation for humans | user's browser | `https://hub.recteon.com` |

## Deployment Scenarios

### Scenario 1: Single server (simplest)

MCP Server and Recteon on the same machine — local dev / single-host testing.

```bash
recteon-mcp config set recteon.url http://localhost:8080
recteon-mcp config set recteon.public_url http://localhost:8080
```

### Scenario 2: Multi-server + private network (recommended for production)

MCP Server and Recteon on different servers with internal connectivity; Recteon not exposed publicly.

```bash
recteon-mcp config set recteon.url http://10.0.0.5:8080
recteon-mcp config set recteon.public_url https://hub.recteon.com
```

### Scenario 3: Multi-server + public network only

No internal connectivity — both reachable over the internet.

```bash
recteon-mcp config set recteon.url https://hub.recteon.com
recteon-mcp config set recteon.public_url https://hub.recteon.com
```

### Docker

Container agents run with `cwd=/` by default. Configure `allowed_paths` or set `working_dir` (see the Docker deployment options below):

```bash
# Environment variable
MCP_ALLOWED_PATHS=/data:/app
# or config file
recteon-mcp config set server.allowed_paths /data:/app
```

Volume mounts must use the same path inside and outside the container (`namespace` only rewrites agent-passed prefixes, not real paths):

```yaml
volumes:
  - /data/project:/data/project   # ✅ same path
  - /host/path:/container/path     # ❌ different paths break publish_files
```

## Authentication

Two authentication modes are supported:

1. **API Key mode (default, `MCP_OAUTH_ENABLED=false`)** — each user passes their own `rc_live_` API key:

```
Agent (Alice) → Bearer rc_live_alice → MCP Server → validate via /auth/me → Recteon (Alice's entries)
Agent (Bob)   → Bearer rc_live_bob   → MCP Server → validate via /auth/me → Recteon (Bob's entries)
```

2. **OAuth 2.1 multi-user mode (`MCP_OAUTH_ENABLED=true`)** — for remote MCP clients such as Google Gemini and OpenAI ChatGPT. Inbound client `at_` tokens are **never** passed through to business APIs; the MCP Server verifies and exchanges them via `/api/v1/auth/oauth/exchange` for short-lived per-user downstream tokens (`aud=recteon-api`) preserving the exact user identity and granted scope subset. See [OAuth Deployment Guide](../../docs/guides/oauth-deployment.md) for full backend + MCP setup.

## Troubleshooting

```bash
recteon-mcp config list               # inspect config
MCP_LOG_LEVEL=debug recteon-mcp serve  # foreground + debug logs
journalctl --user -u recteon-mcp -f    # service logs
curl http://localhost:33333/health
```

## Upgrade

```bash
npm install -g @recteon/mcp-server@latest
recteon-mcp service restart
recteon-mcp --version
```

## Uninstall

```bash
recteon-mcp service stop
recteon-mcp service uninstall --user
npm uninstall -g @recteon/mcp-server
rm ~/.recteon/mcp-config.yaml         # optional
```

## Development

```bash
cd packages/mcp-server
npm install
npm run build
npm test                 # unit tests (isolated temp HOME)
npm run test:integration # requires debug backend + API key
npm start
```

## License

MIT
