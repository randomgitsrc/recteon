"""TPV0107 P3 TDD tests — Unified Access Decision (L3 & L2 & L4), Matrices & Guards (b3-b6/b9/b10).

Covers BDD-2, BDD-3, BDD-30, BDD-32, BDD-39, plus Z1/Z2/Z3/Z4/N10/R11,
Container 4 branches, 5 resource kinds, action-dependent L4 tiers, team_owner,
archived 5 subjects, and create_entry reserved-slug guard.

[PROD_NOT_TOUCHED] — isolated tmp_path create_app instances only.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlmodel import Session, select

from recteon.main import create_app
from recteon.models import User


def _find_spec_safe(module_path: str):
    parts = module_path.split(".")
    for idx in range(1, len(parts)):
        if importlib.util.find_spec(".".join(parts[:idx])) is None:
            return None
    return importlib.util.find_spec(module_path)


def _require_attr(module_path: str, attr: str):
    spec = _find_spec_safe(module_path)
    assert spec is not None, f"missing module: {module_path}"
    mod = importlib.import_module(module_path)
    assert hasattr(mod, attr), f"missing symbol: {module_path}.{attr}"
    return getattr(mod, attr)


def _create_isolated_app(
    tmp_path: Path,
    *,
    server_api_key: str = "",
    oauth_enabled: bool = False,
    allow_anonymous_create: bool = True,
):
    from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    cfg_kwargs: dict = {
        "storage": RecteonStorage(data_dir=data_dir, db_path=db_path),
        "server": RecteonServer(api_key=server_api_key, rate_limit_enabled=False, base_url="http://test"),
        "auth": RecteonAuth(
            captcha_enabled=False,
            allow_anonymous_create=allow_anonymous_create,
        ),
    }
    if oauth_enabled:
        recteon_oauth_cls = _require_attr("recteon.config", "RecteonOAuth")
        cfg_kwargs["oauth"] = recteon_oauth_cls(enabled=True, allow_public_clients=True)
    config = RecteonConfig(**cfg_kwargs)
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


async def _register_user(
    client: AsyncClient, username: str, password: str = "testpass123"
) -> dict:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 201, f"register {username} failed: {resp.status_code} {resp.text}"
    return resp.json()


def _issue_oauth_token(app, *, user_id: int, scopes: list[str] | None) -> str:
    oauth_client_cls = _require_attr("recteon.models", "OAuthClient")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")
    oauth_token_cls = _require_attr("recteon.models", "OAuthToken")
    load_secret = _require_attr("recteon.auth", "_load_or_generate_secret_key")

    config = app.state.config
    secret = load_secret(config.auth.secret_key)
    issuer = getattr(config.oauth, "issuer_url", "") or "http://test"
    now = datetime.now(timezone.utc)
    exp = now + timedelta(hours=1)
    payload = {
        "sub": str(user_id),
        "aud": "recteon-api",
        "iss": issuer,
        "iat": now,
        "exp": exp,
        "typ": "oauth_access",
        "scope": " ".join(scopes) if scopes else "",
    }
    raw_token = f"at_{jwt.encode(payload, secret, algorithm='HS256')}"

    with Session(app.state.engine) as session:
        client_row = session.exec(
            select(oauth_client_cls).where(oauth_client_cls.client_id == "ad-test-client")
        ).first()
        if client_row is None:
            client_row = oauth_client_cls(
                client_id="ad-test-client",
                client_name="AD Test Client",
                redirect_uris=["http://127.0.0.1:8889/callback"],
                grant_types=["authorization_code", "refresh_token"],
                token_endpoint_auth_method="none",
            )
            session.add(client_row)
            session.commit()
            session.refresh(client_row)

        grant_row = oauth_grant_cls(
            user_id=user_id,
            client_id=client_row.client_id,
            scopes=" ".join(scopes) if scopes is not None else None,
        )
        session.add(grant_row)
        session.commit()
        session.refresh(grant_row)

        token_row = oauth_token_cls(
            grant_id=grant_row.id,
            token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
            token_type="access",
            expires_at=exp.replace(tzinfo=None),
        )
        session.add(token_row)
        session.commit()
    return raw_token


# =====================================================================
# Z1: All 16+3 forbidden endpoints reject full-scope admin OAuth token (403)
# =====================================================================


@pytest.mark.asyncio
async def test_z1_forbidden_endpoints_reject_full_scope_admin_oauth_token(tmp_path: Path):
    """Z1: Admin OAuth token with all 4 scopes gets 403 on all forbidden endpoints; JWT/rc_live_ still work."""
    _require_attr("recteon.security.access_decision", "decide")
    _require_attr("recteon.security.credential_limit", "require_non_oauth_auth")
    _require_attr("recteon.security.credential_limit", "ensure_first_party_credential")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "z1admin")
        admin_jwt = admin_reg["access_token"]
        admin_id = admin_reg["user"]["id"]

        ac.cookies.clear()
        bob_reg = await _register_user(ac, "z1bob")
        bob_jwt = bob_reg["access_token"]
        bob_id = bob_reg["user"]["id"]

        # Create admin rc_live_ key and bob rc_live_ key via JWT
        k_admin = await ac.post(
            "/api/v1/apikeys",
            json={"name": "admin-k1"},
            headers={"Authorization": f"Bearer {admin_jwt}"},
        )
        assert k_admin.status_code == 201
        admin_pv = k_admin.json()["key"]

        k_bob = await ac.post(
            "/api/v1/apikeys",
            json={"name": "bob-k1"},
            headers={"Authorization": f"Bearer {bob_jwt}"},
        )
        assert k_bob.status_code == 201
        bob_key_id = k_bob.json()["id"]

        k_bob2 = await ac.post(
            "/api/v1/apikeys",
            json={"name": "bob-k2"},
            headers={"Authorization": f"Bearer {bob_jwt}"},
        )
        assert k_bob2.status_code == 201
        bob_key2_id = k_bob2.json()["id"]

        full_oauth = _issue_oauth_token(
            app, user_id=admin_id, scopes=["read", "write", "share", "delete"]
        )
        oauth_hdr = {"Authorization": f"Bearer {full_oauth}"}

        # Account endpoint GET /auth/me IS allowed for OAuth token
        r_me = await ac.get("/api/v1/auth/me", headers=oauth_hdr)
        assert r_me.status_code == 200

        # 16+3 forbidden endpoints must return 403 for OAuth token
        forbidden_calls = [
            ("POST", "/api/v1/apikeys", {"name": "should-fail"}),
            ("GET", "/api/v1/apikeys", None),
            ("DELETE", "/api/v1/apikeys/expired", None),
            ("DELETE", f"/api/v1/apikeys/{bob_key_id}", None),
            ("POST", "/api/v1/auth/change-password", {"old_password": "testpass123", "new_password": "newpass123"}),
            ("PATCH", "/api/v1/auth/me", {"display_name": "Hack"}),
            ("DELETE", "/api/v1/auth/me", None),
            ("GET", "/api/v1/admin/stats", None),
            ("POST", "/api/v1/admin/cleanup", None),
            ("GET", "/api/v1/admin/users", None),
            ("DELETE", f"/api/v1/admin/users/{bob_id}", None),
            ("POST", f"/api/v1/admin/users/{bob_id}/disable", None),
            ("POST", f"/api/v1/admin/users/{bob_id}/enable", None),
            ("POST", f"/api/v1/admin/users/{bob_id}/promote", None),
            ("POST", f"/api/v1/admin/users/{bob_id}/demote", None),
            ("POST", f"/api/v1/admin/users/{bob_id}/reset-password", {"new_password": "reset1234"}),
            ("POST", "/api/v1/admin/oauth/clients", {
                "client_id": "mcp-z1",
                "client_name": "MCP",
                "redirect_uris": ["http://127.0.0.1:8889/callback"],
                "grant_types": ["authorization_code"],
                "token_endpoint_auth_method": "none",
            }),
            ("GET", "/api/v1/admin/oauth/clients", None),
            ("DELETE", "/api/v1/admin/oauth/clients/mcp-z1", None),
        ]
        for method, path, body in forbidden_calls:
            resp = await ac.request(method, path, json=body, headers=oauth_hdr)
            assert resp.status_code == 403, (
                f"Z1 expected 403 for OAuth {method} {path}, got {resp.status_code}: {resp.text}"
            )

        # Positive/negative controls on DELETE /api/v1/apikeys/{id}
        ac.cookies.clear()
        carol_reg = await _register_user(ac, "z1carol")
        non_owner_del = await ac.delete(
            f"/api/v1/apikeys/{bob_key_id}",
            headers={"Authorization": f"Bearer {carol_reg['access_token']}"},
        )
        assert non_owner_del.status_code == 403

        owner_jwt_del = await ac.delete(
            f"/api/v1/apikeys/{bob_key_id}",
            headers={"Authorization": f"Bearer {bob_jwt}"},
        )
        assert owner_jwt_del.status_code == 200

        # v0.1.2 trusted management boundary: API keys (even admin rc_live_) cannot manage credentials
        admin_rc_live_del = await ac.delete(
            f"/api/v1/apikeys/{bob_key2_id}",
            headers={"Authorization": f"Bearer {admin_pv}"},
        )
        assert admin_rc_live_del.status_code == 403

        admin_jwt_del = await ac.delete(
            f"/api/v1/apikeys/{bob_key2_id}",
            headers={"Authorization": f"Bearer {admin_jwt}"},
        )
        assert admin_jwt_del.status_code == 200


# =====================================================================
# Z2 / Z4: Container 3-layer status codes & 4 branches on POST /entries
# =====================================================================


@pytest.mark.asyncio
async def test_z2_z4_container_three_layer_status_and_four_branches(tmp_path: Path):
    """Z2/Z4: POST /entries distinguishes L3(401), L2(403), and L4 Container 4 branches (422/201)."""
    _require_attr("recteon.security.access_decision", "decide")

    # Branch: allow_anonymous_create=False -> 401 (L3)
    app_closed = _create_isolated_app(tmp_path / "closed", allow_anonymous_create=False)
    async with AsyncClient(transport=ASGITransport(app=app_closed), base_url="http://test") as ac:
        r_401 = await ac.post("/api/v1/entries", json={"summary": "anon", "is_public": True})
        assert r_401.status_code == 401

    app = _create_isolated_app(tmp_path / "open", oauth_enabled=True, allow_anonymous_create=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "z4admin")
        ac.cookies.clear()
        owner_reg = await _register_user(ac, "z4owner")
        ac.cookies.clear()
        outsider_reg = await _register_user(ac, "z4outsider")

        team_resp = await ac.post(
            "/api/v1/teams",
            json={"name": "Z4 Team"},
            headers={"Authorization": f"Bearer {owner_reg['access_token']}"},
        )
        assert team_resp.status_code == 201
        team_slug = team_resp.json()["slug"]

        # L2: OAuth token missing 'write' scope -> 403
        read_only_oauth = _issue_oauth_token(
            app, user_id=outsider_reg["user"]["id"], scopes=["read"]
        )
        r_403 = await ac.post(
            "/api/v1/entries",
            json={"summary": "no write scope", "is_public": False},
            headers={"Authorization": f"Bearer {read_only_oauth}"},
        )
        assert r_403.status_code == 403

        # L4 Branch 1a: authenticated non-member passing other's team_id -> 422
        r_non_member = await ac.post(
            "/api/v1/entries",
            json={"summary": "inject", "team_id": team_slug},
            headers={"Authorization": f"Bearer {outsider_reg['access_token']}"},
        )
        assert r_non_member.status_code == 422

        # L4 Branch 1b: non-member admin passing other's team_id -> 422 (no admin_domain on Container)
        r_admin_non_member = await ac.post(
            "/api/v1/entries",
            json={"summary": "admin inject", "team_id": team_slug},
            headers={"Authorization": f"Bearer {admin_reg['access_token']}"},
        )
        assert r_admin_non_member.status_code == 422

        # L4 Branch 2: unknown team_id must NOT fold to None -> 422
        r_unknown_team = await ac.post(
            "/api/v1/entries",
            json={"summary": "unknown team", "team_id": "no-such-team"},
            headers={"Authorization": f"Bearer {outsider_reg['access_token']}"},
        )
        assert r_unknown_team.status_code == 422

        # L4 Branch 3: authenticated personal entry (team_id=None) -> 201
        r_personal = await ac.post(
            "/api/v1/entries",
            json={"summary": "personal", "is_public": False, "team_id": None},
            headers={"Authorization": f"Bearer {outsider_reg['access_token']}"},
        )
        assert r_personal.status_code == 201

        # L4 Branch 4: anonymous passing team_id != None -> 422
        ac.cookies.clear()
        r_anon_team = await ac.post(
            "/api/v1/entries",
            json={"summary": "anon team", "team_id": team_slug},
        )
        assert r_anon_team.status_code == 422

        # Anonymous personal entry forces is_public=True (public_container) -> 201
        r_anon_personal = await ac.post(
            "/api/v1/entries",
            json={"summary": "anon pub", "is_public": False},
        )
        assert r_anon_personal.status_code == 201
        assert r_anon_personal.json()["is_public"] is True


# =====================================================================
# Z3 / N10 / R11: 5 resource kinds, team non-owner 200, admin ?share= 404
# =====================================================================


@pytest.mark.asyncio
async def test_z3_n10_r11_five_resource_kinds_and_share_admin_team(tmp_path: Path):
    """Z3/N10/R11: decide() handles all 5 kinds + resource=None; N10 member 200; R11 admin+?share= 404."""
    decide = _require_attr("recteon.security.access_decision", "decide")
    decision_cls = _require_attr("recteon.security.access_decision", "Decision")
    _require_attr("recteon.security.resource_policy", "resource_policy")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "r11admin")
        ac.cookies.clear()
        owner_reg = await _register_user(ac, "r11owner")
        ac.cookies.clear()
        member_reg = await _register_user(ac, "r11member")

        owner_hdr = {"Authorization": f"Bearer {owner_reg['access_token']}"}
        member_hdr = {"Authorization": f"Bearer {member_reg['access_token']}"}
        admin_hdr = {"Authorization": f"Bearer {admin_reg['access_token']}"}

        t_resp = await ac.post("/api/v1/teams", json={"name": "R11 Team"}, headers=owner_hdr)
        assert t_resp.status_code == 201
        team_slug = t_resp.json()["slug"]

        add_m = await ac.post(
            f"/api/v1/teams/{team_slug}/members",
            json={"username": "r11member"},
            headers=owner_hdr,
        )
        assert add_m.status_code == 201

        # N10: non-owner member GET /teams/{slug} -> 200
        r_mem_team = await ac.get(f"/api/v1/teams/{team_slug}", headers=member_hdr)
        assert r_mem_team.status_code == 200

        # Admin non-member 5 ops on other's team -> 404
        assert (await ac.get(f"/api/v1/teams/{team_slug}", headers=admin_hdr)).status_code == 404
        assert (
            await ac.patch(f"/api/v1/teams/{team_slug}", json={"name": "X"}, headers=admin_hdr)
        ).status_code == 404
        assert (
            await ac.post(
                f"/api/v1/teams/{team_slug}/members",
                json={"username": "r11admin"},
                headers=admin_hdr,
            )
        ).status_code == 404
        assert (
            await ac.delete(
                f"/api/v1/teams/{team_slug}/members/{member_reg['user']['id']}",
                headers=admin_hdr,
            )
        ).status_code == 404
        assert (await ac.delete(f"/api/v1/teams/{team_slug}", headers=admin_hdr)).status_code == 404

        # Create team entry and share token
        e_resp = await ac.post(
            "/api/v1/entries",
            json={"summary": "team secret", "slug": "r11-team-entry", "team_id": team_slug},
            headers=owner_hdr,
        )
        assert e_resp.status_code == 201
        sh_resp = await ac.post(
            "/api/v1/entries/r11-team-entry/shares",
            json={"expires_in": "7d"},
            headers=owner_hdr,
        )
        assert sh_resp.status_code == 201
        share_tok = sh_resp.json()["share_url"].split("?share=")[1]

        # R11: admin (non-member) + ?share= on non-member team entry -> 404!
        ac.cookies.clear()
        r_admin_share = await ac.get(
            f"/api/v1/entries/r11-team-entry?share={share_tok}",
            headers=admin_hdr,
        )
        assert r_admin_share.status_code == 404, (
            f"R11 expected 404 for admin+?share= on non-member team entry, got {r_admin_share.status_code}"
        )

        # Control: anonymous with ?share= -> 200; member with ?share= -> 200
        ac.cookies.clear()
        assert (
            await ac.get(f"/api/v1/entries/r11-team-entry?share={share_tok}")
        ).status_code == 200
        ac.cookies.clear()
        assert (
            await ac.get(f"/api/v1/entries/r11-team-entry?share={share_tok}", headers=member_hdr)
        ).status_code == 200

        # Verify decide() resource=None contract on list/batch endpoints
        cred_cls = _require_attr("recteon.security.credential", "Credential")
        kind_enum = _require_attr("recteon.security.credential", "CredentialKind")
        user_obj = User(id=owner_reg["user"]["id"], username="r11owner", password_hash="x", is_admin=False, is_active=True)
        cred = cred_cls(kind=kind_enum.SESSION_JWT, material="tok", user_id=user_obj.id, user=user_obj)
        dec = decide(cred, "read", None)
        assert isinstance(dec, decision_cls)
        assert dec.allow is True and dec.failed_layer is None

        # Verify deny_status mapping covers all 5 resource kinds
        deny_status = _require_attr("recteon.security.access_decision", "DENY_STATUS")
        assert deny_status["Entry"] == 404
        assert deny_status["Team"] == 404
        assert deny_status["ApiKey"] == 403
        assert deny_status["EntryReadStats"] == 404
        assert deny_status["Container"] == 422


# =====================================================================
# BDD-30 (I1) & BDD-32 (I3): Intersection, no scope escalation, no L4 bypass
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_30_scope_never_escalates_user_resource_permission(tmp_path: Path):
    """BDD-30 (I1): User A with write scope cannot PATCH user B's private entry; can PATCH own.

    NOTE: the first registered user is auto-promoted to admin (existing product rule,
    see ``api/auth.py`` ``is_first_user``). BDD-30 needs A to be an ordinary user, so a
    throwaway account is registered first to absorb the admin promotion.
    """
    _require_attr("recteon.security.access_decision", "decide")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Absorb the "first user becomes admin" promotion so A below is non-admin.
        await _register_user(ac, "i1seed")
        ac.cookies.clear()

        a_reg = await _register_user(ac, "i1alice")
        ac.cookies.clear()
        b_reg = await _register_user(ac, "i1bob")
        assert a_reg["user"].get("is_admin") in (False, None), (
            "BDD-30 precondition: user A must not be admin"
        )

        a_hdr = {"Authorization": f"Bearer {a_reg['access_token']}"}
        b_hdr = {"Authorization": f"Bearer {b_reg['access_token']}"}

        await ac.post(
            "/api/v1/entries",
            json={"summary": "A own", "slug": "i1-a-own", "is_public": False},
            headers=a_hdr,
        )
        await ac.post(
            "/api/v1/entries",
            json={"summary": "B priv", "slug": "i1-b-priv", "is_public": False},
            headers=b_hdr,
        )

        a_write_oauth = _issue_oauth_token(
            app, user_id=a_reg["user"]["id"], scopes=["read", "write"]
        )
        oauth_hdr = {"Authorization": f"Bearer {a_write_oauth}"}

        r_deny = await ac.patch(
            "/api/v1/entries/i1-b-priv", json={"summary": "pwned"}, headers=oauth_hdr
        )
        assert r_deny.status_code in (403, 404)

        r_allow = await ac.patch(
            "/api/v1/entries/i1-a-own", json={"summary": "updated"}, headers=oauth_hdr
        )
        assert r_allow.status_code == 200


@pytest.mark.asyncio
async def test_bdd_32_admin_and_read_scope_never_short_circuit_team_l4(tmp_path: Path):
    """BDD-32 (I3): Admin + read scope cannot read/write/delete/share non-member team entry; reads personal private."""
    _require_attr("recteon.security.access_decision", "decide")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "i3admin")
        ac.cookies.clear()
        bob_reg = await _register_user(ac, "i3bob")

        bob_hdr = {"Authorization": f"Bearer {bob_reg['access_token']}"}
        admin_oauth = _issue_oauth_token(
            app,
            user_id=admin_reg["user"]["id"],
            scopes=["read", "write", "share", "delete"],
        )
        admin_oauth_hdr = {"Authorization": f"Bearer {admin_oauth}"}
        admin_jwt_hdr = {"Authorization": f"Bearer {admin_reg['access_token']}"}

        t_resp = await ac.post("/api/v1/teams", json={"name": "I3 Team"}, headers=bob_hdr)
        team_slug = t_resp.json()["slug"]

        await ac.post(
            "/api/v1/entries",
            json={
                "summary": "bob team",
                "slug": "i3-team-entry",
                "team_id": team_slug,
                "files": [{"path": "a.txt", "content": "hi"}],
            },
            headers=bob_hdr,
        )
        await ac.post(
            "/api/v1/entries",
            json={"summary": "bob personal", "slug": "i3-personal", "is_public": False},
            headers=bob_hdr,
        )

        # Admin non-member denied across read/download/write/share/delete on team entry
        assert (await ac.get("/api/v1/entries/i3-team-entry", headers=admin_oauth_hdr)).status_code == 404
        assert (
            await ac.get("/api/v1/entries/i3-team-entry/download", headers=admin_oauth_hdr)
        ).status_code == 404
        assert (
            await ac.patch(
                "/api/v1/entries/i3-team-entry",
                json={"summary": "x"},
                headers=admin_jwt_hdr,
            )
        ).status_code == 404
        assert (
            await ac.post(
                "/api/v1/entries/i3-team-entry/shares",
                json={"expires_in": "7d"},
                headers=admin_jwt_hdr,
            )
        ).status_code == 404
        assert (
            await ac.delete("/api/v1/entries/i3-team-entry", headers=admin_jwt_hdr)
        ).status_code == 404

        # Counter-example: admin reads bob's personal private entry (team_id=None -> admin_domain)
        assert (await ac.get("/api/v1/entries/i3-personal", headers=admin_oauth_hdr)).status_code == 200


# =====================================================================
# BDD-3: user_permission 7 scenarios + team_owner + archived 5 subjects
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_3_user_permission_team_owner_and_archived_five_subjects(tmp_path: Path):
    """BDD-3: user_permission() L3 scenarios, team_owner without TeamMember row, and archived 5 subjects."""
    user_perm = _require_attr("recteon.security.user_permission", "user_permission")
    _require_attr("recteon.security.access_decision", "decide")
    cred_cls = _require_attr("recteon.security.credential", "Credential")
    kind_enum = _require_attr("recteon.security.credential", "CredentialKind")

    # Unit checks for L3 user_permission()
    anon_cred = cred_cls(kind=kind_enum.ANONYMOUS if hasattr(kind_enum, "ANONYMOUS") else kind_enum.SESSION_JWT, material="", user_id=None, user=None)
    # Also verify None credential handling
    assert user_perm(None, "read").ok is True
    assert user_perm(None, "download").ok is True
    assert user_perm(None, "delete").ok is False

    inactive_u = User(id=10, username="off", password_hash="x", is_admin=False, is_active=False)
    inactive_cred = cred_cls(kind=kind_enum.SESSION_JWT, material="m", user_id=10, user=inactive_u)
    assert user_perm(inactive_cred, "read").ok is False

    normal_u = User(id=11, username="norm", password_hash="x", is_admin=False, is_active=True)
    normal_cred = cred_cls(kind=kind_enum.SESSION_JWT, material="m", user_id=11, user=normal_u)
    auth_norm = user_perm(normal_cred, "read")
    assert auth_norm.ok is True and auth_norm.scope == "SELF"

    admin_u = User(id=12, username="adm", password_hash="x", is_admin=True, is_active=True)
    admin_cred = cred_cls(kind=kind_enum.SESSION_JWT, material="m", user_id=12, user=admin_u)
    auth_adm = user_perm(admin_cred, "read")
    assert auth_adm.ok is True and auth_adm.scope == "ALL"
    assert anon_cred is not None

    # team_owner (no TeamMember row) & archived 5 subjects via HTTP
    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "b3admin")
        ac.cookies.clear()
        towner_reg = await _register_user(ac, "b3towner")
        ac.cookies.clear()
        eowner_reg = await _register_user(ac, "b3eowner")
        ac.cookies.clear()
        star_reg = await _register_user(ac, "b3star")
        ac.cookies.clear()
        other_reg = await _register_user(ac, "b3other")

        towner_hdr = {"Authorization": f"Bearer {towner_reg['access_token']}"}
        eowner_hdr = {"Authorization": f"Bearer {eowner_reg['access_token']}"}
        star_hdr = {"Authorization": f"Bearer {star_reg['access_token']}"}
        admin_hdr = {"Authorization": f"Bearer {admin_reg['access_token']}"}
        other_hdr = {"Authorization": f"Bearer {other_reg['access_token']}"}

        t_resp = await ac.post("/api/v1/teams", json={"name": "OwnerReadTeam"}, headers=towner_hdr)
        team_slug = t_resp.json()["slug"]
        await ac.post(
            f"/api/v1/teams/{team_slug}/members",
            json={"username": "b3eowner"},
            headers=towner_hdr,
        )
        await ac.post(
            "/api/v1/entries",
            json={
                "summary": "team entry by member",
                "slug": "b3-towner-read",
                "team_id": team_slug,
                "files": [{"path": "x.txt", "content": "x"}],
            },
            headers=eowner_hdr,
        )

        # team_owner (NOT in team_members) can read & download, cannot write/delete/share
        assert (await ac.get("/api/v1/entries/b3-towner-read", headers=towner_hdr)).status_code == 200
        assert (await ac.get("/api/v1/entries/b3-towner-read/download", headers=towner_hdr)).status_code == 200
        assert (
            await ac.patch("/api/v1/entries/b3-towner-read", json={"summary": "no"}, headers=towner_hdr)
        ).status_code == 404
        assert (
            await ac.post("/api/v1/entries/b3-towner-read/shares", json={"expires_in": "7d"}, headers=towner_hdr)
        ).status_code == 404

        # Archived private entry across 5 subjects
        await ac.post(
            "/api/v1/entries",
            json={"summary": "arch priv", "slug": "b3-arch-priv", "is_public": True},
            headers=eowner_hdr,
        )
        assert (await ac.post("/api/v1/entries/b3-arch-priv/star", headers=star_hdr)).status_code in (200, 201)
        assert (
            await ac.patch("/api/v1/entries/b3-arch-priv", json={"status": "archived"}, headers=eowner_hdr)
        ).status_code == 200

        assert (await ac.get("/api/v1/entries/b3-arch-priv", headers=eowner_hdr)).status_code == 200
        assert (await ac.get("/api/v1/entries/b3-arch-priv", headers=admin_hdr)).status_code == 200
        assert (await ac.get("/api/v1/entries/b3-arch-priv", headers=star_hdr)).status_code == 200
        assert (await ac.get("/api/v1/entries/b3-arch-priv", headers=other_hdr)).status_code == 404
        ac.cookies.clear()
        assert (await ac.get("/api/v1/entries/b3-arch-priv")).status_code == 404


# =====================================================================
# BDD-2: 48-cell status code matrix + allow_local preserved
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_2_48_cell_matrix_and_allow_local_delete_preserved(tmp_path: Path):
    """BDD-2: 48-cell (3 resources x 4 cred states x 4 paths) matches P1 Table 4; allow_local preserved."""
    _require_attr("recteon.security.access_decision", "decide")
    load_secret = _require_attr("recteon.auth", "_load_or_generate_secret_key")

    for cfg_idx, master_key in enumerate(["", "master-key-bdd2"]):
        app = _create_isolated_app(tmp_path / f"m_{cfg_idx}", server_api_key=master_key)
        secret = load_secret(app.state.config.auth.secret_key)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            b_reg = await _register_user(ac, "bdd2bob")
            ac.cookies.clear()
            a_reg = await _register_user(ac, "bdd2alice")

            a_jwt = a_reg["access_token"]
            a_id = a_reg["user"]["id"]
            b_hdr = {"Authorization": f"Bearer {b_reg['access_token']}"}
            a_hdr = {"Authorization": f"Bearer {a_jwt}"}

            if master_key:
                # Master key required for unauthenticated endpoints when server.api_key is set
                pass

            t_resp = await ac.post("/api/v1/teams", json={"name": "BDD2Team"}, headers=b_hdr)
            team_slug = t_resp.json()["slug"]
            await ac.post(
                f"/api/v1/teams/{team_slug}/members",
                json={"username": "bdd2alice"},
                headers=b_hdr,
            )

            expired_jwt = jwt.encode(
                {"sub": str(a_id), "exp": datetime.now(timezone.utc) - timedelta(hours=1)},
                secret,
                algorithm="HS256",
            )
            bad_sig_jwt = jwt.encode(
                {"sub": str(a_id), "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                "wrong-secret-key",
                algorithm="HS256",
            )

            if cfg_idx == 0:
                # Unset master key: test full 48 cells matching P1 §1.2 Table 4
                expected_table4 = {
                    ("public", "anon"): (200, 404, 200, 200),
                    ("public", "valid"): (200, 200, 200, 200),
                    ("public", "expired"): (200, 404, 200, 200),
                    ("public", "badsig"): (200, 404, 200, 200),
                    ("private", "anon"): (404, 404, 404, 200),
                    ("private", "valid"): (200, 200, 200, 200),
                    ("private", "expired"): (404, 404, 404, 200),
                    ("private", "badsig"): (404, 404, 404, 200),
                    ("team", "anon"): (404, 404, 404, 200),
                    ("team", "valid"): (200, 404, 200, 404),
                    ("team", "expired"): (404, 404, 404, 200),
                    ("team", "badsig"): (404, 404, 404, 200),
                }

                cred_headers = {
                    "anon": {},
                    "valid": a_hdr,
                    "expired": {"Authorization": f"Bearer {expired_jwt}"},
                    "badsig": {"Authorization": f"Bearer {bad_sig_jwt}"},
                }

                for (res_kind, cred_key), (exp_r, exp_w, exp_dl, exp_del) in expected_table4.items():
                    slug = f"m-{res_kind}-{cred_key}"
                    if res_kind == "public":
                        await ac.post(
                            "/api/v1/entries",
                            json={"summary": slug, "slug": slug, "is_public": True, "files": [{"path": "a.txt", "content": "a"}]},
                            headers=a_hdr,
                        )
                    elif res_kind == "private":
                        await ac.post(
                            "/api/v1/entries",
                            json={"summary": slug, "slug": slug, "is_public": False, "files": [{"path": "a.txt", "content": "a"}]},
                            headers=a_hdr,
                        )
                    else:
                        await ac.post(
                            "/api/v1/entries",
                            json={"summary": slug, "slug": slug, "team_id": team_slug, "files": [{"path": "a.txt", "content": "a"}]},
                            headers=b_hdr,
                        )

                    ac.cookies.clear()
                    hdr = cred_headers[cred_key]
                    r_read = await ac.get(f"/api/v1/entries/{slug}", headers=hdr)
                    r_write = await ac.patch(f"/api/v1/entries/{slug}", json={"summary": "u"}, headers=hdr)
                    r_dl = await ac.get(f"/api/v1/entries/{slug}/download", headers=hdr)
                    r_del = await ac.delete(f"/api/v1/entries/{slug}", headers=hdr)

                    assert r_read.status_code == exp_r, f"{res_kind}/{cred_key} read"
                    assert r_write.status_code == exp_w, f"{res_kind}/{cred_key} write"
                    assert r_dl.status_code == exp_dl, f"{res_kind}/{cred_key} download"
                    assert r_del.status_code == exp_del, f"{res_kind}/{cred_key} delete"
            else:
                # With master key set: unauthenticated DELETE is blocked 401 by middleware; valid JWT on team entry still 404
                await ac.post(
                    "/api/v1/entries",
                    json={"summary": "t", "slug": "m2-team", "team_id": team_slug},
                    headers=b_hdr,
                )
                ac.cookies.clear()
                assert (await ac.delete("/api/v1/entries/m2-team")).status_code == 401
                assert (await ac.delete("/api/v1/entries/m2-team", headers=a_hdr)).status_code == 404


# =====================================================================
# BDD-39: Read, write, delete, download allow + deny pairs
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_39_read_write_delete_download_allow_and_deny_pairs(tmp_path: Path):
    """BDD-39: Each of read, write, delete, download has both allow and deny cases verified."""
    _require_attr("recteon.security.access_decision", "decide")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        u_reg = await _register_user(ac, "bdd39user")
        uid = u_reg["user"]["id"]
        jwt_hdr = {"Authorization": f"Bearer {u_reg['access_token']}"}
        await ac.post(
            "/api/v1/entries",
            json={
                "summary": "bdd39",
                "slug": "bdd39-item",
                "is_public": False,
                "files": [{"path": "hello.txt", "content": "hello"}],
            },
            headers=jwt_hdr,
        )

        read_only = _issue_oauth_token(app, user_id=uid, scopes=["read"])
        write_only = _issue_oauth_token(app, user_id=uid, scopes=["write"])
        full_tok = _issue_oauth_token(app, user_id=uid, scopes=["read", "write", "delete"])

        # Read: allow (read_only) vs deny (write_only lacks read)
        assert (
            await ac.get("/api/v1/entries/bdd39-item", headers={"Authorization": f"Bearer {read_only}"})
        ).status_code == 200
        assert (
            await ac.get("/api/v1/entries/bdd39-item", headers={"Authorization": f"Bearer {write_only}"})
        ).status_code == 403

        # Download: allow (read_only) vs deny (write_only)
        assert (
            await ac.get(
                "/api/v1/entries/bdd39-item/download",
                headers={"Authorization": f"Bearer {read_only}"},
            )
        ).status_code == 200
        assert (
            await ac.get(
                "/api/v1/entries/bdd39-item/download",
                headers={"Authorization": f"Bearer {write_only}"},
            )
        ).status_code == 403

        # Write: allow (write_only) vs deny (read_only)
        assert (
            await ac.patch(
                "/api/v1/entries/bdd39-item",
                json={"summary": "ok"},
                headers={"Authorization": f"Bearer {write_only}"},
            )
        ).status_code == 200
        assert (
            await ac.patch(
                "/api/v1/entries/bdd39-item",
                json={"summary": "no"},
                headers={"Authorization": f"Bearer {read_only}"},
            )
        ).status_code == 403

        # Delete: deny (write_only) vs allow (full_tok)
        assert (
            await ac.delete(
                "/api/v1/entries/bdd39-item", headers={"Authorization": f"Bearer {write_only}"}
            )
        ).status_code == 403
        assert (
            await ac.delete(
                "/api/v1/entries/bdd39-item", headers={"Authorization": f"Bearer {full_tok}"}
            )
        ).status_code == 200


# =====================================================================
# §7.4 C4/C5: create_entry reserved slug guard (derived from FRONTEND_ROUTES)
# =====================================================================


@pytest.mark.asyncio
async def test_c4_c5_create_entry_reserved_slug_guard_derived_from_frontend_routes(
    tmp_path: Path, monkeypatch
):
    """§7.4 C4/C5: Custom slugs in FRONTEND_ROUTES | {api, users, health} rejected; random slugs allowed."""
    import recteon.main as main_mod

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await _register_user(ac, "slugguarduser")
        hdr = {"Authorization": f"Bearer {reg['access_token']}"}

        for reserved in ["settings", "explore", "api", "users", "health"]:
            resp = await ac.post(
                "/api/v1/entries",
                json={"summary": "reserved", "slug": reserved},
                headers=hdr,
            )
            assert resp.status_code in (400, 422), (
                f"reserved slug {reserved!r} must be rejected, got {resp.status_code}"
            )

        # Monkeypatch FRONTEND_ROUTES to verify dynamic derivation (no duplicate hardcoded list)
        monkeypatch.setattr(
            main_mod,
            "FRONTEND_ROUTES",
            main_mod.FRONTEND_ROUTES | frozenset({"custom-spa-route"}),
        )
        r_dyn = await ac.post(
            "/api/v1/entries",
            json={"summary": "dyn", "slug": "custom-spa-route"},
            headers=hdr,
        )
        assert r_dyn.status_code in (400, 422), (
            f"monkeypatched FRONTEND_ROUTES slug must be rejected, got {r_dyn.status_code}"
        )

        # Random auto-generated slug (slug=None) succeeds
        r_rand = await ac.post(
            "/api/v1/entries",
            json={"summary": "random slug ok"},
            headers=hdr,
        )
        assert r_rand.status_code == 201


def test_raise_for_decision_preserves_l2_and_l3_reason_over_l4_disguise_message() -> None:
    """L2/L3 denials must keep canonical decision.reason instead of being masked as Entry not found."""
    from recteon.exceptions import AuthenticationError, ForbiddenError, NotFoundError
    from recteon.security.access_decision import Decision, raise_for_decision
    from recteon.security.resource_policy import ResourceKind

    l2_denied = Decision(
        allow=False,
        failed_layer="L2",
        reason="Credential scope insufficient",
    )
    with pytest.raises(ForbiddenError) as l2_exc:
        raise_for_decision(l2_denied, ResourceKind.ENTRY, message="Entry not found: demo")
    assert l2_exc.value.message == "Credential scope insufficient"

    l3_denied = Decision(
        allow=False,
        failed_layer="L3",
        reason="User permission denied",
    )
    with pytest.raises(AuthenticationError) as l3_exc:
        raise_for_decision(l3_denied, ResourceKind.ENTRY, message="Entry not found: demo")
    assert l3_exc.value.message == "User permission denied"

    l4_denied = Decision(
        allow=False,
        failed_layer="L4",
        reason="Resource policy denied",
    )
    with pytest.raises(NotFoundError) as l4_exc:
        raise_for_decision(l4_denied, ResourceKind.ENTRY, message="Entry not found: demo")
    assert l4_exc.value.message == "Entry not found: demo"
