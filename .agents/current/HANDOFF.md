# Handoff

- Goal: `G2` — Production Readiness & Engineering Reliability
- Completed: `T000` DONE; `T001` DONE; `T002` DONE; `T003` DONE; `T004` implemented (`IN_REVIEW`) — added `RESTORE_MERGE_COVERED_TABLES` / `RESTORE_MERGE_EXCLUDED_TABLES` registries and `PRAGMA foreign_key_check` in `run_litestream_restore_drill`, synced DEBT0006 resolved status in `docs/roadmap/improvement-backlog.md`, and verified 45/45 tests (`test_g2_data_reliability.py` + `test_admin_backup.py`).
- Verified clauses: G2-C1, G2-C2, G2-C3 (G2-C4 implemented, pending independent review)
- Unverified clauses: G2-C4 (IN_REVIEW), G2-C5, G2-C6
- Next step: independent reviewer claims `T004` (`REVIEW`) to verify `admin_service.py`, `test_g2_data_reliability.py` (AST + SQLModel table-coverage guard, isolated DEBT0006 merge-restore, Litestream drill), and `docs/roadmap/improvement-backlog.md`; after `T004` passes `DONE`, proceed to `T005`.
