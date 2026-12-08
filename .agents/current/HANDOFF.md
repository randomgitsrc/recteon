# Handoff

- Goal: `G2` — Production Readiness & Engineering Reliability
- Completed: `T000`–`T003` DONE; `T004` independent review passed (`review_pass` -> `DONE`) — verified `RESTORE_MERGE_COVERED_TABLES` (11 tables) + `RESTORE_MERGE_EXCLUDED_TABLES` (4 OAuth tables) AST mechanical guard, `run_litestream_restore_drill` `foreign_key_check` hardening, DEBT0006 ID-remapped merge-restore test, `improvement-backlog.md` status sync, 45/45 passing data/backup tests, and hygiene `4/6` mapped clauses.
- Verified clauses: G2-C1, G2-C2, G2-C3, G2-C4
- Unverified clauses: G2-C5, G2-C6
- Next step: claim `T005` (move `@vue/test-utils` to `devDependencies`, add non-watch `test:unit` in `frontend/package.json`, zero out 6 pre-existing backend ruff warnings, and wire both frontend Vitest unit tests and backend `ruff check` into `.github/workflows/ci.yml`).
