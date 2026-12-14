# Recteon Frontend (Web UI)

Vue 3 + Vite + TypeScript SPA for Recteon: rich human reading surface with Shiki code highlighting, Markdown/KaTeX rendering, Mermaid/PlantUML diagrams, sandboxed HTML preview, quick publishing, teams, stars, and OAuth 2.1 consent.

## Features

- **Code Viewer**: Shiki syntax highlighting (100+ languages), line numbers, wrap mode, URL hash linking
- **Markdown & Diagrams**: GFM Markdown with auto TOC, KaTeX math, Mermaid & PlantUML rendering (fullscreen, zoom, code/diagram toggle)
- **HTML & Structured Data**: Sandboxed HTML iframe preview (Three.js / Canvas / WebGL), JSON/CSV/TSV/YAML/XML tree & table views, image viewer
- **Publishing & Sharing**: Quick web publish (`/publish`), multi-file tree & ZIP download, fullscreen view (`/{slug}/f`), share link management
- **Organization & Collaboration**: Full-text search, All/Mine/Starred filters, Teams management (`/teams`), Stars (`/stars`)
- **Auth & Settings**: JWT login/register, OAuth 2.1 consent screen (`/oauth/authorize`), API key management (`/settings/apikeys`), quota usage, dark/light themes with FOUC prevention
- **Responsive**: Desktop 3-column layout, Zen reading mode, mobile drawer navigation + bottom bar

## Development

```bash
npm ci
# Recommended: build & run via isolated debug server (:8888)
# (Running `npm run dev` on :5173 proxies /api to :8080, which may hit a local production service)
cd .. && make debug-quick
```

## Build & Quality Gates

```bash
npx vue-tsc --noEmit    # Type check (required by CI)
npm run test:unit       # Vitest unit tests (non-watch, required by CI)
npm run build           # Build to dist/ and copy into backend/recteon/static/
```

> **Note**: Avoid `npm run test` in automated/agent runs because it starts Vitest in watch mode. Always use `npm run test:unit` (or `make test-frontend` from repo root). Node.js >= 20 is recommended for Vitest/jsdom.

## E2E Testing

```bash
cd .. && make debug-test                              # full Playwright suite against :8888
cd .. && E2E_SPEC=e2e/search.spec.ts make debug-test  # single spec
```

## Key Conventions

- Router file is `src/router.ts` (not `src/router/index.ts`)
- Entry detail route is `/:slug` (not `/entries/:slug`)
- After frontend changes, run `make build-frontend` (or `npm run build`) to refresh `backend/recteon/static/`
- Design tokens and UI rules live in [../DESIGN.md](../DESIGN.md)
