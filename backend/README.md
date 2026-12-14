# Recteon — Backend, CLI & REST API

> Core FastAPI + SQLite (WAL + FTS5) server, OAuth 2.1 Authorization Server, Click CLI, and REST API for Recteon.

## Features

- **Publish & share** — turn files (code, Markdown, diagrams, structured data, HTML) into shareable entries with rendered web pages
- **Rich rendering** — Shiki code highlighting (100+ languages), GitHub-flavored Markdown with TOC & KaTeX, Mermaid / PlantUML diagrams, sandboxed HTML iframes (Three.js / Canvas / WebGL), images, multi-file entries with file tree & ZIP download
- **Full-text search** — SQLite FTS5, including CJK support
- **Agent-friendly read-back** — `GET /api/v1/entries/{slug}/raw` & `/{slug}/raw` (structured JSON), `GET /{slug}.md` (raw Markdown direct link), `Accept: application/json` content negotiation, `?share={token}` one-shot private share read, `?purify=true` base64 stripping
- **Authentication & Authorization** — JWT httpOnly cookies (`__Host-`), user-level `rc_live_` API keys (scoped & expirable), optional global API key, optional **OAuth 2.1 Authorization Server** (PKCE S256, DCR, CIMD, RFC 8707, Token Exchange), plus Teams & Stars
- **Security & Operations** — path traversal protection, storage allowlist, sandboxed HTML CSP, private entries hidden via 404 (no slug enumeration), `RECTEON_MODE=cloud` guard, `/health` 200/503 probe, Prometheus `/metrics`
- **Admin** — user enable/disable, promote/demote, password reset, entry takedown, global stats, backup/restore

## Install & Quick Start

```bash
pipx install recteon                        # recommended for self-hosted
# or: pip install recteon
recteon serve                               # local: http://localhost:8080
recteon serve --host 0.0.0.0 --port 8080    # bind all interfaces
```

Create your first entry:

```bash
recteon create file.txt -s "My document"
recteon create src/*.py -s "Project" -t python -t cli   # multi-file + tags
echo "code" | recteon create -s "From stdin" --from-stdin
recteon create file.py -s "Private" --visibility private
```

## CLI Reference

### Entry management

```bash
recteon create <file...> -s "Summary" [-t tag] [--visibility public|private|team]
recteon get <slug>                     # show details (--json for machine output)
recteon list [-q "search"] [-t tag]    # list / FTS5 search / tag filter
recteon delete <slug>                  # delete (with confirmation, -y to skip)
```

### Auth, config & remote mode

```bash
recteon login [--url https://hub.recteon.com] [--provider github|google]
recteon config list                    # inspect resolved configuration
recteon api <method> <path>            # call Recteon REST API directly
```

### User & admin management

```bash
recteon user create <username>         # create user (prompts for password)
recteon user list
recteon user promote <username>        # promote to admin
recteon user demote <username>
recteon user disable <username> / enable <username>
recteon admin --help                   # backup / restore / cleanup / takedown
```

### API keys

```bash
recteon apikey create "CI Bot"         # → rc_live_xxxxxxxx...
recteon apikey create "Temp" --expires 30d
recteon apikey list
recteon apikey revoke <key_id>
recteon apikey cleanup                 # remove expired keys
```

### Service management

```bash
recteon service install --base-url https://example.com   # systemd / launchd
recteon service install --user
recteon service status / start / stop / uninstall
```

## Configuration

Configure via environment variables (prefix `RECTEON_`, `__` for nesting) or `~/.recteon/config.yaml`.

