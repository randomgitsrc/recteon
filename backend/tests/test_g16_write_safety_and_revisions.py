# @contract: G16-C1
"""G16 Phase A tests: write safety, re-entrant migration, immutable blobs, and RevisionService."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest
from sqlmodel import Session, select

from recteon.config import RecteonConfig
from recteon.database import init_db, migrate_g16_revisions
from recteon.exceptions import (
    ConflictError,
    ForbiddenPathError,
    ParameterValidationError,
    PayloadTooLargeError,
    StorageError,
)
from recteon.models import (
    Entry,
    EntryBlob,
    EntryRevision,
    File,
    RevisionMember,
    User,
)
from recteon.services.entry_service import EntryService
from recteon.services.revision_service import (
    RevisionCommitRequest,
    RevisionPreconditionFailedError,
    RevisionPreconditionRequiredError,
    RevisionService,
)
from recteon.services.upload_session_service import UploadSessionService
from recteon.storage import StorageManager


@pytest.fixture()
def env(tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "recteon.db"
    config = RecteonConfig()
    config.storage.data_dir = data_dir
    config.storage.db_path = db_path
    config.limits.max_file_size = 1024
    config.limits.max_entry_size = 4096
    config.limits.max_entry_files = 10
    config.limits.max_user_storage_bytes = 2048
    config.auth.allow_anonymous_create = True

    engine = init_db(db_path, run_migrations=True, data_dir=data_dir)
    storage = StorageManager(config=config)
    entry_service = EntryService(engine=engine, storage=storage, config=config)
    rev_service = RevisionService(engine=engine, storage=storage, config=config)
    upload_service = UploadSessionService(engine, entry_service)

    with Session(engine) as s:
        user = User(username="alice", password_hash="x", is_active=True, is_admin=False)
        s.add(user)
        s.commit()
        s.refresh(user)
        user_id = user.id

    return {
        "tmp_path": tmp_path,
        "data_dir": data_dir,
        "db_path": db_path,
        "config": config,
        "engine": engine,
        "storage": storage,
        "entry_service": entry_service,
        "rev_service": rev_service,
        "upload_service": upload_service,
        "user_id": user_id,
    }


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestWriteSafetyRegressions:
    def test_patch_remove_old_add_oversize_preserves_everything(self, env):
        es: EntryService = env["entry_service"]
        storage: StorageManager = env["storage"]
        engine = env["engine"]
        uid = env["user_id"]

        original_bytes = b"hello original world\n"
        created, _ = es.create_entry(
            summary="write safety",
            slug="ws-oversize",
            files_data=[{"filename": "keep.txt", "content": original_bytes.decode()}],
            current_user_id=uid,
            is_public=True,
        )
        old_file_id = created.files[0].id
        old_sha = _sha(original_bytes)

        with pytest.raises(PayloadTooLargeError):
            es.update_entry(
                slug="ws-oversize",
                remove_file_ids=[old_file_id],
                add_files=[{"filename": "huge.txt", "content": "x" * 2000}],
                current_user_id=uid,
            )

        # Verify original file row, disk bytes, sha256, revision, and manifest are 100% intact
        with Session(engine) as s:
            entry = s.exec(select(Entry).where(Entry.slug == "ws-oversize")).one()
            assert entry.head_version == 1
            files = s.exec(select(File).where(File.entry_id == entry.id)).all()
            assert len(files) == 1
            assert files[0].id == old_file_id
            assert files[0].sha256 == old_sha
            revs = s.exec(select(EntryRevision).where(EntryRevision.entry_id == entry.id)).all()
            assert len(revs) == 1
            disk_bytes = storage.read_file(entry.id, "keep.txt", None)
            assert disk_bytes == original_bytes

        # No lingering temp files in staging dir
        staging = storage.get_entry_data_dir(created.id) / ".blobs" / ".staging"
        if staging.exists():
            assert list(staging.iterdir()) == []

    def test_patch_disk_write_failure_preserves_everything(self, env, monkeypatch):
        es: EntryService = env["entry_service"]
        storage: StorageManager = env["storage"]
        engine = env["engine"]
        uid = env["user_id"]

        original_bytes = b"stable content v1"
        created, _ = es.create_entry(
            summary="disk fail",
            slug="ws-disk-fail",
            files_data=[{"filename": "a.txt", "content": original_bytes.decode()}],
            current_user_id=uid,
        )
        old_file_id = created.files[0].id

        def boom(*args, **kwargs):
            raise StorageError("injected disk full")

        monkeypatch.setattr(storage, "stage_blob", boom)

        with pytest.raises(StorageError, match="injected disk full"):
            es.update_entry(
                slug="ws-disk-fail",
                remove_file_ids=[old_file_id],
                add_files=[{"filename": "b.txt", "content": "new"}],
                current_user_id=uid,
            )

        with Session(engine) as s:
            entry = s.exec(select(Entry).where(Entry.slug == "ws-disk-fail")).one()
            assert entry.head_version == 1
            files = s.exec(select(File).where(File.entry_id == entry.id)).all()
            assert len(files) == 1
            assert files[0].filename == "a.txt"
            assert files[0].sha256 == _sha(original_bytes)

        assert storage.read_file(created.id, "a.txt", None) == original_bytes

    def test_patch_db_commit_failure_preserves_old_files_and_rows(self, env, monkeypatch):
        es: EntryService = env["entry_service"]
        storage: StorageManager = env["storage"]
        engine = env["engine"]
        uid = env["user_id"]

        original_bytes = b"commit-fail original bytes"
        created, _ = es.create_entry(
            summary="db fail",
            slug="ws-db-fail",
            files_data=[{"filename": "a.txt", "content": original_bytes.decode()}],
            current_user_id=uid,
        )
        old_file_id = created.files[0].id

        orig_commit = Session.commit
        call_count = {"n": 0}

        def failing_commit(self_sess):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise RuntimeError("injected DB commit failure")
            return orig_commit(self_sess)

        monkeypatch.setattr(Session, "commit", failing_commit)

        with pytest.raises(RuntimeError, match="injected DB commit failure"):
            es.update_entry(
                slug="ws-db-fail",
                remove_file_ids=[old_file_id],
                add_files=[{"filename": "a.txt", "content": "corrupted replacement"}],
                current_user_id=uid,
            )

        monkeypatch.setattr(Session, "commit", orig_commit)

        with Session(engine) as s:
            entry = s.exec(select(Entry).where(Entry.slug == "ws-db-fail")).one()
            assert entry.head_version == 1
            files = s.exec(select(File).where(File.entry_id == entry.id)).all()
            assert len(files) == 1
            assert files[0].id == old_file_id
            assert files[0].sha256 == _sha(original_bytes)
            revs = s.exec(select(EntryRevision).where(EntryRevision.entry_id == entry.id)).all()
            assert len(revs) == 1

        # Legacy file on disk must be 100% untouched
        assert storage.read_file(created.id, "a.txt", None) == original_bytes

        # Staging dir must be empty
        staging = storage.get_entry_data_dir(created.id) / ".blobs" / ".staging"
        if staging.exists():
            assert list(staging.iterdir()) == []


class TestReentrantMigration:
    def test_migration_backfills_uid_and_v1_idempotently(self, tmp_path: Path):
        db_path = tmp_path / "legacy.db"
        data_dir = tmp_path / "data"
        (data_dir / "default" / "1").mkdir(parents=True)
        present_bytes = b"legacy file on disk"
        (data_dir / "default" / "1" / "hello.txt").write_bytes(present_bytes)

        # Build a pre-G16 minimal SQLite schema
        con = sqlite3.connect(db_path)
        con.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                is_active BOOLEAN DEFAULT 1,
                is_admin BOOLEAN DEFAULT 0
            );
            CREATE TABLE entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                summary TEXT NOT NULL,
                status TEXT DEFAULT 'ACTIVE',
                tags TEXT DEFAULT '[]',
                user_id TEXT DEFAULT 'default',
                is_public BOOLEAN DEFAULT 1,
                owner_id INTEGER,
                team_id INTEGER,
                created_by_credential_id INTEGER,
                created_by_auth_type TEXT,
                expires_at DATETIME DEFAULT NULL,
                archived_at DATETIME DEFAULT NULL,
                archive_delete_at DATETIME DEFAULT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_id INTEGER NOT NULL,
                path TEXT,
                filename TEXT NOT NULL,
                language TEXT,
                is_binary BOOLEAN DEFAULT 0,
                is_primary BOOLEAN DEFAULT 0,
                size INTEGER NOT NULL,
                sha256 TEXT,
                line_count INTEGER,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO users (id, username, password_hash) VALUES (1, 'bob', 'x');
            INSERT INTO entries (id, slug, summary, owner_id) VALUES (1, 'has-file', 'with file', 1);
            INSERT INTO entries (id, slug, summary, owner_id) VALUES (2, 'missing-file', 'missing', 1);
            INSERT INTO entries (id, slug, summary, owner_id) VALUES (3, 'empty-shell', 'empty', 1);
            INSERT INTO files (id, entry_id, path, filename, size, sha256, is_primary)
                VALUES (10, 1, 'hello.txt', 'hello.txt', 19, NULL, 1);
            INSERT INTO files (id, entry_id, path, filename, size, sha256, is_primary)
                VALUES (20, 2, 'gone.txt', 'gone.txt', 42, NULL, 1);
        """)
        con.commit()
        con.close()

        engine = init_db(db_path, run_migrations=True, data_dir=data_dir)
        # Re-run migration a second time to verify 100% re-entrancy/idempotency
        migrate_g16_revisions(engine, data_dir=data_dir)

        with Session(engine) as s:
            e1 = s.exec(select(Entry).where(Entry.slug == "has-file")).one()
            e2 = s.exec(select(Entry).where(Entry.slug == "missing-file")).one()
            e3 = s.exec(select(Entry).where(Entry.slug == "empty-shell")).one()

            assert len({e1.entry_uid, e2.entry_uid, e3.entry_uid}) == 3
            assert all(len(u) == 16 for u in (e1.entry_uid, e2.entry_uid, e3.entry_uid))

            assert e1.head_version == 1
            f1 = s.exec(select(File).where(File.entry_id == e1.id)).one()
            assert f1.sha256 == _sha(present_bytes)
            b1 = s.exec(select(EntryBlob).where(EntryBlob.entry_id == e1.id)).all()
            assert len(b1) == 1
            assert b1[0].is_missing is False
            assert b1[0].storage_key == "legacy:hello.txt"

            assert e2.head_version == 1
            b2 = s.exec(select(EntryBlob).where(EntryBlob.entry_id == e2.id)).all()
            assert len(b2) == 1
            assert b2[0].is_missing is True

            assert e3.head_version == 0
            r3 = s.exec(select(EntryRevision).where(EntryRevision.entry_id == e3.id)).all()
            assert len(r3) == 0

            # No duplicate revisions or members after second run
            assert len(s.exec(select(EntryRevision)).all()) == 2
            assert len(s.exec(select(RevisionMember)).all()) == 2


