# Decisions (G2)
- [G2/T001] G2 targets Production Readiness & Engineering Reliability across 4 pillars (ops, security, data, CD); DEBT0006 code is inherited/verified rather than re-implemented, and public-internet/third-party go-live checks remain explicitly separated from isolated R&D L3 acceptance.
- [G2/T004] `admin_service.py` declares `RESTORE_MERGE_COVERED_TABLES` (11 tables) and `RESTORE_MERGE_EXCLUDED_TABLES` (4 ephemeral OAuth tables); any new `SQLModel(table=True)` must update `_restore_merge` or the exclusion allowlist to pass `test_g2_data_reliability.py`.
- [G2/T005] `.github/workflows/ci.yml` now enforces `ruff check recteon tests` (via `pip install -e ".[test,dev]"`) and non-watch frontend `npm run test:unit` (`vitest run`); `@vue/test-utils` is in `devDependencies`.
