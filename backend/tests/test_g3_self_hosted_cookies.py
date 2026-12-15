"""Contract tests for G3-C1: Unified protocol/mode-aware cookie policy.

# contract: G3-C1
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage
from recteon.main import create_app
from recteon.security.credential import (
    SESSION_COOKIE_BASE_NAME,
    cookie_name_for,
    get_cookie_value,
    is_secure_cookie,
    use_host_cookie_prefix,
)


def _build_app(
    tmp_path,
    *,
    mode: str = "self-hosted",
    base_url: str = "",
    github_oauth: bool = False,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    auth_kwargs: dict = {
        "secret_key": "test-g3-cookie-policy-secret",
        "captcha_enabled": False,
    }
    if github_oauth:
        auth_kwargs["github_client_id"] = "gh-client-123"
        auth_kwargs["github_client_secret"] = "gh-secret-456"
    config = RecteonConfig(
        mode=mode,
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(base_url=base_url, rate_limit_enabled=False),
        auth=RecteonAuth(**auth_kwargs),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


def _make_request(
    *,
    scheme: str = "http",
    headers: dict[str, str] | None = None,
    cookies: dict[str, str] | None = None,
    app=None,
) -> Request:
    raw_headers: list[tuple[bytes, bytes]] = []
    for k, v in (headers or {}).items():
        raw_headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))
    if cookies:
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        raw_headers.append((b"cookie", cookie_str.encode("latin-1")))
    scope: dict = {
        "type": "http",
        "scheme": scheme,
        "method": "GET",
        "path": "/api/v1/auth/me",
        "query_string": b"",
        "headers": raw_headers,
    }
    if app is not None:
        scope["app"] = app
    return Request(scope)


def _has_secure_attr(set_cookie_header: str) -> bool:
    parts = [part.strip().lower() for part in set_cookie_header.split(";")[1:]]
    return "secure" in parts


# contract: G3-C1
class TestCookiePolicyUnit:
    """Unit tests for the authoritative protocol/mode-aware cookie policy helper."""

    def test_fail_closed_when_both_missing(self):
        assert is_secure_cookie(None, None) is True
        assert use_host_cookie_prefix(None, None) is True

    def test_self_hosted_plain_http_returns_false(self, tmp_path):
        app = _build_app(tmp_path, mode="self-hosted", base_url="http://192.168.1.50:8080")
        req = _make_request(scheme="http", app=app)
        assert is_secure_cookie(req) is False
        assert use_host_cookie_prefix(req) is False
        assert cookie_name_for(SESSION_COOKIE_BASE_NAME, secure=False) == "recteon_token"

    def test_self_hosted_https_scheme_returns_true(self, tmp_path):
        app = _build_app(tmp_path, mode="self-hosted")
        req = _make_request(scheme="https", app=app)
        assert is_secure_cookie(req) is True
        assert cookie_name_for(SESSION_COOKIE_BASE_NAME, secure=True) == "__Host-recteon_token"

    def test_self_hosted_x_forwarded_proto_https_returns_true(self, tmp_path):
        app = _build_app(tmp_path, mode="self-hosted")
        req = _make_request(scheme="http", headers={"X-Forwarded-Proto": "https"}, app=app)
        assert is_secure_cookie(req) is True

    def test_self_hosted_https_base_url_returns_true(self, tmp_path):
        app = _build_app(tmp_path, mode="self-hosted", base_url="https://notes.example.com")
        req = _make_request(scheme="http", app=app)
        assert is_secure_cookie(req) is True

    def test_cloud_mode_always_returns_true_even_on_http(self, tmp_path):
        app = _build_app(tmp_path, mode="cloud", base_url="http://127.0.0.1:8080")
        req = _make_request(scheme="http", app=app)
        assert is_secure_cookie(req) is True
        assert (
            get_cookie_value(
                _make_request(
                    scheme="http",
                    cookies={"recteon_token": "downgrade-token"},
                    app=app,
                ),
                SESSION_COOKIE_BASE_NAME,
            )
            == ""
        )

    def test_get_cookie_value_prefers_host_prefix_over_unprefixed(self, tmp_path):
        app = _build_app(tmp_path, mode="self-hosted")
        req = _make_request(
            scheme="http",
            cookies={
                "__Host-recteon_token": "host-val",
                "recteon_token": "plain-val",
            },
            app=app,
        )
        assert get_cookie_value(req, SESSION_COOKIE_BASE_NAME) == "host-val"


# contract: G3-C1
class TestSelfHostedPlainHttpCookies:
    """Self-hosted mode over plain HTTP (localhost, 127.0.0.1, LAN IP)."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "base_url",
        [
            "http://localhost:8080",
            "http://127.0.0.1:8080",
            "http://192.168.1.50:8080",
        ],
    )
    async def test_login_auth_logout_and_share_cookies_over_plain_http(
        self, tmp_path, base_url: str
    ):
        app = _build_app(tmp_path, mode="self-hosted", base_url=base_url)
        async with AsyncClient(transport=ASGITransport(app=app), base_url=base_url) as client:
            # 1. Register sets unprefixed non-Secure recteon_token
            reg = await client.post(
                "/api/v1/auth/register",
                json={"username": "lanuser", "password": "password123"},
            )
            assert reg.status_code == 201
            reg_cookie = reg.headers.get("set-cookie", "")
            assert reg_cookie.startswith("recteon_token=")
            assert not reg_cookie.startswith("__Host-")
            assert not _has_secure_attr(reg_cookie)
            assert "httponly" in reg_cookie.lower()
            assert "samesite=lax" in reg_cookie.lower()
            assert "path=/" in reg_cookie.lower()
            assert "domain=" not in reg_cookie.lower()

            # 2. Login sets unprefixed non-Secure recteon_token
            client.cookies.clear()
            login = await client.post(
                "/api/v1/auth/login",
                json={"username": "lanuser", "password": "password123"},
            )
            assert login.status_code == 200
            login_cookie = login.headers.get("set-cookie", "")
            assert login_cookie.startswith("recteon_token=")
            assert not _has_secure_attr(login_cookie)
            assert "httponly" in login_cookie.lower()
            assert "samesite=lax" in login_cookie.lower()
            assert "path=/" in login_cookie.lower()
            assert "domain=" not in login_cookie.lower()

            # 3. Subsequent authenticated request via HTTP cookie succeeds (200)
            me = await client.get("/api/v1/auth/me")
            assert me.status_code == 200
            assert me.json()["username"] == "lanuser"

            # 4. Create private entry with file + share link
            entry_resp = await client.post(
                "/api/v1/entries",
                json={
                    "slug": "lan-private",
                    "summary": "Private LAN entry",
                    "is_public": False,
                    "files": [{"filename": "hello.txt", "content": "hello over LAN"}],
                },
            )
            assert entry_resp.status_code == 201
            share_resp = await client.post(
                "/api/v1/entries/lan-private/shares",
                json={"expires_in": "7d"},
            )
            assert share_resp.status_code == 201
            share_token = share_resp.json()["share_url"].split("?share=")[1]

            # 5. Logout clears recteon_token and subsequent /auth/me returns 401
            logout = await client.post("/api/v1/auth/logout")
            assert logout.status_code == 204
            logout_cookies = logout.headers.get_list("set-cookie")
            assert any(
                h.startswith("recteon_token=")
                and "max-age=0" in h.lower()
                and not _has_secure_attr(h)
                for h in logout_cookies
            )
            me_after_logout = await client.get("/api/v1/auth/me")
            assert me_after_logout.status_code == 401

            # 6. Private share unlock sets unprefixed non-Secure recteon_share_<slug>
            client.cookies.clear()
            unlock = await client.get(f"/api/v1/entries/lan-private?share={share_token}")
            assert unlock.status_code == 200
            share_headers = unlock.headers.get_list("set-cookie")
            matching = [h for h in share_headers if h.startswith("recteon_share_lan-private=")]
            assert len(matching) == 1
            share_cookie_hdr = matching[0]
            assert not _has_secure_attr(share_cookie_hdr)
            assert "httponly" in share_cookie_hdr.lower()
            assert "samesite=lax" in share_cookie_hdr.lower()
            assert "path=/" in share_cookie_hdr.lower()
            assert "domain=" not in share_cookie_hdr.lower()

            # 7. Private share entry & sub-resource load with 200 using cookie (no ?share=)
            entry_again = await client.get("/api/v1/entries/lan-private")
            assert entry_again.status_code == 200
            assert entry_again.json().get("share_context", {}).get("is_share_access") is True

            file_id = unlock.json()["files"][0]["id"]
            file_content = await client.get(
                f"/api/v1/entries/lan-private/files/{file_id}/content"
            )
            assert file_content.status_code == 200
            assert "hello over LAN" in file_content.text

    @pytest.mark.asyncio
    async def test_social_oauth_flow_over_plain_http(self, tmp_path, monkeypatch):
        import recteon.api.auth as auth_api

        async def fake_exchange(provider: str, code: str, redirect_uri: str, auth_cfg):
            return {
                "provider": provider,
                "provider_user_id": "4242",
                "username": "lan_octo",
                "display_name": "LAN Octo",
            }

        monkeypatch.setattr(auth_api, "_exchange_social_oauth_code", fake_exchange)

        app = _build_app(
            tmp_path,
            mode="self-hosted",
            base_url="http://192.168.1.50:8080",
            github_oauth=True,
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://192.168.1.50:8080"
        ) as client:
            start = await client.get("/api/v1/auth/oauth/github/login", follow_redirects=False)
            assert start.status_code == 302
            state_cookie = start.headers.get("set-cookie", "")
            assert state_cookie.startswith("recteon_oauth_state=")
            assert not _has_secure_attr(state_cookie)

            state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
            cb = await client.get(
                f"/api/v1/auth/oauth/github/callback?code=abc&state={state}",
                follow_redirects=False,
            )
            assert cb.status_code == 200
            cb_cookies = cb.headers.get_list("set-cookie")
            assert any(
                h.startswith("recteon_token=") and not _has_secure_attr(h) for h in cb_cookies
            )
            me = await client.get("/api/v1/auth/me")
            assert me.status_code == 200
            assert me.json()["username"] == "lan_octo"


