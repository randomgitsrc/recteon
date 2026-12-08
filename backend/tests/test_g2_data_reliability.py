"""G2-C4 contract tests: Data Reliability (DEBT0006 merge-restore, Litestream drill, SQLModel table-coverage guard)."""

from __future__ import annotations

import ast
import inspect
import sqlite3
import textwrap
from pathlib import Path

from sqlmodel import Session, SQLModel, select

import recteon.models  # noqa: F401 - ensure all SQLModel table definitions are registered
from recteon.config import RecteonConfig
from recteon.database import init_db
from recteon.models import (
    Entry,
    EntryStar,
    EntryStatus,
    EntryTombstone,
    File,
    RestorePreview,
    RestoreResult,
    Team,
    TeamMember,
    User,
)
from recteon.services.admin_service import (
    RESTORE_MERGE_COVERED_TABLES,
    RESTORE_MERGE_EXCLUDED_TABLES,
    AdminService,
    run_litestream_restore_drill,
)
from recteon.storage import StorageManager

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BACKLOG_MD = REPO_ROOT / "docs" / "roadmap" / "improvement-backlog.md"


def _make_isolated_admin(root: Path) -> tuple[AdminService, RecteonConfig]:
    cfg = RecteonConfig()
    cfg.storage.data_dir = root / "data"
    cfg.storage.db_path = root / "recteon.db"
    cfg.auth.secret_key = "g2-c4-isolated-secret"
    cfg.auth.captcha_enabled = False
    cfg.storage.data_dir.mkdir(parents=True, exist_ok=True)
    engine = init_db(cfg.db_path, run_migrations=True)
    storage = StorageManager(cfg)
    return AdminService(engine=engine, storage=storage, config=cfg), cfg


def _extract_restore_merge_table_names() -> set[str]:
    """Parse AdminService._restore_merge AST for `_table_exists(backup_conn, "<table>")` calls."""
    source = textwrap.dedent(inspect.getsource(AdminService._restore_merge))
    tree = ast.parse(source)
    tables: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_table_exists"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            tables.add(node.args[1].value)
    return tables


def _restore_merge_sets_entry_team_id() -> bool:
    """Verify Entry(...) reconstruction in _restore_merge explicitly sets team_id."""
    source = textwrap.dedent(inspect.getsource(AdminService._restore_merge))
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Entry"
        ):
            kw_names = {kw.arg for kw in node.keywords if kw.arg is not None}
            if "team_id" in kw_names:
                return True
    return False


