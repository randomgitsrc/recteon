"""Database initialization and management.

Handles SQLite setup with WAL mode, FTS5 for search, and triggers.
"""

from __future__ import annotations

import contextlib
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import Engine, event, text
from sqlmodel import Session, SQLModel, create_engine, select

from recteon.exceptions import SchemaMismatchError

if TYPE_CHECKING:
    from recteon.config import RecteonConfig
    from recteon.storage import StorageManager

logger = logging.getLogger(__name__)

FTS_CONTENT_TRUNCATE = 100_000
FTS_CONTENT_MAX_PER_ENTRY = 1_000_000

OAUTH_TABLES = frozenset(
    {
        "oauth_clients",
        "oauth_grants",
        "oauth_tokens",
        "oauth_consent_pending",
    }
)


# Default SQLite pragmas for performance and safety
_BASE_PRAGMAS = {
    "busy_timeout": 5000,  # 5 second busy timeout
    "foreign_keys": "ON",  # Enforce foreign key constraints
    "synchronous": "NORMAL",  # Balance safety and performance
    "cache_size": -64000,  # 64MB cache (negative = pages)
    "temp_store": "MEMORY",  # Store temp tables in memory
    "mmap_size": 268435456,  # 256MB memory-mapped I/O
}


def _journal_mode() -> str:
    """Journal mode with deployment override.

    WAL requires shared memory + POSIX locks that are unreliable on network
    filesystems (kernel-level hangs on NFS — PythonAnywhere deployment).
    Such deployments set RECTEON_DATABASE__JOURNAL_MODE=DELETE.
    """
    import os

    return os.environ.get("RECTEON_DATABASE__JOURNAL_MODE", "WAL").upper()


def _default_pragmas() -> dict:
    pragmas = dict(_BASE_PRAGMAS)
    pragmas["journal_mode"] = _journal_mode()
    return pragmas


