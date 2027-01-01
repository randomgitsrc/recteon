"""G2-C4 & G2-C4.1 contract tests: Data Reliability (DEBT0006 merge-restore, ApiKey scopes, artifact integrity, Litestream drill)."""

from __future__ import annotations

import ast
import hashlib
import inspect
import sqlite3
import textwrap
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, select

import recteon.models  # noqa: F401 - ensure all SQLModel table definitions are registered
from recteon.config import RecteonConfig
from recteon.database import init_db
from recteon.main import create_app
from recteon.models import (
    ApiKey,
    Entry,
    EntryShare,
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
from recteon.services.apikey_service import ApiKeyService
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


def _restore_merge_sets_model_fields(model_name: str, required_fields: set[str]) -> bool:
    """Verify `<model_name>(...)` reconstruction in `_restore_merge` explicitly sets all required fields."""
    source = textwrap.dedent(inspect.getsource(AdminService._restore_merge))
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == model_name
        ):
            kw_names = {kw.arg for kw in node.keywords if kw.arg is not None}
            if required_fields.issubset(kw_names):
                return True
    return False


# contract: G2-C4
# contract: G2-C4.1
class TestG2C4DataReliability:
    """Verify DEBT0006 merge-restore, ApiKey scopes, artifact integrity, Litestream drill, and backlog sync."""

    def test_mechanical_sqlmodel_table_coverage_guard(self) -> None:
        all_sqlmodel_tables = set(SQLModel.metadata.tables.keys())
        assert all_sqlmodel_tables, "Expected registered SQLModel tables"

        ephemeral_pending_registry: dict[str, str] = {
            "download_sessions": (
                "Short-lived single-entry read-only download sessions are ephemeral and "
                "instance-scoped (mirrors upload_sessions)."
            ),
            "entry_blobs": (
                "G16 entry-scoped immutable blob registry; covered by G16 backup/restore drill (T107)."
            ),
            "entry_revisions": (
                "G16 linear revision manifest table; covered by G16 backup/restore drill (T107)."
            ),
            "revision_members": (
                "G16 revision file member table; covered by G16 backup/restore drill (T107)."
            ),
            "revision_idempotency_receipts": (
                "G16 short-lived revision idempotency receipts (mirrors upload_session_idempotency)."
            ),
            "entry_threads": (
                "G16 threaded review comments; covered by G16 backup/restore drill."
            ),
            "thread_events": (
                "G16 threaded review comment events; covered by G16 backup/restore drill."
            ),
        }
        covered = set(RESTORE_MERGE_COVERED_TABLES)
        excluded_map = {**RESTORE_MERGE_EXCLUDED_TABLES, **ephemeral_pending_registry}
        excluded = set(excluded_map.keys())

        overlap = covered & excluded
        assert not overlap, f"Tables cannot be both covered and excluded: {sorted(overlap)}"

        for table_name, reason in excluded_map.items():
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
        assert _restore_merge_sets_model_fields("Entry", {"team_id"}), (
            "AdminService._restore_merge must explicitly preserve Entry.team_id"
        )
        assert _restore_merge_sets_model_fields("ApiKey", {"scopes"}), (
            "AdminService._restore_merge must explicitly preserve ApiKey.scopes"
        )
        assert _restore_merge_sets_model_fields("EntryShare", {"revoked_at"}), (
            "AdminService._restore_merge must explicitly preserve EntryShare.revoked_at"
        )
        assert _restore_merge_sets_model_fields("File", {"sha256", "line_count", "is_primary"}), (
            "AdminService._restore_merge must explicitly preserve File.sha256, File.line_count, and File.is_primary"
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

    def test_g2_c4_1_merge_restore_preserves_api_key_scopes_and_revoked_shares(
        self, tmp_path: Path
    ) -> None:
        src_admin, _src_cfg = _make_isolated_admin(tmp_path / "src_scopes")
        revoked_token_hash = hashlib.sha256(b"tok-revoked-001").hexdigest()
        try:
            with Session(src_admin.engine) as session:
                alice = User(username="alice_scopes", password_hash="hash_a")
                session.add(alice)
                session.flush()
                alice_id = alice.id

                entry = Entry(
                    slug="scoped-doc",
                    summary="Document with revoked share",
                    status=EntryStatus.ACTIVE,
                    is_public=True,
                    owner_id=alice_id,
                )
                session.add(entry)
                session.flush()

                revoked_at = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
                session.add(
                    EntryShare(
                        entry_id=entry.id,
                        token_hash=revoked_token_hash,
                        token_prefix="tok-rev",
                        created_by=alice_id,
                        revoked_at=revoked_at,
                    )
                )
                session.commit()

            key_svc = ApiKeyService(engine=src_admin.engine)
            ro_created = key_svc.create_api_key(
                user_id=alice_id,
                name="readonly-ci",
                scopes=["read"],
            )
            key_svc.create_api_key(
                user_id=alice_id,
                name="unrestricted-admin",
                scopes=None,
            )

            backup_tar = tmp_path / "scopes-backup.tar.gz"
            src_admin.backup(output_path=backup_tar)
            assert backup_tar.exists()
        finally:
            src_admin.engine.dispose()

        dst_admin, dst_cfg = _make_isolated_admin(tmp_path / "dst_scopes")
        try:
            # Seed pre-existing user so user_id remapping occurs during merge-restore
            with Session(dst_admin.engine) as session:
                session.add(User(username="existing_dst_user", password_hash="hash_x"))
                session.commit()

            result = dst_admin.restore(backup_tar, dry_run=False, replace=False)
            assert isinstance(result, RestoreResult)
            assert result.api_keys_imported == 2
            assert result.shares_imported == 1

            with Session(dst_admin.engine) as session:
                ro_key = session.exec(
                    select(ApiKey).where(ApiKey.name == "readonly-ci")
                ).first()
                assert ro_key is not None
                assert ro_key.scopes == "read", (
                    f"Expected read-only API key scopes='read' after merge-restore, got {ro_key.scopes!r}"
                )

                full_key = session.exec(
                    select(ApiKey).where(ApiKey.name == "unrestricted-admin")
                ).first()
                assert full_key is not None
                assert full_key.scopes is None

                revoked_share = session.exec(
                    select(EntryShare).where(EntryShare.token_hash == revoked_token_hash)
                ).first()
                assert revoked_share is not None
                assert revoked_share.revoked_at is not None

            # Real HTTP enforcement check: read-only key can GET but MUST be denied POST (403)
            app = create_app(config=dst_cfg)
            with TestClient(app) as client:
                headers = {"Authorization": f"Bearer {ro_created.key}"}
                get_resp = client.get("/api/v1/entries", headers=headers)
                assert get_resp.status_code == 200, get_resp.text

                post_resp = client.post(
                    "/api/v1/entries",
                    headers=headers,
                    json={"slug": "should-fail-write", "summary": "Denied by scope"},
                )
                assert post_resp.status_code == 403, (
                    f"Read-only API key must not escalate to write after merge-restore: "
                    f"got {post_resp.status_code} {post_resp.text}"
                )
        finally:
            dst_admin.engine.dispose()

    def test_g2_c4_1_artifact_file_recovery_integrity_merge_and_replace(
        self, tmp_path: Path
    ) -> None:
        artifacts: dict[str, tuple[bytes, str, bool, int | None]] = {
            "README.md": (
                b"# Artifact Integrity Test\nLine 2\nLine 3\n",
                "markdown",
                False,
                3,
            ),
            "src/module/app.py": (
                b"def greet(name: str) -> str:\n    return f'hello {name}'\n",
                "python",
                False,
                2,
            ),
            "assets/logo.bin": (
                bytes(range(256)) * 4,
                "binary",
                True,
                None,
            ),
        }

        src_admin, _src_cfg = _make_isolated_admin(tmp_path / "src_artifacts")
        try:
            with Session(src_admin.engine) as session:
                alice = User(username="alice_art", password_hash="hash_a")
                session.add(alice)
                session.flush()

                entry = Entry(
                    slug="artifact-bundle",
                    summary="Multi-file text + nested + binary artifact bundle",
                    status=EntryStatus.ACTIVE,
                    is_public=True,
                    owner_id=alice.id,
                )
                session.add(entry)
                session.flush()
                src_entry_id = entry.id

                for rel_path, (raw_bytes, lang, is_bin, line_count) in artifacts.items():
                    src_admin.storage.write_file(entry.id, rel_path, raw_bytes)
                    digest = hashlib.sha256(raw_bytes).hexdigest()
                    session.add(
                        File(
                            entry_id=entry.id,
                            path=rel_path,
                            filename=Path(rel_path).name,
                            language=lang,
                            is_binary=is_bin,
                            size=len(raw_bytes),
                            sha256=digest,
                            line_count=line_count,
                        )
                    )
                session.commit()

            backup_tar = tmp_path / "artifacts-backup.tar.gz"
            src_admin.backup(output_path=backup_tar)
            assert backup_tar.exists()
        finally:
            src_admin.engine.dispose()

        # 1. ID-remapped merge-restore (replace=False)
        dst_merge, dst_merge_cfg = _make_isolated_admin(tmp_path / "dst_merge")
        try:
            with Session(dst_merge.engine) as session:
                pre_user = User(username="preexisting_art", password_hash="hash_p")
                session.add(pre_user)
                session.flush()
                session.add(
                    Entry(
                        slug="preexisting-entry",
                        summary="Forces entry ID remapping",
                        is_public=True,
                        owner_id=pre_user.id,
                    )
                )
                session.commit()

            merge_res = dst_merge.restore(backup_tar, dry_run=False, replace=False)
            assert isinstance(merge_res, RestoreResult)
            assert merge_res.entries_imported == 1

            with Session(dst_merge.engine) as session:
                restored = session.exec(
                    select(Entry).where(Entry.slug == "artifact-bundle")
                ).first()
                assert restored is not None
                assert restored.id != src_entry_id, "Expected remapped entry ID in merge-restore"

                files = session.exec(
                    select(File).where(File.entry_id == restored.id)
                ).all()
                by_path = {f.path: f for f in files}
                assert set(by_path.keys()) == set(artifacts.keys())

                for rel_path, (expected_bytes, _lang, _is_bin, expected_lines) in artifacts.items():
                    rec = by_path[rel_path]
                    actual_bytes = dst_merge.storage.read_file(
                        restored.id, rec.filename, rec.path
                    )
                    assert actual_bytes == expected_bytes
                    assert hashlib.sha256(actual_bytes).hexdigest() == rec.sha256
                    assert rec.line_count == expected_lines

            # Verify HTTP /raw endpoint serves restored text artifact cleanly
            app = create_app(config=dst_merge_cfg)
            with TestClient(app) as client:
                raw_resp = client.get("/api/v1/entries/artifact-bundle/raw")
                assert raw_resp.status_code == 200, raw_resp.text
                assert "# Artifact Integrity Test" in raw_resp.text
                assert "def greet(name: str) -> str:" in raw_resp.text
        finally:
            dst_merge.engine.dispose()

        # 2. Full replace-restore (replace=True)
        dst_replace, _dst_replace_cfg = _make_isolated_admin(tmp_path / "dst_replace")
        try:
            replace_res = dst_replace.restore(backup_tar, dry_run=False, replace=True)
            assert isinstance(replace_res, RestoreResult)
            with Session(dst_replace.engine) as session:
                restored = session.exec(
                    select(Entry).where(Entry.slug == "artifact-bundle")
                ).first()
                assert restored is not None
                files = session.exec(
                    select(File).where(File.entry_id == restored.id)
                ).all()
                by_path = {f.path: f for f in files}
                assert set(by_path.keys()) == set(artifacts.keys())
                for rel_path, (expected_bytes, _lang, _is_bin, expected_lines) in artifacts.items():
                    rec = by_path[rel_path]
                    actual_bytes = dst_replace.storage.read_file(
                        restored.id, rec.filename, rec.path
                    )
                    assert actual_bytes == expected_bytes
                    assert hashlib.sha256(actual_bytes).hexdigest() == rec.sha256
                    assert rec.line_count == expected_lines
        finally:
            dst_replace.engine.dispose()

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


    # contract: G3-C4
    def test_g3_c4_merge_restore_preserves_file_is_primary(self, tmp_path: Path) -> None:
        src_admin, _src_cfg = _make_isolated_admin(tmp_path / "src_primary")
        try:
            with Session(src_admin.engine) as session:
                alice = User(username="alice_primary", password_hash="hash_a")
                session.add(alice)
                session.flush()

                entry = Entry(
                    slug="primary-bundle",
                    summary="Multi-file entry with persisted primary file",
                    status=EntryStatus.ACTIVE,
                    is_public=True,
                    owner_id=alice.id,
                )
                session.add(entry)
                session.flush()

                readme_bytes = b"# README\n"
                guide_bytes = b"# Primary Guide\n"
                src_admin.storage.write_file(entry.id, "README.md", readme_bytes)
                src_admin.storage.write_file(entry.id, "guide.md", guide_bytes, file_path="docs/guide.md")

                session.add(
                    File(
                        entry_id=entry.id,
                        path="README.md",
                        filename="README.md",
                        language="markdown",
                        is_binary=False,
                        is_primary=False,
                        size=len(readme_bytes),
                        sha256=hashlib.sha256(readme_bytes).hexdigest(),
                        line_count=1,
                    )
                )
                session.add(
                    File(
                        entry_id=entry.id,
                        path="docs/guide.md",
                        filename="guide.md",
                        language="markdown",
                        is_binary=False,
                        is_primary=True,
                        size=len(guide_bytes),
                        sha256=hashlib.sha256(guide_bytes).hexdigest(),
                        line_count=1,
                    )
                )
                session.commit()

            backup_tar = tmp_path / "primary-backup.tar.gz"
            src_admin.backup(output_path=backup_tar)
            assert backup_tar.exists()
        finally:
            src_admin.engine.dispose()

        dst_admin, dst_cfg = _make_isolated_admin(tmp_path / "dst_primary")
        try:
            with Session(dst_admin.engine) as session:
                pre_user = User(username="pre_primary_user", password_hash="hash_p")
                session.add(pre_user)
                session.flush()
                session.add(
                    Entry(
                        slug="pre-primary-entry",
                        summary="Forces entry ID remapping",
                        is_public=True,
                        owner_id=pre_user.id,
                    )
                )
                session.commit()

            res = dst_admin.restore(backup_tar, dry_run=False, replace=False)
            assert isinstance(res, RestoreResult)
            assert res.files_imported == 2

            with Session(dst_admin.engine) as session:
                restored = session.exec(
                    select(Entry).where(Entry.slug == "primary-bundle")
                ).first()
                assert restored is not None
                files = session.exec(
                    select(File).where(File.entry_id == restored.id)
                ).all()
                by_path = {f.path: f for f in files}
                assert by_path["docs/guide.md"].is_primary is True
                assert by_path["README.md"].is_primary is False

            app = create_app(config=dst_cfg)
            with TestClient(app) as client:
                resp = client.get("/api/v1/entries/primary-bundle")
                assert resp.status_code == 200, resp.text
                api_by_path = {f["path"]: f for f in resp.json()["files"]}
                assert api_by_path["docs/guide.md"]["is_primary"] is True
                assert api_by_path["README.md"]["is_primary"] is False
        finally:
            dst_admin.engine.dispose()
