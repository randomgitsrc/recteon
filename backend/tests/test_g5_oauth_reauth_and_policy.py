# @contract: G5-C3
"""G5-C3 tests: OAuth re-authorization echo/clear, default_visibility/team consistency, and revoked agent_key reuse isolation."""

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


async def _register(ac: AsyncClient, username: str) -> tuple[str, int]:
    r = await ac.post("/api/v1/auth/register", json={"username": username, "password": "password123"})
    assert r.status_code in (200, 201), r.text
    return r.json()["access_token"], r.json()["user"]["id"]


async def _register_client(ac: AsyncClient, name: str = "Gemini") -> tuple[str, str]:
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
    r = await ac.post(
        "/oauth/register",
        json={
            "client_name": name,
            "redirect_uris": [redirect_uri],
            "token_endpoint_auth_method": "none",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["client_id"], redirect_uri


async def _get_context(ac: AsyncClient, jwt: str, issuer: str, client_id: str, redirect_uri: str, state: str):
    verifier = f"verifier-{state}-" + ("v" * 32)
    challenge = _make_pkce_challenge(verifier)
    r = await ac.get(
        "/api/v1/oauth/consent-context",
        headers={"Authorization": f"Bearer {jwt}", "Origin": issuer},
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
    assert r.status_code == 200, r.text
    return r.json(), verifier


async def _approve_and_exchange(
    ac: AsyncClient,
    jwt: str,
    issuer: str,
    client_id: str,
    redirect_uri: str,
    state: str,
    csrf_token: str,
    verifier: str,
    governance: dict,
) -> tuple[str, int]:
    sub = await ac.post(
        "/api/v1/oauth/authorize/consent",
        headers={
            "Authorization": f"Bearer {jwt}",
            "Origin": issuer,
            "X-CSRF-Token": csrf_token,
        },
        json={
            "decision": "approve",
            "client_id": client_id,
            "state": state,
            "csrf_token": csrf_token,
            **governance,
        },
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
    mcp_at = tok.json()["access_token"]

    exch = await ac.post(
        "/api/v1/auth/oauth/exchange",
        headers={"Authorization": f"Bearer {jwt}"},
        json={"subject_token": mcp_at, "expected_audience": f"{issuer}/mcp"},
    )
    assert exch.status_code == 200, exch.text
    return exch.json()["access_token"], grant_id


@pytest.mark.asyncio
async def test_g5_c3_reauth_echo_clear_and_team_visibility_consistency(tmp_path: Path):
    """Re-authorization echoes existing governance, clearing/switching visibility clears stale default_team_id, and team visibility requires a team."""
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        jwt, _ = await _register(ac, "alice_reauth")
        auth_hdr = {"Authorization": f"Bearer {jwt}"}

        # Create team
        t = await ac.post("/api/v1/teams", headers=auth_hdr, json={"name": "Lab"})
        assert t.status_code == 201, t.text
        team_slug = t.json()["slug"]

        client_id, redirect_uri = await _register_client(ac, "Gemini Lab")

        # 1. First authorization: default_visibility=team WITHOUT team_id must be rejected (422)
        ctx0, _v0 = await _get_context(ac, jwt, issuer, client_id, redirect_uri, "st-bad")
        assert ctx0["already_granted"] is False
        assert ctx0["existing_governance"] is None
        bad_sub = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**auth_hdr, "Origin": issuer, "X-CSRF-Token": ctx0["csrf_token"]},
            json={
                "decision": "approve",
                "client_id": client_id,
                "state": "st-bad",
                "csrf_token": ctx0["csrf_token"],
                "default_visibility": "team",
            },
        )
        assert bad_sub.status_code == 422, bad_sub.text

        # 2. Valid authorization with team visibility + own_only + agent_key + display_label
        # Note: CSRF was NOT consumed by validation error above, so we can reuse ctx0["csrf_token"]!
        api_tok1, grant_id1 = await _approve_and_exchange(
            ac,
            jwt,
            issuer,
            client_id,
            redirect_uri,
            "st-bad",
            ctx0["csrf_token"],
            _v0,
            {
                "display_label": "Gemini Lab",
                "agent_key": "google-x",
                "default_visibility": "team",
                "default_team_id": team_slug,
                "delete_policy": "own_only",
            },
        )

        # Verify /api/v1/auth/me exposes default_team_slug
        me1 = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {api_tok1}"})
        assert me1.status_code == 200, me1.text
        cred1 = me1.json()["credential"]
        assert cred1["agent_key"] == "google-x"
        assert cred1["default_visibility"] == "team"
        assert cred1["default_team_slug"] == team_slug
        assert cred1["delete_policy"] == "own_only"

        # Entry created without explicit team/visibility goes to lab-team
        e1 = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {api_tok1}"},
            json={"summary": "Team default entry", "files": [{"filename": "a.md", "content": "hi"}]},
        )
        assert e1.status_code == 201, e1.text
        e1_detail = (await ac.get(f"/api/v1/entries/{e1.json()['slug']}", headers=auth_hdr)).json()
        assert e1_detail["team"]["slug"] == team_slug
        assert e1.json()["is_public"] is False

        # 3. Re-authorization: consent-context MUST echo existing_governance accurately
        ctx2, v2 = await _get_context(ac, jwt, issuer, client_id, redirect_uri, "st-reauth")
        assert ctx2["already_granted"] is True
        eg = ctx2["existing_governance"]
        assert eg is not None
        assert eg["display_label"] == "Gemini Lab"
        assert eg["agent_key"] == "google-x"
        assert eg["default_visibility"] == "team"
        assert eg["default_team_slug"] == team_slug
        assert eg["delete_policy"] == "own_only"

        # Switch default_visibility to private WITHOUT passing default_team_id, and clear display_label
        api_tok2, grant_id2 = await _approve_and_exchange(
            ac,
            jwt,
            issuer,
            client_id,
            redirect_uri,
            "st-reauth",
            ctx2["csrf_token"],
            v2,
            {
                "display_label": None,
                "default_visibility": "private",
                "delete_policy": "any",
            },
        )
        assert grant_id2 == grant_id1  # same active grant reused

        # Stale default_team_id MUST be cleared and NOT silently route entries to lab-team!
        me2 = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {api_tok2}"})
        assert me2.status_code == 200, me2.text
        cred2 = me2.json()["credential"]
        assert cred2["display_label"] is None
        assert cred2["default_visibility"] == "private"
        assert cred2["default_team_id"] is None
        assert cred2["default_team_slug"] is None
        assert cred2["delete_policy"] == "any"

        e2 = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {api_tok2}"},
            json={"summary": "Private after switch", "files": [{"filename": "b.md", "content": "priv"}]},
        )
        assert e2.status_code == 201, e2.text
        e2_detail = (await ac.get(f"/api/v1/entries/{e2.json()['slug']}", headers=auth_hdr)).json()
        assert e2_detail.get("team") is None
        assert e2.json()["is_public"] is False


