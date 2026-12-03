"""TPV0107 P3 TDD tests — Unified Credential Typing & Auth Boundaries (b1).

Covers BDD-6, BDD-7, BDD-8, BDD-9, BDD-10, BDD-13, BDD-14, BDD-15, BDD-38.
Uses importlib.util.find_spec for unimplemented modules so P3 produces pure
AssertionError red-light failures without collection or import errors.

[PROD_NOT_TOUCHED] — isolated tmp_path create_app instances only.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import inspect
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlmodel import Session, select
from starlette.requests import Request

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


def _require_module(module_path: str):
    spec = _find_spec_safe(module_path)
    assert spec is not None, f"missing module: {module_path}"
    return importlib.import_module(module_path)


def _make_fake_request(
    headers: dict[str, str] | None = None,
    cookies: dict[str, str] | None = None,
    query_string: str = "",
    app=None,
) -> Request:
    raw_headers: list[tuple[bytes, bytes]] = []
    for k, v in (headers or {}).items():
        raw_headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))
    if cookies:
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        raw_headers.append((b"cookie", cookie_str.encode("latin-1")))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/auth/me",
        "query_string": query_string.encode("latin-1"),
        "headers": raw_headers,
    }
    if app is not None:
        scope["app"] = app
    return Request(scope)


async def _register_user(client: AsyncClient, username: str, password: str = "testpass123") -> dict:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 201, f"register {username} failed: {resp.status_code} {resp.text}"
    return resp.json()


def _create_isolated_app(tmp_path: Path, *, server_api_key: str = "", oauth_enabled: bool = False):
    from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    cfg_kwargs: dict = {
        "storage": RecteonStorage(data_dir=data_dir, db_path=db_path),
        "server": RecteonServer(api_key=server_api_key, rate_limit_enabled=False, base_url="http://test"),
        "auth": RecteonAuth(captcha_enabled=False),
    }
    if oauth_enabled:
        assert hasattr(RecteonConfig.model_fields, "__contains__")
        recteon_oauth_cls = _require_attr("recteon.config", "RecteonOAuth")
        cfg_kwargs["oauth"] = recteon_oauth_cls(enabled=True)
    config = RecteonConfig(**cfg_kwargs)
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


def _issue_test_oauth_token(
    app,
    *,
    user_id: int,
    scopes: list[str] | None,
    aud: str = "recteon-api",
    iss: str | None = None,
    expires_delta: timedelta = timedelta(hours=1),
    sign_secret: str | None = None,
    store_tampered_hash: bool = False,
) -> str:
    """Create an OAuth client, grant, and token row for credential verification tests."""
    oauth_client_cls = _require_attr("recteon.models", "OAuthClient")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")
    oauth_token_cls = _require_attr("recteon.models", "OAuthToken")
    load_secret = _require_attr("recteon.auth", "_load_or_generate_secret_key")

    config = app.state.config
    real_secret = load_secret(config.auth.secret_key)
    signing_key = sign_secret if sign_secret is not None else real_secret
    issuer = iss if iss is not None else (getattr(config.oauth, "issuer_url", "") or "http://test")
    now = datetime.now(timezone.utc)
    exp = now + expires_delta

    payload = {
        "sub": str(user_id),
        "aud": aud,
        "iss": issuer,
        "iat": now,
        "exp": exp,
        "typ": "oauth_access",
        "scope": " ".join(scopes) if scopes else "",
    }
    raw_jwt = jwt.encode(payload, signing_key, algorithm="HS256")
    raw_token = f"at_{raw_jwt}"

    with Session(app.state.engine) as session:
        client_row = session.exec(
            select(oauth_client_cls).where(oauth_client_cls.client_id == "cred-test-client")
        ).first()
        if client_row is None:
            client_row = oauth_client_cls(
                client_id="cred-test-client",
                client_name="Cred Test Client",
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

        hash_input = f"{raw_token}-tampered" if store_tampered_hash else raw_token
        token_hash = hashlib.sha256(hash_input.encode("utf-8")).hexdigest()
        token_row = oauth_token_cls(
            grant_id=grant_row.id,
            token_hash=token_hash,
            token_type="access",
            expires_at=exp.replace(tzinfo=None),
        )
        session.add(token_row)
        session.commit()

    return raw_token


# =====================================================================
# BDD-10: Unified credential classify() — unambiguous & no downgrade
# =====================================================================


def test_bdd_10_classify_module_and_four_credential_kinds(tmp_path):
    """BDD-10: classify() distinguishes rc_live_, at_, JWT, master key, share, and None."""
    classify = _require_attr("recteon.security.credential", "classify")
    classify_auth_header = _require_attr(
        "recteon.security.credential", "classify_authorization_header"
    )
    classify_cookie = _require_attr("recteon.security.credential", "classify_cookie")
    classify_query = _require_attr("recteon.security.credential", "classify_query")
    prefixes = _require_attr("recteon.security.credential", "CREDENTIAL_PREFIXES")

    assert prefixes["API_KEY"] == "rc_live_"
    assert prefixes["OAUTH_ACCESS_TOKEN"] == "at_"

    app = _create_isolated_app(tmp_path, server_api_key="master-key-xyz")
    sample_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"

    c_pv = classify(_make_fake_request(headers={"Authorization": "Bearer rc_live_abc123"}, app=app))
    assert c_pv is not None and str(c_pv.kind).endswith("API_KEY")

    c_rc_live_hdr = classify(_make_fake_request(headers={"X-API-Key": "rc_live_abc123"}, app=app))
    assert c_rc_live_hdr is not None and str(c_rc_live_hdr.kind).endswith("API_KEY")

    c_at = classify(_make_fake_request(headers={"Authorization": "Bearer at_tok123"}, app=app))
    assert c_at is not None and str(c_at.kind).endswith("OAUTH_ACCESS_TOKEN")

    c_jwt = classify(_make_fake_request(headers={"Authorization": f"Bearer {sample_jwt}"}, app=app))
    assert c_jwt is not None and str(c_jwt.kind).endswith("SESSION_JWT")

    c_master = classify(
        _make_fake_request(headers={"X-API-Key": "master-key-xyz"}, app=app)
    )
    assert c_master is not None and str(c_master.kind).endswith("MASTER_KEY")

    c_share_q = classify_query(_make_fake_request(query_string="share=tok12345", app=app))
    assert c_share_q is not None and str(c_share_q.kind).endswith("SHARE_TOKEN")

    c_share_cookie = classify_cookie(
        _make_fake_request(cookies={"__Host-recteon_share_myslug": "12345678"}, app=app)
    )
    assert c_share_cookie is not None and str(c_share_cookie.kind).endswith("SHARE_COOKIE")

    assert classify_auth_header("Bearer not-a-jwt-and-no-prefix") is None


@pytest.mark.asyncio
async def test_bdd_10_classify_failure_never_downgrades_cookie_and_headers(tmp_path):
    """BDD-10: Garbage tokens in cookie/Authorization/X-API-Key/share act as unauthenticated, never 5xx."""
    classify = _require_attr("recteon.security.credential", "classify")
    classify_cookie = _require_attr("recteon.security.credential", "classify_cookie")

    app = _create_isolated_app(tmp_path)

    assert classify_cookie(_make_fake_request(cookies={"__Host-recteon_token": "totally-garbage"}, app=app)) is None
    assert classify(_make_fake_request(headers={"Authorization": "Bearer not.valid"}, app=app)) is None
    assert classify(_make_fake_request(headers={"X-API-Key": "unknown_prefix_123"}, app=app)) is None
    assert classify(_make_fake_request(query_string="share=" + ("x" * 65), app=app)) is None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        for req_kwargs in [
            {"cookies": {"__Host-recteon_token": "totally-garbage-not-a-jwt"}},
            {"headers": {"Authorization": "Bearer totally-garbage"}},
            {"headers": {"Authorization": "Bearer a.b.c.d"}},
            {"headers": {"X-API-Key": "garbage-key"}},
        ]:
            resp = await ac.get("/api/v1/auth/me", **req_kwargs)
            assert resp.status_code == 401, f"expected 401, got {resp.status_code}"


# =====================================================================
# BDD-7 & BDD-8: Invalid credentials vs anonymous (without breaking 404)
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_7_auth_required_endpoint_distinguishes_invalid_credentials(tmp_path):
    """BDD-7: Auth-required endpoint returns 401 UNAUTHORIZED for wrong-sig, expired, and malformed creds."""
    _require_attr("recteon.security.credential", "classify")
    load_secret = _require_attr("recteon.auth", "_load_or_generate_secret_key")

    app = _create_isolated_app(tmp_path)
    secret = load_secret(app.state.config.auth.secret_key)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await _register_user(ac, "bdd7user")
        valid_jwt = reg["access_token"]
        user_id = reg["user"]["id"]

        ok_resp = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {valid_jwt}"})
        assert ok_resp.status_code == 200

        wrong_sig = jwt.encode(
            {"sub": str(user_id), "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
            "completely-wrong-secret-key",
            algorithm="HS256",
        )
        expired_jwt = jwt.encode(
            {"sub": str(user_id), "exp": datetime.now(timezone.utc) - timedelta(hours=1)},
            secret,
            algorithm="HS256",
        )

        for bad in [wrong_sig, expired_jwt, "malformed-garbage"]:
            resp = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad}"})
            assert resp.status_code == 401
            assert resp.json()["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.asyncio
async def test_bdd_8_anonymous_endpoints_unchanged_with_invalid_credentials(tmp_path):
    """BDD-8: Anonymous endpoints return same status for anon vs invalid cred; private stays 404."""
    _require_attr("recteon.security.credential", "classify")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await _register_user(ac, "bdd8owner")
        hdr = {"Authorization": f"Bearer {reg['access_token']}"}
        pub = await ac.post(
            "/api/v1/entries",
            json={"summary": "pub", "slug": "bdd8-pub", "is_public": True},
            headers=hdr,
        )
        assert pub.status_code == 201
        priv = await ac.post(
            "/api/v1/entries",
            json={"summary": "priv", "slug": "bdd8-priv", "is_public": False},
            headers=hdr,
        )
        assert priv.status_code == 201

        # `_register_user` leaves the session cookie on the client, so an
        # "anonymous" request would silently be authenticated. Clear it first.
        ac.cookies.clear()

        for path, expected in [
            ("/api/v1/entries", 200),
            ("/api/v1/entries/bdd8-pub", 200),
            ("/api/v1/entries/bdd8-priv", 404),
        ]:
            r_anon = await ac.get(path)
            r_bad = await ac.get(path, headers={"Authorization": "Bearer bad.jwt.token"})
            assert r_anon.status_code == expected
            assert r_bad.status_code == expected


# =====================================================================
# BDD-9 & BDD-6: Invalid OAuth token never downgrades & cross-aud reject
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_9_invalid_oauth_token_never_downgrades_to_anonymous(tmp_path):
    """BDD-9: Invalid at_ token (bad sig, expired, bad aud, bad iss) fails 401 even on public entry."""
    _require_attr("recteon.security.credential", "classify")
    _require_attr("recteon.oauth.store", "resolve_access_token")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await _register_user(ac, "bdd9user")
        user_id = reg["user"]["id"]
        hdr = {"Authorization": f"Bearer {reg['access_token']}"}
        pub = await ac.post(
            "/api/v1/entries",
            json={"summary": "pub", "slug": "bdd9-pub", "is_public": True},
            headers=hdr,
        )
        assert pub.status_code == 201

        valid_at = _issue_test_oauth_token(app, user_id=user_id, scopes=["read"])
        r_ok_me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {valid_at}"})
        assert r_ok_me.status_code == 200
        r_ok_pub = await ac.get(
            "/api/v1/entries/bdd9-pub", headers={"Authorization": f"Bearer {valid_at}"}
        )
        assert r_ok_pub.status_code == 200

        bad_tokens = [
            _issue_test_oauth_token(
                app,
                user_id=user_id,
                scopes=["read"],
                sign_secret="evil-signing-secret",
                store_tampered_hash=True,
            ),
            _issue_test_oauth_token(
                app, user_id=user_id, scopes=["read"], expires_delta=timedelta(minutes=-5)
            ),
            _issue_test_oauth_token(app, user_id=user_id, scopes=["read"], aud="other-api"),
            _issue_test_oauth_token(
                app, user_id=user_id, scopes=["read"], iss="https://evil.example"
            ),
        ]

        for bad_at in bad_tokens:
            r_me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad_at}"})
            assert r_me.status_code == 401
            r_pub = await ac.get(
                "/api/v1/entries/bdd9-pub", headers={"Authorization": f"Bearer {bad_at}"}
            )
            assert r_pub.status_code == 401, (
                f"invalid at_ token must NOT downgrade to anonymous on public entry: {r_pub.status_code}"
            )


@pytest.mark.asyncio
async def test_bdd_6_cross_resource_audience_token_rejected_without_oracle(tmp_path):
    """BDD-6: Token issued for audience A cannot access resource B and leaks no existence oracle."""
    _require_attr("recteon.security.credential", "classify")
    _require_attr("recteon.oauth.store", "resolve_access_token")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await _register_user(ac, "bdd6user")
        hdr = {"Authorization": f"Bearer {reg['access_token']}"}
        priv = await ac.post(
            "/api/v1/entries",
            json={"summary": "secret", "slug": "bdd6-secret", "is_public": False},
            headers=hdr,
        )
        assert priv.status_code == 201

        wrong_aud_token = _issue_test_oauth_token(
            app, user_id=reg["user"]["id"], scopes=["read"], aud="mcp-server"
        )
        r_exists = await ac.get(
            "/api/v1/entries/bdd6-secret", headers={"Authorization": f"Bearer {wrong_aud_token}"}
        )
        r_missing = await ac.get(
            "/api/v1/entries/bdd6-does-not-exist",
            headers={"Authorization": f"Bearer {wrong_aud_token}"},
        )
        assert r_exists.status_code == 401
        assert r_missing.status_code == 401
        assert r_exists.json()["error"]["code"] == r_missing.json()["error"]["code"]


# =====================================================================
# BDD-13, BDD-14, BDD-15, BDD-38: Session JWT, disable, gap doc, legacy
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_13_website_login_session_lifecycle_and_claims(tmp_path):
    """BDD-13: Register/login sets cookie + typ='session', aud='recteon-api'; logout clears cookie."""
    decode_token = _require_attr("recteon.auth", "decode_access_token")
    load_secret = _require_attr("recteon.auth", "_load_or_generate_secret_key")

    app = _create_isolated_app(tmp_path)
    secret = load_secret(app.state.config.auth.secret_key)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as ac:
        await _register_user(ac, "bdd13user")
        ac.cookies.clear()
        login = await ac.post(
            "/api/v1/auth/login", json={"username": "bdd13user", "password": "testpass123"}
        )
        assert login.status_code == 200
        tok = login.json()["access_token"]
        assert "audience" in inspect.signature(decode_token).parameters, (
            "decode_access_token missing audience parameter"
        )
        payload = decode_token(tok, secret, audience="recteon-api")
        assert payload is not None
        assert payload.get("typ") == "session", f"expected typ='session', got {payload}"
        assert payload.get("aud") == "recteon-api", f"expected aud='recteon-api', got {payload}"

        me = await ac.get("/api/v1/auth/me")
        assert me.status_code == 200

        out = await ac.post("/api/v1/auth/logout")
        assert out.status_code == 204
        me_after = await ac.get("/api/v1/auth/me")
        assert me_after.status_code == 401


@pytest.mark.asyncio
async def test_bdd_14_disabled_user_session_and_apikey_rejected(tmp_path):
    """BDD-14: Disabled user's session JWT and rc_live_ API key both return 401; re-login rejected."""
    _require_attr("recteon.security.credential", "classify")
    _require_attr("recteon.security.user_permission", "user_permission")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "bdd14admin")
        ac.cookies.clear()
        bob_reg = await _register_user(ac, "bdd14bob")
        bob_jwt = bob_reg["access_token"]
        bob_id = bob_reg["user"]["id"]

        key_resp = await ac.post(
            "/api/v1/apikeys",
            json={"name": "bob-key"},
            headers={"Authorization": f"Bearer {bob_jwt}"},
        )
        assert key_resp.status_code == 201
        bob_pv = key_resp.json()["key"]

        dis = await ac.post(
            f"/api/v1/admin/users/{bob_id}/disable",
            headers={"Authorization": f"Bearer {admin_reg['access_token']}"},
        )
        assert dis.status_code == 200

        r_jwt = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bob_jwt}"})
        r_pv = await ac.get("/api/v1/auth/me", headers={"X-API-Key": bob_pv})
        r_login = await ac.post(
            "/api/v1/auth/login", json={"username": "bdd14bob", "password": "testpass123"}
        )
        assert r_jwt.status_code == 401
        assert r_pv.status_code == 401
        assert r_login.status_code == 401


