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


def test_legacy_partial_index_upgraded_to_permanent_uniqueness(tmp_path: Path):
    """Legacy ux_oauth_grants_user_agent_key with revoked_at IS NULL is upgraded on init."""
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
            WHERE agent_key IS NOT NULL AND revoked_at IS NULL;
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
    assert "revoked_at" not in idx_sql.lower()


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

        # Historical agent_key 'gemini-prod' cannot be reused by another grant or API key
        reuse_grant = await ac.patch(
            f"/api/v1/auth/oauth/grants/{gid_b}",
            json={"agent_key": "gemini-prod"},
            headers=alice_sess,
        )
        assert reuse_grant.status_code == 409

        reuse_key = await ac.post(
            "/api/v1/apikeys",
            json={"name": "Try Reuse", "agent_key": "gemini-prod"},
            headers=alice_sess,
        )
        assert reuse_key.status_code == 409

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
