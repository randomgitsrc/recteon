"""TPV0107 P3 TDD tests — OAuth Consent CSRF Protection & Single-Use Token (b8).

Covers BDD-42 (backend consent approve/deny) and BDD-45 (server-side CSRF
synchronizer token + Origin/Referer verification, with explicit victim cookies
and reverse positive controls proving the defense is not SameSite alone).

[PROD_NOT_TOUCHED] — isolated tmp_path create_app instances only.
"""

from __future__ import annotations

import base64
import hashlib
import importlib
import importlib.util
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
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


def _create_isolated_app(tmp_path: Path):
    from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    recteon_oauth_cls = _require_attr("recteon.config", "RecteonOAuth")
    config = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        # Consent-origin verification trusts ONLY deployment config (never the
        # request's Host header), so the test app must declare its own base_url.
        # `cors_origins` is deliberately NOT a trusted same-origin source.
        server=RecteonServer(
            rate_limit_enabled=False,
            base_url="http://test",
            cors_origins=["http://test"],
        ),
        auth=RecteonAuth(captcha_enabled=False),
        oauth=recteon_oauth_cls(enabled=True, allow_public_clients=True),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


async def _setup_user_and_client(ac: AsyncClient, username: str) -> tuple[str, int]:
    reg = await ac.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "testpass123"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    uid = reg.json()["user"]["id"]

    c_resp = await ac.post(
        "/api/v1/admin/oauth/clients",
        json={
            "client_id": "mcp-csrf",
            "client_name": "CSRF Test Client",
            "redirect_uris": ["http://127.0.0.1:8889/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert c_resp.status_code in (200, 201)
    return token, uid


async def _fetch_consent_context(ac: AsyncClient, cookie_jwt: str, state: str = "s1") -> dict:
    verifier = "csrf-pkce-verifier-012345678901234567890123456789"
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    resp = await ac.get(
        "/api/v1/oauth/consent-context",
        params={
            "client_id": "mcp-csrf",
            "redirect_uri": "http://127.0.0.1:8889/callback",
            "response_type": "code",
            "scope": "read write",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        cookies={"__Host-recteon_token": cookie_jwt},
    )
    assert resp.status_code == 200, f"consent-context failed: {resp.status_code} {resp.text}"
    return resp.json()


# =====================================================================
# BDD-42: Consent deny creates 0 grants/tokens; approve creates grant + code
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_42_consent_context_and_deny_creates_no_grant(tmp_path: Path):
    """BDD-42: GET consent-context returns csrf_token; POST deny returns error=access_denied with 0 grants."""
    _require_attr("recteon.oauth.csrf", "verify_consent_csrf")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")
    oauth_token_cls = _require_attr("recteon.models", "OAuthToken")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        user_jwt, _ = await _setup_user_and_client(ac, "bdd42deny")
        ac.cookies.clear()

        ctx = await _fetch_consent_context(ac, user_jwt, state="deny-state")
        assert "csrf_token" in ctx and len(ctx["csrf_token"]) >= 16
        assert ctx["client_id"] == "mcp-csrf"
        assert "scopes" in ctx

        deny_resp = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "deny", "client_id": "mcp-csrf", "state": "deny-state"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"X-CSRF-Token": ctx["csrf_token"], "Origin": "http://test"},
        )
        assert deny_resp.status_code == 200
        redirect_to = deny_resp.json()["redirect_to"]
        qs = parse_qs(urlparse(redirect_to).query)
        assert qs.get("error") == ["access_denied"]

        with Session(app.state.engine) as session:
            assert session.exec(select(oauth_grant_cls)).all() == []
            assert session.exec(select(oauth_token_cls)).all() == []


@pytest.mark.asyncio
async def test_bdd_42_consent_approve_creates_grant_and_consumes_csrf_once(tmp_path: Path):
    """BDD-42: POST approve creates OAuthGrant + code and consumes pending csrf_token single-use."""
    _require_attr("recteon.oauth.csrf", "verify_consent_csrf")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        user_jwt, uid = await _setup_user_and_client(ac, "bdd42ok")
        ac.cookies.clear()

        ctx = await _fetch_consent_context(ac, user_jwt, state="ok-state")
        ok_resp = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "ok-state"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"X-CSRF-Token": ctx["csrf_token"], "Origin": "http://test"},
        )
        assert ok_resp.status_code == 200
        qs = parse_qs(urlparse(ok_resp.json()["redirect_to"]).query)
        assert "code" in qs and qs.get("state") == ["ok-state"]

        with Session(app.state.engine) as session:
            grants = session.exec(
                select(oauth_grant_cls).where(oauth_grant_cls.user_id == uid)
            ).all()
            assert len(grants) == 1

        # Replaying the same pending csrf_token must be rejected
        replay = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "ok-state"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"X-CSRF-Token": ctx["csrf_token"], "Origin": "http://test"},
        )
        assert replay.status_code == 403