def _run_migrations(
    engine: Engine,
    oauth_enabled: bool = False,
    data_dir: Path | None = None,
) -> None:
    """Run database migrations for schema evolution.

    Adds new columns to existing tables without breaking existing data.
    Must be called AFTER SQLModel.metadata.create_all() so that
    referenced tables (e.g., users) already exist.

    Note: SQLModel.metadata.create_all() handles CREATE TABLE (including
    entry_shares, entry_reads). This function only handles ALTER TABLE
    migrations for schema evolution on existing databases.
    """
    with engine.connect() as conn:
        # Check existing columns in entries table
        columns = {row[1] for row in conn.execute(text("PRAGMA table_info(entries)"))}

        if "is_public" not in columns:
            conn.execute(text("ALTER TABLE entries ADD COLUMN is_public BOOLEAN DEFAULT 1"))
            conn.commit()
            logger.info("Migration: added is_public column to entries")

        if "owner_id" not in columns:
            conn.execute(
                text(
                    "ALTER TABLE entries ADD COLUMN owner_id INTEGER "
                    "REFERENCES users(id) ON DELETE CASCADE"
                )
            )
            conn.commit()
            logger.info("Migration: added owner_id column to entries")

        if "archived_at" not in columns:
            conn.execute(text("ALTER TABLE entries ADD COLUMN archived_at DATETIME DEFAULT NULL"))
            conn.commit()
            logger.info("Migration: added archived_at column to entries")

        if "idempotency_key" not in columns:
            conn.execute(
                text("ALTER TABLE entries ADD COLUMN idempotency_key VARCHAR(128) DEFAULT NULL")
            )
            conn.commit()
            logger.info("Migration: added idempotency_key column to entries")

        if "archive_delete_at" not in columns:
            conn.execute(
                text("ALTER TABLE entries ADD COLUMN archive_delete_at DATETIME DEFAULT NULL")
            )
            conn.commit()
            logger.info("Migration: added archive_delete_at column to entries")

        # entry_stars / entry_tombstones tables (IF NOT EXISTS fallback for old DBs;
        # new DBs are covered by create_all). entry_stars.entry_id is a plain integer
        # (no FK) so stars survive entry deletion; user_id CASCADE removes stars on
        # account deletion; tombstone_id is a plain integer binding (no FK).
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS entry_stars (
                id INTEGER PRIMARY KEY,
                entry_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                tombstone_id INTEGER,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_entry_stars_entry_id ON entry_stars(entry_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_entry_stars_user_id ON entry_stars(user_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_entry_stars_tombstone_id ON entry_stars(tombstone_id)
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS entry_tombstones (
                id INTEGER PRIMARY KEY,
                entry_id INTEGER,
                slug TEXT NOT NULL,
                title TEXT NOT NULL,
                cover TEXT,
                deleted_by TEXT NOT NULL,
                deleted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reason TEXT NOT NULL DEFAULT 'author_deleted'
            )
        """))
        conn.commit()
        logger.info("Migration: ensured entry_stars / entry_tombstones tables")

        # Check existing columns in users table
        user_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(users)"))}

        if "is_admin" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN is_admin BOOLEAN DEFAULT 0"))
            conn.commit()
            logger.info("Migration: added is_admin column to users")

            # Bootstrap: if no admin exists, make the first user admin
            admin_count = conn.execute(
                text("SELECT COUNT(*) FROM users WHERE is_admin = 1")
            ).scalar()
            if admin_count == 0:
                conn.execute(
                    text("UPDATE users SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM users)")
                )
                conn.commit()
                logger.info("Migration: promoted first user to admin")

        for col, col_type in [
            ("disabled_at", "DATETIME"),
            ("disabled_by", "INTEGER"),
            ("disabled_reason", "VARCHAR(500)"),
        ]:
            if col not in user_columns:
                conn.execute(
                    text(f"ALTER TABLE users ADD COLUMN {col} {col_type} DEFAULT NULL")
                )
                conn.commit()
                logger.info(f"Migration: added {col} column to users")

        # Check existing indexes
        indexes = {
            row[0]
            for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='index'"))
        }

        if "idx_entries_is_public" not in indexes:
            conn.execute(text("CREATE INDEX idx_entries_is_public ON entries(is_public)"))
            conn.commit()
            logger.info("Migration: added idx_entries_is_public index")

        if "idx_entries_is_public_status_created" not in indexes:
            conn.execute(
                text(
                    "CREATE INDEX idx_entries_is_public_status_created "
                    "ON entries(is_public, status, created_at DESC)"
                )
            )
            conn.commit()
            logger.info("Migration: added idx_entries_is_public_status_created index")

        # FTS5 migration: ensure entries_fts has (summary, tags, files, slug, content)
        try:
            fts_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(entries_fts)"))}
        except Exception:
            fts_columns = set()

        if not {"content", "files", "slug"}.issubset(fts_columns):
            conn.execute(text("DROP TABLE IF EXISTS entries_fts"))
            conn.execute(text("DROP TRIGGER IF EXISTS entries_ai"))
            conn.execute(text("DROP TRIGGER IF EXISTS entries_ad"))
            conn.execute(text("DROP TRIGGER IF EXISTS entries_au"))
            conn.commit()
            logger.info("Migration: dropped old FTS5 table for files/slug/content column expansion")

        # FTS trigger migration: application layer manages FTS writes via jieba tokenization.
        # Scope entries_au strictly to searchable text columns so status/visibility/view updates
        # (e.g. archive, restore, team share) never wipe FTS rows.
        conn.execute(text("DROP TRIGGER IF EXISTS entries_ai"))
        conn.execute(text("DROP TRIGGER IF EXISTS entries_au"))

        conn.execute(text("""
            CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE OF summary, tags, slug ON entries
            BEGIN
                DELETE FROM entries_fts WHERE rowid = OLD.id;
            END
        """))
        conn.commit()
        logger.info("Migration: updated FTS triggers to searchable-column-only delete")

        # Origin filtering indexes (idempotent; expression indexes degrade gracefully if unsupported)
        if "idx_entries_created_by_auth_type" not in indexes:
            try:
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_entries_created_by_auth_type "
                    "ON entries(created_by_auth_type)"
                ))
                conn.commit()
            except Exception:
                pass
        if "idx_entries_created_by_credential_id" not in indexes:
            try:
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_entries_created_by_credential_id "
                    "ON entries(created_by_credential_id)"
                ))
                conn.commit()
            except Exception:
                pass
        if "idx_entries_origin_client_type" not in indexes:
            try:
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_entries_origin_client_type "
                    "ON entries(LOWER(json_extract(created_by_snapshot, '$.client_type')))"
                ))
                conn.commit()
            except Exception:
                pass
        if "idx_entries_origin_agent_key" not in indexes:
            try:
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_entries_origin_agent_key "
                    "ON entries(LOWER(json_extract(created_by_snapshot, '$.agent_key')))"
                ))
                conn.commit()
            except Exception:
                pass

        # entry_reads.source column migration
        read_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(entry_reads)"))}
        if "source" not in read_columns:
            conn.execute(
                text("ALTER TABLE entry_reads ADD COLUMN source VARCHAR(20) DEFAULT NULL")
            )
            conn.commit()
            logger.info("Migration: added source column to entry_reads")

        # TPV0095 team visibility: teams / team_members fallback tables for old
        # DBs (new DBs are covered by create_all since Team/TeamMember are in
        # SQLModel.metadata), entries.team_id column, and the two lookup indexes.
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS teams (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                slug TEXT NOT NULL,
                owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS team_members (
                team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                joined_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (team_id, user_id)
            )
        """))
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ux_teams_owner_name ON teams(owner_id, name)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_teams_owner_id ON teams(owner_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_team_members_user_id ON team_members(user_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_team_members_team_id ON team_members(team_id)
        """))
        entry_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(entries)"))}
        if "team_id" not in entry_columns:
            conn.execute(
                text(
                    "ALTER TABLE entries ADD COLUMN team_id INTEGER "
                    "REFERENCES teams(id) ON DELETE SET NULL"
                )
            )
            conn.commit()
            logger.info("Migration: added team_id column to entries")
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_entries_team_id ON entries(team_id)
        """))
        conn.commit()
        logger.info("Migration: ensured teams / team_members tables + team_id column")

        # G8: normalized entry_team_shares join table + idempotent backfill from entries.team_id
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS entry_team_shares (
                entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
                team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
                shared_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (entry_id, team_id)
            )
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_entry_team_shares_entry_id
            ON entry_team_shares(entry_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_entry_team_shares_team_id
            ON entry_team_shares(team_id)
        """))
        conn.execute(text("""
            INSERT OR IGNORE INTO entry_team_shares (entry_id, team_id, shared_by, created_at)
            SELECT id, team_id, owner_id, created_at
            FROM entries
            WHERE team_id IS NOT NULL
        """))
        conn.commit()
        logger.info("Migration: ensured entry_team_shares table + backfilled legacy team_id")

        # TPV0107: optional scopes column on api_keys (NULL = full privilege)
        apikey_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(api_keys)"))}
        if "scopes" not in apikey_columns:
            conn.execute(text("ALTER TABLE api_keys ADD COLUMN scopes TEXT DEFAULT NULL"))
            conn.commit()
            logger.info("Migration: added scopes column to api_keys")

        # G3-C4: persisted primary file flag on files table
        file_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(files)"))}
        if "is_primary" not in file_columns:
            conn.execute(
                text("ALTER TABLE files ADD COLUMN is_primary BOOLEAN NOT NULL DEFAULT 0")
            )
            conn.commit()
            logger.info("Migration: added is_primary column to files")

        # G4: credential governance metadata, entry provenance snapshots, and audit events
        _ensure_g4_origin_schema(conn)

        # G15-T102: scoped short-lived read-only download sessions
        _ensure_download_sessions_table(conn)

        # G16: revision/blob schema and re-entrant v1 backfill
        _ensure_g16_revision_schema(conn, data_dir=data_dir)
        # G16-C1: anchored thread/event schema and version-pin columns
        _ensure_g16_thread_schema(conn)

        if oauth_enabled:
            _ensure_oauth_tables(conn)


def _compute_file_sha256_streaming(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _ensure_g16_revision_schema(conn, data_dir: Path | None = None) -> None:
    """Idempotently ensure G16 revision/blob schema, backfill entry_uid, and map legacy entries to v1."""
    import hashlib
    import json
    import secrets

    entry_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(entries)"))}
    for col, ddl in (
        ("entry_uid", "VARCHAR(16) DEFAULT NULL"),
        ("head_version", "INTEGER NOT NULL DEFAULT 0"),
        ("audience_generation", "INTEGER NOT NULL DEFAULT 1"),
        ("team_history_start_version", "INTEGER NOT NULL DEFAULT 1"),
    ):
        if col not in entry_columns:
            conn.execute(text(f"ALTER TABLE entries ADD COLUMN {col} {ddl}"))
            logger.info("Migration: added %s column to entries", col)

    # Backfill missing entry_uid values before creating unique index
    rows_needing_uid = conn.execute(
        text("SELECT id FROM entries WHERE entry_uid IS NULL OR entry_uid = ''")
    ).fetchall()
    if rows_needing_uid:
        existing_uids = {
            r[0]
            for r in conn.execute(
                text("SELECT entry_uid FROM entries WHERE entry_uid IS NOT NULL AND entry_uid != ''")
            ).fetchall()
        }
        for (eid,) in rows_needing_uid:
            uid = secrets.token_hex(8)
            while uid in existing_uids:
                uid = secrets.token_hex(8)
            existing_uids.add(uid)
            conn.execute(
                text("UPDATE entries SET entry_uid = :uid WHERE id = :id"),
                {"uid": uid, "id": eid},
            )
        logger.info("Migration: backfilled entry_uid for %d entries", len(rows_needing_uid))

    conn.execute(
        text("CREATE UNIQUE INDEX IF NOT EXISTS ix_entries_entry_uid ON entries(entry_uid)")
    )

    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS entry_blobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id INTEGER NOT NULL REFERENCES entries(id),
            sha256 VARCHAR(64) NOT NULL,
            storage_key VARCHAR(255) NOT NULL,
            size INTEGER NOT NULL,
            is_missing BOOLEAN NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entry_id, sha256)
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_entry_blobs_entry_id ON entry_blobs(entry_id)"))

    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS entry_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id INTEGER NOT NULL REFERENCES entries(id),
            version INTEGER NOT NULL,
            parent_version INTEGER DEFAULT NULL,
            primary_path VARCHAR(500) DEFAULT NULL,
            manifest_sha256 VARCHAR(64) NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_by INTEGER DEFAULT NULL,
            credential_id INTEGER DEFAULT NULL,
            credential_auth_type VARCHAR(32) DEFAULT NULL,
            change_summary VARCHAR(500) DEFAULT NULL,
            restored_from_version INTEGER DEFAULT NULL,
            UNIQUE(entry_id, version)
        )
    """))
    conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_entry_revisions_entry_id ON entry_revisions(entry_id)")
    )

    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS revision_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            revision_id INTEGER NOT NULL REFERENCES entry_revisions(id),
            path VARCHAR(500) NOT NULL,
            blob_id INTEGER DEFAULT NULL REFERENCES entry_blobs(id),
            file_id INTEGER DEFAULT NULL,
            filename VARCHAR(255) NOT NULL,
            mime_type VARCHAR(128) DEFAULT NULL,
            language VARCHAR(50) DEFAULT NULL,
            size INTEGER NOT NULL,
            sha256 VARCHAR(64) NOT NULL,
            line_count INTEGER DEFAULT NULL,
            is_binary BOOLEAN NOT NULL DEFAULT 0,
            is_primary BOOLEAN NOT NULL DEFAULT 0,
            UNIQUE(revision_id, path)
        )
    """))
    conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_revision_members_revision_id ON revision_members(revision_id)")
    )
    conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_revision_members_blob_id ON revision_members(blob_id)")
    )
    conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_revision_members_file_id ON revision_members(file_id)")
    )

    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS revision_idempotency_receipts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_key VARCHAR(128) NOT NULL,
            entry_uid VARCHAR(64) NOT NULL,
            operation VARCHAR(64) NOT NULL,
            idempotency_key VARCHAR(128) NOT NULL,
            request_fingerprint VARCHAR(64) NOT NULL,
            response_json TEXT NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(actor_key, entry_uid, operation, idempotency_key)
        )
    """))

    # Map existing non-empty entries (head_version == 0 with files rows) to logical v1
    legacy_entries = conn.execute(text("""
        SELECT e.id, e.owner_id, e.created_by_credential_id, e.created_by_auth_type, e.created_at
        FROM entries e
        WHERE COALESCE(e.head_version, 0) = 0
          AND EXISTS (SELECT 1 FROM files f WHERE f.entry_id = e.id)
          AND NOT EXISTS (
              SELECT 1 FROM entry_revisions r WHERE r.entry_id = e.id AND r.version = 1
          )
    """)).fetchall()

    resolved_data_dir = Path(data_dir).resolve() if data_dir is not None else None
    for eid, owner_id, cred_id, cred_auth_type, created_at in legacy_entries:
        file_rows = conn.execute(text("""
            SELECT id, path, filename, language, is_binary, is_primary, size, sha256, line_count
            FROM files
            WHERE entry_id = :eid
            ORDER BY COALESCE(path, filename), id
        """), {"eid": eid}).fetchall()
        if not file_rows:
            continue

        members_payload: list[dict] = []
        manifest_items: list[list] = []
        primary_path: str | None = None
        seen_paths: set[str] = set()

        for fid, fpath, fname, lang, is_bin, is_prim, fsize, fsha, flines in file_rows:
            rel_path = (fpath or fname or "").strip().replace("\\", "/").lstrip("/")
            if not rel_path or rel_path in seen_paths:
                continue
            seen_paths.add(rel_path)

            disk_path: Path | None = None
            if resolved_data_dir is not None:
                entry_base = (resolved_data_dir / "default" / str(eid)).resolve()
                candidate = (entry_base / rel_path).resolve()
                try:
                    candidate.relative_to(entry_base)
                    if candidate.is_file():
                        disk_path = candidate
                except ValueError:
                    disk_path = None

            is_missing = 0
            sha_hex = fsha.strip().lower() if isinstance(fsha, str) and len(fsha.strip()) == 64 else ""
            if disk_path is not None:
                if not sha_hex:
                    sha_hex = _compute_file_sha256_streaming(disk_path)
                    conn.execute(
                        text("UPDATE files SET sha256 = :sha WHERE id = :fid"),
                        {"sha": sha_hex, "fid": fid},
                    )
                storage_key = f"legacy:{rel_path}"
            elif resolved_data_dir is not None:
                # Explicitly isolate missing file on disk without fabricating bytes
                is_missing = 1
                if not sha_hex:
                    sha_hex = hashlib.sha256(
                        f"missing:{eid}:{fid}:{rel_path}".encode()
                    ).hexdigest()
                storage_key = f"missing:{fid}"
            else:
                # data_dir not provided during schema init — preserve legacy reference
                if not sha_hex:
                    sha_hex = hashlib.sha256(
                        f"unverified:{eid}:{fid}:{rel_path}".encode()
                    ).hexdigest()
                storage_key = f"legacy:{rel_path}"

            conn.execute(text("""
                INSERT OR IGNORE INTO entry_blobs (entry_id, sha256, storage_key, size, is_missing)
                VALUES (:eid, :sha, :skey, :size, :is_missing)
            """), {
                "eid": eid,
                "sha": sha_hex,
                "skey": storage_key,
                "size": int(fsize or 0),
                "is_missing": is_missing,
            })
            blob_id = conn.execute(
                text("SELECT id FROM entry_blobs WHERE entry_id = :eid AND sha256 = :sha"),
                {"eid": eid, "sha": sha_hex},
            ).scalar()

            if is_prim and primary_path is None:
                primary_path = rel_path

            members_payload.append({
                "path": rel_path,
                "blob_id": blob_id,
                "file_id": fid,
                "filename": fname or Path(rel_path).name,
                "language": lang,
                "size": int(fsize or 0),
                "sha256": sha_hex,
                "line_count": flines,
                "is_binary": int(bool(is_bin)),
                "is_primary": int(bool(is_prim)),
            })
            manifest_items.append([rel_path, sha_hex, bool(is_prim)])

        if not members_payload:
            continue

        manifest_items.sort(key=lambda item: item[0])
        manifest_sha = hashlib.sha256(
            json.dumps(manifest_items, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()

        conn.execute(text("""
            INSERT INTO entry_revisions (
                entry_id, version, parent_version, primary_path, manifest_sha256,
                created_at, created_by, credential_id, credential_auth_type, change_summary
            ) VALUES (
                :eid, 1, NULL, :primary_path, :manifest_sha,
                COALESCE(:created_at, CURRENT_TIMESTAMP), :created_by, :cred_id, :cred_auth_type,
                'initial migration'
            )
        """), {
            "eid": eid,
            "primary_path": primary_path,
            "manifest_sha": manifest_sha,
            "created_at": created_at,
            "created_by": owner_id,
            "cred_id": cred_id,
            "cred_auth_type": cred_auth_type,
        })
        rev_id = conn.execute(
            text("SELECT id FROM entry_revisions WHERE entry_id = :eid AND version = 1"),
            {"eid": eid},
        ).scalar()

        for m in members_payload:
            conn.execute(text("""
                INSERT OR IGNORE INTO revision_members (
                    revision_id, path, blob_id, file_id, filename, language,
                    size, sha256, line_count, is_binary, is_primary
                ) VALUES (
                    :rev_id, :path, :blob_id, :file_id, :filename, :language,
                    :size, :sha256, :line_count, :is_binary, :is_primary
                )
            """), {"rev_id": rev_id, **m})

        conn.execute(
            text("UPDATE entries SET head_version = 1 WHERE id = :eid"),
            {"eid": eid},
        )

    conn.commit()
    logger.info("Migration: ensured G16 revision/blob schema (migrated %d entries)", len(legacy_entries))


def _ensure_g16_thread_schema(conn) -> None:
    """Idempotently ensure G16 Phase C1 thread/event tables, indexes, and version-pin columns."""
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS entry_threads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id INTEGER NOT NULL REFERENCES entries(id),
            audience_generation INTEGER NOT NULL DEFAULT 1,
            target_version INTEGER NOT NULL,
            anchor_type VARCHAR(32) NOT NULL,
            file_path VARCHAR(500) DEFAULT NULL,
            file_sha256 VARCHAR(64) DEFAULT NULL,
            anchor_payload_json TEXT DEFAULT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'open',
            created_by INTEGER DEFAULT NULL,
            created_by_auth_type VARCHAR(32) DEFAULT NULL,
            created_by_credential_id INTEGER DEFAULT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            resolved_at DATETIME DEFAULT NULL,
            resolved_by INTEGER DEFAULT NULL,
            latest_event_id INTEGER DEFAULT NULL,
            event_count INTEGER NOT NULL DEFAULT 0
        )
    """))
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_entry_threads_entry_gen_status "
            "ON entry_threads(entry_id, audience_generation, status)"
        )
    )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_entry_threads_entry_latest_event "
            "ON entry_threads(entry_id, latest_event_id)"
        )
    )

    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS thread_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id INTEGER NOT NULL REFERENCES entry_threads(id),
            entry_id INTEGER NOT NULL REFERENCES entries(id),
            audience_generation INTEGER NOT NULL DEFAULT 1,
            event_type VARCHAR(16) NOT NULL,
            body TEXT NOT NULL DEFAULT '',
            body_safe TEXT NOT NULL DEFAULT '',
            created_by INTEGER DEFAULT NULL,
            created_by_auth_type VARCHAR(32) DEFAULT NULL,
            created_by_credential_id INTEGER DEFAULT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            idempotency_key VARCHAR(128) DEFAULT NULL,
            request_hash VARCHAR(64) DEFAULT NULL,
            referenced_version INTEGER DEFAULT NULL,
            attachment_ref VARCHAR(500) DEFAULT NULL
        )
    """))
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_thread_events_thread_id "
            "ON thread_events(thread_id, id)"
        )
    )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_thread_events_entry_gen_id "
            "ON thread_events(entry_id, audience_generation, id)"
        )
    )
    conn.execute(text("DROP INDEX IF EXISTS uq_thread_events_entry_idem"))
    conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_thread_events_entry_gen_actor_idem "
            "ON thread_events(entry_id, audience_generation, COALESCE(created_by, -1), idempotency_key) "
            "WHERE idempotency_key IS NOT NULL"
        )
    )

    for table, column, col_type in (
        ("entry_shares", "pinned_version", "INTEGER"),
        ("download_sessions", "locked_version", "INTEGER"),
    ):
        has_table = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name=:t"),
            {"t": table},
        ).first()
        if not has_table:
            continue
        cols = {
            row[1]
            for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
        }
        if column not in cols:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}"))
            logger.info("Migration (G16-C1): added %s.%s", table, column)

    conn.commit()
    logger.info("Migration: ensured G16 thread/event schema")


