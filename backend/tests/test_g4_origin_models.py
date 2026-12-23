"""Unit tests for G4 credential governance metadata, entry provenance, and audit events."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from recteon.database import check_schema, init_db, is_agent_key_available
from recteon.models import (
    AUDIT_ACTION_VALUES,
    CREDENTIAL_DELETE_POLICY_VALUES,
    CREDENTIAL_VISIBILITY_VALUES,
    ApiKey,
    Entry,
    EntryAuditEvent,
    OAuthGrant,
    User,
)

EXPECTED_CREDENTIAL_COLS = {
    "display_label",
    "agent_key",
    "client_type",
    "notes",
    "default_team_id",
    "default_visibility",
    "delete_policy",
    "last_used_at",
    "last_tool_name",
}

EXPECTED_ENTRY_ORIGIN_COLS = {
    "created_by_auth_type",
    "created_by_credential_id",
    "created_by_snapshot",
    "updated_by_auth_type",
    "updated_by_credential_id",
    "updated_by_snapshot",
    "declared_context",
}

EXPECTED_AUDIT_COLS = {
    "id",
    "entry_id",
    "entry_slug",
    "team_id",
    "owner_user_id",
    "action",
    "actor_user_id",
    "actor_auth_type",
    "actor_credential_id",
    "actor_snapshot",
    "mcp_tool_name",
    "request_id",
    "declared_session_ref",
    "diff_summary",
    "created_at",
}

EXPECTED_AUDIT_INDEXES = {
    "idx_entry_audit_events_entry_id",
    "idx_entry_audit_events_entry_slug",
    "idx_entry_audit_events_owner_user_id",
    "idx_entry_audit_events_actor_user_id",
    "idx_entry_audit_events_actor_credential",
    "idx_entry_audit_events_created_at",
}


def _table_columns(engine, table_name: str) -> set[str]:
    with engine.connect() as conn:
        return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table_name})"))}


def _index_names(engine) -> set[str]:
    with engine.connect() as conn:
        return {
            row[0]
            for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='index'"))
        }


def _create_legacy_db(db_path: Path) -> None:
    """Create a pre-G4 SQLite DB missing governance, provenance, and audit schema."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                display_name TEXT DEFAULT NULL,
                password_hash TEXT NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT 1,
                is_admin BOOLEAN NOT NULL DEFAULT 0,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE api_keys (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                name TEXT NOT NULL,
                key_prefix TEXT NOT NULL,
                key_hash TEXT NOT NULL UNIQUE,
                scopes TEXT DEFAULT NULL,
                expires_at DATETIME DEFAULT NULL,
                last_used_at DATETIME DEFAULT NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE entries (
                id INTEGER PRIMARY KEY,
                slug TEXT NOT NULL UNIQUE,
                summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                tags JSON DEFAULT '[]',
                user_id TEXT DEFAULT 'default',
                is_public BOOLEAN DEFAULT 1,
                owner_id INTEGER REFERENCES users(id),
                expires_at DATETIME DEFAULT NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE entry_reads (
                id INTEGER PRIMARY KEY,
                entry_id INTEGER,
                reader_id INTEGER,
                reader_fingerprint TEXT,
                reader_type TEXT,
                is_self_read BOOLEAN DEFAULT 0,
                action TEXT NOT NULL DEFAULT 'read',
                channel TEXT NOT NULL DEFAULT 'web',
                count INTEGER NOT NULL DEFAULT 1,
                window_key TEXT,
                read_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE files (
                id INTEGER PRIMARY KEY,
                entry_id INTEGER NOT NULL REFERENCES entries(id),
                filename TEXT NOT NULL,
                path TEXT,
                language TEXT NOT NULL DEFAULT 'text',
                size INTEGER NOT NULL DEFAULT 0,
                line_count INTEGER NOT NULL DEFAULT 0,
                sha256 TEXT,
                is_binary BOOLEAN NOT NULL DEFAULT 0,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE oauth_grants (
                id INTEGER PRIMARY KEY,
                user_id INTEGER,
                client_id VARCHAR(512) NOT NULL,
                scopes TEXT,
                expires_at DATETIME,
                revoked_at DATETIME,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            INSERT INTO users (id, username, password_hash) VALUES (1, 'alice', 'hash');
            INSERT INTO api_keys (id, user_id, name, key_prefix, key_hash)
                VALUES (1, 1, 'legacy-key', 'rc_live_', 'abc123');
            INSERT INTO entries (id, slug, summary, owner_id)
                VALUES (1, 'legacy-entry', 'Legacy Entry', 1);
            INSERT INTO oauth_grants (id, user_id, client_id, scopes)
                VALUES (1, 1, 'legacy-client', 'read write');
        """)
        conn.commit()
    finally:
        conn.close()


def test_fresh_db_creation_with_oauth_enabled(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh_oauth.db"
    engine = init_db(db_path, run_migrations=True, oauth_enabled=True)
    try:
        check_schema(engine)
        assert EXPECTED_CREDENTIAL_COLS.issubset(_table_columns(engine, "api_keys"))
        assert EXPECTED_CREDENTIAL_COLS.issubset(_table_columns(engine, "oauth_grants"))
        assert EXPECTED_ENTRY_ORIGIN_COLS.issubset(_table_columns(engine, "entries"))
        assert EXPECTED_AUDIT_COLS.issubset(_table_columns(engine, "entry_audit_events"))

        indexes = _index_names(engine)
        assert EXPECTED_AUDIT_INDEXES.issubset(indexes)
        assert "ux_api_keys_user_agent_key" in indexes
        assert "ux_oauth_grants_user_agent_key" in indexes
    finally:
        engine.dispose()


def test_fresh_db_creation_without_oauth_skips_oauth_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh_no_oauth.db"
    engine = init_db(db_path, run_migrations=False, oauth_enabled=False)
    try:
        check_schema(engine)
        assert EXPECTED_CREDENTIAL_COLS.issubset(_table_columns(engine, "api_keys"))
        assert EXPECTED_ENTRY_ORIGIN_COLS.issubset(_table_columns(engine, "entries"))
        assert EXPECTED_AUDIT_COLS.issubset(_table_columns(engine, "entry_audit_events"))
        indexes = _index_names(engine)
        assert "ux_api_keys_user_agent_key" in indexes
        with engine.connect() as conn:
            has_grants = conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name='oauth_grants'")
            ).scalar()
            assert has_grants is None
    finally:
        engine.dispose()


def test_legacy_db_migration_and_idempotent_rerun(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    _create_legacy_db(db_path)

    # First upgrade
    engine = init_db(db_path, run_migrations=True, oauth_enabled=True)
    try:
        check_schema(engine)
        assert EXPECTED_CREDENTIAL_COLS.issubset(_table_columns(engine, "api_keys"))
        assert EXPECTED_CREDENTIAL_COLS.issubset(_table_columns(engine, "oauth_grants"))
        assert EXPECTED_ENTRY_ORIGIN_COLS.issubset(_table_columns(engine, "entries"))
        assert EXPECTED_AUDIT_COLS.issubset(_table_columns(engine, "entry_audit_events"))

        with Session(engine) as session:
            key = session.exec(select(ApiKey).where(ApiKey.id == 1)).one()
            assert key.delete_policy == "any"
            assert key.agent_key is None
            assert key.display_label is None

            grant = session.exec(select(OAuthGrant).where(OAuthGrant.id == 1)).one()
            assert grant.delete_policy == "any"
            assert grant.agent_key is None
            assert grant.last_used_at is None

            entry = session.exec(select(Entry).where(Entry.id == 1)).one()
            assert entry.created_by_auth_type is None
            assert entry.created_by_credential_id is None
            assert entry.created_by_snapshot is None
            assert entry.declared_context is None
    finally:
        engine.dispose()

    # Second run must be completely idempotent
    engine2 = init_db(db_path, run_migrations=True, oauth_enabled=True)
    try:
        check_schema(engine2)
        indexes = _index_names(engine2)
        assert EXPECTED_AUDIT_INDEXES.issubset(indexes)
        assert "ux_api_keys_user_agent_key" in indexes
        assert "ux_oauth_grants_user_agent_key" in indexes
    finally:
        engine2.dispose()


def test_agent_key_uniqueness_and_cross_table_helper(tmp_path: Path) -> None:
    db_path = tmp_path / "uniqueness.db"
    engine = init_db(db_path, run_migrations=True, oauth_enabled=True)
    try:
        with Session(engine) as session:
            alice = User(username="alice", password_hash="h1")
            bob = User(username="bob", password_hash="h2")
            session.add_all([alice, bob])
            session.commit()
            session.refresh(alice)
            session.refresh(bob)

            # Multiple NULL agent_key values allowed for same user
            session.add(
                ApiKey(
                    user_id=alice.id,
                    name="k-null-1",
                    key_prefix="rc_live_",
                    key_hash="hash_null_1",
                    agent_key=None,
                )
            )
            session.add(
                ApiKey(
                    user_id=alice.id,
                    name="k-null-2",
                    key_prefix="rc_live_",
                    key_hash="hash_null_2",
                    agent_key=None,
                )
            )
            session.commit()

            # Non-null agent_key on alice's API key
            alice_key = ApiKey(
                user_id=alice.id,
                name="opencode",
                key_prefix="rc_live_",
                key_hash="hash_oc_1",
                agent_key="opencode",
                delete_policy="own_only",
                default_visibility="private",
            )
            session.add(alice_key)
            session.commit()
            session.refresh(alice_key)

            # Same agent_key for different user (bob) is allowed
            bob_key = ApiKey(
                user_id=bob.id,
                name="opencode",
                key_prefix="rc_live_",
                key_hash="hash_oc_2",
                agent_key="opencode",
            )
            session.add(bob_key)
            session.commit()

            # Duplicate non-null agent_key for alice on api_keys fails
            session.add(
                ApiKey(
                    user_id=alice.id,
                    name="opencode-dup",
                    key_prefix="rc_live_",
                    key_hash="hash_oc_3",
                    agent_key="opencode",
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

            # Active oauth_grant with same agent_key for alice fails
            g1 = OAuthGrant(
                user_id=alice.id,
                client_id="client-a",
                scopes="read write",
                agent_key="gemini-a",
                display_label="Gemini A",
            )
            session.add(g1)
            session.commit()
            session.refresh(g1)

            session.add(
                OAuthGrant(
                    user_id=alice.id,
                    client_id="client-b",
                    scopes="read write",
                    agent_key="gemini-a",
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

            # Revoked grant releases agent_key for reuse by a new active grant (v0.1.3 policy)
            g1.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
            session.add(g1)
            session.commit()

            assert is_agent_key_available(session, alice.id, "gemini-a") is True

            g2 = OAuthGrant(
                user_id=alice.id,
                client_id="client-c",
                scopes="read write",
                agent_key="gemini-a",
                display_label="Gemini A (new)",
            )
            session.add(g2)
            session.commit()
            session.refresh(g2)
            assert g2.id != g1.id

            # A second concurrent active grant with the same agent_key is still rejected
            session.add(
                OAuthGrant(
                    user_id=alice.id,
                    client_id="client-d",
                    scopes="read write",
                    agent_key="gemini-a",
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

            assert is_agent_key_available(session, alice.id, "gemini-a") is False

            # Cross-table validation helper
            assert not is_agent_key_available(session, alice.id, "opencode")
            assert is_agent_key_available(
                session,
                alice.id,
                "opencode",
                exclude_auth_type="api_key",
                exclude_id=alice_key.id,
            )
            assert not is_agent_key_available(session, alice.id, "gemini-a")
            assert is_agent_key_available(
                session,
                alice.id,
                "gemini-a",
                exclude_auth_type="oauth",
                exclude_id=g2.id,
            )
            assert is_agent_key_available(session, alice.id, "gemini-b")
            assert is_agent_key_available(session, bob.id, "gemini-a")
    finally:
        engine.dispose()


def test_entry_audit_event_persists_without_entry_fk(tmp_path: Path) -> None:
    assert "own_only" in CREDENTIAL_DELETE_POLICY_VALUES
    assert "private" in CREDENTIAL_VISIBILITY_VALUES
    assert set(AUDIT_ACTION_VALUES) == {
        "create",
        "update",
        "delete",
        "archive",
        "restore",
        "visibility_change",
        "permission_denied",
    }

    db_path = tmp_path / "audit.db"
    engine = init_db(db_path, run_migrations=True, oauth_enabled=True)
    try:
        with Session(engine) as session:
            evt = EntryAuditEvent(
                entry_id=999,
                entry_slug="deleted-slug",
                owner_user_id=1,
                action="delete",
                actor_user_id=1,
                actor_auth_type="oauth",
                actor_credential_id=42,
                actor_snapshot={
                    "auth_type": "oauth",
                    "credential_id": 42,
                    "agent_key": "gemini-b",
                    "display_label": "Gemini B",
                },
                mcp_tool_name="delete_entry",
                request_id="req-123",
                declared_session_ref="sess-abc",
                diff_summary={"deleted": True},
            )
            session.add(evt)
            session.commit()
            session.refresh(evt)

            loaded = session.exec(
                select(EntryAuditEvent).where(EntryAuditEvent.id == evt.id)
            ).one()
            assert loaded.entry_slug == "deleted-slug"
            assert loaded.actor_snapshot["agent_key"] == "gemini-b"
            assert loaded.diff_summary == {"deleted": True}
            assert loaded.mcp_tool_name == "delete_entry"
    finally:
        engine.dispose()
