"""TPV0107 P3 TDD tests — OAuth Authorization Server Core, PKCE, Refresh & FK Independence (b7 / b9).

Covers BDD-23, BDD-24, BDD-25, BDD-26, BDD-27, BDD-28.
Uses importlib.util.find_spec for unimplemented modules so P3 produces pure
AssertionError red-light failures without collection or import errors.

[PROD_NOT_TOUCHED] — isolated tmp_path create_app instances only.
"""

from __future__ import annotations

import base64
import hashlib
import importlib
import importlib.util
import socket
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlmodel import Session, select

from recteon.main import create_app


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
    oauth_enabled: bool = True,
    allow_public_clients: bool = True,
):
    from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    cfg_kwargs: dict = {
        "storage": RecteonStorage(data_dir=data_dir, db_path=db_path),
        "server": RecteonServer(rate_limit_enabled=False, base_url="http://test"),
        "auth": RecteonAuth(captcha_enabled=False),
    }
    if oauth_enabled:
        recteon_oauth_cls = _require_attr("recteon.config", "RecteonOAuth")
        cfg_kwargs["oauth"] = recteon_oauth_cls(
            enabled=True,
            allow_public_clients=allow_public_clients,
        )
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


def _pkce_pair(verifier: str = "tpv0107-pkce-verifier-string-0123456789abcdef") -> tuple[str, str]:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


# =====================================================================
# BDD-28: AS tables have NO FK constraints & survive user deletion
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_28_as_tables_no_foreign_keys_and_user_delete_preserves_rows(tmp_path: Path):
    """BDD-28: oauth_clients/oauth_grants/oauth_tokens have empty foreign_key_list and survive DELETE users."""
    oauth_client_cls = _require_attr("recteon.models", "OAuthClient")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")
    oauth_token_cls = _require_attr("recteon.models", "OAuthToken")
    _require_attr("recteon.oauth.store", "resolve_access_token")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "bdd28admin")
        ac.cookies.clear()
        user_reg = await _register_user(ac, "bdd28user")
        uid = user_reg["user"]["id"]

        # Verify PRAGMA foreign_key_list is empty (no CASCADE FK) on all 3 AS tables
        with app.state.engine.connect() as conn:
            for tbl in ("oauth_clients", "oauth_grants", "oauth_tokens"):
                fk_rows = conn.execute(text(f"PRAGMA foreign_key_list({tbl})")).fetchall()
                assert fk_rows == [], f"{tbl} must have no FK constraints, found: {fk_rows}"

        # Seed client, grant, and token via admin/AS flow
        c_resp = await ac.post(
            "/api/v1/admin/oauth/clients",
            json={
                "client_id": "mcp-fk",
                "client_name": "FK Test",
                "redirect_uris": ["http://127.0.0.1:8889/callback"],
                "grant_types": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_method": "none",
            },
            headers={"Authorization": f"Bearer {admin_reg['access_token']}"},
        )
        assert c_resp.status_code in (200, 201)

        verifier, challenge = _pkce_pair()
        ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            params={
                "client_id": "mcp-fk",
                "redirect_uri": "http://127.0.0.1:8889/callback",
                "response_type": "code",
                "scope": "read",
                "state": "s28",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            headers={"Authorization": f"Bearer {user_reg['access_token']}"},
        )
        assert ctx.status_code == 200
        csrf_tok = ctx.json()["csrf_token"]

        consent = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-fk", "state": "s28"},
            headers={
                "Authorization": f"Bearer {user_reg['access_token']}",
                "X-CSRF-Token": csrf_tok,
                "Origin": "http://test",
            },
        )
        assert consent.status_code == 200
        code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

        tok_resp = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://127.0.0.1:8889/callback",
                "client_id": "mcp-fk",
                "code_verifier": verifier,
            },
        )
        assert tok_resp.status_code == 200
        at_token = tok_resp.json()["access_token"]

        # Delete user directly from users table — must succeed without IntegrityError and leave AS rows
        with app.state.engine.connect() as conn:
            conn.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
            conn.commit()

        with Session(app.state.engine) as session:
            grants = session.exec(
                select(oauth_grant_cls).where(oauth_grant_cls.user_id == uid)
            ).all()
            tokens = session.exec(select(oauth_token_cls)).all()
            clients = session.exec(select(oauth_client_cls)).all()
            assert len(grants) >= 1, "AS grant row must survive users delete"
            assert len(tokens) >= 1, "AS token row must survive users delete"
            assert len(clients) >= 1

        # Subsequent request using orphan user's token returns explicit 401 (no 5xx)
        r_after = await ac.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {at_token}"}
        )
        assert r_after.status_code == 401


