# Goal G9: Entry Detail Origin/Audit UX Redesign & Share Reliability

- **Goal Obligation Digest**: `bd2057e66da328d77b482f04d2c6f4a0223c9ebb1e087d259e010a686a086579`

## Authority Refs

- [`frontend/src/views/EntryDetailView.vue`](../../../frontend/src/views/EntryDetailView.vue)
- [`frontend/src/components/EntryDetailHeader.vue`](../../../frontend/src/components/EntryDetailHeader.vue)
- [`frontend/src/components/EntryOriginAuditPanel.vue`](../../../frontend/src/components/EntryOriginAuditPanel.vue)
- [`frontend/src/components/ShareDialog.vue`](../../../frontend/src/components/ShareDialog.vue)
- [`frontend/src/components/ShareDialogContent.vue`](../../../frontend/src/components/ShareDialogContent.vue)
- [`backend/recteon/services/share_service.py`](../../../backend/recteon/services/share_service.py)

## Acceptance Clauses

- **G9-C1**: Origin & Audit Timeline is removed from the bottom of EntryDetailView and relocated to a clean on-demand modal/sheet triggered from the desktop header meta-row and the OverflowMenu (desktop & mobile), never obscured by EntryDetailMobileBar.
- **G9-C2**: Share button is available on non-archived public entries (and non-owner views) providing 1-tap quick copy for Entry URL, Raw URL (/{slug}/raw), and Slug without calling owner-only listShares APIs, while owners of private/team entries retain full secret share link management.
- **G9-C3**: Share Create Link expiry and max-views selectors use accessible segmented pill controls instead of native <select> elements, and ShareDialog fixes mobile sheet touch-drag interception and desktop internal-scroll dismissal.
- **G9-C4**: Creating a share link with 'Never' expiry succeeds end-to-end (backend accepts 'never' and '0'; frontend sends '0'), real backend error messages are surfaced instead of generic failures, and expired entries clearly explain why new share links cannot be created.