def migrate_g16_revisions(engine: Engine, data_dir: Path | None = None) -> None:
    """Public re-entrant entrypoint for G16 schema and v1 legacy migration."""
    with engine.connect() as conn:
        _ensure_g16_revision_schema(conn, data_dir=data_dir)
        _ensure_g16_thread_schema(conn)


def _ensure_download_sessions_table(conn) -> None:
    """Idempotently ensure download_sessions table and indexes exist."""
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS download_sessions (
            id INTEGER PRIMARY KEY,
            entry_id INTEGER NOT NULL REFERENCES entries(id),
            created_by INTEGER REFERENCES users(id),
            credential_id INTEGER,
            credential_auth_type VARCHAR(32),
            token_prefix VARCHAR(24) NOT NULL,
            token_hash VARCHAR(64) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'active',
            max_requests INTEGER NOT NULL DEFAULT 20,
            request_count INTEGER NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at DATETIME NOT NULL,
            last_used_at DATETIME DEFAULT NULL,
            revoked_at DATETIME DEFAULT NULL
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_download_sessions_entry_id
        ON download_sessions(entry_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_download_sessions_created_by
        ON download_sessions(created_by)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_download_sessions_token_prefix
        ON download_sessions(token_prefix)
    """))
    conn.execute(text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ix_download_sessions_token_hash
        ON download_sessions(token_hash)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_download_sessions_status
        ON download_sessions(status)
    """))
    conn.commit()
    logger.info("Migration: ensured download_sessions table and indexes")


