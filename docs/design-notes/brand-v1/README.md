# Recteon — Open Editorial / Brand design candidate v1
Status: design branch; not a release or acceptance claim. Supersedes the exploratory cube mark in this branch, not main. User selected 03E-1 flowing two-part silhouette. Atlantic is the designer's proposed default; Mineral Teal remains a design comparison, not a shipped switch. No Template runtime, admin theme editor, backend or route changes.

## Identity
An open platform for publishing, presenting and sharing digital work. Human and agent authors/readers are equally first-class; preserve agent-native CLI/API/MCP strengths. Candidate tagline: Publish. Present. Share. Do not imply every entry is publicly accessible. Brand mark is the supplied two-path geometry, same in all colors. Wordmark: Inter 600, normal case, -0.02em tracking; standard UI text uses Inter 600; this is an intentional typographic wordmark, not bespoke lettering. Keep a clear area at least 1/4 of symbol height. Use square icon viewBox for favicon, check 16/24/32px. No gradients, shadows or extra dots. Assets here include six standalone SVG symbols; the app uses BrandSymbol and public/logo.svg. Verify exact path parity when changing either. External trademark clearance remains open.

## Color and hierarchy
Atlantic light: #315D77 accent, #F5F7FA canvas, #FFFFFF panel, #E7EDF3 recessed, #202832 primary text, #52616E secondary. Dark: #92C4E1 accent, #151C25 canvas, #1F2934 panel, #19232E recessed, #E8EDF2 primary, #A2AFBC secondary. Dark CTA text #151C25, light CTA white. Mineral comparison: #176B64 / #83C8B7 accent; #F7F8F5 / #151D1D canvas; #FFFFFF / #202A28 panel. No brand color for errors or user content. Public/private/team/shared are visibility semantics, not severity. Keep semantic warning for sandbox badge. Keep existing 4px rhythm, 3/6/8px radii, 56px navigation, responsive breakpoints, Inter and local font fallback. Strong keyboard focus; avoid color-only state. Content stays dominant, no global glows.

## Surface adaptation
| Existing surface | Treatment | Invariant |
|---|---|---|
| / and LandingView | Replace marketing-heavy entrance with instance-first composition (see preview); retain working MCP tabs, snippets, current instance URL, login/register rules, version and links | auth redirect, local offline operation, existing onboarding |
| /explore and /users/:username | same grid/list/search, understated header, quiet metadata and clear selection | filtering, ownership, visibility, responsive controls |
| /:slug and /:slug/f | preserve file tree, TOC, action hierarchy and scrolling; neutral readable body, no brand wash | share tokens, locked Zen, file selection, keyboard, sandbox |
| /publish | preserve form order, file drop, quotas and feedback | validation, publish result, limits |
| /settings, /teams, /stars | shared symbol, low-noise forms, consistent badges | role boundaries and controls |
| /oauth/authorize, login, errors | neutral surfaces and clear trust cues; no hiding origin or scopes | consent, CAPTCHA, permissions |
| Markdown / code / data / images / HTML | style chrome and native text; keep syntax semantics and authored media intact | no rewriting HTML, no security relaxation |
| Mobile | same layout rules; touch targets >=44px where required | drawers, scroll, bottom safe area |

## Portal vs instance
Official portal is independent distribution/marketing/docs, not an operational dependency. Show real examples, install docs, source, release history, and optional live demo only when available. Instance root is an operational welcome: browse public entries, sign in, connect via MCP/CLI/API with actual instance-derived configuration. Authenticated root continues to redirect to Explore. If no official portal yet, retain GitHub/docs links and installation guidance as useful secondary material. No invented host or endpoint. The preview uses illustrative text, not executable connection credentials. Portal implementation and deployment are separate from the app release.

## Implementation and acceptance
This commit applies Atlantic tokens, canonical symbol component to identified embedded logo sites, favicon, document title and sandbox badge; it does not claim final visual approval. The standalone preview is a design reference, not a new app or a runtime Template. The instance landing now uses operational copy and an optional demo; the existing connection controls and auth behavior are retained. See portal.html for the independent portal prototype and acceptance.md for evidence.
Review real browser captures for both modes, logged out and in, 390px and desktop: landing including MCP options and copy, Explore grid/list, Markdown with file tree and TOC, code, JSON/CSV, image, sandbox HTML, locked Zen, Publish, Settings, Teams, Stars, OAuth consent, login and empty/error/access denied. Check WCAG AA 4.5:1 normal text / 3:1 large text and meaningful UI boundaries, focus, hover, disabled, selected, overflow, mixed CJK/Latin, 16px mark. Compare baseline and candidate at identical data/viewport; run existing unit/E2E and build. The existing design-visual-baseline workflow provides initial screenshots but is not comprehensive. No merge until actual pixels inspected. No Template mechanism or theme preference expansion in this scope.