@pytest.mark.asyncio
async def test_bdd_15_logout_and_password_change_gap_documented(tmp_path):
    """BDD-15: Logout/change-password gap for stateless JWT is explicitly documented as D3 input."""
    doc_path = Path(__file__).resolve().parent.parent.parent / "docs" / "architecture" / "authz-model.md"
    assert doc_path.is_file(), f"missing authz model doc: {doc_path}"
    text = doc_path.read_text(encoding="utf-8")
    assert "logout" in text.lower() or "登出" in text
    assert "password" in text.lower() or "改密" in text or "密码" in text

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await _register_user(ac, "bdd15user")
        jwt_tok = reg["access_token"]
        await ac.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {jwt_tok}"})
        still_ok = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {jwt_tok}"})
        assert still_ok.status_code == 200


@pytest.mark.asyncio
async def test_bdd_38_legacy_jwt_and_rc_live_carriers_under_both_master_key_configs(tmp_path):
    """BDD-38: Legacy JWT (no typ/aud) stays valid; rc_live_ Bearer & X-API-Key work +/- master key."""
    decode_token = _require_attr("recteon.auth", "decode_access_token")
    load_secret = _require_attr("recteon.auth", "_load_or_generate_secret_key")
    _require_attr("recteon.security.credential", "OAUTH_TOKEN_PREFIX")

    for idx, master_key in enumerate(["", "master-secret-38"]):
        sub_dir = tmp_path / f"cfg_{idx}"
        app = _create_isolated_app(sub_dir, server_api_key=master_key)
        secret = load_secret(app.state.config.auth.secret_key)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            reg = await _register_user(ac, f"bdd38user{idx}")
            uid = reg["user"]["id"]
            legacy_jwt = jwt.encode(
                {
                    "sub": str(uid),
                    "exp": datetime.now(timezone.utc) + timedelta(hours=1),
                    "iat": datetime.now(timezone.utc),
                },
                secret,
                algorithm="HS256",
            )
            decoded = decode_token(legacy_jwt, secret, audience="recteon-api")
            assert decoded is not None and decoded["sub"] == str(uid)

            r_legacy = await ac.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {legacy_jwt}"}
            )
            assert r_legacy.status_code == 200

            key_resp = await ac.post(
                "/api/v1/apikeys",
                json={"name": "compat-key"},
                headers={"Authorization": f"Bearer {reg['access_token']}"},
            )
            assert key_resp.status_code == 201
            rc_live_key = key_resp.json()["key"]

            r_bearer = await ac.post(
                "/api/v1/entries",
                json={"summary": "via bearer", "is_public": False},
                headers={"Authorization": f"Bearer {rc_live_key}"},
            )
            r_xkey = await ac.post(
                "/api/v1/entries",
                json={"summary": "via x-api-key", "is_public": False},
                headers={"X-API-Key": rc_live_key},
            )
            assert r_bearer.status_code == 201
            assert r_xkey.status_code == 201