# =====================================================================
# BDD-45: Missing/tampered X-CSRF-Token & cross-origin Origin rejected (403)
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_45_rejects_missing_or_tampered_csrf_token_with_reverse_control(tmp_path: Path):
    """BDD-45: Missing/wrong X-CSRF-Token returns 403 with 0 grants even with valid cookie; valid token succeeds."""
    _require_attr("recteon.oauth.csrf", "verify_consent_csrf")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        user_jwt, _ = await _setup_user_and_client(ac, "bdd45tok")
        ac.cookies.clear()

        ctx = await _fetch_consent_context(ac, user_jwt, state="s45-a")

        # 1. Missing X-CSRF-Token (explicitly carrying victim's recteon_token cookie)
        r_missing = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-a"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"Origin": "http://test"},
        )
        assert r_missing.status_code == 403

        # 2. Tampered X-CSRF-Token
        r_wrong = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-a"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"X-CSRF-Token": "tampered-csrf-value", "Origin": "http://test"},
        )
        assert r_wrong.status_code == 403

        with Session(app.state.engine) as session:
            assert session.exec(select(oauth_grant_cls)).all() == []

        # 3. Reverse control: same cookie + same payload + valid X-CSRF-Token succeeds (200)
        r_ctrl = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-a"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"X-CSRF-Token": ctx["csrf_token"], "Origin": "http://test"},
        )
        assert r_ctrl.status_code == 200


@pytest.mark.asyncio
async def test_bdd_45_rejects_cross_origin_and_cross_referer_even_with_cookie_and_token(
    tmp_path: Path,
):
    """BDD-45: Cross-origin Origin/Referer returns 403 with 0 grants even when cookie + csrf_token present."""
    _require_attr("recteon.oauth.csrf", "verify_consent_csrf")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        user_jwt, _ = await _setup_user_and_client(ac, "bdd45orig")
        ac.cookies.clear()

        ctx = await _fetch_consent_context(ac, user_jwt, state="s45-b")

        r_evil_origin = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-b"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"X-CSRF-Token": ctx["csrf_token"], "Origin": "https://evil.example"},
        )
        assert r_evil_origin.status_code == 403

        r_evil_referer = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-b"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={
                "X-CSRF-Token": ctx["csrf_token"],
                "Referer": "https://evil.example/form.html",
            },
        )
        assert r_evil_referer.status_code == 403

        with Session(app.state.engine) as session:
            assert session.exec(select(oauth_grant_cls)).all() == []

        # Reverse control: same-origin Origin succeeds (200)
        r_same_origin = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-b"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"X-CSRF-Token": ctx["csrf_token"], "Origin": "http://test"},
        )
        assert r_same_origin.status_code == 200


@pytest.mark.asyncio
async def test_bdd_45_same_origin_basis_is_deployment_config_not_request_host(
    tmp_path: Path,
):
    """BDD-45 (security review high-1): the consent origin allowlist must come from
    deployment configuration only.

    A request must not be able to certify its own origin by spoofing `Host`: with
    `Origin=evil.example` + `Host=evil.example` the old implementation added the
    attacker's host to the allowlist and returned 200 (issuing a real grant).
    `cors_origins` entries are likewise NOT trusted same-origin sources — that
    setting answers "which foreign origins may read responses", not "who is us".
    """
    _require_attr("recteon.oauth.csrf", "verify_consent_csrf")
    oauth_grant_cls = _require_attr("recteon.models", "OAuthGrant")

    # The test app configures base_url="http://test" and cors_origins=["http://test"].
    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        user_jwt, _ = await _setup_user_and_client(ac, "bdd45host")
        ac.cookies.clear()

        ctx = await _fetch_consent_context(ac, user_jwt, state="s45-host")

        # 1) Self-certification via a spoofed Host must be rejected.
        r_spoofed_host = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-host"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={
                "X-CSRF-Token": ctx["csrf_token"],
                "Origin": "https://evil.example",
                "Host": "evil.example",
            },
        )
        assert r_spoofed_host.status_code == 403, (
            "a request-controlled Host header must not authorize its own Origin"
        )

        # 2) An origin that merely appears in the CORS allowlist is not "us".
        r_cors_origin = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-host"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={
                "X-CSRF-Token": ctx["csrf_token"],
                "Origin": "http://localhost:5173",
            },
        )
        assert r_cors_origin.status_code == 403, (
            "cors_origins must not be treated as a trusted same-origin source"
        )

        with Session(app.state.engine) as session:
            assert session.exec(select(oauth_grant_cls)).all() == []

        # 3) Reverse control: the configured same origin still works.
        ctx2 = await _fetch_consent_context(ac, user_jwt, state="s45-host-ok")
        r_ok = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "s45-host-ok"},
            cookies={"__Host-recteon_token": user_jwt},
            headers={"X-CSRF-Token": ctx2["csrf_token"], "Origin": "http://test"},
        )
        assert r_ok.status_code == 200


