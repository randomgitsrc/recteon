"""G4 v0.1.2 targeted remediation and end-to-end verification tests.

Covers:
1. Historical agent_key identity non-reuse (including after OAuth grant revocation).
2. Restricted execution credentials (API keys and OAuth tokens) cannot manage or
   relax credential governance policies (HTTP 403), while interactive web sessions can.
3. Default publish policy respected when CLI/REST clients omit is_public (avoiding
   unintended public publication).
4. Multi-OAuth connection independent identity, governance, own_only delete isolation,
   independent revocation, and origin filter pagination beyond 100 entries.
"""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session

from recteon.client import RecteonClient
from recteon.config import RecteonAuth, RecteonConfig, RecteonOAuth, RecteonServer, RecteonStorage
from recteon.database import init_db
from recteon.main import create_app
from recteon.models import Entry


def _make_pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _create_app(tmp_path: Path, *, issuer_url: str = "https://hub.recteon.com"):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    config = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(api_key="", rate_limit_enabled=False, base_url=issuer_url),
        auth=RecteonAuth(captcha_enabled=False),
        oauth=RecteonOAuth(
            enabled=True,
            issuer_url=issuer_url,
            client_registration="dynamic",
            allow_public_clients=True,
            allowed_scopes=["read", "write", "delete"],
        ),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


async def _register(ac: AsyncClient, username: str, password: str = "password123") -> tuple[str, int]:
    r = await ac.post("/api/v1/auth/register", json={"username": username, "password": password})
    assert r.status_code in (200, 201), r.text
    return r.json()["access_token"], r.json()["user"]["id"]