def _ensure_oauth_grant_governance_columns(conn) -> None:
    """Idempotently add G4 credential governance columns to oauth_grants."""
    grant_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(oauth_grants)"))}
    for col, ddl in (
        ("display_label", "VARCHAR(128) DEFAULT NULL"),
        ("agent_key", "VARCHAR(64) DEFAULT NULL"),
        ("client_type", "VARCHAR(64) DEFAULT NULL"),
        ("notes", "TEXT DEFAULT NULL"),
        ("default_team_id", "INTEGER DEFAULT NULL"),
        ("default_visibility", "VARCHAR(16) DEFAULT NULL"),
        ("delete_policy", "VARCHAR(16) NOT NULL DEFAULT 'any'"),
        ("last_used_at", "DATETIME DEFAULT NULL"),
        ("last_tool_name", "VARCHAR(128) DEFAULT NULL"),
    ):
        if col not in grant_columns:
            conn.execute(text(f"ALTER TABLE oauth_grants ADD COLUMN {col} {ddl}"))
            logger.info("Migration: added %s column to oauth_grants", col)
    existing_sql = conn.execute(
        text(
            "SELECT sql FROM sqlite_master "
            "WHERE type='index' AND name='ux_oauth_grants_user_agent_key'"
        )
    ).scalar()
    if existing_sql and "revoked_at" not in existing_sql.lower():
        conn.execute(text("DROP INDEX IF EXISTS ux_oauth_grants_user_agent_key"))
    conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_oauth_grants_user_agent_key "
            "ON oauth_grants(user_id, agent_key) "
            "WHERE agent_key IS NOT NULL AND revoked_at IS NULL"
        )
    )


