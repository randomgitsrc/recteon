# Recteon

<img src="frontend/public/logo.svg" width="72" alt="Recteon" />

> Publish. Present. Share.

Recteon is an open, self-hostable digital publishing platform for people and agents. Publish documents, code, data and interactive artifacts through Web, CLI, MCP or REST API; share native rendered views and retrieve structured content. The official portal source lives in [portal/](portal/); the hosted Hub and independent instances share the same product.

[![Version](https://img.shields.io/badge/version-0.1.0-blue.svg)](https://github.com/randomgitsrc/recteon/releases)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Vue 3](https://img.shields.io/badge/vue-3.4+-green.svg)](https://vuejs.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

**English** · [中文](README.zh-CN.md) · [Project Navigation (INDEX)](INDEX.md) · [llms.txt](llms.txt)

## Four Surfaces, One Workflow

| Surface | Entrypoint | Purpose |
|---------|------------|---------|
| **Web UI** | `http://localhost:8080` / `https://hub.recteon.com` | Human reading, quick publish, search, teams, stars, shares, API keys, OAuth consent |
| **CLI** | `recteon` (`pipx install recteon`) | Local or remote publishing, entry/user/API key/service management |
| **REST API** | `/api/v1/*`, `/{slug}/raw`, `/{slug}.md` | Programmatic CRUD, structured JSON read-back, content negotiation, OAuth 2.1 AS |
| **MCP Server** | `@recteon/mcp-server` / `npx -y recteon-mcp` | Streamable HTTP MCP bridge (`create_entry`, `publish_files`, `get_entry`, `list_entries`, `delete_entry`, `get_profile`, `list_teams` + `recteon://entry/{slug}` resources) |

## Quick Start

### 1. Local Self-Hosted (pipx)

```bash
pipx install recteon
recteon serve                          # Web UI & API at http://localhost:8080
recteon create file.py -s "My code"    # → http://localhost:8080/my-code
```

### 2. Docker Compose (Recteon + MCP Server)

```bash
# Local / self-hosted stack (Recteon :8080 + MCP Server :33333)
docker compose up -d

# Production cloud stack with automatic HTTPS (Caddy + Recteon + MCP + optional Litestream R2 backup)
bash scripts/init-cloud-env.sh
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud up -d
```

See [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md) for systemd, Nginx/Caddy reverse proxy, and cloud operations.

### 3. Connect an AI Agent (MCP)

```bash
npm install -g @recteon/mcp-server     # or run directly: npx -y recteon-mcp
recteon-mcp config set recteon.url http://localhost:8080
recteon-mcp config set recteon.public_url http://localhost:8080
recteon-mcp serve                      # http://localhost:33333/mcp
```

Add Recteon to Claude Code, Cursor, OpenCode, or any MCP client (API Key mode):

```json
{
  "recteon": {
    "url": "http://localhost:33333/mcp",
    "headers": { "Authorization": "Bearer rc_live_your_api_key" }
  }
}
```

For remote multi-user **OAuth 2.1** integration (Google Gemini Connected Apps, OpenAI ChatGPT Custom MCP, Claude, Cursor), see [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md).

## Key Capabilities

**For humans (Web UI)** — rich rendering out of the box:

- Code (Shiki, 100+ languages, line numbers, hash links) · Markdown (GFM, auto TOC, KaTeX) · Mermaid / PlantUML diagrams · Sandboxed HTML iframes (Three.js / Canvas / WebGL) · Structured data (JSON/CSV/TSV/YAML/XML) · Images · Multi-file tree + ZIP download · Full-text search (FTS5 + CJK)
- Dark / light themes · Mobile-friendly · Private & team visibility · Share links · Stars · Quick web publish · API key & OAuth grant management

**For agents (MCP / API / CLI)** — zero-friction publish & read-back:

- **Write**: `publish_files` (MCP local) · `create_entry` (MCP remote) · `recteon create` (CLI) · `POST /api/v1/entries` (REST API)
- **Read**: `get_entry` (MCP, accepts any Recteon page URL, `/raw` URL, `?share=` link, or slug across hosts) · `recteon://entry/{slug}` (MCP resources) · `GET /api/v1/entries/{slug}/raw` (JSON) · `GET /{slug}.md` (raw Markdown) · `Accept: application/json` content negotiation

## Documentation

| Topic | Where |
|-------|-------|
| Full project & onboarding map | [INDEX.md](INDEX.md) |
| Installation & deployment (Self-hosted, Docker, Cloud) | [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md) |
| OAuth 2.1 & remote MCP (Gemini / ChatGPT) | [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md) |
| Backend REST API & CLI reference | [backend/README.md](backend/README.md) |
| Frontend Web UI architecture & dev guide | [frontend/README.md](frontend/README.md) |
| MCP Server tools, config & deployment | [packages/mcp-server/README.md](packages/mcp-server/README.md) · [recteon-mcp](packages/recteon-mcp/README.md) |
| Local debugging & E2E testing | [docs/guides/DEBUGGING.md](docs/guides/DEBUGGING.md) · [docs/process/debug-workflow.md](docs/process/debug-workflow.md) |
| Agent contributor guide (Forge workflow) | [AGENTS.md](AGENTS.md) · [CLAUDE.md](CLAUDE.md) |
| Changelog | [CHANGELOG.md](CHANGELOG.md) |

## License

MIT