@pytest.mark.asyncio
async def test_bdd_45_oauth_endpoints_are_rate_limited(
    monkeypatch, test_config, tmp_path: Path
):
    """BDD-45 (security review high-2): the AS surface must be rate limited.

    `/oauth/token` is reachable without a session and does DB work per call, so a
    missing limit is a DoS lever. Before the fix, `main.py` set
    `limiter.default_limits = [...]`, which slowapi ignores (global limits live in
    the private `_default_limits`, populated only via the constructor) — leaving
    every OAuth route unlimited.

    Config is injected through the environment (the project's existing
    rate-limit test idiom) because `create_app` re-loads a fresh `RecteonConfig` from
    env/file and would otherwise discard a passed-in config object.
    """
    from recteon.api.rate_limit import set_oauth_token_rate_limit

    monkeypatch.setenv("RECTEON_SERVER__RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RECTEON_SERVER__BASE_URL", "http://test")
    monkeypatch.setenv("RECTEON_SERVER__RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("RECTEON_OAUTH__ENABLED", "true")
    monkeypatch.setenv("RECTEON_OAUTH__ALLOW_PUBLIC_CLIENTS", "true")

    set_oauth_token_rate_limit("2/minute")
    try:
        app = create_app(
            data_dir=test_config.data_dir,
            db_path=test_config.db_path,
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            codes = []
            for _ in range(8):
                r = await ac.post(
                    "/oauth/token",
                    data={"grant_type": "authorization_code", "code": "bogus"},
                )
                codes.append(r.status_code)
            assert 429 in codes, f"/oauth/token must be rate limited, got {codes}"
    finally:
        set_oauth_token_rate_limit("30/minute")


@pytest.mark.asyncio
async def test_bdd_42_pending_housedy_cleanup_must_not_drop_other_users_live_codes(
    tmp_path: Path,
):
    """Regression (security review high-3): row hygiene must not drop live auth codes.

    An *approved but not yet exchanged* authorization code is stored on the same
    `OAuthConsentPending` row, and its CSRF token is already consumed at approval
    time (`consumed_at` set, `expires_at` moved to the code TTL). A cleanup
    predicate keyed on `consumed_at` therefore deletes other users' redeemable
    codes whenever anybody merely opens a consent page — cross-user, unprivileged,
    on the normal UI path. The predicate must key on `code_used_at` instead.
    """
    _require_attr("recteon.oauth.csrf", "verify_consent_csrf")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Only the first registered user is admin (product rule), so create the
        # client once and register the bystander as an ordinary user.
        victim_jwt, _ = await _setup_user_and_client(ac, "hygv")
        ac.cookies.clear()
        bystander_reg = await ac.post(
            "/api/v1/auth/register",
            json={"username": "hygb", "password": "testpass123"},
        )
        assert bystander_reg.status_code == 201
        bystander_jwt = bystander_reg.json()["access_token"]
        ac.cookies.clear()

        # Victim approves -> authorization code issued, not yet exchanged.
        v_ctx = await _fetch_consent_context(ac, victim_jwt, state="hyg-v")
        approve = await ac.post(
            "/api/v1/oauth/authorize/consent",
            json={"decision": "approve", "client_id": "mcp-csrf", "state": "hyg-v"},
            cookies={"__Host-recteon_token": victim_jwt},
            headers={"X-CSRF-Token": v_ctx["csrf_token"], "Origin": "http://test"},
        )
        assert approve.status_code == 200
        code = parse_qs(urlparse(approve.json()["redirect_to"]).query)["code"][0]

        # A different, unprivileged user just opens the consent page.
        await _fetch_consent_context(ac, bystander_jwt, state="hyg-b")

        # The victim's code must still be redeemable.
        tok = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://127.0.0.1:8889/callback",
                "client_id": "mcp-csrf",
                "code_verifier": "csrf-pkce-verifier-012345678901234567890123456789",
            },
        )
        assert tok.status_code == 200, (
            "another user opening a consent page must not invalidate a live "
            f"authorization code (got {tok.status_code}: {tok.text[:200]})"
        )