| Variable | Default | Description |
|----------|---------|-------------|
| `RECTEON_MODE` | `self-hosted` | Deployment mode: `self-hosted` or `cloud` (cloud disables anonymous writes) |
| `RECTEON_SERVER__HOST` | `0.0.0.0` | Bind address (`127.0.0.1` for local-only) |
| `RECTEON_SERVER__PORT` | `8080` | Listen port |
| `RECTEON_SERVER__BASE_URL` | `""` | External public URL (used for links & OAuth `iss`) |
| `RECTEON_SERVER__API_KEY` | `""` | Optional global API key |
| `RECTEON_SERVER__CORS_ORIGINS` | `http://localhost:5173` | Allowed CORS origins |
| `RECTEON_STORAGE__DATA_DIR` | `~/.recteon/data` | File storage directory |
| `RECTEON_STORAGE__DB_PATH` | `~/.recteon/recteon.db` | SQLite database path |
| `RECTEON_STORAGE__ALLOWED_PATHS` | `[]` | Allowlist for local_path reads |
| `RECTEON_AUTH__SECRET_KEY` | `""` | JWT signing key (empty = auto-generate) |
| `RECTEON_AUTH__TOKEN_EXPIRE_DAYS` | `7` | JWT validity in days |
| `RECTEON_AUTH__ALLOW_REGISTRATION` | `true` | Allow user registration |
| `RECTEON_AUTH__ALLOW_ANONYMOUS_CREATE` | `true` | Allow anonymous creation (`false` in `cloud` mode) |
| `RECTEON_OAUTH__ENABLED` | `false` | Enable OAuth 2.1 Authorization Server (see [oauth-deployment.md](../docs/guides/oauth-deployment.md)) |
| `RECTEON_LIMITS__MAX_FILE_SIZE` | `10485760` | Max single file size (10 MB) |
| `RECTEON_LIMITS__MAX_ENTRY_FILES` | `50` | Max files per entry |
| `RECTEON_LIMITS__MAX_PER_PAGE` | `50` | Max items per page |
| `RECTEON_CLEANUP__CHECK_ON_START` | `true` | Check expired entries on startup |
| `RECTEON_CLEANUP__INTERVAL_SECONDS` | `3600` | Cleanup interval (0 = disabled) |
| `RECTEON_LOGGING__LEVEL` | `INFO` | Log level |
| `RECTEON_REMOTE__URL` | `""` | Remote server URL (CLI remote mode) |
| `RECTEON_REMOTE__API_KEY` | `""` | API key for remote server |
| `RECTEON_REMOTE__TOKEN` | `""` | JWT token for remote user |

Config file example (`~/.recteon/config.yaml`):

```yaml
server:
  host: 0.0.0.0
  port: 8080
  base_url: https://hub.recteon.com
storage:
  data_dir: /var/recteon/data
  db_path: /var/recteon/recteon.db
auth:
  secret_key: ""
  token_expire_days: 7
  allow_registration: true
  allow_anonymous_create: true
limits:
  max_file_size: 10485760
  max_entry_files: 50
  max_per_page: 50
remote:
  url: ""
  api_key: ""
  token: ""
```

## REST API Reference

Interactive OpenAPI docs are available at `/docs` (Swagger UI) and `/openapi.json` when the server is running.

### Health & Runtime Config

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Health probe: `{ "status": "ok", "version": "0.1.0" }` (`503` on DB/storage failure) |
| GET | `/metrics` | Prometheus metrics (block at reverse proxy in production) |
| GET | `/api/v1/config/mode` | Current deployment mode (`self-hosted` / `cloud`) |
| GET | `/api/v1/config/limits` | Upload & pagination limits |
| GET | `/api/v1/config/captcha` · `/diagram` | Captcha & diagram rendering config |

### Entries, Files & Agent Read-Back

| Method | Endpoint | Description | Auth |
|--------|----------|-------------|------|
| GET | `/api/v1/entries` | List entries (`page`, `per_page`, `q` FTS5, `tag`, `owner=me`) | Optional |
| POST | `/api/v1/entries` | Create entry | Optional* |
| GET | `/api/v1/entries/{slug}` | Get entry details | Optional* |
| PATCH | `/api/v1/entries/{slug}` | Update entry (including visibility) | Owner/Admin |
| DELETE | `/api/v1/entries/{slug}` | Delete entry | Owner/Admin |
| GET | `/api/v1/entries/{slug}/reads` | Read tracking stats | Owner/Admin |
| POST / DELETE | `/api/v1/entries/{slug}/star` | Star / unstar entry | Authenticated |
| GET | `/api/v1/entries/{slug}/files/{file_id}` | Get file metadata | Optional* |
| GET | `/api/v1/entries/{slug}/files/{file_id}/content` | Get raw file content | Optional* |
| GET | `/api/v1/entries/{slug}/files/{file_id}/render` | Sandboxed HTML preview render | Optional* |
| GET | `/api/v1/entries/{slug}/download` | Download entry as ZIP | Optional* |
| GET | `/api/v1/entries/{slug}/raw` · `/{slug}/raw` | Structured JSON (`?share={token}`, `?purify=true`) | Optional* |
| GET | `/{slug}.md` | Direct Markdown response (`text/markdown`) | Optional* |
| GET | `/{slug}/f` | Fullscreen presentation view | Optional* |