# contract: G3-C1
class TestSelfHostedHttpsCookies:
    """Self-hosted mode over HTTPS strictly enforces __Host- prefix + Secure=True."""

    @pytest.mark.asyncio
    async def test_https_enforces_host_prefix_and_rejects_unprefixed_cookies(self, tmp_path):
        app = _build_app(tmp_path, mode="self-hosted")
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://notes.example.com"
        ) as client:
            reg = await client.post(
                "/api/v1/auth/register",
                json={"username": "httpsuser", "password": "password123"},
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]
            set_cookie = reg.headers.get("set-cookie", "")
            assert set_cookie.startswith("__Host-recteon_token=")
            assert _has_secure_attr(set_cookie)
            assert "httponly" in set_cookie.lower()
            assert "samesite=lax" in set_cookie.lower()
            assert "path=/" in set_cookie.lower()
            assert "domain=" not in set_cookie.lower()

            # Unprefixed session cookie MUST be rejected on HTTPS
            client.cookies.clear()
            client.cookies.set("recteon_token", token)
            me_rejected = await client.get("/api/v1/auth/me")
            assert me_rejected.status_code == 401

            # Prefixed __Host- cookie succeeds on HTTPS
            client.cookies.clear()
            client.cookies.set("__Host-recteon_token", token)
            me_ok = await client.get("/api/v1/auth/me")
            assert me_ok.status_code == 200

            # Private share over HTTPS enforces __Host-recteon_share_<slug> + Secure
            entry_resp = await client.post(
                "/api/v1/entries",
                json={
                    "slug": "https-private",
                    "summary": "HTTPS private",
                    "is_public": False,
                    "files": [{"filename": "sec.txt", "content": "secret"}],
                },
            )
            assert entry_resp.status_code == 201
            share_resp = await client.post(
                "/api/v1/entries/https-private/shares",
                json={"expires_in": "7d"},
            )
            share_token = share_resp.json()["share_url"].split("?share=")[1]

            client.cookies.clear()
            unlock = await client.get(f"/api/v1/entries/https-private?share={share_token}")
            assert unlock.status_code == 200
            share_cookie_hdrs = unlock.headers.get_list("set-cookie")
            assert any(
                h.startswith("__Host-recteon_share_https-private=") and _has_secure_attr(h)
                for h in share_cookie_hdrs
            )

            # Unprefixed share cookie MUST be rejected on HTTPS
            client.cookies.clear()
            client.cookies.set("recteon_share_https-private", share_token[:8])
            file_id = unlock.json()["files"][0]["id"]
            rejected_file = await client.get(
                f"/api/v1/entries/https-private/files/{file_id}/content"
            )
            assert rejected_file.status_code == 404

    # contract: G3-C1
    @pytest.mark.asyncio
    async def test_x_forwarded_proto_https_private_share_unlock_and_subresource(self, tmp_path):
        """Reverse-proxy TLS termination (X-Forwarded-Proto: https, unset base_url)
        must issue __Host-recteon_share_<slug>; Secure and accept it on sub-resources
        while rejecting unprefixed share cookies.
        """
        app = _build_app(tmp_path, mode="self-hosted", base_url="")
        proxy_headers = {"X-Forwarded-Proto": "https"}
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1:8080"
        ) as client:
            reg = await client.post(
                "/api/v1/auth/register",
                json={"username": "proxyuser", "password": "password123"},
                headers=proxy_headers,
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]
            auth_headers = {**proxy_headers, "Authorization": f"Bearer {token}"}

            entry_resp = await client.post(
                "/api/v1/entries",
                json={
                    "slug": "proxy-private",
                    "summary": "Reverse proxy HTTPS private entry",
                    "is_public": False,
                    "files": [{"filename": "proxy.txt", "content": "behind reverse proxy"}],
                },
                headers=auth_headers,
            )
            assert entry_resp.status_code == 201

            share_resp = await client.post(
                "/api/v1/entries/proxy-private/shares",
                json={"expires_in": "7d"},
                headers=auth_headers,
            )
            assert share_resp.status_code == 201
            share_token = share_resp.json()["share_url"].split("?share=")[1]

            # Unlock via X-Forwarded-Proto: https with no base_url configured
            client.cookies.clear()
            unlock = await client.get(
                f"/api/v1/entries/proxy-private?share={share_token}",
                headers=proxy_headers,
            )
            assert unlock.status_code == 200
            share_cookie_hdrs = unlock.headers.get_list("set-cookie")
            matching = [
                h
                for h in share_cookie_hdrs
                if h.startswith("__Host-recteon_share_proxy-private=")
            ]
            assert len(matching) == 1
            share_cookie_hdr = matching[0]
            assert _has_secure_attr(share_cookie_hdr)
            assert "httponly" in share_cookie_hdr.lower()
            assert "samesite=lax" in share_cookie_hdr.lower()
            assert "path=/" in share_cookie_hdr.lower()
            assert "domain=" not in share_cookie_hdr.lower()
            assert not any(
                h.startswith("recteon_share_proxy-private=") for h in share_cookie_hdrs
            )

            cookie_val = share_cookie_hdr.split("=", 1)[1].split(";", 1)[0]
            file_id = unlock.json()["files"][0]["id"]

            # Subsequent entry & sub-resource requests with __Host- cookie succeed (200)
            client.cookies.clear()
            host_cookie_headers = {
                **proxy_headers,
                "Cookie": f"__Host-recteon_share_proxy-private={cookie_val}",
            }
            entry_again = await client.get(
                "/api/v1/entries/proxy-private",
                headers=host_cookie_headers,
            )
            assert entry_again.status_code == 200
            assert entry_again.json().get("share_context", {}).get("is_share_access") is True

            subresource = await client.get(
                f"/api/v1/entries/proxy-private/files/{file_id}/content",
                headers=host_cookie_headers,
            )
            assert subresource.status_code == 200
            assert "behind reverse proxy" in subresource.text

            # Unprefixed share cookie MUST be rejected under X-Forwarded-Proto: https
            unprefixed_headers = {
                **proxy_headers,
                "Cookie": f"recteon_share_proxy-private={cookie_val}",
            }
            rejected_entry = await client.get(
                "/api/v1/entries/proxy-private",
                headers=unprefixed_headers,
            )
            assert rejected_entry.status_code == 404

            rejected_subresource = await client.get(
                f"/api/v1/entries/proxy-private/files/{file_id}/content",
                headers=unprefixed_headers,
            )
            assert rejected_subresource.status_code == 404


