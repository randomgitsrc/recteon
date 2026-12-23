# @contract: G5-C1
# @contract: G5-C2
"""G5-C1 & G5-C2 tests: Auth boundary hardening and denied-access audit privacy."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient

from recteon.config import RecteonAuth, RecteonConfig, RecteonOAuth, RecteonServer, RecteonStorage
from recteon.main import create_app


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


async def _create_api_key(
    ac: AsyncClient,
    user_jwt: str,
    *,
    name: str = "full-key",
    scopes: list[str] | None = None,
    delete_policy: str = "any",
) -> str:
    body: dict = {"name": name, "delete_policy": delete_policy}
    if scopes is not None:
        body["scopes"] = scopes
    r = await ac.post(
        "/api/v1/apikeys",
        headers={"Authorization": f"Bearer {user_jwt}"},
        json=body,
    )
    assert r.status_code == 201, r.text
    return r.json()["key"]


async def _register_oauth_client(ac: AsyncClient, name: str = "Test Agent") -> tuple[str, str]:
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
    reg = await ac.post(
        "/oauth/register",
        json={
            "client_name": name,
            "redirect_uris": [redirect_uri],
            "token_endpoint_auth_method": "none",
        },
    )
    assert reg.status_code == 201, reg.text
    return reg.json()["client_id"], redirect_uri


async def _issue_oauth_token(
    ac: AsyncClient,
    user_jwt: str,
    *,
    issuer: str = "https://hub.recteon.com",
    client_name: str = "Test Agent",
    state: str = "g5-state",
    governance: dict | None = None,
) -> tuple[str, int, str]:
    client_id, redirect_uri = await _register_oauth_client(ac, client_name)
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
            "resource": f"{issuer}/mcp",
        },
    )
    assert ctx.status_code == 200, ctx.text
    csrf_token = ctx.json()["csrf_token"]

    body = {
        "decision": "approve",
        "client_id": client_id,
        "state": state,
        "csrf_token": csrf_token,
        **(governance or {}),
    }
    sub = await ac.post(
        "/api/v1/oauth/authorize/consent",
        headers={**headers, "X-CSRF-Token": csrf_token},
        json=body,
    )
    assert sub.status_code == 200, sub.text
    grant_id = sub.json()["grant_id"]
    code = parse_qs(urlparse(sub.json()["redirect_to"]).query)["code"][0]

    tok = await ac.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
            "resource": f"{issuer}/mcp",
        },
    )
    assert tok.status_code == 200, tok.text
    return tok.json()["access_token"], grant_id, client_id


@pytest.mark.asyncio
async def test_g5_c1_api_keys_and_oauth_blocked_on_consent_and_account_management(tmp_path: Path):
    """Full-scope/restricted API keys and OAuth tokens cannot call OAuth consent or account management."""
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        # Register admin first so alice is a non-admin who could otherwise self-delete
        _admin_jwt, _ = await _register(ac, "admin_g5")
        alice_jwt, _ = await _register(ac, "alice_g5")

        full_api_key = await _create_api_key(
            ac, alice_jwt, name="full-scope-key", scopes=["read", "write", "share", "delete"]
        )
        restricted_api_key = await _create_api_key(
            ac, alice_jwt, name="restricted-key", scopes=["read", "write"], delete_policy="disabled"
        )
        oauth_tok, _grant_id, client_id = await _issue_oauth_token(ac, alice_jwt, issuer=issuer)

        client_id2, redirect_uri = await _register_oauth_client(ac, "Escalation Target")
        verifier = "verifier-" + ("x" * 40)
        challenge = _make_pkce_challenge(verifier)
        consent_params = {
            "client_id": client_id2,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "read write delete",
            "state": "s1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": f"{issuer}/mcp",
        }

        # Exchange the MCP OAuth token for a downstream recteon-api OAuth token
        exch = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers={"X-API-Key": full_api_key},
            json={"subject_token": oauth_tok, "expected_audience": f"{issuer}/mcp"},
        )
        assert exch.status_code == 200, exch.text
        downstream_oauth_tok = exch.json()["access_token"]

        for cred_headers in (
            {"X-API-Key": full_api_key, "Origin": issuer},
            {"Authorization": f"Bearer {full_api_key}", "Origin": issuer},
            {"X-API-Key": restricted_api_key, "Origin": issuer},
            {"Authorization": f"Bearer {downstream_oauth_tok}", "Origin": issuer},
        ):
            # 1. OAuth consent-context blocked
            r_ctx = await ac.get("/api/v1/oauth/consent-context", headers=cred_headers, params=consent_params)
            assert r_ctx.status_code == 403, f"expected 403 on consent-context, got {r_ctx.status_code}: {r_ctx.text}"

            # 2. OAuth submit_consent blocked
            r_sub = await ac.post(
                "/api/v1/oauth/authorize/consent",
                headers=cred_headers,
                json={"decision": "approve", "client_id": client_id2, "state": "s1", "csrf_token": "fake"},
            )
            assert r_sub.status_code == 403, f"expected 403 on submit_consent, got {r_sub.status_code}: {r_sub.text}"

            # 3. Account management (PATCH /me, DELETE /me, change-password) blocked
            r_patch = await ac.patch(
                "/api/v1/auth/me", headers=cred_headers, json={"display_name": "Hijacked"}
            )
            assert r_patch.status_code == 403, r_patch.text

            r_pwd = await ac.post(
                "/api/v1/auth/change-password",
                headers=cred_headers,
                json={"old_password": "password123", "new_password": "newpassword123"},
            )
            assert r_pwd.status_code == 403, r_pwd.text

            r_del = await ac.delete("/api/v1/auth/me", headers=cred_headers)
            assert r_del.status_code == 403, r_del.text

        # Trusted service-to-service MCP token introspect & exchange MUST still work for full-scope key / session
        r_introspect = await ac.post(
            "/api/v1/auth/oauth/introspect",
            headers={"X-API-Key": full_api_key},
            json={"token": oauth_tok, "expected_audience": f"{issuer}/mcp"},
        )
        assert r_introspect.status_code == 200, r_introspect.text
        assert r_introspect.json()["active"] is True

        r_exchange = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers={"X-API-Key": full_api_key},
            json={"subject_token": oauth_tok, "expected_audience": f"{issuer}/mcp"},
        )
        assert r_exchange.status_code == 200, r_exchange.text
        assert r_exchange.json()["access_token"]

        # Interactive session still succeeds on consent-context, PATCH /me, and DELETE /me
        r_sess_ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            headers={"Authorization": f"Bearer {alice_jwt}", "Origin": issuer},
            params=consent_params,
        )
        assert r_sess_ctx.status_code == 200, r_sess_ctx.text

        r_sess_patch = await ac.patch(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"display_name": "Alice Verified"},
        )
        assert r_sess_patch.status_code == 200, r_sess_patch.text
        assert r_sess_patch.json()["display_name"] == "Alice Verified"

        r_sess_del = await ac.delete(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {alice_jwt}"},
        )
        assert r_sess_del.status_code == 204, r_sess_del.text


@pytest.mark.asyncio
async def test_g5_c2_permission_denied_audit_privacy_entries_and_teams(tmp_path: Path):
    """Unauthorized users must not learn private entry or team existence/metadata via audit events."""
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        _admin_jwt, _ = await _register(ac, "admin_audit")
        alice_jwt, alice_id = await _register(ac, "alice_audit")
        bob_jwt, bob_id = await _register(ac, "bob_audit")

        alice_hdr = {"Authorization": f"Bearer {alice_jwt}"}
        bob_hdr = {"Authorization": f"Bearer {bob_jwt}"}

        # Alice creates a private team and a private entry
        team_resp = await ac.post(
            "/api/v1/teams",
            headers=alice_hdr,
            json={"name": "Alice Secret Team", "slug": "alice-secret-team"},
        )
        assert team_resp.status_code == 201, team_resp.text
        from sqlmodel import Session, select

        from recteon.models import Team
        with Session(app.state.engine) as db_sess:
            secret_team_id = db_sess.exec(select(Team).where(Team.slug == "alice-secret-team")).one().id

        entry_resp = await ac.post(
            "/api/v1/entries",
            headers=alice_hdr,
            json={
                "summary": "Alice top secret",
                "is_public": False,
                "files": [{"filename": "secret.md", "content": "confidential"}],
            },
        )
        assert entry_resp.status_code == 201, entry_resp.text
        secret_slug = entry_resp.json()["slug"]

        # Bob probes Alice's private entry via PATCH and DELETE -> both 404
        r_upd = await ac.patch(
            f"/api/v1/entries/{secret_slug}",
            headers=bob_hdr,
            json={"summary": "probe"},
        )
        assert r_upd.status_code == 404, r_upd.text

        r_del = await ac.delete(f"/api/v1/entries/{secret_slug}", headers=bob_hdr)
        assert r_del.status_code == 404, r_del.text

        # Bob probes Alice's private team via create_entry -> denied
        r_team_probe = await ac.post(
            "/api/v1/entries",
            headers=bob_hdr,
            json={
                "summary": "probe team",
                "team_id": "alice-secret-team",
                "files": [{"filename": "a.md", "content": "x"}],
            },
        )
        assert r_team_probe.status_code in (403, 404, 422), r_team_probe.text

        # Bob queries /audit-events (unfiltered and filtered by secret_slug)
        bob_audit_all = await ac.get("/api/v1/entries/audit-events", headers=bob_hdr)
        assert bob_audit_all.status_code == 200, bob_audit_all.text
        bob_items = bob_audit_all.json()["items"]
        # Must NOT contain Alice's private entry slug, entry_id, owner_user_id, or secret_team_id
        for ev in bob_items:
            assert ev["entry_slug"] != secret_slug
            assert ev["owner_user_id"] != alice_id
            assert ev["team_id"] != secret_team_id

        bob_audit_slug = await ac.get(
            "/api/v1/entries/audit-events",
            headers=bob_hdr,
            params={"entry_slug": secret_slug, "action": "permission_denied"},
        )
        assert bob_audit_slug.status_code == 200, bob_audit_slug.text
        assert bob_audit_slug.json()["total"] == 0
        assert bob_audit_slug.json()["items"] == []

        # Alice (owner) STILL sees Bob's denied attempts against her private entry
        alice_audit = await ac.get(
            "/api/v1/entries/audit-events",
            headers=alice_hdr,
            params={"entry_slug": secret_slug, "action": "permission_denied"},
        )
        assert alice_audit.status_code == 200, alice_audit.text
        assert alice_audit.json()["total"] == 2
        assert all(ev["actor_user_id"] == bob_id for ev in alice_audit.json()["items"])

        # Alice's own restricted API key (delete_policy=disabled) denied on her own entry:
        # Alice STILL sees that permission_denied event (owner_user_id == alice_id)
        alice_nodel_key = await _create_api_key(
            ac, alice_jwt, name="no-del-key", scopes=["read", "write", "delete"], delete_policy="disabled"
        )
        r_self_del = await ac.delete(
            f"/api/v1/entries/{secret_slug}",
            headers={"X-API-Key": alice_nodel_key},
        )
        assert r_self_del.status_code == 403, r_self_del.text

        alice_audit_after = await ac.get(
            "/api/v1/entries/audit-events",
            headers=alice_hdr,
            params={"entry_slug": secret_slug, "action": "permission_denied"},
        )
        assert alice_audit_after.status_code == 200
        assert alice_audit_after.json()["total"] == 3