def _ensure_g4_origin_schema(conn) -> None:
    """Idempotently ensure G4 credential governance, entry provenance, and audit tables."""
    # 1. Credential governance columns on api_keys
    apikey_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(api_keys)"))}
    for col, ddl in (
        ("display_label", "VARCHAR(128) DEFAULT NULL"),
        ("agent_key", "VARCHAR(64) DEFAULT NULL"),
        ("client_type", "VARCHAR(64) DEFAULT NULL"),
        ("notes", "TEXT DEFAULT NULL"),
        ("default_team_id", "INTEGER DEFAULT NULL"),
        ("default_visibility", "VARCHAR(16) DEFAULT NULL"),
        ("delete_policy", "VARCHAR(16) NOT NULL DEFAULT 'any'"),
        ("last_used_at", "DATETIME DEFAULT NULL"),
        ("last_tool_name", "VARCHAR(128) DEFAULT NULL"),
    ):
        if col not in apikey_columns:
            conn.execute(text(f"ALTER TABLE api_keys ADD COLUMN {col} {ddl}"))
            logger.info("Migration: added %s column to api_keys", col)

    # 2. Unforgeable provenance & isolated declared context columns on entries
    entry_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(entries)"))}
    for col, ddl in (
        ("created_by_auth_type", "VARCHAR(32) DEFAULT NULL"),
        ("created_by_credential_id", "INTEGER DEFAULT NULL"),
        ("created_by_snapshot", "JSON DEFAULT NULL"),
        ("updated_by_auth_type", "VARCHAR(32) DEFAULT NULL"),
        ("updated_by_credential_id", "INTEGER DEFAULT NULL"),
        ("updated_by_snapshot", "JSON DEFAULT NULL"),
        ("declared_context", "JSON DEFAULT NULL"),
        ("idempotency_fingerprint", "VARCHAR(64) DEFAULT NULL"),
    ):
        if col not in entry_columns:
            conn.execute(text(f"ALTER TABLE entries ADD COLUMN {col} {ddl}"))
            logger.info("Migration: added %s column to entries", col)

    # 3. Independent audit event table (no SQL FKs so history survives deletion/revocation)
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS entry_audit_events (
            id INTEGER PRIMARY KEY,
            entry_id INTEGER,
            entry_slug VARCHAR(128),
            team_id INTEGER,
            owner_user_id INTEGER,
            action VARCHAR(32) NOT NULL,
            actor_user_id INTEGER,
            actor_auth_type VARCHAR(32),
            actor_credential_id INTEGER,
            actor_snapshot JSON DEFAULT NULL,
            mcp_tool_name VARCHAR(128),
            request_id VARCHAR(128),
            declared_session_ref VARCHAR(256),
            diff_summary JSON DEFAULT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_entry_audit_events_entry_id
        ON entry_audit_events(entry_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_entry_audit_events_entry_slug
        ON entry_audit_events(entry_slug)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_entry_audit_events_owner_user_id
        ON entry_audit_events(owner_user_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_entry_audit_events_actor_user_id
        ON entry_audit_events(actor_user_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_entry_audit_events_actor_credential
        ON entry_audit_events(actor_auth_type, actor_credential_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_entry_audit_events_created_at
        ON entry_audit_events(created_at)
    """))

    # 4. Upgrade oauth_grants if table already exists (even when oauth_enabled=False)
    has_oauth_grants = (
        conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='oauth_grants'")
        ).scalar()
        is not None
    )
    if has_oauth_grants:
        _ensure_oauth_grant_governance_columns(conn)

    # 5. Monotonic ID watermarks (prevents Entry/ApiKey ID reuse after deletion,
    # including on legacy SQLite databases created before AUTOINCREMENT).
    _ensure_id_sequences_table(conn)

    conn.commit()
    logger.info("Migration: ensured G4 origin provenance and credential governance schema")


def _ensure_oauth_tables(conn) -> None:
    """Create OAuth AS tables and indexes without SQL foreign keys (D1/BDD-28)."""
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS oauth_clients (
            id INTEGER PRIMARY KEY,
            client_id VARCHAR(128) NOT NULL,
            client_name VARCHAR(200) NOT NULL,
            client_secret_hash VARCHAR(128),
            redirect_uris JSON NOT NULL,
            grant_types JSON NOT NULL,
            response_types JSON NOT NULL,
            token_endpoint_auth_method VARCHAR(64) NOT NULL DEFAULT 'none',
            scope VARCHAR(500) NOT NULL DEFAULT 'read write',
            user_id INTEGER,
            is_active BOOLEAN NOT NULL DEFAULT 1,
            revoked_at DATETIME,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ix_oauth_clients_client_id
        ON oauth_clients(client_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_clients_user_id
        ON oauth_clients(user_id)
    """))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS oauth_grants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            client_id VARCHAR(128) NOT NULL,
            scopes TEXT,
            display_label VARCHAR(128) DEFAULT NULL,
            agent_key VARCHAR(64) DEFAULT NULL,
            client_type VARCHAR(64) DEFAULT NULL,
            notes TEXT DEFAULT NULL,
            default_team_id INTEGER DEFAULT NULL,
            default_visibility VARCHAR(16) DEFAULT NULL,
            delete_policy VARCHAR(16) NOT NULL DEFAULT 'any',
            last_used_at DATETIME DEFAULT NULL,
            last_tool_name VARCHAR(128) DEFAULT NULL,
            expires_at DATETIME,
            revoked_at DATETIME,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_grants_user_id ON oauth_grants(user_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_grants_client_id ON oauth_grants(client_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_oauth_grants_user_client
        ON oauth_grants(user_id, client_id)
    """))
    _ensure_oauth_grant_governance_columns(conn)
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS oauth_tokens (
            id INTEGER PRIMARY KEY,
            grant_id INTEGER,
            user_id INTEGER,
            client_id VARCHAR(128),
            token_hash VARCHAR(64) NOT NULL,
            token_type VARCHAR(32) NOT NULL DEFAULT 'access',
            scope TEXT,
            parent_token_id INTEGER,
            expires_at DATETIME,
            revoked_at DATETIME,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ix_oauth_tokens_token_hash
        ON oauth_tokens(token_hash)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_tokens_grant_id ON oauth_tokens(grant_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_tokens_user_id ON oauth_tokens(user_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_tokens_client_id ON oauth_tokens(client_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_tokens_parent_token_id
        ON oauth_tokens(parent_token_id)
    """))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS oauth_consent_pending (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            client_id VARCHAR(128) NOT NULL,
            redirect_uri VARCHAR(2000) NOT NULL,
            scope VARCHAR(500) NOT NULL DEFAULT '',
            state VARCHAR(500),
            code_challenge VARCHAR(256),
            code_challenge_method VARCHAR(16),
            csrf_token_hash VARCHAR(64) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'pending',
            auth_code_hash VARCHAR(64),
            grant_id INTEGER,
            code_used_at DATETIME,
            expires_at DATETIME NOT NULL,
            consumed_at DATETIME,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    conn.execute(text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ix_oauth_consent_pending_csrf_token_hash
        ON oauth_consent_pending(csrf_token_hash)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_consent_pending_user_id
        ON oauth_consent_pending(user_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_consent_pending_client_id
        ON oauth_consent_pending(client_id)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_consent_pending_auth_code_hash
        ON oauth_consent_pending(auth_code_hash)
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_oauth_consent_pending_grant_id
        ON oauth_consent_pending(grant_id)
    """))
    oauth_token_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(oauth_tokens)"))}
    if "resource" not in oauth_token_cols:
        conn.execute(text("ALTER TABLE oauth_tokens ADD COLUMN resource VARCHAR(2000) DEFAULT NULL"))
    oauth_pending_cols = {
        row[1] for row in conn.execute(text("PRAGMA table_info(oauth_consent_pending)"))
    }
    if "resource" not in oauth_pending_cols:
        conn.execute(
            text("ALTER TABLE oauth_consent_pending ADD COLUMN resource VARCHAR(2000) DEFAULT NULL")
        )
    conn.commit()
    logger.info("Migration: ensured OAuth AS tables")


FTS_VERSION = 4  # v4 = consistent primary token stream + trailing version aliases


def _get_user_version(conn) -> int:
    result = conn.execute(text("PRAGMA user_version")).scalar()
    return result or 0


def _set_user_version(conn, version: int) -> None:
    conn.execute(text(f"PRAGMA user_version = {version}"))


def check_schema(engine: Engine) -> None:
    """Compare actual DB columns against SQLModel metadata expectations.

    Raises SchemaMismatchError if any expected columns are missing.

    Implementation notes:
    - Queries sqlite_master first to get existing table names
    - Skips tables not yet created (handled by create_all)
    - Skips virtual/FTS tables (not in SQLModel.metadata)
    - For each existing table: PRAGMA table_info vs model columns
    """
    missing_columns: dict[str, list[str]] = {}

    with engine.connect() as conn:
        existing_tables = {
            row[0]
            for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
        }

        for table_name, table in SQLModel.metadata.tables.items():
            if table_name not in existing_tables:
                continue

            actual_columns = {
                row[1] for row in conn.execute(text(f"PRAGMA table_info({table_name})"))
            }
            expected_columns = set(table.columns.keys())
            missing = sorted(col for col in expected_columns if col not in actual_columns)
            if missing:
                missing_columns[table_name] = missing

    if missing_columns:
        raise SchemaMismatchError(missing_columns)


def init_db(
    db_path: Path | str,
    run_migrations: bool = False,
    oauth_enabled: bool = False,
    data_dir: Path | None = None,
) -> Engine:
    """Initialize the database with proper settings.

    Creates tables if they don't exist and sets up FTS5 virtual table
    for full-text search.

    Args:
        db_path: Path to SQLite database file
        run_migrations: If True, run schema migrations (Server startup only)
        oauth_enabled: If True, include OAuth AS tables during initialization
        data_dir: Optional data directory for legacy file sha256 backfill

    Returns:
        Configured SQLAlchemy Engine
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # Create engine with SQLite pragmas
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        echo=False,
    )

    # Apply pragmas
    expected_journal = _journal_mode().lower()
    with engine.connect() as conn:
        for pragma, value in _default_pragmas().items():
            conn.execute(text(f"PRAGMA {pragma} = {value}"))

        # Verify journal mode matches configuration
        result = conn.execute(text("PRAGMA journal_mode"))
        journal_mode = result.scalar()
        if journal_mode != expected_journal:
            logger.warning(
                "Journal mode not enabled (expected: %s, current: %s)",
                expected_journal,
                journal_mode,
            )

    # Ensure models are registered before create_all
    from recteon import models as _models  # noqa: F401

    # Create tables (skip OAuth AS tables when OAuth is disabled)
    if oauth_enabled:
        SQLModel.metadata.create_all(engine)
    else:
        non_oauth_tables = [
            table
            for name, table in SQLModel.metadata.tables.items()
            if name not in OAUTH_TABLES
        ]
        SQLModel.metadata.create_all(engine, tables=non_oauth_tables)

    # Run migrations (must be after create_all so users table exists)
    if run_migrations:
        _run_migrations(engine, oauth_enabled=oauth_enabled, data_dir=data_dir)

    # Setup indexes (always run, idempotent)
    _setup_indexes(engine)

    # Setup FTS5
    setup_fts5(engine)

    logger.info(f"Database initialized: {db_path}")
    return engine


def _setup_indexes(engine: Engine) -> None:
    """Setup indexes that must always exist, regardless of migration flag.

    create_all() creates tables from SQLModel metadata but does not create
    partial unique indexes. This function ensures they exist.
    """
    with engine.connect() as conn:
        indexes = {
            row[0]
            for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='index'"))
        }

        if "idx_entries_idempotency_key" not in indexes:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX idx_entries_idempotency_key ON entries(idempotency_key) "
                    "WHERE idempotency_key IS NOT NULL"
                )
            )
            conn.commit()
            logger.info("Setup: added unique index on entries.idempotency_key")

        # Partial unique index: at most one live (non-tombstone-bound) star per
        # (entry_id, user_id). Duplicate concurrent stars hit IntegrityError and
        # are handled idempotently by StarService; tombstone-bound rows coexist.
        if "ux_live_star" not in indexes:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX ux_live_star ON entry_stars(entry_id, user_id) "
                    "WHERE tombstone_id IS NULL"
                )
            )
            conn.commit()
            logger.info("Setup: added partial unique index ux_live_star on entry_stars")

        # G4: per-user uniqueness of non-null agent_key on api_keys
        if "ux_api_keys_user_agent_key" not in indexes:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX ux_api_keys_user_agent_key "
                    "ON api_keys(user_id, agent_key) "
                    "WHERE agent_key IS NOT NULL"
                )
            )
            conn.commit()
            logger.info("Setup: added partial unique index ux_api_keys_user_agent_key on api_keys")

        # G4: per-user uniqueness of non-null agent_key on active oauth_grants
        has_oauth_grants = (
            conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name='oauth_grants'")
            ).scalar()
            is not None
        )
        if has_oauth_grants:
            existing_sql = conn.execute(
                text(
                    "SELECT sql FROM sqlite_master "
                    "WHERE type='index' AND name='ux_oauth_grants_user_agent_key'"
                )
            ).scalar()
            if existing_sql and "revoked_at" not in existing_sql.lower():
                conn.execute(text("DROP INDEX IF EXISTS ux_oauth_grants_user_agent_key"))
                indexes.discard("ux_oauth_grants_user_agent_key")
        if has_oauth_grants and "ux_oauth_grants_user_agent_key" not in indexes:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX ux_oauth_grants_user_agent_key "
                    "ON oauth_grants(user_id, agent_key) "
                    "WHERE agent_key IS NOT NULL AND revoked_at IS NULL"
                )
            )
            conn.commit()
            logger.info(
                "Setup: added partial unique index ux_oauth_grants_user_agent_key on oauth_grants"
            )

        # G15-T102: ensure download_sessions indexes exist even when run_migrations=False
        has_download_sessions = (
            conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name='download_sessions'")
            ).scalar()
            is not None
        )
        if has_download_sessions:
            for idx_sql in (
                "CREATE INDEX IF NOT EXISTS ix_download_sessions_entry_id ON download_sessions(entry_id)",
                "CREATE INDEX IF NOT EXISTS ix_download_sessions_created_by ON download_sessions(created_by)",
                "CREATE INDEX IF NOT EXISTS ix_download_sessions_token_prefix ON download_sessions(token_prefix)",
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_download_sessions_token_hash ON download_sessions(token_hash)",
                "CREATE INDEX IF NOT EXISTS ix_download_sessions_status ON download_sessions(status)",
            ):
                conn.execute(text(idx_sql))
            conn.commit()

        # G16: ensure entry_uid unique index and revision table indexes exist
        entry_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(entries)"))}
        if "entry_uid" in entry_cols and "ix_entries_entry_uid" not in indexes:
            conn.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS ix_entries_entry_uid ON entries(entry_uid)")
            )
            conn.commit()
        for tbl, idx_sqls in (
            (
                "entry_blobs",
                ("CREATE INDEX IF NOT EXISTS ix_entry_blobs_entry_id ON entry_blobs(entry_id)",),
            ),
            (
                "entry_revisions",
                ("CREATE INDEX IF NOT EXISTS ix_entry_revisions_entry_id ON entry_revisions(entry_id)",),
            ),
            (
                "revision_members",
                (
                    "CREATE INDEX IF NOT EXISTS ix_revision_members_revision_id ON revision_members(revision_id)",
                    "CREATE INDEX IF NOT EXISTS ix_revision_members_blob_id ON revision_members(blob_id)",
                    "CREATE INDEX IF NOT EXISTS ix_revision_members_file_id ON revision_members(file_id)",
                ),
            ),
        ):
            has_tbl = (
                conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table' AND name=:t"),
                    {"t": tbl},
                ).scalar()
                is not None
            )
            if has_tbl:
                for sql in idx_sqls:
                    conn.execute(text(sql))
                conn.commit()