# contract: G3-C1
class TestCloudModeZeroDowngrade:
    """RECTEON_MODE=cloud ALWAYS enforces __Host- + Secure=True even over local HTTP proxy."""

    @pytest.mark.asyncio
    async def test_cloud_mode_never_downgrades_even_on_http_scheme(self, tmp_path):
        app = _build_app(
            tmp_path,
            mode="cloud",
            base_url="http://127.0.0.1:8080",
            github_oauth=True,
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1:8080"
        ) as client:
            reg = await client.post(
                "/api/v1/auth/register",
                json={"username": "clouduser", "password": "password123"},
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]
            set_cookie = reg.headers.get("set-cookie", "")
            assert set_cookie.startswith("__Host-recteon_token=")
            assert _has_secure_attr(set_cookie)

            # Unprefixed downgrade session cookie MUST NEVER be accepted in cloud mode
            client.cookies.clear()
            client.cookies.set("recteon_token", token)
            me_downgrade = await client.get("/api/v1/auth/me")
            assert me_downgrade.status_code == 401

            # Share unlock in cloud mode MUST set __Host-recteon_share_<slug> with Secure
            entry_resp = await client.post(
                "/api/v1/entries",
                json={
                    "slug": "cloud-private",
                    "summary": "Cloud private",
                    "is_public": False,
                    "files": [{"filename": "c.txt", "content": "cloud secret"}],
                },
                headers={"Authorization": f"Bearer {token}"},
            )
            assert entry_resp.status_code == 201
            share_resp = await client.post(
                "/api/v1/entries/cloud-private/shares",
                json={"expires_in": "7d"},
                headers={"Authorization": f"Bearer {token}"},
            )
            share_token = share_resp.json()["share_url"].split("?share=")[1]

            client.cookies.clear()
            unlock = await client.get(f"/api/v1/entries/cloud-private?share={share_token}")
            assert unlock.status_code == 200
            share_cookie_hdrs = unlock.headers.get_list("set-cookie")
            assert any(
                h.startswith("__Host-recteon_share_cloud-private=") and _has_secure_attr(h)
                for h in share_cookie_hdrs
            )

            # Unprefixed downgrade share cookie MUST NEVER be accepted in cloud mode
            client.cookies.clear()
            client.cookies.set("recteon_share_cloud-private", share_token[:8])
            file_id = unlock.json()["files"][0]["id"]
            file_downgrade = await client.get(
                f"/api/v1/entries/cloud-private/files/{file_id}/content"
            )
            assert file_downgrade.status_code == 404

            # OAuth state cookie in cloud mode MUST use __Host- + Secure and reject unprefixed
            client.cookies.clear()
            oauth_start = await client.get(
                "/api/v1/auth/oauth/github/login", follow_redirects=False
            )
            assert oauth_start.status_code == 302
            oauth_cookie = oauth_start.headers.get("set-cookie", "")
            assert oauth_cookie.startswith("__Host-recteon_oauth_state=")
            assert _has_secure_attr(oauth_cookie)

            state = parse_qs(urlparse(oauth_start.headers["location"]).query)["state"][0]
            client.cookies.clear()
            client.cookies.set("recteon_oauth_state", state)
            cb_downgrade = await client.get(
                f"/api/v1/auth/oauth/github/callback?code=abc&state={state}",
                follow_redirects=False,
            )
            assert cb_downgrade.status_code == 400