class TestRevisionCommitKernel:
    def test_intra_entry_dedup_and_cross_entry_isolation(self, env):
        es: EntryService = env["entry_service"]
        rs: RevisionService = env["rev_service"]
        engine = env["engine"]
        uid = env["user_id"]

        shared_bytes = b"identical payload bytes"
        c1, _ = es.create_entry(
            summary="entry 1",
            slug="dedup-e1",
            files_data=[{"filename": "one.txt", "content": shared_bytes.decode()}],
            current_user_id=uid,
        )
        c2, _ = es.create_entry(
            summary="entry 2",
            slug="dedup-e2",
            files_data=[{"filename": "copy.txt", "content": shared_bytes.decode()}],
            current_user_id=uid,
        )

        # Adding same bytes under a second path in entry 1 reuses the same EntryBlob
        res = rs.commit_revision(
            RevisionCommitRequest(
                slug="dedup-e1",
                upsert_files=[{"filename": "two.txt", "content_bytes": shared_bytes}],
                current_user_id=uid,
            )
        )
        assert res.version == 2

        with Session(engine) as s:
            blobs_e1 = s.exec(select(EntryBlob).where(EntryBlob.entry_id == c1.id)).all()
            blobs_e2 = s.exec(select(EntryBlob).where(EntryBlob.entry_id == c2.id)).all()
            assert len(blobs_e1) == 1
            assert len(blobs_e2) == 1
            assert blobs_e1[0].id != blobs_e2[0].id

    def test_retained_unique_blob_quota(self, env):
        es: EntryService = env["entry_service"]
        rs: RevisionService = env["rev_service"]
        uid = env["user_id"]

        # max_user_storage_bytes = 2048, max_file_size = 1024
        es.create_entry(
            summary="quota entry",
            slug="quota-e1",
            files_data=[{"filename": "f1.txt", "content": "a" * 900}],
            current_user_id=uid,
        )
        # Replace f1.txt with 900 new bytes -> total retained unique blobs = 1800 <= 2048 (OK)
        rs.commit_revision(
            RevisionCommitRequest(
                slug="quota-e1",
                remove_paths=["f1.txt"],
                upsert_files=[{"filename": "f2.txt", "content_bytes": b"b" * 900}],
                current_user_id=uid,
            )
        )
        # Replace f2.txt with 900 more unique bytes -> retained unique would add 900 (exceeds 2048)
        with pytest.raises(PayloadTooLargeError):
            rs.commit_revision(
                RevisionCommitRequest(
                    slug="quota-e1",
                    remove_paths=["f2.txt"],
                    upsert_files=[{"filename": "f3.txt", "content_bytes": b"c" * 900}],
                    current_user_id=uid,
                )
            )

    def test_idempotency_replay_vs_conflict(self, env):
        es: EntryService = env["entry_service"]
        rs: RevisionService = env["rev_service"]
        uid = env["user_id"]

        es.create_entry(
            summary="idem entry",
            slug="idem-e1",
            files_data=[{"filename": "a.txt", "content": "v1"}],
            current_user_id=uid,
        )

        req1 = RevisionCommitRequest(
            slug="idem-e1",
            upsert_files=[{"filename": "a.txt", "content_bytes": b"v2"}],
            idempotency_key="k-123",
            current_user_id=uid,
        )
        r1 = rs.commit_revision(req1)
        assert r1.status == "committed"
        assert r1.version == 2

        # Same key + same params -> replay without bumping version
        r2 = rs.commit_revision(req1)
        assert r2.status == "replayed"
        assert r2.is_replayed is True
        assert r2.version == 2

        # Same key + different params -> 409 Conflict
        with pytest.raises(ConflictError):
            rs.commit_revision(
                RevisionCommitRequest(
                    slug="idem-e1",
                    upsert_files=[{"filename": "a.txt", "content_bytes": b"different"}],
                    idempotency_key="k-123",
                    current_user_id=uid,
                )
            )

    def test_noop_unchanged_without_version_bump(self, env):
        es: EntryService = env["entry_service"]
        rs: RevisionService = env["rev_service"]
        uid = env["user_id"]

        es.create_entry(
            summary="noop entry",
            slug="noop-e1",
            files_data=[{"filename": "a.txt", "content": "same"}],
            current_user_id=uid,
        )
        res = rs.commit_revision(
            RevisionCommitRequest(
                slug="noop-e1",
                upsert_files=[{"filename": "a.txt", "content_bytes": b"same"}],
                current_user_id=uid,
            )
        )
        assert res.status == "unchanged"
        assert res.version == 1

    def test_baseline_errors_and_pure_append_conflicts(self, env):
        es: EntryService = env["entry_service"]
        rs: RevisionService = env["rev_service"]
        uid = env["user_id"]

        es.create_entry(
            summary="baseline entry",
            slug="base-e1",
            files_data=[{"filename": "a.txt", "content": "v1"}],
            current_user_id=uid,
        )

        with pytest.raises(RevisionPreconditionRequiredError):
            rs.commit_revision(
                RevisionCommitRequest(
                    slug="base-e1",
                    upsert_files=[{"filename": "b.txt", "content_bytes": b"v2"}],
                    require_baseline=True,
                    current_user_id=uid,
                )
            )

        with pytest.raises(ConflictError):
            rs.commit_revision(
                RevisionCommitRequest(
                    slug="base-e1",
                    expected_version=99,
                    upsert_files=[{"filename": "b.txt", "content_bytes": b"v2"}],
                    current_user_id=uid,
                )
            )

        with pytest.raises(RevisionPreconditionFailedError):
            rs.commit_revision(
                RevisionCommitRequest(
                    slug="base-e1",
                    if_match='"99"',
                    upsert_files=[{"filename": "b.txt", "content_bytes": b"v2"}],
                    current_user_id=uid,
                )
            )

        # Pure append rejects duplicate path without needing baseline
        with pytest.raises(ConflictError):
            rs.commit_revision(
                RevisionCommitRequest(
                    slug="base-e1",
                    pure_append=True,
                    upsert_files=[{"filename": "a.txt", "content_bytes": b"overwrite"}],
                    current_user_id=uid,
                )
            )

    def test_pending_empty_shell_produces_v1_on_first_upload(self, env):
        es: EntryService = env["entry_service"]
        us: UploadSessionService = env["upload_service"]
        engine = env["engine"]
        uid = env["user_id"]

        created, _ = es.create_entry(
            summary="empty shell",
            slug="shell-e1",
            files_data=[],
            current_user_id=uid,
        )
        with Session(engine) as s:
            entry = s.exec(select(Entry).where(Entry.id == created.id)).one()
            assert entry.head_version == 0
            assert len(s.exec(select(EntryRevision).where(EntryRevision.entry_id == entry.id)).all()) == 0

        sess_resp = us.create_session(
            slug="shell-e1",
            public_base_url="http://localhost:8000",
            current_user_id=uid,
        )
        us.upload_files(
            raw_token=sess_resp.upload_token,
            add_files=[{"filename": "first.txt", "content": "hello v1"}],
            finalize=True,
            public_base_url="http://localhost:8000",
        )
        with Session(engine) as s:
            entry = s.exec(select(Entry).where(Entry.id == created.id)).one()
            assert entry.head_version == 1
            revs = s.exec(select(EntryRevision).where(EntryRevision.entry_id == entry.id)).all()
            assert len(revs) == 1
            assert revs[0].version == 1

    def test_path_validation_rejects_traversal_abs_and_collisions(self, env):
        es: EntryService = env["entry_service"]
        rs: RevisionService = env["rev_service"]
        uid = env["user_id"]

        es.create_entry(
            summary="path val",
            slug="path-e1",
            files_data=[{"filename": "ok.txt", "content": "ok"}],
            current_user_id=uid,
        )

        for bad_path in ("/etc/passwd", "../secret.txt", "dir/../../escape.txt"):
            with pytest.raises(ForbiddenPathError):
                rs.commit_revision(
                    RevisionCommitRequest(
                        slug="path-e1",
                        upsert_files=[{"path": bad_path, "filename": "x", "content_bytes": b"x"}],
                        current_user_id=uid,
                    )
                )

        # File vs directory prefix collision
        with pytest.raises(ParameterValidationError):
            rs.commit_revision(
                RevisionCommitRequest(
                    slug="path-e1",
                    upsert_files=[
                        {"path": "foo", "filename": "foo", "content_bytes": b"1"},
                        {"path": "foo/bar.txt", "filename": "bar.txt", "content_bytes": b"2"},
                    ],
                    current_user_id=uid,
                )
            )