@pytest.mark.asyncio
async def test_g5_c3_revoked_agent_key_reusable_without_identity_confusion(tmp_path: Path):
    """Revoking and reconnecting with the same agent_key mints a new grant_id and keeps own_only / snapshot isolation."""
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        jwt, _ = await _register(ac, "alice_reuse")
        auth_hdr = {"Authorization": f"Bearer {jwt}"}
        client_id, redirect_uri = await _register_client(ac, "Gemini Reuse")

        # First connection with agent_key='google-x', delete_policy='own_only'
        ctx1, v1 = await _get_context(ac, jwt, issuer, client_id, redirect_uri, "st-1")
        tok1, grant1 = await _approve_and_exchange(
            ac,
            jwt,
            issuer,
            client_id,
            redirect_uri,
            "st-1",
            ctx1["csrf_token"],
            v1,
            {"agent_key": "google-x", "display_label": "Old Gemini", "delete_policy": "own_only"},
        )

        # Create entry under grant1
        e1 = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {tok1}"},
            json={"summary": "Created by old grant", "files": [{"filename": "old.md", "content": "1"}]},
        )
        assert e1.status_code == 201, e1.text
        old_slug = e1.json()["slug"]

        # Revoke grant1
        rev = await ac.delete(f"/api/v1/auth/oauth/grants/{grant1}", headers=auth_hdr)
        assert rev.status_code in (200, 204), rev.text

        # Reconnect with the SAME agent_key='google-x' -> succeeds with a NEW grant_id
        ctx2, v2 = await _get_context(ac, jwt, issuer, client_id, redirect_uri, "st-2")
        assert ctx2["already_granted"] is False
        tok2, grant2 = await _approve_and_exchange(
            ac,
            jwt,
            issuer,
            client_id,
            redirect_uri,
            "st-2",
            ctx2["csrf_token"],
            v2,
            {"agent_key": "google-x", "display_label": "New Gemini", "delete_policy": "own_only"},
        )
        assert grant2 != grant1

        # New grant with own_only MUST NOT be able to delete entry created by revoked grant1
        del_old = await ac.delete(
            f"/api/v1/entries/{old_slug}",
            headers={"Authorization": f"Bearer {tok2}"},
        )
        assert del_old.status_code == 403, del_old.text

        # Historical snapshot on old_slug still points to grant1 & "Old Gemini"
        detail = await ac.get(f"/api/v1/entries/{old_slug}", headers=auth_hdr)
        assert detail.status_code == 200, detail.text
        created_by = detail.json()["origin"]["created_by"]
        assert created_by["credential_id"] == grant1
        assert created_by["display_label"] == "Old Gemini"
