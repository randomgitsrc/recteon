# @contract: G5-C3
"""Regression tests for unified credential default_visibility/default_team_id policy consistency.

Covers both API Keys and OAuth Grants in isolated test databases:
- Legacy conflicting DB rows (private+team -> private without team leak; public+team -> team without visibility expansion)
- Partial single-field updates (cannot bypass consistency validation or resurrect stale team_id)
- Unified view across entry publishing, get_profile, OAuth consent-context, and credential settings listings
- Normal team publishing and explicit caller publish parameter precedence
"""

from __future__ import annotations

import base64
import hashlib
import urllib.parse
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session

from recteon.config import RecteonAuth, RecteonConfig, RecteonOAuth, RecteonServer, RecteonStorage
from recteon.main import create_app
from recteon.models import ApiKey, Entry, OAuthGrant, Team, TeamMember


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


async def _register_user(ac: AsyncClient, username: str) -> tuple[str, int]:
    resp = await ac.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Password123!"},
    )
    assert resp.status_code in (200, 201), resp.text
    token = resp.json()["access_token"]
    me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    return token, me.json()["id"]


def _pkce_pair(verifier: str = "policy-consistency-verifier-1234567890") -> tuple[str, str]:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


async def _issue_oauth_token(
    ac: AsyncClient,
    user_jwt: str,
    *,
    issuer: str = "https://hub.recteon.com",
    client_name: str = "Policy Test Client",
    consent_extra: dict | None = None,
    client_id: str | None = None,
) -> tuple[str, str, int]:
    """Register (or reuse) OAuth client, complete consent + PKCE exchange, return (token, client_id, grant_id)."""
    redirect_uri = "https://client.example.com/callback"
    if client_id is None:
        reg = await ac.post(
            "/oauth/register",
            json={
                "client_name": client_name,
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
        assert reg.status_code in (200, 201), reg.text
        client_id = reg.json()["client_id"]

    verifier, challenge = _pkce_pair(f"verifier-{client_id}-" + "x" * 32)
    ctx = await ac.get(
        "/api/v1/oauth/consent-context",
        headers={"Authorization": f"Bearer {user_jwt}"},
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "read write delete",
            "state": "state-1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": f"{issuer}/mcp",
        },
    )
    assert ctx.status_code == 200, ctx.text
    csrf_token = ctx.json()["csrf_token"]
    request_id = ctx.json()["request_id"]

    payload = {
        "request_id": request_id,
        "csrf_token": csrf_token,
        "decision": "approve",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": "read write delete",
        "state": "state-1",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": f"{issuer}/mcp",
    }
    if consent_extra:
        payload.update(consent_extra)

    sub = await ac.post(
        "/api/v1/oauth/authorize/consent",
        headers={"Authorization": f"Bearer {user_jwt}", "Origin": issuer, "X-CSRF-Token": csrf_token},
        json=payload,
    )
    assert sub.status_code == 200, sub.text
    parsed = urllib.parse.urlparse(sub.json()["redirect_to"])
    code = urllib.parse.parse_qs(parsed.query)["code"][0]

    tok = await ac.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": f"{issuer}/mcp",
        },
    )
    assert tok.status_code == 200, tok.text
    mcp_at = tok.json()["access_token"]
    exch = await ac.post(
        "/api/v1/auth/oauth/exchange",
        headers={"Authorization": f"Bearer {user_jwt}"},
        json={"subject_token": mcp_at, "expected_audience": f"{issuer}/mcp"},
    )
    assert exch.status_code == 200, exch.text
    access_token = exch.json()["access_token"]

    me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me.status_code == 200, me.text
    grant_id = me.json()["credential"]["id"]
    return access_token, client_id, grant_id