# contract: G2-C4
class TestG2C4DataReliability:
    """Verify DEBT0006 merge-restore, Litestream restore drill, schema-table coverage guard, and backlog sync."""

    def test_mechanical_sqlmodel_table_coverage_guard(self) -> None:
        all_sqlmodel_tables = set(SQLModel.metadata.tables.keys())
        assert all_sqlmodel_tables, "Expected registered SQLModel tables"

        covered = set(RESTORE_MERGE_COVERED_TABLES)
        excluded = set(RESTORE_MERGE_EXCLUDED_TABLES.keys())

        overlap = covered & excluded
        assert not overlap, f"Tables cannot be both covered and excluded: {sorted(overlap)}"

        for table_name, reason in RESTORE_MERGE_EXCLUDED_TABLES.items():
            assert isinstance(reason, str) and reason.strip(), (
                f"Excluded table {table_name!r} must have a non-empty justification"
            )

        uncovered = all_sqlmodel_tables - (covered | excluded)
        assert not uncovered, (
            "Uncovered SQLModel tables detected (add to AdminService._restore_merge + "
            f"RESTORE_MERGE_COVERED_TABLES or justify in RESTORE_MERGE_EXCLUDED_TABLES): {sorted(uncovered)}"
        )

        stale = (covered | excluded) - all_sqlmodel_tables
        assert not stale, f"Stale tables in merge-restore coverage registry: {sorted(stale)}"

        ast_tables = _extract_restore_merge_table_names()
        missing_in_impl = covered - ast_tables
        assert not missing_in_impl, (
            f"Tables declared in RESTORE_MERGE_COVERED_TABLES but not handled in _restore_merge: {sorted(missing_in_impl)}"
        )
        assert _restore_merge_sets_entry_team_id(), (
            "AdminService._restore_merge must explicitly preserve Entry.team_id"
        )

    def test_debt0006_merge_restore_preserves_teams_stars_tombstones_and_integrity(
        self, tmp_path: Path
    ) -> None:
        src_admin, src_cfg = _make_isolated_admin(tmp_path / "src")
        try:
            with Session(src_admin.engine) as session:
                alice = User(username="alice_src", password_hash="hash_a")
                bob = User(username="bob_src", password_hash="hash_b")
                session.add(alice)
                session.add(bob)
                session.flush()

                team = Team(name="Platform", slug="platform-team", owner_id=alice.id)
                session.add(team)
                session.flush()

                session.add(TeamMember(team_id=team.id, user_id=alice.id))
                session.add(TeamMember(team_id=team.id, user_id=bob.id))

                team_entry = Entry(
                    slug="team-private-doc",
                    summary="Team-visible private document",
                    status=EntryStatus.ACTIVE,
                    tags=["ops"],
                    is_public=False,
                    owner_id=alice.id,
                    team_id=team.id,
                )
                session.add(team_entry)
                session.flush()

                content = b"# Platform Runbook\n"
                src_admin.storage.write_file(team_entry.id, "README.md", content)
                session.add(
                    File(
                        entry_id=team_entry.id,
                        path="README.md",
                        filename="README.md",
                        language="markdown",
                        is_binary=False,
                        size=len(content),
                    )
                )

                session.add(EntryStar(entry_id=team_entry.id, user_id=bob.id))

                tomb = EntryTombstone(
                    entry_id=9999,
                    slug="deleted-runbook",
                    title="Old Runbook",
                    deleted_by="alice_src",
                    reason="author_deleted",
                )
                session.add(tomb)
                session.flush()
                session.add(
                    EntryStar(entry_id=9999, user_id=alice.id, tombstone_id=tomb.id)
                )
                session.commit()

            backup_tar = tmp_path / "debt0006-backup.tar.gz"
            src_admin.backup(output_path=backup_tar)
            assert backup_tar.exists()
        finally:
            src_admin.engine.dispose()

        dst_admin, dst_cfg = _make_isolated_admin(tmp_path / "dst")
        try:
            # Seed pre-existing records so merged IDs must be remapped
            with Session(dst_admin.engine) as session:
                existing_user = User(username="preexisting_user", password_hash="hash_p")
                session.add(existing_user)
                session.flush()
                existing_team = Team(
                    name="Existing", slug="existing-team", owner_id=existing_user.id
                )
                session.add(existing_team)
                session.flush()
                session.add(
                    Entry(
                        slug="existing-doc",
                        summary="Pre-existing entry",
                        is_public=True,
                        owner_id=existing_user.id,
                    )
                )
                session.commit()

            preview = dst_admin.restore(backup_tar, dry_run=True)
            assert isinstance(preview, RestorePreview)
            assert preview.team_count == 1
            assert preview.team_member_count == 2
            assert preview.star_count == 2
            assert preview.tombstone_count == 1
            assert preview.entry_count == 1

            result = dst_admin.restore(backup_tar, dry_run=False, replace=False)
            assert isinstance(result, RestoreResult)
            assert result.teams_imported == 1
            assert result.team_members_imported == 2
            assert result.entries_imported == 1
            assert result.stars_imported == 2
            assert result.tombstones_imported == 1

            with Session(dst_admin.engine) as session:
                restored_team = session.exec(
                    select(Team).where(Team.slug == "platform-team")
                ).first()
                assert restored_team is not None

                restored_entry = session.exec(
                    select(Entry).where(Entry.slug == "team-private-doc")
                ).first()
                assert restored_entry is not None
                assert restored_entry.is_public is False
                assert restored_entry.team_id == restored_team.id

                restored_bob = session.exec(
                    select(User).where(User.username == "bob_src")
                ).first()
                assert restored_bob is not None

                bob_membership = session.exec(
                    select(TeamMember).where(
                        TeamMember.team_id == restored_team.id,
                        TeamMember.user_id == restored_bob.id,
                    )
                ).first()
                assert bob_membership is not None

                live_star = session.exec(
                    select(EntryStar).where(
                        EntryStar.entry_id == restored_entry.id,
                        EntryStar.user_id == restored_bob.id,
                        EntryStar.tombstone_id.is_(None),
                    )
                ).first()
                assert live_star is not None

                restored_tomb = session.exec(
                    select(EntryTombstone).where(
                        EntryTombstone.slug == "deleted-runbook"
                    )
                ).first()
                assert restored_tomb is not None

                tomb_star = session.exec(
                    select(EntryStar).where(
                        EntryStar.tombstone_id == restored_tomb.id
                    )
                ).first()
                assert tomb_star is not None

            conn = sqlite3.connect(str(dst_cfg.db_path))
            try:
                assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
            finally:
                conn.close()
        finally:
            dst_admin.engine.dispose()

    def test_litestream_restore_drill_passes_integrity_and_fk_checks(
        self, tmp_path: Path
    ) -> None:
        drill = run_litestream_restore_drill(tmp_path / "litestream_drill")
        assert drill["ok"] is True
        assert drill["integrity_check"] == "ok"
        assert drill["foreign_key_check"] == "ok"
        assert drill["fts_searchable"] is True
        assert int(drill["entries_restored"]) >= 1

        restored_db = Path(str(drill["restored_db"]))
        assert restored_db.exists()
        conn = sqlite3.connect(str(restored_db))
        try:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        finally:
            conn.close()

    def test_backlog_records_debt0006_as_resolved(self) -> None:
        text = BACKLOG_MD.read_text(encoding="utf-8")
        assert "DEBT0006 open" not in text
        debt_lines = [line for line in text.splitlines() if "DEBT0006" in line]
        assert debt_lines, "Expected DEBT0006 entries in improvement-backlog.md"
        assert any("✅" in line for line in debt_lines), (
            "Expected DEBT0006 to be marked resolved (✅) in improvement-backlog.md"
        )