# =====================================================================
# BDD-25: PKCE S256, auth code single-use, refresh rotation, zero external net
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_25_pkce_s256_refresh_rotation_and_offline_isolation(
    tmp_path: Path, monkeypatch
):
    """BDD-25: Full OAuth flow with PKCE S256 & refresh rotation succeeds with external network blocked."""
    _require_attr("recteon.oauth.starlette_adapter", "StarletteAuthorizationServer")
    _require_attr("recteon.oauth.grants", "register_grants")

    def _forbid_network(*args, **kwargs):
        raise AssertionError("BDD-25: external network call attempted during OAuth flow")

    monkeypatch.setattr(socket, "create_connection", _forbid_network)

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "bdd25admin")
        c_resp = await ac.post(
            "/api/v1/admin/oauth/clients",
            json={
                "client_id": "mcp-pkce",
                "client_name": "PKCE Client",
                "redirect_uris": ["http://127.0.0.1:8889/callback"],
                "grant_types": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_method": "none",
            },
            headers={"Authorization": f"Bearer {admin_reg['access_token']}"},
        )
        assert c_resp.status_code in (200, 201)

        verifier, challenge = _pkce_pair()
        ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            params={
                "client_id": "mcp-pkce",
                "redirect_uri": "http://127.0.0.1:8889/callback",
                "response_type": "code",
                "scope": "read write",
                "state": "s25",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            headers={"Authorization": f"Bearer {admin_reg['access_token']}"},
        )
        assert ctx.status_code == 200
        csrf_tok = ctx.json()["csrf_token"]

        consent = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-pkce", "state": "s25"},
            headers={
                "Authorization": f"Bearer {admin_reg['access_token']}",
                "X-CSRF-Token": csrf_tok,
                "Origin": "http://test",
            },
        )
        assert consent.status_code == 200
        code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

        # Wrong verifier must fail
        r_bad_pkce = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://127.0.0.1:8889/callback",
                "client_id": "mcp-pkce",
                "code_verifier": "wrong-verifier-0123456789012345678901234567890",
            },
        )
        assert r_bad_pkce.status_code in (400, 401)

        # Valid verifier succeeds and issues at_ + refresh_token
        r_tok = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://127.0.0.1:8889/callback",
                "client_id": "mcp-pkce",
                "code_verifier": verifier,
            },
        )
        assert r_tok.status_code == 200
        tok1 = r_tok.json()
        assert tok1["access_token"].startswith("at_")
        assert "refresh_token" in tok1

        # Replaying authorization code fails
        r_replay_code = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://127.0.0.1:8889/callback",
                "client_id": "mcp-pkce",
                "code_verifier": verifier,
            },
        )
        assert r_replay_code.status_code in (400, 401)

        # Refresh token rotation yields new access + new refresh token
        r_ref = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": tok1["refresh_token"],
                "client_id": "mcp-pkce",
            },
        )
        assert r_ref.status_code == 200
        tok2 = r_ref.json()
        assert tok2["access_token"] != tok1["access_token"]
        assert tok2["refresh_token"] != tok1["refresh_token"]

        # Replaying old refresh token revokes the entire grant chain
        r_replay_ref = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": tok1["refresh_token"],
                "client_id": "mcp-pkce",
            },
        )
        assert r_replay_ref.status_code in (400, 401)

        r_after_chain_revoke = await ac.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tok2['access_token']}"},
        )
        assert r_after_chain_revoke.status_code == 401