\* Private/team entries require auth or share token; anonymous creation is disabled when `allow_anonymous_create=false` or `RECTEON_MODE=cloud`.

### Shares & Teams

| Method | Endpoint | Description | Auth |
|--------|----------|-------------|------|
| POST | `/api/v1/entries/{slug}/shares` | Create share link (`?share={token}`) | Owner/Admin |
| GET | `/api/v1/entries/{slug}/shares` | List shares | Owner/Admin |
| POST | `/api/v1/entries/{slug}/shares/revoke` | Revoke share | Owner/Admin |
| GET / POST | `/api/v1/teams` | List / create teams | Authenticated |
| GET / PATCH / DELETE | `/api/v1/teams/{slug}` | Team details, update, delete | Member/Owner |
| POST / DELETE | `/api/v1/teams/{slug}/members` · `/members/{user_id}` · `/leave` | Manage team membership | Owner/Member |

### Auth, API Keys & OAuth 2.1

| Method | Endpoint | Description | Auth |
|--------|----------|-------------|------|
| POST | `/api/v1/auth/register` · `/login` · `/logout` | Account registration, login, logout | Public |
| GET / PATCH / DELETE | `/api/v1/auth/me` · `/quota` · `/change-password` | Current user profile, quota, password | Authenticated |
| GET | `/api/v1/auth/oauth/{provider}/login` · `/callback` | Optional GitHub / Google social login | Public |
| POST | `/api/v1/auth/oauth/introspect` · `/exchange` | First-party MCP OAuth introspection & Token Exchange | Service `rc_live_` Key |
| POST / GET / DELETE | `/api/v1/apikeys` · `/{key_id}` · `/expired` | Create, list, revoke, cleanup `rc_live_` API keys (max 10/user) | JWT |

When `RECTEON_OAUTH__ENABLED=true`, standard OAuth 2.1 endpoints (`/.well-known/oauth-authorization-server`, `/oauth/register`, `/oauth/authorize`, `/oauth/token`, `/oauth/revoke`) are also mounted — see [docs/guides/oauth-deployment.md](../docs/guides/oauth-deployment.md).

### Admin

| Method | Endpoint | Description | Auth |
|--------|----------|-------------|------|
| GET | `/api/v1/admin/users` | List all users | Admin |
| POST / DELETE | `/api/v1/admin/users/{user_id}/{disable,enable,promote,demote,reset-password}` | Manage user status & roles | Admin |
| POST | `/api/v1/admin/entries/{slug}/takedown` | Content moderation takedown | Admin |
| GET / POST | `/api/v1/admin/stats` · `/cleanup` | Global stats & expired entry cleanup | Admin |

### Authentication Methods

- **JWT**: `Authorization: Bearer <jwt>` or `__Host-recteon_token` httpOnly cookie
- **User API key**: `X-API-Key: rc_live_...` or `Authorization: Bearer rc_live_...` (bound to user & optional scopes)
- **Global API key**: `X-API-Key: <RECTEON_SERVER__API_KEY>` (service-level)

## Development

```bash
git clone https://github.com/randomgitsrc/recteon.git
cd recteon
make dev                                # create isolated backend/.venv
make test-quick                         # run backend unit tests
make lint                               # ruff check recteon tests
make debug-quick                        # isolated dev server on :8888
```

Multi-instance testing: `make debug-extra PORT=8889` — see [docs/process/debug-workflow.md](../docs/process/debug-workflow.md).

## License

MIT