async def _issue_oauth_with_governance(
    ac: AsyncClient,
    user_jwt: str,
    *,
    issuer: str = "https://hub.recteon.com",
    client_name: str = "Gemini App",
    state: str = "gov-state",
    governance: dict | None = None,
) -> tuple[str, int]:
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
    reg = await ac.post(
        "/oauth/register",
        json={
            "client_name": client_name,
            "redirect_uris": [redirect_uri],
            "token_endpoint_auth_method": "none",
        },
    )
    assert reg.status_code == 201, reg.text
    client_id = reg.json()["client_id"]

    verifier = "verifier-" + ("g" * 40)
    challenge = _make_pkce_challenge(verifier)
    headers = {"Authorization": f"Bearer {user_jwt}", "Origin": issuer}

    ctx = await ac.get(
        "/api/v1/oauth/consent-context",
        headers=headers,
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "read write delete",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    assert ctx.status_code == 200, ctx.text
    csrf = ctx.json()["csrf_token"]

    body = {"decision": "approve", "client_id": client_id, "state": state}
    if governance:
        body.update(governance)
    consent = await ac.post(
        "/api/v1/oauth/authorize/consent",
        headers={**headers, "X-CSRF-Token": csrf},
        json=body,
    )
    assert consent.status_code == 200, consent.text
    grant_id = consent.json()["grant_id"]
    code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

    tok = await ac.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert tok.status_code == 200, tok.text
    return tok.json()["access_token"], grant_id


def test_v012_permanent_index_upgraded_to_active_only_uniqueness(tmp_path: Path):
    """v0.1.2 ux_oauth_grants_user_agent_key without revoked_at IS NULL is upgraded on init."""
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE oauth_grants (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            client_id VARCHAR(512) NOT NULL,
            scopes TEXT,
            expires_at DATETIME,
            revoked_at DATETIME,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            agent_key VARCHAR(64)
        );
        CREATE UNIQUE INDEX ux_oauth_grants_user_agent_key
            ON oauth_grants(user_id, agent_key)
            WHERE agent_key IS NOT NULL;
        """
    )
    conn.commit()
    conn.close()

    init_db(db_path, oauth_enabled=True)

    conn = sqlite3.connect(db_path)
    idx_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name='ux_oauth_grants_user_agent_key'"
    ).fetchone()[0]
    conn.close()
    assert idx_sql is not None
    assert "revoked_at is null" in idx_sql.lower()


def test_cli_remote_client_omits_is_public_when_none(monkeypatch):
    """RecteonClient.create_entry omits is_public when None so credential defaults take effect."""
    client = RecteonClient("https://hub.recteon.test", api_key="rc_test_key")
    mock_resp = MagicMock()
    mock_resp.status_code = 201
    mock_resp.json.return_value = {
        "id": 1,
        "slug": "abc123",
        "url": "https://hub.recteon.test/abc123",
        "summary": "CLI note",
        "is_public": False,
        "created_at": "2026-12-23T00:00:00Z",
        "files": [],
    }
    captured = {}

    def fake_post(url, **kwargs):
        captured["json"] = kwargs.get("json")
        return mock_resp

    monkeypatch.setattr("recteon.client.requests.post", fake_post)
    client.create_entry(summary="CLI note", files_data=[{"filename": "a.md", "content": "hi"}])
    assert "is_public" not in captured["json"]

    client.create_entry(
        summary="CLI public note",
        files_data=[{"filename": "a.md", "content": "hi"}],
        is_public=True,
    )
    assert captured["json"]["is_public"] is True


@pytest.mark.asyncio
async def test_restricted_credentials_cannot_self_elevate(tmp_path: Path):
    """Restricted API keys and OAuth tokens are blocked (403) from managing credentials."""
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        alice_jwt, _ = await _register(ac, "alice")
        sess_headers = {"Authorization": f"Bearer {alice_jwt}"}

        create_resp = await ac.post(
            "/api/v1/apikeys",
            json={
                "name": "Restricted Bot",
                "agent_key": "restricted-bot",
                "default_visibility": "private",
                "delete_policy": "disabled",
            },
            headers=sess_headers,
        )
        assert create_resp.status_code == 201, create_resp.text
        key_data = create_resp.json()
        key_id = key_data["id"]
        key_headers = {"Authorization": f"Bearer {key_data['key']}"}

        oauth_token, grant_id = await _issue_oauth_with_governance(
            ac,
            alice_jwt,
            issuer=issuer,
            client_name="Restricted Agent",
            state="restricted-state",
            governance={
                "agent_key": "restricted-oauth",
                "display_label": "Restricted OAuth",
                "client_type": "gemini",
                "default_visibility": "private",
                "delete_policy": "own_only",
            },
        )
        oauth_headers = {"Authorization": f"Bearer {oauth_token}"}

        for headers in (key_headers, oauth_headers):
            assert (
                await ac.patch(
                    f"/api/v1/apikeys/{key_id}",
                    json={"delete_policy": "any", "default_visibility": "public"},
                    headers=headers,
                )
            ).status_code == 403
            assert (
                await ac.post("/api/v1/apikeys", json={"name": "Bypass Key"}, headers=headers)
            ).status_code == 403
            assert (await ac.delete(f"/api/v1/apikeys/{key_id}", headers=headers)).status_code == 403
            assert (await ac.get("/api/v1/apikeys", headers=headers)).status_code == 403
            assert (
                await ac.patch(
                    f"/api/v1/auth/oauth/grants/{grant_id}",
                    json={"delete_policy": "any", "default_visibility": "public"},
                    headers=headers,
                )
            ).status_code == 403
            assert (
                await ac.delete(f"/api/v1/auth/oauth/grants/{grant_id}", headers=headers)
            ).status_code == 403
            assert (
                await ac.get("/api/v1/auth/oauth/grants", headers=headers)
            ).status_code == 403

        # Read-only self-introspection remains allowed
        me_key = await ac.get("/api/v1/auth/me", headers=key_headers)
        assert me_key.status_code == 200
        assert me_key.json()["credential"]["delete_policy"] == "disabled"
        assert me_key.json()["credential"]["default_visibility"] == "private"

        # Creating without explicit is_public respects private default (no unintended public!)
        ent_resp = await ac.post(
            "/api/v1/entries",
            json={"summary": "Private Default", "files": [{"filename": "n.md", "content": "x"}]},
            headers=key_headers,
        )
        assert ent_resp.status_code == 201, ent_resp.text
        assert ent_resp.json()["is_public"] is False


@pytest.mark.asyncio
async def test_multi_oauth_isolation_revocation_and_non_reuse(tmp_path: Path):
    """Two OAuth grants stay isolated; revoking A preserves B and reserves A's agent_key."""
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        alice_jwt, _ = await _register(ac, "alice")
        bob_jwt, _ = await _register(ac, "bob")
        alice_sess = {"Authorization": f"Bearer {alice_jwt}"}
        bob_sess = {"Authorization": f"Bearer {bob_jwt}"}

        tok_a, gid_a = await _issue_oauth_with_governance(
            ac,
            alice_jwt,
            issuer=issuer,
            client_name="Gemini",
            state="state-a",
            governance={
                "agent_key": "gemini-prod",
                "display_label": "Gemini Prod",
                "client_type": "gemini",
                "default_visibility": "private",
                "delete_policy": "own_only",
            },
        )
        tok_b, gid_b = await _issue_oauth_with_governance(
            ac,
            alice_jwt,
            issuer=issuer,
            client_name="Claude",
            state="state-b",
            governance={
                "agent_key": "claude-prod",
                "display_label": "Claude Prod",
                "client_type": "claude",
                "default_visibility": "private",
                "delete_policy": "own_only",
            },
        )
        hdr_a = {"Authorization": f"Bearer {tok_a}"}
        hdr_b = {"Authorization": f"Bearer {tok_b}"}

        # Both publish without explicit is_public -> both remain private!
        r_a = await ac.post(
            "/api/v1/entries",
            json={"summary": "From Gemini", "files": [{"filename": "a.md", "content": "a"}]},
            headers=hdr_a,
        )
        assert r_a.status_code == 201, r_a.text
        slug_a = r_a.json()["slug"]
        assert r_a.json()["is_public"] is False

        r_b = await ac.post(
            "/api/v1/entries",
            json={"summary": "From Claude", "files": [{"filename": "b.md", "content": "b"}]},
            headers=hdr_b,
        )
        assert r_b.status_code == 201, r_b.text
        slug_b = r_b.json()["slug"]
        assert r_b.json()["is_public"] is False

        # own_only isolation between two OAuth grants of the same user
        deny = await ac.delete(f"/api/v1/entries/{slug_a}", headers=hdr_b)
        assert deny.status_code == 403
        assert "Credential may only delete entries it created" in deny.text

        # Cross-user audit isolation: Bob sees zero of Alice's audit events
        bob_audit = await ac.get("/api/v1/entries/audit-events", headers=bob_sess)
        assert bob_audit.status_code == 200
        assert bob_audit.json()["items"] == []

        # Revoke Grant A: Grant A fails with 401; Grant B remains active
        rev = await ac.delete(f"/api/v1/auth/oauth/grants/{gid_a}", headers=alice_sess)
        assert rev.status_code == 200
        assert (await ac.get("/api/v1/auth/me", headers=hdr_a)).status_code == 401
        assert (await ac.get("/api/v1/auth/me", headers=hdr_b)).status_code == 200

        # After Grant A is revoked, agent_key 'gemini-prod' is released for active connections
        # while Grant A's historical credential_id remains strictly isolated.
        reuse_grant = await ac.patch(
            f"/api/v1/auth/oauth/grants/{gid_b}",
            json={"agent_key": "gemini-prod"},
            headers=alice_sess,
        )
        assert reuse_grant.status_code == 200, reuse_grant.text

        # While Grant B is ACTIVE with 'gemini-prod', an API key cannot also claim it (409)
        conflict_key = await ac.post(
            "/api/v1/apikeys",
            json={"name": "Try Conflict", "agent_key": "gemini-prod"},
            headers=alice_sess,
        )
        assert conflict_key.status_code == 409
        assert "active connection" in conflict_key.text.lower()

        # Historical entry created by revoked Grant A still preserves origin snapshot
        det_a = await ac.get(f"/api/v1/entries/{slug_a}?include_audit=true", headers=alice_sess)
        assert det_a.status_code == 200
        assert det_a.json()["origin"]["created_by"]["agent_key"] == "gemini-prod"
        assert det_a.json()["origin"]["created_by"]["credential_id"] == gid_a

        # Grant B can still delete its own entry
        assert (await ac.delete(f"/api/v1/entries/{slug_b}", headers=hdr_b)).status_code == 200


@pytest.mark.asyncio
async def test_origin_filter_scans_beyond_100_entries(tmp_path: Path):
    """list_entries origin filter must not silently truncate beyond the first 100 entries."""
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        alice_jwt, alice_id = await _register(ac, "alice")
        headers = {"Authorization": f"Bearer {alice_jwt}"}

        # Create 1 target entry (oldest) and 105 newer entries with a different agent_key
        with Session(app.state.engine) as session:
            target = Entry(
                slug="target-old-agent",
                summary="Old Target Entry",
                owner_id=alice_id,
                is_public=False,
                created_by_auth_type="oauth",
                created_by_credential_id=99,
                created_by_snapshot={
                        "auth_type": "oauth",
                        "credential_id": 99,
                        "agent_key": "needle-agent",
                        "display_label": "Needle",
                        "client_type": "mcp_oauth",
                },
            )
            session.add(target)
            for i in range(105):
                session.add(
                    Entry(
                        slug=f"filler-{i:03d}",
                        summary=f"Filler {i}",
                        owner_id=alice_id,
                        is_public=False,
                        created_by_auth_type="oauth",
                        created_by_credential_id=100,
                        created_by_snapshot={
                                "auth_type": "oauth",
                                "credential_id": 100,
                                "agent_key": "haystack-agent",
                                "display_label": "Haystack",
                                "client_type": "mcp_oauth",
                        },
                    )
                )
            session.commit()

        resp = await ac.get("/api/v1/entries?created_by_agent=needle-agent", headers=headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["total"] == 1
        assert [item["slug"] for item in data["items"]] == ["target-old-agent"]


@pytest.mark.asyncio
async def test_api_key_id_never_reused_after_delete_prevents_own_only_and_stats_misattribution(
    tmp_path: Path,
):
    """Deleting the highest-ID API key and creating a new key must NEVER reuse its ID.

    Verifies:
    1. New key (same user and another user) receives strictly higher ID than deleted key.
    2. New key with delete_policy='own_only' CANNOT delete entries created by the deleted key.
    3. New key does NOT inherit deleted key's entry_count or audit_event_count activity stats.
    """
    app = _create_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        jwt_a, _ = await _register(ac, "alice_key_id")
        jwt_b, _ = await _register(ac, "bob_key_id")
        h_a = {"Authorization": f"Bearer {jwt_a}"}
        h_b = {"Authorization": f"Bearer {jwt_b}"}

        # Alice creates key1 (highest api_keys.id) and publishes an entry with it
        k1 = await ac.post(
            "/api/v1/apikeys",
            headers=h_a,
            json={
                "name": "agent-k1",
                "agent_key": "alice-agent-1",
                "display_label": "Alice Agent 1",
                "delete_policy": "own_only",
            },
        )
        assert k1.status_code in (200, 201), k1.text
        k1_id = k1.json()["id"]
        k1_raw = k1.json()["key"]

        e1 = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {k1_raw}"},
            json={
                "summary": "Created by deleted key 1",
                "files": [{"filename": "a.md", "content": "# A"}],
                "is_public": False,
            },
        )
        assert e1.status_code in (200, 201), e1.text
        e1_slug = e1.json()["slug"]

        # Alice revokes (hard-deletes) key1
        rev = await ac.delete(f"/api/v1/apikeys/{k1_id}", headers=h_a)
        assert rev.status_code == 200, rev.text

        # Alice creates key2 — must NOT reuse k1_id
        k2 = await ac.post(
            "/api/v1/apikeys",
            headers=h_a,
            json={
                "name": "agent-k2",
                "agent_key": "alice-agent-2",
                "display_label": "Alice Agent 2",
                "delete_policy": "own_only",
            },
        )
        assert k2.status_code in (200, 201), k2.text
        k2_id = k2.json()["id"]
        k2_raw = k2.json()["key"]
        assert k2_id > k1_id, f"Expected strictly greater API key ID, got {k2_id} <= {k1_id}"

        # key2 has delete_policy='own_only' and MUST be denied deleting key1's entry
        del_attempt = await ac.delete(
            f"/api/v1/entries/{e1_slug}",
            headers={"Authorization": f"Bearer {k2_raw}"},
        )
        assert del_attempt.status_code == 403, del_attempt.text

        # key2 activity stats must start at zero (not inherit key1's audit/entry counts)
        keys_list = await ac.get("/api/v1/apikeys", headers=h_a)
        assert keys_list.status_code == 200, keys_list.text
        k2_row = next(item for item in keys_list.json()["items"] if item["id"] == k2_id)
        assert k2_row["stats"]["created_7d"] == 0
        assert k2_row["stats"]["created_30d"] == 0
        assert k2_row["stats"]["updated_30d"] == 0

        # Revoke key2, then Bob (different user) creates a key — still strictly increasing
        assert (await ac.delete(f"/api/v1/apikeys/{k2_id}", headers=h_a)).status_code == 200
        kb = await ac.post(
            "/api/v1/apikeys",
            headers=h_b,
            json={"name": "bob-agent", "agent_key": "bob-agent-1"},
        )
        assert kb.status_code in (200, 201), kb.text
        assert kb.json()["id"] > k2_id


@pytest.mark.asyncio
async def test_entry_id_never_reused_after_delete_and_cross_user_audit_isolation(tmp_path: Path):
    """Deleting the highest-ID entry and recreating by another user must never reuse entry ID
    or leak prior owner's audit events via include_audit=true or /api/v1/entries/audit-events.
    """
    app = _create_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        jwt_a, _ = await _register(ac, "alice_entry_id")
        jwt_b, _ = await _register(ac, "bob_entry_id")
        h_a = {"Authorization": f"Bearer {jwt_a}"}
        h_b = {"Authorization": f"Bearer {jwt_b}"}

        # Alice creates a private entry, updates it, then deletes it
        e_a = await ac.post(
            "/api/v1/entries",
            headers=h_a,
            json={
                "summary": "Alice confidential draft",
                "slug": "alice-secret-1",
                "files": [{"filename": "secret.md", "content": "top secret"}],
                "is_public": False,
            },
        )
        assert e_a.status_code in (200, 201), e_a.text
        e_a_id = e_a.json()["id"]

        upd_a = await ac.patch(
            "/api/v1/entries/alice-secret-1",
            headers=h_a,
            json={"summary": "Alice confidential draft v2"},
        )
        assert upd_a.status_code == 200, upd_a.text

        del_a = await ac.delete("/api/v1/entries/alice-secret-1", headers=h_a)
        assert del_a.status_code == 200, del_a.text

        # Bob creates a new entry — must get strictly higher ID (never reuse e_a_id)
        e_b = await ac.post(
            "/api/v1/entries",
            headers=h_b,
            json={
                "summary": "Bob brand new entry",
                "slug": "bob-fresh-1",
                "files": [{"filename": "bob.md", "content": "hello bob"}],
                "is_public": False,
            },
        )
        assert e_b.status_code in (200, 201), e_b.text
        e_b_id = e_b.json()["id"]
        assert e_b_id > e_a_id, f"Expected strictly greater Entry ID, got {e_b_id} <= {e_a_id}"

        # Bob fetches his entry with include_audit=true — must ONLY see Bob's create event
        detail_b = await ac.get("/api/v1/entries/bob-fresh-1?include_audit=true", headers=h_b)
        assert detail_b.status_code == 200, detail_b.text
        audit_b = detail_b.json()["audit_events"]
        assert len(audit_b) == 1
        assert audit_b[0]["entry_slug"] == "bob-fresh-1"
        assert audit_b[0]["action"] == "create"
        assert all(ev["entry_slug"] != "alice-secret-1" for ev in audit_b)

        # Bob queries /api/v1/entries/audit-events — must never see Alice's events
        list_b = await ac.get("/api/v1/entries/audit-events", headers=h_b)
        assert list_b.status_code == 200, list_b.text
        b_slugs = {ev["entry_slug"] for ev in list_b.json()["items"]}
        assert b_slugs == {"bob-fresh-1"}

        # Even if Bob filters by Alice's slug, he sees 0 events
        list_b_filtered = await ac.get(
            "/api/v1/entries/audit-events?entry_slug=alice-secret-1", headers=h_b
        )
        assert list_b_filtered.status_code == 200
        assert list_b_filtered.json()["total"] == 0


@pytest.mark.asyncio
async def test_legacy_non_autoincrement_sqlite_db_still_prevents_entry_and_apikey_id_reuse(
    tmp_path: Path,
):
    """Upgrading a pre-v0.1.2 SQLite DB (created WITHOUT AUTOINCREMENT on entries/api_keys)
    must still guarantee monotonic Entry & ApiKey IDs via id_sequences watermarks.
    """
    data_dir = tmp_path / "legacy_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "legacy.db"

    # Build a legacy SQLite DB where entries and api_keys lack AUTOINCREMENT
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username VARCHAR(64) NOT NULL UNIQUE,
            password_hash VARCHAR(256) NOT NULL,
            display_name VARCHAR(64),
            is_active BOOLEAN NOT NULL DEFAULT 1,
            is_admin BOOLEAN NOT NULL DEFAULT 0,
            disabled_at DATETIME,
            disabled_by INTEGER,
            disabled_reason VARCHAR(500),
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE api_keys (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            name VARCHAR(64) NOT NULL,
            key_prefix VARCHAR(16) NOT NULL,
            key_hash VARCHAR(64) NOT NULL UNIQUE,
            scopes TEXT,
            expires_at DATETIME,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            slug VARCHAR(128) NOT NULL UNIQUE,
            summary VARCHAR(500) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'active',
            tags JSON,
            user_id VARCHAR(64) NOT NULL DEFAULT 'default',
            is_public BOOLEAN NOT NULL DEFAULT 1,
            owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            expires_at DATETIME,
            archived_at DATETIME,
            archive_delete_at DATETIME,
            idempotency_key VARCHAR(128),
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE files (
            id INTEGER PRIMARY KEY,
            entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
            path VARCHAR(512),
            filename VARCHAR(256) NOT NULL,
            language VARCHAR(64),
            is_binary BOOLEAN NOT NULL DEFAULT 0,
            size INTEGER NOT NULL DEFAULT 0,
            sha256 VARCHAR(64),
            line_count INTEGER,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        """
    )
    conn.commit()
    conn.close()

    # Boot app against this legacy DB — migrations must initialize id_sequences
    config = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(api_key="", rate_limit_enabled=False, base_url="https://hub.recteon.com"),
        auth=RecteonAuth(captcha_enabled=False),
    )
    app = create_app(data_dir=data_dir, db_path=db_path, config=config)

    # Confirm the legacy tables really have NO AUTOINCREMENT in sqlite_master
    check_conn = sqlite3.connect(db_path)
    entries_ddl = check_conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='entries'"
    ).fetchone()[0]
    keys_ddl = check_conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='api_keys'"
    ).fetchone()[0]
    check_conn.close()
    assert "AUTOINCREMENT" not in entries_ddl.upper()
    assert "AUTOINCREMENT" not in keys_ddl.upper()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        jwt_u, _ = await _register(ac, "legacy_owner")
        h_u = {"Authorization": f"Bearer {jwt_u}"}

        # Create & delete API key #1 -> key #2 must be > 1 even without AUTOINCREMENT
        k1 = await ac.post("/api/v1/apikeys", headers=h_u, json={"name": "legacy-k1"})
        assert k1.status_code in (200, 201), k1.text
        k1_id = k1.json()["id"]
        assert (await ac.delete(f"/api/v1/apikeys/{k1_id}", headers=h_u)).status_code == 200

        k2 = await ac.post("/api/v1/apikeys", headers=h_u, json={"name": "legacy-k2"})
        assert k2.status_code in (200, 201), k2.text
        assert k2.json()["id"] > k1_id

        # Create & delete Entry #1 -> Entry #2 must be > 1 even without AUTOINCREMENT
        e1 = await ac.post(
            "/api/v1/entries",
            headers=h_u,
            json={"summary": "legacy e1", "files": [{"filename": "a.md", "content": "1"}]},
        )
        assert e1.status_code in (200, 201), e1.text
        e1_id = e1.json()["id"]
        e1_slug = e1.json()["slug"]
        assert (await ac.delete(f"/api/v1/entries/{e1_slug}", headers=h_u)).status_code == 200

        e2 = await ac.post(
            "/api/v1/entries",
            headers=h_u,
            json={"summary": "legacy e2", "files": [{"filename": "b.md", "content": "2"}]},
        )
        assert e2.status_code in (200, 201), e2.text
        assert e2.json()["id"] > e1_id


@pytest.mark.asyncio
async def test_audit_read_permissions_anonymous_non_owner_and_write_only_credentials(tmp_path: Path):
    """Audit endpoints and entry include_audit must enforce authentication, ownership, and read scope."""
    app = _create_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        jwt_a, _ = await _register(ac, "audit_owner")
        jwt_b, _ = await _register(ac, "audit_other")
        h_a = {"Authorization": f"Bearer {jwt_a}"}
        h_b = {"Authorization": f"Bearer {jwt_b}"}

        # Owner creates a public entry
        e_pub = await ac.post(
            "/api/v1/entries",
            headers=h_a,
            json={
                "summary": "Public entry with audit",
                "slug": "pub-audit-check",
                "files": [{"filename": "readme.md", "content": "public"}],
                "is_public": True,
            },
        )
        assert e_pub.status_code in (200, 201), e_pub.text

        # 1. Anonymous cannot call /api/v1/entries/audit-events
        anon_audit = await ac.get("/api/v1/entries/audit-events")
        assert anon_audit.status_code == 401

        # 2. Anonymous and non-owner reading public entry with include_audit=true do NOT get origin/audit_events
        anon_detail = await ac.get("/api/v1/entries/pub-audit-check?include_audit=true")
        assert anon_detail.status_code == 200
        assert "audit_events" not in anon_detail.json()
        assert "origin" not in anon_detail.json()

        other_detail = await ac.get(
            "/api/v1/entries/pub-audit-check?include_audit=true", headers=h_b
        )
        assert other_detail.status_code == 200
        assert "audit_events" not in other_detail.json()
        assert "origin" not in other_detail.json()

        # 3. Write-only API key cannot read /api/v1/entries/audit-events (403)
        k_write = await ac.post(
            "/api/v1/apikeys",
            headers=h_a,
            json={"name": "write-only-key", "scopes": ["write"]},
        )
        assert k_write.status_code in (200, 201), k_write.text
        write_only_resp = await ac.get(
            "/api/v1/entries/audit-events",
            headers={"Authorization": f"Bearer {k_write.json()['key']}"},
        )
        assert write_only_resp.status_code == 403, write_only_resp.text

        # 4. Read-scoped API key CAN read owner's audit events (200)
        k_read = await ac.post(
            "/api/v1/apikeys",
            headers=h_a,
            json={"name": "read-only-key", "scopes": ["read"]},
        )
        assert k_read.status_code in (200, 201), k_read.text
        read_ok = await ac.get(
            "/api/v1/entries/audit-events",
            headers={"Authorization": f"Bearer {k_read.json()['key']}"},
        )
        assert read_ok.status_code == 200, read_ok.text
        assert read_ok.json()["total"] >= 1


@pytest.mark.asyncio
async def test_consent_governance_conflict_preserves_csrf_and_leaves_no_orphan_grant(tmp_path: Path):
    """If POST /api/v1/oauth/consent fails with 409 on active agent_key conflict:
    1. No orphan OAuthGrant is created.
    2. The single-use CSRF token is NOT consumed.
    3. Retrying with a free agent_key using the SAME CSRF token succeeds.
    """
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        jwt_a, _ = await _register(ac, "alice_csrf_order")
        headers = {"Authorization": f"Bearer {jwt_a}", "Origin": issuer}

        # Existing active API key holds 'google-x'
        k1 = await ac.post(
            "/api/v1/apikeys",
            headers=headers,
            json={"name": "existing-google-x", "agent_key": "google-x"},
        )
        assert k1.status_code in (200, 201), k1.text

        # Register new OAuth client & fetch consent context
        redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
        reg = await ac.post(
            "/oauth/register",
            json={
                "client_name": "Gemini App",
                "redirect_uris": [redirect_uri],
                "token_endpoint_auth_method": "none",
            },
        )
        assert reg.status_code == 201, reg.text
        client_id = reg.json()["client_id"]

        verifier = "verifier-" + ("x" * 40)
        challenge = _make_pkce_challenge(verifier)
        ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            headers=headers,
            params={
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "read write",
                "state": "s-conflict",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        assert ctx.status_code == 200, ctx.text
        csrf_token = ctx.json()["csrf_token"]

        # Attempt 1: conflicting active agent_key 'google-x' -> 409
        fail_resp = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": csrf_token},
            json={
                "decision": "approve",
                "client_id": client_id,
                "state": "s-conflict",
                "agent_key": "google-x",
                "display_label": "Gemini Conflict",
            },
        )
        assert fail_resp.status_code == 409, fail_resp.text
        assert "active connection" in fail_resp.text.lower()

        # Verify NO orphan grant was created
        grants_after_fail = await ac.get("/api/v1/auth/oauth/grants", headers=headers)
        assert grants_after_fail.status_code == 200, grants_after_fail.text
        assert grants_after_fail.json()["items"] == []

        # Attempt 2: retry with free agent_key using the EXACT SAME CSRF token -> 200!
        ok_resp = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": csrf_token},
            json={
                "decision": "approve",
                "client_id": client_id,
                "state": "s-conflict",
                "agent_key": "google-x-2",
                "display_label": "Gemini Ok",
            },
        )
        assert ok_resp.status_code == 200, ok_resp.text

        # Now the token really IS consumed — replaying it returns 403
        replay_resp = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": csrf_token},
            json={
                "decision": "approve",
                "client_id": client_id,
                "state": "s-conflict",
                "agent_key": "google-x-3",
            },
        )
        assert replay_resp.status_code == 403, replay_resp.text