_MONOTONIC_TABLES = frozenset({"entries", "api_keys", "users", "teams"})


def _table_exists(conn, table_name: str) -> bool:
    return (
        conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name=:name"),
            {"name": table_name},
        ).scalar()
        is not None
    )


def _compute_table_high_water(conn, table_name: str) -> int:
    """Compute highest live or historically referenced ID for entries/api_keys."""
    candidates: list[int] = [0]

    def _collect(sql: str) -> None:
        val = conn.execute(text(sql)).scalar()
        if val is not None:
            candidates.append(int(val))

    if _table_exists(conn, "id_sequences"):
        val = conn.execute(
            text("SELECT last_id FROM id_sequences WHERE table_name = :t"),
            {"t": table_name},
        ).scalar()
        if val is not None:
            candidates.append(int(val))

    if _table_exists(conn, "sqlite_sequence"):
        val = conn.execute(
            text("SELECT seq FROM sqlite_sequence WHERE name = :t"),
            {"t": table_name},
        ).scalar()
        if val is not None:
            candidates.append(int(val))

    if table_name == "entries":
        if _table_exists(conn, "entries"):
            _collect("SELECT COALESCE(MAX(id), 0) FROM entries")
        if _table_exists(conn, "entry_audit_events"):
            _collect("SELECT COALESCE(MAX(entry_id), 0) FROM entry_audit_events")
        if _table_exists(conn, "entry_tombstones"):
            _collect("SELECT COALESCE(MAX(entry_id), 0) FROM entry_tombstones")
        if _table_exists(conn, "entry_stars"):
            _collect("SELECT COALESCE(MAX(entry_id), 0) FROM entry_stars")
    elif table_name == "api_keys":
        if _table_exists(conn, "api_keys"):
            _collect("SELECT COALESCE(MAX(id), 0) FROM api_keys")
        if _table_exists(conn, "entries"):
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(entries)"))}
            if "created_by_credential_id" in cols and "created_by_auth_type" in cols:
                _collect(
                    "SELECT COALESCE(MAX(created_by_credential_id), 0) FROM entries "
                    "WHERE created_by_auth_type = 'api_key'"
                )
            if "updated_by_credential_id" in cols and "updated_by_auth_type" in cols:
                _collect(
                    "SELECT COALESCE(MAX(updated_by_credential_id), 0) FROM entries "
                    "WHERE updated_by_auth_type = 'api_key'"
                )
        if _table_exists(conn, "entry_audit_events"):
            _collect(
                "SELECT COALESCE(MAX(actor_credential_id), 0) FROM entry_audit_events "
                "WHERE actor_auth_type = 'api_key'"
            )
    elif table_name == "users":
        if _table_exists(conn, "users"):
            _collect("SELECT COALESCE(MAX(id), 0) FROM users")
        if _table_exists(conn, "entries"):
            _collect("SELECT COALESCE(MAX(owner_id), 0) FROM entries")
        if _table_exists(conn, "entry_audit_events"):
            _collect("SELECT COALESCE(MAX(owner_user_id), 0) FROM entry_audit_events")
            _collect("SELECT COALESCE(MAX(actor_user_id), 0) FROM entry_audit_events")
        if _table_exists(conn, "api_keys"):
            _collect("SELECT COALESCE(MAX(user_id), 0) FROM api_keys")
        if _table_exists(conn, "oauth_grants"):
            _collect("SELECT COALESCE(MAX(user_id), 0) FROM oauth_grants")
        if _table_exists(conn, "oauth_tokens"):
            _collect("SELECT COALESCE(MAX(user_id), 0) FROM oauth_tokens")
        if _table_exists(conn, "oauth_consent_pending"):
            _collect("SELECT COALESCE(MAX(user_id), 0) FROM oauth_consent_pending")
        if _table_exists(conn, "teams"):
            _collect("SELECT COALESCE(MAX(owner_id), 0) FROM teams")
        if _table_exists(conn, "team_members"):
            _collect("SELECT COALESCE(MAX(user_id), 0) FROM team_members")
    elif table_name == "teams":
        if _table_exists(conn, "teams"):
            _collect("SELECT COALESCE(MAX(id), 0) FROM teams")
        if _table_exists(conn, "entries"):
            _collect("SELECT COALESCE(MAX(team_id), 0) FROM entries")
        if _table_exists(conn, "entry_audit_events"):
            _collect("SELECT COALESCE(MAX(team_id), 0) FROM entry_audit_events")
        if _table_exists(conn, "team_members"):
            _collect("SELECT COALESCE(MAX(team_id), 0) FROM team_members")
        if _table_exists(conn, "entry_team_shares"):
            _collect("SELECT COALESCE(MAX(team_id), 0) FROM entry_team_shares")
        if _table_exists(conn, "api_keys"):
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(api_keys)"))}
            if "default_team_id" in cols:
                _collect("SELECT COALESCE(MAX(default_team_id), 0) FROM api_keys")
        if _table_exists(conn, "oauth_grants"):
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(oauth_grants)"))}
            if "default_team_id" in cols:
                _collect("SELECT COALESCE(MAX(default_team_id), 0) FROM oauth_grants")

    return max(candidates)