# =====================================================================
# BDD-23: Wrong aud / iss / excessive scope / empty scope all rejected
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_23_tampered_aud_iss_scope_and_empty_scope_rejected(tmp_path: Path):
    """BDD-23: Tampered aud/iss, over-grant scope, and missing/empty scope are all rejected."""
    _require_attr("recteon.oauth.store", "resolve_access_token")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")
    oauth_token_cls = _require_attr("recteon.models", "OAuthToken")
    oauth_client_cls = _require_attr("recteon.models", "OAuthClient")
    load_secret = _require_attr("recteon.auth", "_load_or_generate_secret_key")
    from jose import jwt as jose_jwt

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    secret = load_secret(app.state.config.auth.secret_key)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await _register_user(ac, "bdd23user")
        uid = reg["user"]["id"]
        await ac.post(
            "/api/v1/entries",
            json={"summary": "priv23", "slug": "bdd23-priv", "is_public": False},
            headers={"Authorization": f"Bearer {reg['access_token']}"},
        )

        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        exp = now + timedelta(hours=1)

        def _mint(grant_scopes: str | None, tok_scope: str, aud: str, iss: str) -> str:
            # A unique `jti` keeps `token_hash` distinct: `""` and `None` grant scopes
            # both yield an empty `scope` claim, which would otherwise produce
            # byte-identical tokens and violate the token_hash UNIQUE constraint.
            payload = {
                "sub": str(uid),
                "aud": aud,
                "iss": iss,
                "iat": now,
                "exp": exp,
                "scope": tok_scope,
                "jti": uuid.uuid4().hex,
            }
            raw = f"at_{jose_jwt.encode(payload, secret, algorithm='HS256')}"
            with Session(app.state.engine) as s:
                c = s.exec(
                    select(oauth_client_cls).where(oauth_client_cls.client_id == "c23")
                ).first()
                if not c:
                    c = oauth_client_cls(
                        client_id="c23",
                        client_name="C23",
                        redirect_uris=["http://127.0.0.1:8889/callback"],
                        grant_types=["authorization_code"],
                        token_endpoint_auth_method="none",
                    )
                    s.add(c)
                    s.commit()
                g = oauth_grant_cls(user_id=uid, client_id="c23", scopes=grant_scopes)
                s.add(g)
                s.commit()
                s.refresh(g)
                t = oauth_token_cls(
                    grant_id=g.id,
                    token_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                    token_type="access",
                    expires_at=exp.replace(tzinfo=None),
                )
                s.add(t)
                s.commit()
            return raw

        t_bad_aud = _mint("read", "read", "other-resource", "http://test")
        t_bad_iss = _mint("read", "read", "recteon-api", "https://rogue.issuer")
        t_over_scope = _mint("read", "read write", "recteon-api", "http://test")
        t_empty_scope = _mint("", "", "recteon-api", "http://test")
        t_none_scope = _mint(None, "", "recteon-api", "http://test")

        assert (
            await ac.get("/api/v1/entries/bdd23-priv", headers={"Authorization": f"Bearer {t_bad_aud}"})
        ).status_code in (401, 403)
        assert (
            await ac.get("/api/v1/entries/bdd23-priv", headers={"Authorization": f"Bearer {t_bad_iss}"})
        ).status_code in (401, 403)
        assert (
            await ac.patch(
                "/api/v1/entries/bdd23-priv",
                json={"summary": "escalate"},
                headers={"Authorization": f"Bearer {t_over_scope}"},
            )
        ).status_code in (401, 403)
        assert (
            await ac.get("/api/v1/entries/bdd23-priv", headers={"Authorization": f"Bearer {t_empty_scope}"})
        ).status_code in (401, 403)
        assert (
            await ac.get("/api/v1/entries/bdd23-priv", headers={"Authorization": f"Bearer {t_none_scope}"})
        ).status_code in (401, 403)


# =====================================================================
# BDD-24 / BDD-26 / BDD-27: OAuth disabled default, adapter boundary, single process
# =====================================================================


def test_bdd_24_26_27_oauth_disabled_default_and_single_app_adapter(tmp_path: Path):
    """BDD-24/26/27: RecteonOAuth defaults disabled (0 routes/0 tables); enabled mounts in same FastAPI app."""
    recteon_oauth_cls = _require_attr("recteon.config", "RecteonOAuth")
    _require_attr("recteon.oauth.starlette_adapter", "StarletteAuthorizationServer")
    assert recteon_oauth_cls().enabled is False

    app_off = _create_isolated_app(tmp_path / "off", oauth_enabled=False)
    assert app_off.state.config.oauth.enabled is False
    assert getattr(app_off.state, "oauth_service", None) is None
    # Exclude FastAPI's built-in Swagger helper route (`/docs/oauth2-redirect`)
    # and the non-OAuth RFC 9116 disclosure route (`/.well-known/security.txt`),
    # both of which exist independently of the OAuth AS.
    oauth_routes_off = [
        getattr(r, "path", "")
        for r in app_off.routes
        if (
            ("oauth" in getattr(r, "path", "") or ".well-known" in getattr(r, "path", ""))
            and getattr(r, "path", "") not in {"/docs/oauth2-redirect", "/.well-known/security.txt"}
        )
    ]
    assert oauth_routes_off == []
    with app_off.state.engine.connect() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            ).fetchall()
        }
        assert "oauth_clients" not in tables
        assert "oauth_grants" not in tables
        assert "oauth_tokens" not in tables

    app_on = _create_isolated_app(tmp_path / "on", oauth_enabled=True)
    oauth_routes_on = [getattr(r, "path", "") for r in app_on.routes if "oauth" in getattr(r, "path", "")]
    assert len(oauth_routes_on) > 0