@pytest.mark.asyncio
async def test_api_key_legacy_conflicts_partial_updates_and_explicit_overrides(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_jwt, user_id = await _register_user(ac, "alice")

        with Session(app.state.engine) as session:
            t1 = Team(name="Alpha", slug="alpha", owner_id=user_id)
            t2 = Team(name="Beta", slug="beta", owner_id=user_id)
            session.add(t1)
            session.add(t2)
            session.flush()
            session.add(TeamMember(team_id=t1.id, user_id=user_id, role="owner"))
            session.add(TeamMember(team_id=t2.id, user_id=user_id, role="owner"))
            session.commit()
            t1_id, t2_id = t1.id, t2.id

        ck = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"name": "legacy-key", "scopes": ["read", "write", "delete"]},
        )
        assert ck.status_code in (200, 201), ck.text
        key_id = ck.json()["id"]
        key_raw = ck.json()["key"]

        # 1. Legacy conflicting DB row: default_visibility='private' + stale default_team_id=t1
        with Session(app.state.engine) as session:
            k = session.get(ApiKey, key_id)
            assert k is not None
            k.default_visibility = "private"
            k.default_team_id = t1_id
            session.add(k)
            session.commit()

        # Unified read: get_profile & list_api_keys both report private / no team
        me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {key_raw}"})
        assert me.status_code == 200
        assert me.json()["credential"]["default_visibility"] == "private"
        assert me.json()["credential"]["default_team_id"] is None
        assert me.json()["credential"]["default_team_slug"] is None

        lst = await ac.get("/api/v1/apikeys", headers={"Authorization": f"Bearer {user_jwt}"})
        k_item = next(item for item in (lst.json()["items"] if isinstance(lst.json(), dict) and "items" in lst.json() else lst.json()) if item["id"] == key_id)
        assert k_item["default_visibility"] == "private"
        assert k_item["default_team_id"] is None
        assert k_item["default_team_slug"] is None

        # Actual publish MUST be private (NEVER routed to stale t1!)
        r_priv = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={"summary": "Must Stay Private", "content": "no team leak"},
        )
        assert r_priv.status_code in (200, 201), r_priv.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_priv.json()["id"])
            assert e is not None
            assert e.team_id is None
            assert e.is_public is False

        # Partial update on legacy ('private', t1_id) sending ONLY default_visibility='team' must reject (no stale resurrection)
        p_resurrect = await ac.patch(
            f"/api/v1/apikeys/{key_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"default_visibility": "team"},
        )
        assert p_resurrect.status_code == 422, p_resurrect.text

        # Partial update sending ONLY default_team_id while default_visibility='private' must reject
        p_priv_team = await ac.patch(
            f"/api/v1/apikeys/{key_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"default_team_id": "alpha"},
        )
        assert p_priv_team.status_code == 422, p_priv_team.text

        # 2. Legacy conflicting DB row: default_visibility='public' + legacy default_team_id=t1
        # Must NOT expand visibility to world-public: resolves to ('team', t1) everywhere
        with Session(app.state.engine) as session:
            k = session.get(ApiKey, key_id)
            assert k is not None
            k.default_visibility = "public"
            k.default_team_id = t1_id
            session.add(k)
            session.commit()

        me2 = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {key_raw}"})
        assert me2.json()["credential"]["default_visibility"] == "team"
        assert me2.json()["credential"]["default_team_id"] == t1_id
        assert me2.json()["credential"]["default_team_slug"] == "alpha"

        lst2 = await ac.get("/api/v1/apikeys", headers={"Authorization": f"Bearer {user_jwt}"})
        k_item2 = next(item for item in (lst2.json()["items"] if isinstance(lst2.json(), dict) and "items" in lst2.json() else lst2.json()) if item["id"] == key_id)
        assert k_item2["default_visibility"] == "team"
        assert k_item2["default_team_id"] == t1_id
        assert k_item2["default_team_slug"] == "alpha"

        r_team_safe = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={"summary": "No Public Expansion", "content": "stays team"},
        )
        assert r_team_safe.status_code in (200, 201), r_team_safe.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_team_safe.json()["id"])
            assert e is not None
            assert e.team_id == t1_id
            assert e.is_public is False

        # 3. Clean team configuration + partial clear rejection + explicit caller overrides
        p_clean_team = await ac.patch(
            f"/api/v1/apikeys/{key_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"default_visibility": "team", "default_team_id": "alpha"},
        )
        assert p_clean_team.status_code == 200, p_clean_team.text

        # Partial update clearing ONLY default_team_id while default_visibility='team' must reject
        p_clear_team_only = await ac.patch(
            f"/api/v1/apikeys/{key_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"default_team_id": None},
        )
        assert p_clear_team_only.status_code == 422, p_clear_team_only.text

        # Normal team publishing
        r_norm = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={"summary": "Normal Team", "content": "team default"},
        )
        assert r_norm.status_code in (200, 201), r_norm.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_norm.json()["id"])
            assert e is not None and e.team_id == t1_id and e.is_public is False

        # Explicit caller team_id='beta' overrides default_team_id='alpha'
        r_exp_team = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={"summary": "Explicit Beta", "content": "beta", "team_id": "beta"},
        )
        assert r_exp_team.status_code in (200, 201), r_exp_team.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_exp_team.json()["id"])
            assert e is not None and e.team_id == t2_id and e.is_public is False

        # Explicit caller is_public=True (without team_id) overrides default_team_id
        r_exp_pub = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={"summary": "Explicit Public", "content": "public", "is_public": True},
        )
        assert r_exp_pub.status_code in (200, 201), r_exp_pub.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_exp_pub.json()["id"])
            assert e is not None and e.team_id is None and e.is_public is True

        # Explicit caller is_public=False (without team_id) overrides default_team_id -> private
        r_exp_priv = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={"summary": "Explicit Private", "content": "private", "is_public": False},
        )
        assert r_exp_priv.status_code in (200, 201), r_exp_priv.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_exp_priv.json()["id"])
            assert e is not None and e.team_id is None and e.is_public is False

        # Switching ONLY default_visibility='private' clears default_team_id in DB
        p_switch_priv = await ac.patch(
            f"/api/v1/apikeys/{key_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"default_visibility": "private"},
        )
        assert p_switch_priv.status_code == 200, p_switch_priv.text
        assert p_switch_priv.json()["default_team_id"] is None
        with Session(app.state.engine) as session:
            k = session.get(ApiKey, key_id)
            assert k is not None and k.default_team_id is None and k.default_visibility == "private"


