# Goal G10: Explore Performance, Systemic Overlay/Layout Architecture & Multi-Team Visibility Redesign

- **Goal Obligation Digest**: `50a09aed161acb706fede02fa5ec9770842ea6de706f090b55530cff0cd3f84a`

## Authority Refs

- [`frontend/vite.config.ts`](../../../frontend/vite.config.ts)
- [`frontend/src/router.ts`](../../../frontend/src/router.ts)
- [`frontend/src/styles/variables.css`](../../../frontend/src/styles/variables.css)
- [`frontend/src/styles/layout.css`](../../../frontend/src/styles/layout.css)
- [`frontend/src/components/EntryDetailMobileBar.vue`](../../../frontend/src/components/EntryDetailMobileBar.vue)
- [`frontend/src/components/VisibilityMenu.vue`](../../../frontend/src/components/VisibilityMenu.vue)
- [`frontend/src/stores/entryDetail.ts`](../../../frontend/src/stores/entryDetail.ts)

## Acceptance Clauses

- **G10-C1**: Explore-to-Detail navigation is fast and non-blocking: EntryDetailContent viewers are async-loaded with Vite manualChunks separating Shiki/Mermaid/KaTeX, route transition shows a top progress indicator, wasted GET .../files/0/content 404 is eliminated, Axios has a finite timeout, and Markdown highlighting/diagram config fetches are parallelized/cached.
- **G10-C2**: Frontend overlay and responsive layout are unified: variables.css defines a canonical --z-* scale, .share-watermark never occludes mobile bars or modals, JS/CSS breakpoints are aligned, DiagramBlock/ShareDialog/dropdowns avoid clipping, EntryDetailMobileBar enforces a 6-slot budget keeping Files and TOC separate with pinned More and view toggles moved into OverflowMenu sheet, and TocNav emits select to close the mobile TOC drawer.
- **G10-C3**: Multi-team VisibilityMenu works reliably on mobile and desktop: EntryCard/EntryListRow remove .prevent so checkboxes toggle cleanly, VisibilityMenu uses Teleported/scrollable positioning and a single unified team checklist (no duplicate single-vs-multi lists) with working Tab navigation, EntryListView toasts multi-team shares accurately, and mobile detail view supports team chips and remove-from-team.
