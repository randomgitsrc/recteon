# Recteon identity redesign — working baseline

Status: exploration, not release authority. Base: e1d22ca5d3c9b10a2b52392128e5c4d6a75c62e6 (G3 main).
No product behavior changes in this baseline commit. No PR or auto-merge.

## Capture actual product before styling
Use the existing isolated E2E runner, real Vue build and backend API with synthetic mixed-language multi-format entries. Capture landing, Explore, reader with independently toggled file tree and TOC, code, CSV, JSON, sandboxed HTML, locked fullscreen, Publish, Settings, Teams, dark and mobile. Screenshots are review artifacts, not mockups. Inspect actual pixels before choosing brand or modifying layout.

## Design obligations
- Preserve route contracts, access boundaries, state transitions, file selection, share limits, independent sidebars, keyboard and mobile behavior.
- Content is the foreground; brand expression belongs mainly to landing and identity, not user HTML or syntax highlighting.
- Separate visibility/status/action/brand colors; private is not an error. No global colored glow or gratuitous cards.
- Readability across CJK and Latin, light and dark, narrow and wide content, data and code. No remote font dependencies.
- Replace scattered logo markup with one canonical asset/component only after visual exploration.
- Validate in real product using repeatable screenshots and existing regressions. Do not merge until independent visual review.