def _ensure_id_sequences_table(conn) -> None:
    """Create and seed monotonic ID watermarks for entries and api_keys."""
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS id_sequences (
                table_name VARCHAR(64) PRIMARY KEY,
                last_id INTEGER NOT NULL DEFAULT 0
            )
            """
        )
    )
    for table_name in sorted(_MONOTONIC_TABLES):
        high_water = _compute_table_high_water(conn, table_name)
        conn.execute(
            text(
                """
                INSERT INTO id_sequences (table_name, last_id)
                VALUES (:table_name, :last_id)
                ON CONFLICT(table_name) DO UPDATE SET
                    last_id = MAX(id_sequences.last_id, excluded.last_id)
                """
            ),
            {"table_name": table_name, "last_id": high_water},
        )


def allocate_monotonic_id(session: Session, table_name: str) -> int:
    """Allocate a strictly increasing ID for table_name within the active transaction.

    Guarantees deleted Entry / ApiKey IDs are never reused — on both fresh
    AUTOINCREMENT tables and legacy upgraded SQLite databases without AUTOINCREMENT.
    """
    if table_name not in _MONOTONIC_TABLES:
        raise ValueError(f"Unsupported monotonic sequence table: {table_name}")

    conn = session.connection()
    if not _table_exists(conn, "id_sequences"):
        _ensure_id_sequences_table(conn)

    high_water = _compute_table_high_water(conn, table_name)
    next_id = high_water + 1
    conn.execute(
        text(
            """
            INSERT INTO id_sequences (table_name, last_id)
            VALUES (:table_name, :next_id)
            ON CONFLICT(table_name) DO UPDATE SET
                last_id = MAX(id_sequences.last_id + 1, excluded.last_id)
            """
        ),
        {"table_name": table_name, "next_id": next_id},
    )
    allocated = conn.execute(
        text("SELECT last_id FROM id_sequences WHERE table_name = :table_name"),
        {"table_name": table_name},
    ).scalar()
    return int(allocated)


def bump_monotonic_watermark(session: Session, table_name: str, min_id: int | None) -> None:
    """Record at least min_id in id_sequences before deleting a row so its ID can never be reused."""
    if min_id is None or table_name not in _MONOTONIC_TABLES:
        return
    conn = session.connection()
    if not _table_exists(conn, "id_sequences"):
        _ensure_id_sequences_table(conn)
    conn.execute(
        text(
            """
            INSERT INTO id_sequences (table_name, last_id)
            VALUES (:table_name, :min_id)
            ON CONFLICT(table_name) DO UPDATE SET
                last_id = MAX(id_sequences.last_id, excluded.last_id)
            """
        ),
        {"table_name": table_name, "min_id": int(min_id)},
    )


def is_agent_key_available(
    session: Session,
    user_id: int,
    agent_key: str,
    *,
    exclude_auth_type: str | None = None,
    exclude_id: int | None = None,
) -> bool:
    """Return True if agent_key is unused for user_id across api_keys and active oauth_grants."""
    from recteon.models import ApiKey, OAuthGrant

    key_stmt = select(ApiKey.id).where(ApiKey.user_id == user_id, ApiKey.agent_key == agent_key)
    if exclude_auth_type == "api_key" and exclude_id is not None:
        key_stmt = key_stmt.where(ApiKey.id != exclude_id)
    if session.exec(key_stmt).first() is not None:
        return False

    has_oauth_grants = (
        session.exec(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='oauth_grants'")
        ).first()
        is not None
    )
    if has_oauth_grants:
        grant_stmt = select(OAuthGrant.id).where(
            OAuthGrant.user_id == user_id,
            OAuthGrant.agent_key == agent_key,
            OAuthGrant.revoked_at.is_(None),
        )
        if exclude_auth_type == "oauth" and exclude_id is not None:
            grant_stmt = grant_stmt.where(OAuthGrant.id != exclude_id)
        if session.exec(grant_stmt).first() is not None:
            return False

    return True


def _fts5_supports_contentless_delete(conn) -> bool:
    """Runtime-probe FTS5 for contentless_delete support.

    sqlite_version_info alone is not reliable here: some hosts (e.g.
    PythonAnywhere) report a modern SQLite version while shipping an FTS5
    build that rejects the contentless_delete option, so we test it
    empirically with a throwaway temp table on the same connection.
    """
    try:
        conn.execute(
            text(
                "CREATE VIRTUAL TABLE temp.fts5_contentless_probe "
                "USING fts5(x, content='', contentless_delete=1)"
            )
        )
        conn.execute(text("DROP TABLE temp.fts5_contentless_probe"))
        return True
    except Exception:
        with contextlib.suppress(Exception):
            conn.rollback()
        return False


def setup_fts5(engine: Engine) -> None:
    """Setup FTS5 virtual table for full-text search.

    Creates the entries_fts virtual table with summary, tags, and content
    columns. Triggers only sync summary/tags; content is managed by the
    application layer (entry_service).

    Support for contentless_delete is probed at runtime (some hosts report a
    modern SQLite version while shipping an FTS5 build without the option).
    When unsupported, the table falls back to a plain (content-storing) FTS5
    table, which supports the same DELETE/UPDATE trigger and app-layer write
    paths.
    """
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='entries_fts'")
        )
        if result.scalar():
            logger.debug("FTS5 table already exists")
            return

        if _fts5_supports_contentless_delete(conn):
            ddl = """
                CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
                    summary,
                    tags,
                    files,
                    slug,
                    content,
                    content='',
                    contentless_delete=1
                )
            """
            mode = "contentless mode, app-layer writes"
        else:
            ddl = """
                CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
                    summary,
                    tags,
                    files,
                    slug,
                    content
                )
            """
            mode = "plain mode (FTS5 without contentless_delete), app-layer writes"

        conn.execute(text(ddl))

        conn.execute(
            text("""
                CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries
                BEGIN
                    DELETE FROM entries_fts WHERE rowid = OLD.id;
                END
            """)
        )

        conn.execute(
            text("""
                CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE OF summary, tags, slug ON entries
                BEGIN
                    DELETE FROM entries_fts WHERE rowid = OLD.id;
                END
            """)
        )

        conn.commit()
        logger.info("FTS5 virtual table and triggers created (%s)", mode)


def get_engine(config_or_path: RecteonConfig | Path | str | None = None) -> Engine:
    """Get or create a database engine.

    This is a convenience function for use in the application.
    For tests, use init_db() directly with a temporary path.

    Args:
        config_or_path: Path to SQLite database file, or RecteonConfig object

    Returns:
        Configured SQLAlchemy Engine
    """
    # Delayed import to avoid circular import
    from recteon.config import RecteonConfig

    if isinstance(config_or_path, RecteonConfig):
        return init_db(config_or_path.db_path, oauth_enabled=config_or_path.oauth.enabled)
    elif config_or_path:
        return init_db(config_or_path)
    else:
        # Default path
        return init_db(RecteonConfig().db_path)


def close_engine(engine: Engine) -> None:
    """Properly close a database engine.

    Ensures all connections are closed and WAL is checkpointed.
    """
    try:
        # Checkpoint WAL before closing
        with engine.connect() as conn:
            conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    except Exception as e:
        logger.warning(f"WAL checkpoint failed: {e}")
    finally:
        engine.dispose()
        logger.debug("Database engine disposed")


def search_entries(session: Session, query: str, limit: int = 100) -> list[int]:
    """Search entries using FTS5.

    Args:
        session: Database session
        query: Search query
        limit: Maximum results

    Returns:
        List of entry IDs matching the query
    """
    from recteon.text_utils import build_fts5_match_expression, parse_search_terms

    terms = parse_search_terms(query)
    exprs = [
        expr
        for term, is_phrase in terms
        if (expr := build_fts5_match_expression(term, is_phrase=is_phrase)) is not None
    ]
    if not exprs:
        return []

    safe_query = " ".join(exprs)

    result = session.exec(
        text(
            """
            SELECT rowid FROM entries_fts
            WHERE entries_fts MATCH :query
            ORDER BY bm25(entries_fts, 10.0, 5.0, 4.0, 8.0, 1.0)
            LIMIT :limit
        """
        ).bindparams(query=safe_query, limit=limit)
    )

    return [row[0] for row in result]


def rebuild_fts_index(engine: Engine, storage: StorageManager | None = None) -> None:
    """Rebuild the FTS5 index from scratch.

    Useful if the FTS index gets out of sync.
    If storage is provided, file content is also indexed.
    """
    from recteon.text_utils import tokenize_for_fts

    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='entries_fts'")
        )
        if not result.scalar():
            logger.warning("FTS5 table does not exist, skipping rebuild")
            return

        try:
            conn.execute(text("DELETE FROM entries_fts"))
        except Exception as e:
            logger.warning(f"Could not delete from entries_fts: {e}")

        with Session(engine) as session:
            from recteon.models import Entry

            entries = session.exec(select(Entry)).all()
            for entry in entries:
                files_text = _aggregate_entry_files(entry.id, session)
                content = _aggregate_entry_content(entry.id, storage, session) if storage else ""
                conn.execute(
                    text(
                        "INSERT INTO entries_fts(rowid, summary, tags, files, slug, content) "
                        "VALUES (:id, :summary, :tags, :files, :slug, :content)"
                    ).bindparams(
                        id=entry.id,
                        summary=tokenize_for_fts(entry.summary),
                        tags=tokenize_for_fts(" ".join(entry.tags or [])),
                        files=tokenize_for_fts(files_text) if files_text else "",
                        slug=tokenize_for_fts(entry.slug),
                        content=tokenize_for_fts(content) if content else "",
                    )
                )

        conn.commit()
        logger.info("FTS5 index rebuilt")


def get_db_stats(engine: Engine) -> dict:
    """Get database statistics.

    Returns:
        Dict with entry count, file count, FTS stats
    """
    with Session(engine) as session:
        entry_count = session.exec(text("SELECT COUNT(*) FROM entries")).scalar()

        file_count = session.exec(text("SELECT COUNT(*) FROM files")).scalar()

        # Get FTS5 stats
        try:
            fts_doc_count = session.exec(text("SELECT COUNT(*) FROM entries_fts")).scalar()
        except Exception:
            fts_doc_count = 0

        # Get database size
        result = session.exec(text("PRAGMA page_count"))
        page_count = result.scalar() or 0
        result = session.exec(text("PRAGMA page_size"))
        page_size = result.scalar() or 0
        db_size = page_count * page_size

        return {
            "entry_count": entry_count,
            "file_count": file_count,
            "fts_doc_count": fts_doc_count,
            "db_size_bytes": db_size,
            "db_size_mb": round(db_size / (1024 * 1024), 2),
        }


def _aggregate_entry_files(entry_id: int, session: Session) -> str:
    """Aggregate filenames and relative paths for all files (including binary) in an entry."""
    from recteon.models import File

    files = session.exec(select(File).where(File.entry_id == entry_id)).all()
    parts: list[str] = []
    for f in files:
        if f.path:
            parts.append(f.path)
        if f.filename and f.filename != f.path:
            parts.append(f.filename)
    return " ".join(parts)


def _aggregate_entry_content(entry_id: int, storage: StorageManager, session: Session) -> str:
    """Aggregate text file content for an entry, with truncation."""
    from recteon.models import File

    files = session.exec(select(File).where(File.entry_id == entry_id, ~File.is_binary)).all()

    content_parts: list[str] = []
    total_len = 0

    for f in files:
        try:
            disk_path = storage.get_disk_path(entry_id, f.filename, f.path)
            if disk_path and disk_path.exists():
                raw = disk_path.read_bytes()
                text_content = raw.decode("utf-8", errors="replace")[:FTS_CONTENT_TRUNCATE]
                if total_len + len(text_content) > FTS_CONTENT_MAX_PER_ENTRY:
                    remaining = FTS_CONTENT_MAX_PER_ENTRY - total_len
                    if remaining > 0:
                        content_parts.append(text_content[:remaining])
                    break
                content_parts.append(text_content)
                total_len += len(text_content)
        except Exception:
            continue

    return " ".join(content_parts)


def backfill_fts_content(engine: Engine, storage: StorageManager) -> None:
    """Backfill FTS content column for existing entries (idempotent).

    Called from application startup after StorageManager is available.
    Uses PRAGMA user_version to track FTS format version — only rebuilds
    when version mismatches or content is incomplete.
    """
    from recteon.text_utils import tokenize_for_fts

    with Session(engine) as session:
        from recteon.models import Entry

        entry_count = session.exec(text("SELECT COUNT(*) FROM entries")).scalar()
        if entry_count == 0:
            return

        current_version = _get_user_version(session)
        fts_doc_count = session.exec(text("SELECT COUNT(*) FROM entries_fts")).scalar() or 0

        if current_version >= FTS_VERSION and fts_doc_count >= entry_count:
            logger.debug("FTS content already backfilled (version %d)", current_version)
            return

        session.exec(text("DELETE FROM entries_fts"))
        _set_user_version(session, FTS_VERSION)

        entries = session.exec(select(Entry)).all()
        for entry in entries:
            files_text = _aggregate_entry_files(entry.id, session)
            content = _aggregate_entry_content(entry.id, storage, session)
            session.exec(
                text(
                    "INSERT INTO entries_fts(rowid, summary, tags, files, slug, content) "
                    "VALUES (:id, :summary, :tags, :files, :slug, :content)"
                ).bindparams(
                    id=entry.id,
                    summary=tokenize_for_fts(entry.summary),
                    tags=tokenize_for_fts(" ".join(entry.tags or [])),
                    files=tokenize_for_fts(files_text),
                    slug=tokenize_for_fts(entry.slug),
                    content=tokenize_for_fts(content),
                )
            )

        session.commit()
        logger.info(f"Backfilled FTS content for {len(entries)} entries (version {FTS_VERSION})")


def backfill_archive_delete_at(engine: Engine, retention_days: int) -> None:
    """Backfill archive_delete_at for legacy archived entries (idempotent).

    Legacy archived entries (created before the star-lifecycle feature) get their
    deletion deadline set from the launch date (first run), so they are not
    deleted retroactively. Data-idempotent: re-running only touches rows where
    archive_delete_at IS NULL, and never touches PRAGMA user_version (FTS owns it).
    """
    if retention_days <= 0:
        return

    from sqlalchemy import update as sa_update

    from recteon.models import Entry, EntryStatus

    launch_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    deadline = launch_naive + timedelta(days=retention_days)

    with Session(engine) as session:
        result = session.exec(
            sa_update(Entry)
            .where(Entry.status == EntryStatus.ARCHIVED, Entry.archive_delete_at.is_(None))
            .values(archive_delete_at=deadline)
        )
        updated = result.rowcount or 0
        session.commit()

    if updated:
        logger.info(
            f"Backfilled archive_delete_at for {updated} legacy archived entries "
            f"(deadline {deadline})"
        )


# Event listeners for debugging (optional)


@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_conn, connection_record):
    """Set SQLite pragmas on each new connection.

    All connection-level pragmas (busy_timeout, synchronous, etc.) must be
    applied here because NullPool creates a fresh connection per request.
    journal_mode is file-level (persistent), but also set here for safety
    and to honor RECTEON_DATABASE__JOURNAL_MODE overrides.
    """
    cursor = dbapi_conn.cursor()
    for pragma, value in _default_pragmas().items():
        cursor.execute(f"PRAGMA {pragma} = {value}")
    cursor.close()