@pytest.mark.asyncio
async def test_oauth_introspect_endpoint_is_first_party_only(tmp_path: Path):
    """`POST /api/v1/auth/oauth/introspect` (security/eng review): the MCP server
    validates client tokens here without ever forwarding them as Bearer.

    Contract:
      * caller must be first-party (`rc_live_` key or session JWT) — an `at_` caller is 403;
      * the token under inspection travels in the BODY, never in `Authorization`;
      * an inactive/unknown token yields `active: false` (not an error ⇒ no oracle);
      * an active token yields identity + scopes.
    """
    _require_attr("recteon.oauth.csrf", "verify_consent_csrf")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        user_jwt, _uid = await _setup_user_and_client(ac, "introspecter")

        # First-party API key caller (this is what MCP is expected to use).
        k = await ac.post(
            "/api/v1/apikeys",
            json={"name": "mcp-introspector"},
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert k.status_code == 201
        rc_live_key = k.json()["key"]

        # 1) unauthenticated -> 401 (clear the registration cookie first: the
        # client carries a session cookie after `_setup_user_and_client`)
        ac.cookies.clear()
        r_anon = await ac.post("/api/v1/auth/oauth/introspect", json={"token": "at_x"})
        assert r_anon.status_code == 401

        # 2) OAuth token as caller -> 403 (first-party only)
        r_oauth_caller = await ac.post(
            "/api/v1/auth/oauth/introspect",
            json={"token": "at_x"},
            headers={"Authorization": "Bearer at_some_oauth_token"},
        )
        assert r_oauth_caller.status_code in (401, 403)

        # 3) unknown token -> active:false, no error, no 5xx
        r_unknown = await ac.post(
            "/api/v1/auth/oauth/introspect",
            json={"token": "at_never_issued"},
            headers={"Authorization": f"Bearer {rc_live_key}"},
        )
        assert r_unknown.status_code == 200
        assert r_unknown.json() == {
            "active": False,
            "user_id": None,
            "username": None,
            "scopes": [],
        }

        # 4) real token -> active:true with identity and scopes
        from tests.test_tpv0107_access_decision import _issue_oauth_token

        real = _issue_oauth_token(app, user_id=_uid, scopes=["read", "write"])
        r_real = await ac.post(
            "/api/v1/auth/oauth/introspect",
            json={"token": real},
            headers={"Authorization": f"Bearer {rc_live_key}"},
        )
        assert r_real.status_code == 200
        body = r_real.json()
        assert body["active"] is True
        assert body["username"] == "introspecter"
        assert set(body["scopes"]) == {"read", "write"}


@pytest.mark.asyncio
async def test_oauth_introspect_requires_full_scope_api_key(tmp_path: Path):
    """The introspection caller key must carry ALL_SCOPES.

    `credential_limit` treats the introspection endpoint as a `forbidden` action,
    and for `API_KEY` credentials that requires the scope set to equal the full
    four-scope set. A "least privilege" read-only key is therefore rejected with
    403 — which, if operators follow the instinct of narrowing the key, silently
    breaks OAuth mode. This test pins the real behaviour so the deployment doc's
    warning stays true.
    """
    _require_attr("recteon.oauth.csrf", "verify_consent_csrf")

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        user_jwt, _uid = await _setup_user_and_client(ac, "scopekey")

        read_only = await ac.post(
            "/api/v1/apikeys",
            json={"name": "read-only", "scopes": ["read"]},
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert read_only.status_code == 201, read_only.text
        read_only_key = read_only.json()["key"]

        r_read_only = await ac.post(
            "/api/v1/auth/oauth/introspect",
            json={"token": "at_x"},
            headers={"Authorization": f"Bearer {read_only_key}"},
        )
        assert r_read_only.status_code == 403, (
            "a read-only API key must NOT be able to call introspection "
            f"(got {r_read_only.status_code}: {r_read_only.text[:160]})"
        )

        # Sanity: a full-privilege key (scopes omitted = legacy full) does work.
        full = await ac.post(
            "/api/v1/apikeys",
            json={"name": "full"},
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert full.status_code == 201
        r_full = await ac.post(
            "/api/v1/auth/oauth/introspect",
            json={"token": "at_x"},
            headers={"Authorization": f"Bearer {full.json()['key']}"},
        )
        assert r_full.status_code == 200
        assert r_full.json()["active"] is False
