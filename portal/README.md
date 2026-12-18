# Recteon Official Portal (`recteon.com`)

Maintained static source for `recteon.com`, independent of the Vue instance frontend (`frontend/`). No backend, cookies, external fonts, or product bundle.

## Local Preview

Serve this directory with any static HTTP server (for example `python3 -m http.server -d portal 8000`). The optional anonymous feed reads the official Hub public API (`https://hub.recteon.com/api/v1/entries`); verify production CORS (`RECTEON_SERVER__CORS_ORIGINS`) and reachability before rollout. Local examples in `index.html` are illustrative, not real published entries.

## Deployment

Published assets include `portal/` (`index.html`, `logo.svg`, `robots.txt`, `_headers`, `.well-known/security.txt`) plus root `llms.txt` (excluding `portal/README.md`).

- **Cloudflare Workers Static Assets (primary)**: configured via root [`wrangler.jsonc`](../wrangler.jsonc), serving `./deploy/cloudflare-pages/dist`.
- **Cloudflare Pages (legacy/alternative)**: configured via [`deploy/cloudflare-pages/wrangler.toml`](../deploy/cloudflare-pages/wrangler.toml) (`pages_build_output_dir = "./dist"`).

Do not deploy a second product frontend as the portal. Brand reference: [`DESIGN.md`](../DESIGN.md) and [`docs/design-notes/brand-v1/`](../docs/design-notes/brand-v1/README.md).