@pytest.mark.asyncio
async def test_oauth_grant_legacy_conflicts_partial_updates_and_consent_consistency(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_jwt, user_id = await _register_user(ac, "bob")

        with Session(app.state.engine) as session:
            t1 = Team(name="Lab", slug="lab", owner_id=user_id)
            session.add(t1)
            session.flush()
            session.add(TeamMember(team_id=t1.id, user_id=user_id, role="owner"))
            session.commit()
            t1_id = t1.id

        access_token, client_id, grant_id = await _issue_oauth_token(
            ac, user_jwt, issuer=issuer
        )

        # 1. Legacy conflicting OAuthGrant row: default_visibility='private' + stale default_team_id=t1
        with Session(app.state.engine) as session:
            g = session.get(OAuthGrant, grant_id)
            assert g is not None
            g.default_visibility = "private"
            g.default_team_id = t1_id
            session.add(g)
            session.commit()

        # get_profile, list_oauth_grants, and consent-context all agree: private, no team
        me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
        assert me.status_code == 200
        assert me.json()["credential"]["default_visibility"] == "private"
        assert me.json()["credential"]["default_team_id"] is None
        assert me.json()["credential"]["default_team_slug"] is None

        grants = await ac.get("/api/v1/auth/oauth/grants", headers={"Authorization": f"Bearer {user_jwt}"})
        g_item = next(item for item in grants.json()["items"] if item["grant_id"] == grant_id)
        assert g_item["default_visibility"] == "private"
        assert g_item["default_team_id"] is None
        assert g_item["default_team_slug"] is None

        _, challenge = _pkce_pair("ctx-check-1")
        ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            headers={"Authorization": f"Bearer {user_jwt}"},
            params={
                "client_id": client_id,
                "redirect_uri": "https://client.example.com/callback",
                "response_type": "code",
                "scope": "read write delete",
                "state": "s2",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": f"{issuer}/mcp",
            },
        )
        assert ctx.status_code == 200
        eg = ctx.json()["existing_governance"]
        assert eg["default_visibility"] == "private"
        assert eg["default_team_id"] is None
        assert eg["default_team_slug"] is None

        # Publishing via OAuth token MUST be private (NEVER routed to stale t1!)
        r_priv = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"summary": "OAuth Private", "content": "no stale team leak"},
        )
        assert r_priv.status_code in (200, 201), r_priv.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_priv.json()["id"])
            assert e is not None and e.team_id is None and e.is_public is False

        # Partial update on OAuth grant: setting ONLY default_team_id while private must reject
        p_bad = await ac.patch(
            f"/api/v1/auth/oauth/grants/{grant_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"default_team_id": "lab"},
        )
        assert p_bad.status_code == 422, p_bad.text

        # 2. Legacy conflicting OAuthGrant row: default_visibility='public' + legacy default_team_id=t1
        # Must NOT expand visibility to world-public: resolves to ('team', t1) everywhere
        with Session(app.state.engine) as session:
            g = session.get(OAuthGrant, grant_id)
            assert g is not None
            g.default_visibility = "public"
            g.default_team_id = t1_id
            session.add(g)
            session.commit()

        me2 = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
        assert me2.json()["credential"]["default_visibility"] == "team"
        assert me2.json()["credential"]["default_team_id"] == t1_id
        assert me2.json()["credential"]["default_team_slug"] == "lab"

        ctx2 = await ac.get(
            "/api/v1/oauth/consent-context",
            headers={"Authorization": f"Bearer {user_jwt}"},
            params={
                "client_id": client_id,
                "redirect_uri": "https://client.example.com/callback",
                "response_type": "code",
                "scope": "read write delete",
                "state": "s3",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": f"{issuer}/mcp",
            },
        )
        assert ctx2.json()["existing_governance"]["default_visibility"] == "team"
        assert ctx2.json()["existing_governance"]["default_team_id"] == t1_id
        assert ctx2.json()["existing_governance"]["default_team_slug"] == "lab"

        r_team = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"summary": "OAuth Stays Team", "content": "no public expansion"},
        )
        assert r_team.status_code in (200, 201), r_team.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_team.json()["id"])
            assert e is not None and e.team_id == t1_id and e.is_public is False

        # Explicit is_public=True overrides team default cleanly
        r_pub = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"summary": "OAuth Explicit Public", "content": "pub", "is_public": True},
        )
        assert r_pub.status_code in (200, 201), r_pub.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, r_pub.json()["id"])
            assert e is not None and e.team_id is None and e.is_public is True
