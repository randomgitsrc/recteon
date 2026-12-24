# Goal G7: Recteon Digital Artifact Complete Delivery, Presentation, and Consumption

- **Goal Obligation Digest**: `f3180dbaa0d1bfe2ad70d634d4fe2667d189a9361be46ba93512c26cb86de7c0`

## Acceptance Clauses

- **G7-C1**: All file publishing and retrieval entrypoints (CLI local/remote single/multi/dir, Local MCP publish_files, Backend REST/ZIP/content, and MCP get_entry) enforce byte-exact fidelity (UTF-8, CRLF, GBK/non-UTF-8, binary), explicit skip/missing-file reporting, and trusted-origin URL authentication covering both internal service URL and public URL while preserving share semantics and strict cross-instance credential isolation.
- **G7-C2**: Web consumption and multi-file HTML presentation reliably serve real digital artifacts under opaque-origin sandbox isolation (no allow-same-origin relaxation): static assets (CSS, inline style url, srcset, images), ES modules via import map, sibling data loading via fetch/XHR, sibling HTML navigation, visible inject-report feedback, byte-exact Web single-file binary downloads, dedicated non-image binary card, pre-fetch image size gating, HTML source toggle, mobile share button, and normalized Markdown root-relative paths.
- **G7-C3**: Self-hosted and first-time usage friction is resolved (non-0.0.0.0 fallback view URLs, offline-safe local /llms.txt) and authoritative documentation captures the 4 delivery semantics, channel selection guide, multi-file presentation security boundary, and empirical cloud-agent native file delivery verdict based on real platform capability and user value without mechanical client thresholds or unstable protocol dependencies.
- **G7-C4**: Representative real artifacts (UTF-8, CRLF, GBK, non-UTF-8 without NUL, PNG, ZIP, and multi-file HTML with CSS/ES module/image/JSON data/sibling page) pass end-to-end SHA-256, path, file-count, and real Playwright browser verification plus full CI and independent review, with a grounded release version recommendation.
