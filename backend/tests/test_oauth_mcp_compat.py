"""Gemini & ChatGPT MCP OAuth 2.1 compatibility tests (M1–M2)."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from recteon.config import RecteonAuth, RecteonConfig, RecteonOAuth, RecteonServer, RecteonStorage
from recteon.main import create_app
from recteon.oauth.cimd import clear_cimd_cache, fetch_cimd_metadata


def _make_pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _create_app(
    tmp_path: Path,
    *,
    server_api_key: str = "",
    client_registration: str = "disabled",
    allow_public_clients: bool = True,
    cimd_enabled: bool = False,
    cimd_allowed_hosts: list[str] | None = None,
    refresh_token_rotation: str = "rotate",
    issuer_url: str = "https://peek.example.com",
):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    config = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(
            api_key=server_api_key,
            rate_limit_enabled=False,
            base_url=issuer_url,
        ),
        auth=RecteonAuth(captcha_enabled=False),
        oauth=RecteonOAuth(
            enabled=True,
            issuer_url=issuer_url,
            client_registration=client_registration,
            allow_public_clients=allow_public_clients,
            cimd_enabled=cimd_enabled,
            cimd_allowed_hosts=cimd_allowed_hosts or [],
            refresh_token_rotation=refresh_token_rotation,
        ),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


# =====================================================================
# T001 & T002: Discovery alias + RFC 9207 iss
# =====================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("master_key", ["", "master-secret-oidc"])
@pytest.mark.parametrize("accept_header", ["*/*", "application/json", "text/html"])
async def test_t001_openid_configuration_and_rfc9207_metadata(
    tmp_path: Path, master_key: str, accept_header: str
):
    app = _create_app(tmp_path, server_api_key=master_key)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://peek.example.com") as ac:
        r_as = await ac.get(
            "/.well-known/oauth-authorization-server",
            headers={"Accept": accept_header},
        )
        r_oidc = await ac.get(
            "/.well-known/openid-configuration",
            headers={"Accept": accept_header},
        )
        assert r_as.status_code == 200
        assert r_oidc.status_code == 200
        assert "application/json" in r_oidc.headers.get("content-type", "")

        as_body = r_as.json()
        oidc_body = r_oidc.json()
        assert as_body == oidc_body
        assert as_body["issuer"] == "https://peek.example.com"
        assert as_body["authorization_response_iss_parameter_supported"] is True
        assert "registration_endpoint" not in as_body
        assert "client_id_metadata_document_supported" not in as_body


@pytest.mark.asyncio
async def test_t001_openid_configuration_mounted_before_spa_catchall(tmp_path: Path):
    app = _create_app(tmp_path)
    route_paths = [getattr(r, "path", None) for r in app.routes]
    route_names = [getattr(r, "name", None) for r in app.routes]
    assert "/.well-known/openid-configuration" in route_paths
    assert "serve_spa_catchall" in route_names
    assert route_paths.index("/.well-known/openid-configuration") < route_names.index(
        "serve_spa_catchall"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approve", "deny"])
async def test_t002_authorization_response_includes_exact_iss(tmp_path: Path, decision: str):
    issuer = "https://peek.example.com"
    app = _create_app(tmp_path, issuer_url=issuer)
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
    challenge = _make_pkce_challenge("verifier-" + "a" * 40)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        reg = await ac.post(
            "/api/v1/auth/register",
            json={"username": "alice", "password": "password123"},
        )
        assert reg.status_code in (200, 201)
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}", "Origin": issuer}

        client_resp = await ac.post(
            "/api/v1/admin/oauth/clients",
            headers=headers,
            json={
                "client_id": "chatgpt-client",
                "client_name": "ChatGPT MCP",
                "redirect_uris": [redirect_uri],
                "token_endpoint_auth_method": "none",
            },
        )
        assert client_resp.status_code == 201

        ctx_resp = await ac.get(
            "/api/v1/oauth/consent-context",
            headers=headers,
            params={
                "client_id": "chatgpt-client",
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "read",
                "state": "xyz-state",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        assert ctx_resp.status_code == 200
        csrf_token = ctx_resp.json()["csrf_token"]

        consent_resp = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": csrf_token},
            json={
                "decision": decision,
                "client_id": "chatgpt-client",
                "state": "xyz-state",
            },
        )
        assert consent_resp.status_code == 200
        redirect_to = consent_resp.json()["redirect_to"]
        parsed = urlparse(redirect_to)
        qs = parse_qs(parsed.query)

        assert qs.get("iss") == [issuer]
        assert qs.get("state") == ["xyz-state"]
        if decision == "approve":
            assert "code" in qs
        else:
            assert qs.get("error") == ["access_denied"]


# =====================================================================
# T003: RFC 7591 Dynamic Client Registration + offline_access
# =====================================================================


@pytest.mark.asyncio
async def test_t003_dcr_disabled_by_default_and_enabled_in_dynamic_mode(tmp_path: Path):
    issuer = "https://peek.example.com"
    disabled_app = _create_app(tmp_path / "disabled", client_registration="disabled", issuer_url=issuer)
    async with AsyncClient(transport=ASGITransport(app=disabled_app), base_url=issuer) as ac:
        r_reg = await ac.post(
            "/oauth/register",
            json={
                "client_name": "Gemini MCP",
                "redirect_uris": ["https://oauth-redirect.googleusercontent.com/r/test"],
            },
        )
        assert r_reg.status_code == 403

    dyn_app = _create_app(
        tmp_path / "dynamic",
        server_api_key="master-secret-dcr",
        client_registration="dynamic",
        allow_public_clients=True,
        issuer_url=issuer,
    )
    verifier = "dcr-verifier-" + "b" * 40
    challenge = _make_pkce_challenge(verifier)
    redirect_uri = "https://oauth-redirect.googleusercontent.com/r/recteon-test"

    async with AsyncClient(transport=ASGITransport(app=dyn_app), base_url=issuer) as ac:
        meta = (await ac.get("/.well-known/oauth-authorization-server")).json()
        assert meta["registration_endpoint"] == f"{issuer}/oauth/register"

        bad_uri = await ac.post(
            "/oauth/register",
            json={
                "client_name": "Bad",
                "redirect_uris": ["http://evil.example.com/cb"],
            },
        )
        assert bad_uri.status_code == 400

        reg_resp = await ac.post(
            "/oauth/register",
            json={
                "client_name": "Gemini Connected App",
                "redirect_uris": [redirect_uri],
                "token_endpoint_auth_method": "none",
                "scope": "read offline_access",
            },
        )
        assert reg_resp.status_code == 201
        dcr_client = reg_resp.json()
        assert dcr_client["client_id"].startswith("dcr_")
        assert dcr_client["scope"] == "read"
        assert "client_secret" not in dcr_client

        user_reg = await ac.post(
            "/api/v1/auth/register",
            json={"username": "alice", "password": "password123"},
        )
        assert user_reg.status_code in (200, 201)
        user_jwt = user_reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {user_jwt}", "Origin": issuer}

        ctx_resp = await ac.get(
            "/api/v1/oauth/consent-context",
            headers=headers,
            params={
                "client_id": dcr_client["client_id"],
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "read offline_access",
                "state": "gemini-s1",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        assert ctx_resp.status_code == 200
        assert ctx_resp.json()["scopes"] == ["read"]

        consent = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": ctx_resp.json()["csrf_token"]},
            json={
                "decision": "approve",
                "client_id": dcr_client["client_id"],
                "state": "gemini-s1",
            },
        )
        assert consent.status_code == 200
        code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

        tok_resp = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": dcr_client["client_id"],
                "code_verifier": verifier,
            },
        )
        assert tok_resp.status_code == 200
        tok = tok_resp.json()
        assert tok["access_token"].startswith("at_")
        assert tok["refresh_token"].startswith("rt_")


# =====================================================================
# T004: CIMD (Client ID Metadata Documents) + SSRF + DB sync + revocation
# =====================================================================


@pytest.mark.asyncio
async def test_t004_cimd_ssrf_blocks_loopback_and_private_hosts():
    clear_cimd_cache()
    for bad_url in [
        "https://localhost/oauth/client.json",
        "https://127.0.0.1/oauth/client.json",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.1/client.json",
        "http://chatgpt.com/oauth/client.json",
    ]:
        with pytest.raises(ValueError):
            await fetch_cimd_metadata(bad_url)


@pytest.mark.asyncio
async def test_t004_cimd_end_to_end_sync_and_admin_revocation(tmp_path: Path):
    clear_cimd_cache()
    issuer = "https://peek.example.com"
    cimd_client_id = "https://chatgpt.com/oauth/client.json"
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"

    cimd_doc = {
        "client_id": cimd_client_id,
        "client_name": "ChatGPT",
        "redirect_uris": [redirect_uri],
        "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
        "token_endpoint_auth_method": "private_key_jwt",
    }

    def mock_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == cimd_client_id
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=json.dumps(cimd_doc).encode("utf-8"),
        )

    app = _create_app(
        tmp_path,
        cimd_enabled=True,
        cimd_allowed_hosts=["chatgpt.com"],
        allow_public_clients=True,
        issuer_url=issuer,
    )
    app.state.cimd_http_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    app.state.cimd_skip_dns_check = True

    verifier = "cimd-verifier-" + "c" * 40
    challenge = _make_pkce_challenge(verifier)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
            meta = (await ac.get("/.well-known/oauth-authorization-server")).json()
            assert meta["client_id_metadata_document_supported"] is True

            user_reg = await ac.post(
                "/api/v1/auth/register",
                json={"username": "alice", "password": "password123"},
            )
            assert user_reg.status_code in (200, 201)
            user_jwt = user_reg.json()["access_token"]
            headers = {"Authorization": f"Bearer {user_jwt}", "Origin": issuer}

            ctx_resp = await ac.get(
                "/api/v1/oauth/consent-context",
                headers=headers,
                params={
                    "client_id": cimd_client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": "read",
                    "state": "cimd-s1",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                },
            )
            assert ctx_resp.status_code == 200
            assert ctx_resp.json()["client_name"] == "ChatGPT"

            consent = await ac.post(
                "/api/v1/oauth/authorize/consent",
                headers={**headers, "X-CSRF-Token": ctx_resp.json()["csrf_token"]},
                json={
                    "decision": "approve",
                    "client_id": cimd_client_id,
                    "state": "cimd-s1",
                },
            )
            assert consent.status_code == 200
            code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

            tok_resp = await ac.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": cimd_client_id,
                    "code_verifier": verifier,
                },
            )
            assert tok_resp.status_code == 200
            access_token = tok_resp.json()["access_token"]

            # Token must pass stateful resolve_access_token against synced oauth_clients row
            me_resp = await ac.get(
                "/api/v1/entries",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert me_resp.status_code == 200

            # Admin revocation must permanently block CIMD re-sync
            del_resp = await ac.delete(
                f"/api/v1/admin/oauth/clients/{cimd_client_id}",
                headers=headers,
            )
            # Note: client_id contains slashes so test via store.revoke_client too
            if del_resp.status_code == 404:
                assert app.state.oauth_store.revoke_client(cimd_client_id) is True

            revoked_ctx = await ac.get(
                "/api/v1/oauth/consent-context",
                headers=headers,
                params={
                    "client_id": cimd_client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": "read",
                    "state": "cimd-s2",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                },
            )
            assert revoked_ctx.status_code == 400
    finally:
        await app.state.cimd_http_client.aclose()
        clear_cimd_cache()


# =====================================================================
# T005: RFC 8707 resource parameter -> aud binding & isolation
# =====================================================================


@pytest.mark.asyncio
async def test_t005_rfc8707_resource_binds_aud_and_blocks_direct_api_access(tmp_path: Path):
    from jose import jwt

    from recteon.oauth.store import get_oauth_signing_secret, resolve_access_token

    issuer = "https://peek.example.com"
    mcp_resource = "https://mcp.example.com/mcp"
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
    app = _create_app(tmp_path, issuer_url=issuer)
    verifier = "res-verifier-" + "d" * 40
    challenge = _make_pkce_challenge(verifier)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_reg = await ac.post(
            "/api/v1/auth/register",
            json={"username": "alice", "password": "password123"},
        )
        assert user_reg.status_code in (200, 201)
        user_jwt = user_reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {user_jwt}", "Origin": issuer}

        c_resp = await ac.post(
            "/api/v1/admin/oauth/clients",
            headers=headers,
            json={
                "client_id": "mcp-res-client",
                "client_name": "MCP Resource Client",
                "redirect_uris": [redirect_uri],
                "token_endpoint_auth_method": "none",
            },
        )
        assert c_resp.status_code == 201

        ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            headers=headers,
            params={
                "client_id": "mcp-res-client",
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "read",
                "state": "res-s1",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": mcp_resource,
            },
        )
        assert ctx.status_code == 200
        assert ctx.json()["resource"] == mcp_resource

        consent = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": ctx.json()["csrf_token"]},
            json={"decision": "approve", "client_id": "mcp-res-client", "state": "res-s1"},
        )
        assert consent.status_code == 200
        code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

        # Mismatched resource at token endpoint must be rejected
        bad_tok = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": "mcp-res-client",
                "code_verifier": verifier,
                "resource": "https://other.example.com/mcp",
            },
        )
        assert bad_tok.status_code == 400

        # Re-issue code and exchange with matching resource
        ctx2 = await ac.get(
            "/api/v1/oauth/consent-context",
            headers=headers,
            params={
                "client_id": "mcp-res-client",
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "read",
                "state": "res-s2",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": mcp_resource,
            },
        )
        consent2 = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": ctx2.json()["csrf_token"]},
            json={"decision": "approve", "client_id": "mcp-res-client", "state": "res-s2"},
        )
        code2 = parse_qs(urlparse(consent2.json()["redirect_to"]).query)["code"][0]

        tok_resp = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code2,
                "redirect_uri": redirect_uri,
                "client_id": "mcp-res-client",
                "code_verifier": verifier,
                "resource": mcp_resource,
            },
        )
        assert tok_resp.status_code == 200
        tok_data = tok_resp.json()
        access_token = tok_data["access_token"]

        secret = get_oauth_signing_secret(app.state.config)
        claims = jwt.decode(
            access_token[3:],
            secret,
            algorithms=["HS256"],
            options={"verify_aud": False, "verify_iss": False},
        )
        assert claims["aud"] == mcp_resource

        # Token minted for MCP resource must NOT be accepted directly by recteon-api
        cred_api = resolve_access_token(app.state.engine, access_token, config=app.state.config)
        assert cred_api is None

        # Token IS valid when verified against its bound MCP audience
        cred_mcp = resolve_access_token(
            app.state.engine,
            access_token,
            expected_aud=mcp_resource,
            config=app.state.config,
        )
        assert cred_mcp is not None
        assert cred_mcp.user is not None
        assert cred_mcp.user.username == "alice"

        # Refresh keeps the bound resource audience
        ref_resp = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": tok_data["refresh_token"],
                "client_id": "mcp-res-client",
            },
        )
        assert ref_resp.status_code == 200
        ref_claims = jwt.decode(
            ref_resp.json()["access_token"][3:],
            secret,
            algorithms=["HS256"],
            options={"verify_aud": False, "verify_iss": False},
        )
        assert ref_claims["aud"] == mcp_resource


# =====================================================================
# T007: Persistent refresh token policy (Gemini Persistent Linking)
# =====================================================================


@pytest.mark.asyncio
async def test_t007_persistent_refresh_token_reuses_same_rt_across_refreshes(tmp_path: Path):
    issuer = "https://peek.example.com"
    redirect_uri = "https://oauth-redirect.googleusercontent.com/r/gemini-app"
    app = _create_app(
        tmp_path,
        issuer_url=issuer,
        refresh_token_rotation="persistent",
    )
    verifier = "persist-verifier-" + "e" * 40
    challenge = _make_pkce_challenge(verifier)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_reg = await ac.post(
            "/api/v1/auth/register",
            json={"username": "alice", "password": "password123"},
        )
        assert user_reg.status_code in (200, 201)
        user_jwt = user_reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {user_jwt}", "Origin": issuer}

        await ac.post(
            "/api/v1/admin/oauth/clients",
            headers=headers,
            json={
                "client_id": "gemini-persist",
                "client_name": "Gemini Persistent",
                "redirect_uris": [redirect_uri],
                "token_endpoint_auth_method": "none",
            },
        )
        ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            headers=headers,
            params={
                "client_id": "gemini-persist",
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "read",
                "state": "g1",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        consent = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": ctx.json()["csrf_token"]},
            json={"decision": "approve", "client_id": "gemini-persist", "state": "g1"},
        )
        code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

        tok1 = (
            await ac.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": "gemini-persist",
                    "code_verifier": verifier,
                },
            )
        ).json()
        rt = tok1["refresh_token"]

        # First refresh returns the exact same refresh token
        ref1 = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rt,
                "client_id": "gemini-persist",
            },
        )
        assert ref1.status_code == 200
        assert ref1.json()["refresh_token"] == rt
        assert ref1.json()["access_token"] != tok1["access_token"]

        # Second refresh with the same RT still succeeds (not treated as replay)
        ref2 = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rt,
                "client_id": "gemini-persist",
            },
        )
        assert ref2.status_code == 200
        assert ref2.json()["refresh_token"] == rt
        assert ref2.json()["access_token"] != ref1.json()["access_token"]


# =====================================================================
# T008: introspect expected_audience + first-party /oauth/exchange
# =====================================================================


@pytest.mark.asyncio
async def test_t008_introspect_expected_audience_and_multiuser_token_exchange(tmp_path: Path):
    issuer = "https://peek.example.com"
    mcp_resource = "https://mcp.example.com/mcp"
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
    app = _create_app(tmp_path, issuer_url=issuer)

    async def _mint_mcp_token(ac: AsyncClient, user_jwt: str, state: str) -> tuple[str, int]:
        verifier = f"exch-{state}-" + "f" * 40
        challenge = _make_pkce_challenge(verifier)
        headers = {"Authorization": f"Bearer {user_jwt}", "Origin": issuer}
        ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            headers=headers,
            params={
                "client_id": "mcp-multiuser",
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "read write",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": mcp_resource,
            },
        )
        assert ctx.status_code == 200
        consent = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**headers, "X-CSRF-Token": ctx.json()["csrf_token"]},
            json={"decision": "approve", "client_id": "mcp-multiuser", "state": state},
        )
        assert consent.status_code == 200
        grant_id = int(consent.json()["grant_id"])
        code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]
        tok = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": "mcp-multiuser",
                "code_verifier": verifier,
                "resource": mcp_resource,
            },
        )
        assert tok.status_code == 200
        return tok.json()["access_token"], grant_id

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        alice_jwt = (
            await ac.post(
                "/api/v1/auth/register",
                json={"username": "alice", "password": "password123"},
            )
        ).json()["access_token"]
        bob_jwt = (
            await ac.post(
                "/api/v1/auth/register",
                json={"username": "bob", "password": "password123"},
            )
        ).json()["access_token"]

        alice_headers = {"Authorization": f"Bearer {alice_jwt}", "Origin": issuer}
        assert (
            await ac.post(
                "/api/v1/admin/oauth/clients",
                headers=alice_headers,
                json={
                    "client_id": "mcp-multiuser",
                    "client_name": "Remote Multiuser MCP",
                    "redirect_uris": [redirect_uri],
                    "token_endpoint_auth_method": "none",
                },
            )
        ).status_code == 201

        # Create a full-privilege rc_live_ API key for MCP server caller
        key_resp = await ac.post(
            "/api/v1/apikeys",
            headers=alice_headers,
            json={"name": "mcp-caller"},
        )
        assert key_resp.status_code == 201
        mcp_api_key = key_resp.json()["key"]
        mcp_headers = {"Authorization": f"Bearer {mcp_api_key}"}

        alice_mcp_tok, alice_grant_id = await _mint_mcp_token(ac, alice_jwt, "alice-1")
        bob_mcp_tok, _ = await _mint_mcp_token(ac, bob_jwt, "bob-1")

        # 1. Introspect without expected_audience fails (default aud=recteon-api)
        r_default = await ac.post(
            "/api/v1/auth/oauth/introspect",
            headers=mcp_headers,
            json={"token": alice_mcp_tok},
        )
        assert r_default.status_code == 200
        assert r_default.json()["active"] is False

        # 2. Introspect with expected_audience=mcp_resource succeeds
        r_aud = await ac.post(
            "/api/v1/auth/oauth/introspect",
            headers=mcp_headers,
            json={"token": alice_mcp_tok, "expected_audience": mcp_resource},
        )
        assert r_aud.status_code == 200
        assert r_aud.json()["active"] is True
        assert r_aud.json()["username"] == "alice"

        # 3. OAuth token cannot act as caller on /oauth/exchange (first-party only)
        r_forbidden = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers={"Authorization": f"Bearer {alice_mcp_tok}"},
            json={"subject_token": alice_mcp_tok, "expected_audience": mcp_resource},
        )
        assert r_forbidden.status_code in (401, 403)

        # 4. Exchange works independently for both Alice and Bob with scope narrowing
        ex_alice = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers=mcp_headers,
            json={
                "subject_token": alice_mcp_tok,
                "expected_audience": mcp_resource,
                "scope": "read",
            },
        )
        assert ex_alice.status_code == 200
        alice_downstream = ex_alice.json()["access_token"]
        assert alice_downstream != alice_mcp_tok
        assert ex_alice.json()["username"] == "alice"
        assert ex_alice.json()["scopes"] == ["read"]

        ex_bob = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers=mcp_headers,
            json={"subject_token": bob_mcp_tok, "expected_audience": mcp_resource},
        )
        assert ex_bob.status_code == 200
        bob_downstream = ex_bob.json()["access_token"]
        assert bob_downstream != bob_mcp_tok
        assert ex_bob.json()["username"] == "bob"

        # Downstream token works against recteon-api with narrowed scope (read allowed, write 403)
        assert (
            await ac.get("/api/v1/entries", headers={"Authorization": f"Bearer {alice_downstream}"})
        ).status_code == 200
        assert (
            await ac.post(
                "/api/v1/entries",
                headers={"Authorization": f"Bearer {alice_downstream}"},
                json={"summary": "denied", "files": [{"filename": "a.txt", "content": "x"}]},
            )
        ).status_code == 403

        # Revoking Alice's grant immediately invalidates her exchanged downstream token
        assert (
            await ac.delete(
                f"/api/v1/auth/oauth/grants/{alice_grant_id}",
                headers=alice_headers,
            )
        ).status_code == 200
        assert (
            await ac.get("/api/v1/entries", headers={"Authorization": f"Bearer {alice_downstream}"})
        ).status_code == 401


@pytest.mark.asyncio
async def test_review_cimd_rejects_oversized_streaming_body():
    clear_cimd_cache()
    url = "https://chatgpt.com/oauth/huge-client.json"

    def huge_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=b" " * (70 * 1024),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(huge_handler)) as mock_client:
        with pytest.raises(ValueError, match="maximum allowed size"):
            await fetch_cimd_metadata(
                url,
                allowed_hosts=["chatgpt.com"],
                http_client=mock_client,
                skip_dns_check=True,
            )


@pytest.mark.asyncio
async def test_closeout_non_admin_service_key_and_grant_revocation(tmp_path: Path):
    """Verify dedicated non-admin service account can introspect/exchange without admin access,
    and grant revocation immediately invalidates both inbound and exchanged downstream tokens."""
    issuer = "https://peek.example.com"
    mcp_resource = "https://mcp.example.com/mcp"
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
    app = _create_app(tmp_path, issuer_url=issuer, client_registration="dynamic")
    verifier = "closeout-verifier-" + "f" * 40
    challenge = _make_pkce_challenge(verifier)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        # 1. Alice (first user = admin) registers
        r_alice = await ac.post(
            "/api/v1/auth/register",
            json={"username": "alice_closeout", "password": "Password123!"},
        )
        assert r_alice.status_code in (200, 201)
        alice_h = {"Authorization": f"Bearer {r_alice.json()['access_token']}", "Origin": issuer}

        # 2. Dedicated non-admin service user registers (second user -> is_admin=False)
        r_svc = await ac.post(
            "/api/v1/auth/register",
            json={"username": "mcp_service_bot", "password": "Password123!"},
        )
        assert r_svc.status_code in (200, 201)
        svc_jwt = r_svc.json()["access_token"]
        svc_me = (await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {svc_jwt}"})).json()
        assert svc_me["is_admin"] is False

        # Service user creates a full-scope rc_live_ key (no scopes restriction)
        r_key = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {svc_jwt}"},
            json={"name": "mcp-svc-key"},
        )
        assert r_key.status_code == 201
        svc_key_h = {"Authorization": f"Bearer {r_key.json()['key']}"}

        # Non-admin service key MUST NOT access admin endpoints (403)
        r_admin = await ac.get("/api/v1/admin/oauth/clients", headers=svc_key_h)
        assert r_admin.status_code == 403

        # 3. DCR + Alice PKCE authorize with resource=mcp_resource
        reg = await ac.post(
            "/oauth/register",
            json={
                "client_name": "Closeout Client",
                "redirect_uris": [redirect_uri],
                "token_endpoint_auth_method": "none",
            },
        )
        assert reg.status_code == 201
        cid = reg.json()["client_id"]

        ctx = await ac.get(
            "/api/v1/oauth/consent-context",
            headers=alice_h,
            params={
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "read write",
                "state": "st1",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": mcp_resource,
            },
        )
        assert ctx.status_code == 200
        dec = await ac.post(
            "/api/v1/oauth/authorize/consent",
            headers={**alice_h, "X-CSRF-Token": ctx.json()["csrf_token"]},
            json={"decision": "approve", "client_id": cid, "state": "st1"},
        )
        assert dec.status_code == 200
        code = parse_qs(urlparse(dec.json()["redirect_to"]).query)["code"][0]

        tok = (
            await ac.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": cid,
                    "code_verifier": verifier,
                    "resource": mcp_resource,
                },
            )
        ).json()
        inbound_at = tok["access_token"]

        # 4. Non-admin service key CAN introspect & exchange Alice's inbound token
        r_intro = await ac.post(
            "/api/v1/auth/oauth/introspect",
            headers=svc_key_h,
            json={"token": inbound_at, "expected_audience": mcp_resource},
        )
        assert r_intro.status_code == 200
        assert r_intro.json()["active"] is True
        assert r_intro.json()["username"] == "alice_closeout"
        assert sorted(r_intro.json()["scopes"]) == ["read", "write"]

        r_exch = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers=svc_key_h,
            json={"subject_token": inbound_at, "expected_audience": mcp_resource},
        )
        assert r_exch.status_code == 200
        downstream_at = r_exch.json()["access_token"]
        assert downstream_at != inbound_at
        assert sorted(r_exch.json()["scopes"]) == ["read", "write"]

        # Downstream token works on /api/v1/auth/me before revocation
        r_me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {downstream_at}"})
        assert r_me.status_code == 200
        assert r_me.json()["username"] == "alice_closeout"

        # 5. Alice revokes her grant -> BOTH inbound & exchanged downstream tokens die immediately
        grants = (await ac.get("/api/v1/auth/oauth/grants", headers=alice_h)).json()
        grant_list = grants.get("items") or grants.get("grants") or []
        assert len(grant_list) == 1
        grant_id = grant_list[0]["grant_id"]

        r_rev = await ac.delete(f"/api/v1/auth/oauth/grants/{grant_id}", headers=alice_h)
        assert r_rev.status_code in (200, 204)

        r_intro_after = await ac.post(
            "/api/v1/auth/oauth/introspect",
            headers=svc_key_h,
            json={"token": inbound_at, "expected_audience": mcp_resource},
        )
        assert r_intro_after.status_code == 200
        assert r_intro_after.json()["active"] is False

        r_exch_after = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers=svc_key_h,
            json={"subject_token": inbound_at, "expected_audience": mcp_resource},
        )
        assert r_exch_after.status_code == 401

        r_me_after = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {downstream_at}"})
        assert r_me_after.status_code == 401


@pytest.mark.asyncio
async def test_service_account_cannot_cross_user_or_team_resource_boundaries(tmp_path: Path):
    """Negative boundary test: the dedicated non-admin MCP service account rc_live_ key
    must NOT read, list, or delete another user's private or team-scoped resources,
    must NOT call admin endpoints, and must NOT forge tokens without a valid subject_token."""
    issuer = "https://peek.example.com"
    app = _create_app(tmp_path, issuer_url=issuer, client_registration="dynamic")

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        # 1. Alice (admin) registers
        r_alice = await ac.post(
            "/api/v1/auth/register",
            json={"username": "alice_boundary", "password": "Password123!"},
        )
        assert r_alice.status_code in (200, 201)
        alice_h = {"Authorization": f"Bearer {r_alice.json()['access_token']}"}

        # 2. Dedicated non-admin service user registers (0 entries, 0 teams)
        r_svc = await ac.post(
            "/api/v1/auth/register",
            json={"username": "mcp_svc_boundary", "password": "Password123!"},
        )
        assert r_svc.status_code in (200, 201)
        svc_jwt = r_svc.json()["access_token"]
        svc_me = (await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {svc_jwt}"})).json()
        assert svc_me["is_admin"] is False

        r_key = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {svc_jwt}"},
            json={"name": "mcp-service-caller"},
        )
        assert r_key.status_code == 201
        svc_key_h = {"Authorization": f"Bearer {r_key.json()['key']}"}

        # 3. Alice creates a private entry
        r_priv = await ac.post(
            "/api/v1/entries",
            headers=alice_h,
            json={
                "summary": "Alice Top Secret Private Doc",
                "is_public": False,
                "files": [{"filename": "secret.md", "content": "private-payload"}],
            },
        )
        assert r_priv.status_code in (200, 201), r_priv.text
        priv_slug = r_priv.json()["slug"]

        # 4. Alice creates a team and a team-only entry (service user is NOT a member)
        r_team = await ac.post(
            "/api/v1/teams",
            headers=alice_h,
            json={"name": "Core Eng", "slug": "core-eng"},
        )
        assert r_team.status_code == 201, r_team.text
        team_id = r_team.json()["slug"]

        r_team_entry = await ac.post(
            "/api/v1/entries",
            headers=alice_h,
            json={
                "summary": "Core Eng Internal Spec",
                "is_public": False,
                "team_id": team_id,
                "files": [{"filename": "spec.md", "content": "team-only-payload"}],
            },
        )
        assert r_team_entry.status_code in (200, 201), r_team_entry.text
        team_slug = r_team_entry.json()["slug"]

        # 5. Service key negative checks on Alice's PRIVATE entry
        r_list = await ac.get("/api/v1/entries", headers=svc_key_h)
        assert r_list.status_code == 200
        visible_slugs = {item["slug"] for item in r_list.json().get("items", [])}
        assert priv_slug not in visible_slugs
        assert team_slug not in visible_slugs

        assert (await ac.get(f"/api/v1/entries/{priv_slug}", headers=svc_key_h)).status_code == 404
        assert (await ac.get(f"/api/v1/entries/{priv_slug}/raw", headers=svc_key_h)).status_code == 404
        assert (await ac.delete(f"/api/v1/entries/{priv_slug}", headers=svc_key_h)).status_code == 404

        # 6. Service key negative checks on Alice's TEAM entry & team metadata
        assert (await ac.get(f"/api/v1/entries/{team_slug}", headers=svc_key_h)).status_code == 404
        assert (await ac.get(f"/api/v1/entries/{team_slug}/raw", headers=svc_key_h)).status_code == 404
        assert (await ac.delete(f"/api/v1/entries/{team_slug}", headers=svc_key_h)).status_code == 404
        assert (await ac.get("/api/v1/teams/core-eng", headers=svc_key_h)).status_code in (403, 404)

        # 7. Service key cannot access admin endpoints or forge tokens without valid subject_token
        assert (await ac.get("/api/v1/admin/oauth/clients", headers=svc_key_h)).status_code == 403
        r_forge = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers=svc_key_h,
            json={"subject_token": "at_forged_subject_token"},
        )
        assert r_forge.status_code == 401

        # 8. Positive control: Alice's private & team entries remain intact and accessible to Alice
        assert (await ac.get(f"/api/v1/entries/{priv_slug}", headers=alice_h)).status_code == 200
        assert (await ac.get(f"/api/v1/entries/{team_slug}", headers=alice_h)).status_code == 200
