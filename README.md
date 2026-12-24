# Recteon

<img src="frontend/public/logo.svg" width="72" alt="Recteon" />

> Publish. Present. Share.

Recteon is an open, self-hostable digital publishing platform for people and agents. Publish documents, code, data, and interactive artifacts through Web, CLI, MCP, or REST API; share native rendered views and retrieve structured content. The official portal source lives in [portal/](portal/); the hosted Hub (`https://hub.recteon.com`) and independent instances share the same product.

[![Releases](https://img.shields.io/github/v/release/randomgitsrc/recteon?include_prereleases&label=release)](https://github.com/randomgitsrc/recteon/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**English** · [中文](README.zh-CN.md) · [Project Navigation (INDEX)](INDEX.md) · [Versions](VERSIONS.json) · [llms.txt](llms.txt)

## Four Surfaces, One Workflow

| Surface | Entrypoint | Purpose |
|---------|------------|---------|
| **Web UI** | `https://hub.recteon.com` / `http://localhost:8080` | Human reading, quick publish, full-text search, teams, stars, share links, API keys, OAuth consent |
| **CLI** | `recteon` (`pipx install recteon`) | Local or remote publishing, entry/user/API key/service management |
| **REST API** | `/api/v1/*`, `/{slug}/raw`, `/{slug}.md` | Programmatic CRUD, structured JSON read-back, content negotiation, OAuth 2.1 AS |
| **MCP Server** | `@recteon/mcp-server` / `npx -y recteon-mcp` | Streamable HTTP MCP bridge (`local` / `remote` modes, tools, `recteon://entry/{slug}` resources, OAuth 2.1) |

## Which Setup Should I Choose?

Recteon ships two independently versioned components (authoritative versions in [VERSIONS.json](VERSIONS.json); runtime requirements in [backend/pyproject.toml](backend/pyproject.toml) and [packages/mcp-server/package.json](packages/mcp-server/package.json)): the **Recteon core server/CLI** and the **MCP Server**. Choose the installation method that matches your topology:

| Scenario | Recteon Core | MCP Server | Why |
|----------|--------------|------------|-----|
| **Use the official hosted Hub** (`hub.recteon.com`) | Not needed (optional `pipx install recteon` for CLI) | Not needed for remote OAuth MCP; install via **npm** only if you want `local` mode to publish local files directly | Zero server ops; remote OAuth 2.1 MCP is built into the Hub |
| **Personal self-hosted + local AI agents** (Claude Code, Cursor, OpenCode) | **PyPI** (`pipx install recteon`) | **npm** (`npm install -g @recteon/mcp-server` or `npx -y recteon-mcp`) | The wheel bundles the built Web UI + CLI; running MCP natively via npm lets `publish_files` read local host files without container mount mapping |
| **Server / team / cloud production** (like `hub.recteon.com`) | **Docker Compose** (GHCR image) | **Docker Compose** (GHCR image, co-deployed) | Multi-service orchestration, automatic HTTPS via Caddy, health checks, log rotation, and optional Litestream R2 backups |

## Quick Start

### Option A: Personal Local Self-Hosted (PyPI + npm)

1. Install and start the Recteon server (includes Web UI, REST API, and CLI):

```bash
pipx install recteon
recteon serve                          # Web UI & API at http://localhost:8080
recteon create file.py -s "My code"    # -> http://localhost:8080/my-code
```

2. Create an API key for your AI agent (either in the Web UI under **Settings → API Keys**, or via CLI):

```bash
recteon apikey create "My Agent"       # outputs an rc_live_... key
```

3. Start the MCP Server and connect your agent:

```bash
npm install -g @recteon/mcp-server     # or run directly: npx -y recteon-mcp
recteon-mcp config set recteon.url http://localhost:8080
recteon-mcp config set recteon.public_url http://localhost:8080
recteon-mcp config set server.mode local
recteon-mcp serve                      # http://localhost:33333/mcp
```

Add Recteon to Claude Code, Cursor, OpenCode, or any MCP client:

```json
{
  "recteon": {
    "url": "http://localhost:33333/mcp",
    "headers": { "Authorization": "Bearer rc_live_your_api_key" }
  }
}
```

### Option B: Server / Cloud Deployment (Docker Compose)

Clone the repository first so you have the Compose manifests and scripts:

```bash
git clone https://github.com/randomgitsrc/recteon.git
cd recteon

# Local / LAN self-hosted stack (Recteon :8080 + MCP Server :33333)
docker compose up -d

# Production cloud stack (Caddy automatic HTTPS + Recteon + MCP + optional Litestream R2 backup)
bash scripts/init-cloud-env.sh
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud up -d
```

See [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md) for source builds, systemd/launchd, Nginx/Caddy reverse proxy, and cloud operations. For remote multi-user **OAuth 2.1** integration (Google Gemini Connected Apps, OpenAI ChatGPT Custom MCP, Claude, Cursor), see [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md).

## Key Capabilities

**For humans (Web UI)** — rich rendering out of the box:

- Code (Shiki syntax highlighting, line numbers, hash links) · Markdown (GFM, auto TOC, KaTeX) · Mermaid / PlantUML diagrams · Sandboxed HTML iframes (Three.js / Canvas / WebGL) · Structured data (JSON/CSV/TSV/YAML/XML) · Images · Multi-file tree + ZIP download · Full-text search (FTS5 + CJK)
- Dark / light themes · Mobile-friendly · Private & team visibility · Share links · Stars · Quick web publish · API key & OAuth grant management

**For agents (MCP / API / CLI)** — zero-friction publish & read-back:

- **Write**: `publish_files` (MCP local) · `create_entry` (MCP remote) · `recteon create` (CLI) · `POST /api/v1/entries` (REST API)
- **Read**: `get_entry` (MCP, accepts any Recteon page URL, `/raw` URL, `?share=` link, or slug across hosts) · `recteon://entry/{slug}` (MCP resources) · `GET /api/v1/entries/{slug}/raw` (JSON) · `GET /{slug}.md` (raw Markdown) · `Accept: application/json` content negotiation

## Documentation

| Topic | Where |
|-------|-------|
| Full project & onboarding map | [INDEX.md](INDEX.md) |
| Artifact delivery, HTML sandbox & cloud-agent architecture | [docs/architecture/artifact-delivery-and-presentation.md](docs/architecture/artifact-delivery-and-presentation.md) |
| Installation & deployment (PyPI, npm, Docker, Cloud, source) | [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md) |
| OAuth 2.1 & remote MCP (Gemini / ChatGPT) | [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md) |
| Backend REST API & CLI reference | [backend/README.md](backend/README.md) |
| Frontend Web UI architecture & dev guide | [frontend/README.md](frontend/README.md) |
| MCP Server tools, config & deployment | [packages/mcp-server/README.md](packages/mcp-server/README.md) · [recteon-mcp](packages/recteon-mcp/README.md) |
| Local debugging & E2E testing | [docs/guides/DEBUGGING.md](docs/guides/DEBUGGING.md) · [docs/process/debug-workflow.md](docs/process/debug-workflow.md) |
| Agent contributor guide (Forge workflow) | [AGENTS.md](AGENTS.md) · [CLAUDE.md](CLAUDE.md) |
| Version source & changelog | [VERSIONS.json](VERSIONS.json) · [CHANGELOG.md](CHANGELOG.md) |

## License

MIT
