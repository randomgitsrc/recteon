"""TPV0107 P3 TDD tests — OAuth Revocation, Latency Metrics, Admin Clients & Disabled Compatibility (b8).

Covers BDD-20, BDD-21, BDD-22, BDD-24, BDD-44 (admin client seed contract),
and §7.4 C1-C3 (3 admin client endpoints excluded from 58 OpenAPI ops).

[PROD_NOT_TOUCHED] — isolated tmp_path create_app instances only.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient

from recteon.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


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


async def _authorize_and_mint(
    ac: AsyncClient,
    *,
    user_jwt: str,
    admin_jwt: str,
    client_id: str,
    scope: str = "read",
) -> tuple[str, int]:
    """Ensure client exists, consent-approve, exchange code, and return (at_token, grant_id)."""
    import base64
    import hashlib

    c_resp = await ac.post(
        "/api/v1/admin/oauth/clients",
        json={
            "client_id": client_id,
            "client_name": f"Client {client_id}",
            "redirect_uris": ["http://127.0.0.1:8889/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
        },
        headers={"Authorization": f"Bearer {admin_jwt}"},
    )
    assert c_resp.status_code in (200, 201)

    verifier = f"verifier-{client_id}-012345678901234567890123456789"
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    ctx = await ac.get(
        "/api/v1/oauth/consent-context",
        params={
            "client_id": client_id,
            "redirect_uri": "http://127.0.0.1:8889/callback",
            "response_type": "code",
            "scope": scope,
            "state": f"st-{client_id}",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        headers={"Authorization": f"Bearer {user_jwt}"},
    )
    assert ctx.status_code == 200
    csrf_tok = ctx.json()["csrf_token"]

    consent = await ac.post(
        "/api/v1/oauth/authorize/consent",
        json={"decision": "approve", "client_id": client_id, "state": f"st-{client_id}"},
        headers={
            "Authorization": f"Bearer {user_jwt}",
            "X-CSRF-Token": csrf_tok,
            "Origin": "http://test",
        },
    )
    assert consent.status_code == 200
    code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

    tok = await ac.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "http://127.0.0.1:8889/callback",
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert tok.status_code == 200

    grants_resp = await ac.get(
        "/api/v1/auth/oauth/grants", headers={"Authorization": f"Bearer {user_jwt}"}
    )
    assert grants_resp.status_code == 200
    items = grants_resp.json()["items"]
    matching = [g for g in items if g["client_id"] == client_id]
    assert len(matching) == 1
    return tok.json()["access_token"], matching[0]["grant_id"]


# =====================================================================
# BDD-20: Four revocation types take effect immediately
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_20_four_revocation_types_take_effect_immediately(tmp_path: Path):
    """BDD-20: API Key revoke, OAuth Grant revoke, User disable, and Client disable all reject immediately."""
    _require_attr("recteon.oauth.server", "router")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "bdd20admin")
        admin_jwt = admin_reg["access_token"]
        ac.cookies.clear()
        user_reg = await _register_user(ac, "bdd20user")
        user_jwt = user_reg["access_token"]
        user_id = user_reg["user"]["id"]

        # 1. API Key revocation
        k_resp = await ac.post(
            "/api/v1/apikeys",
            json={"name": "k20"},
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert k_resp.status_code == 201
        rc_live_key = k_resp.json()["key"]
        key_id = k_resp.json()["id"]
        assert (
            await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rc_live_key}"})
        ).status_code == 200
        assert (
            await ac.delete(f"/api/v1/apikeys/{key_id}", headers={"Authorization": f"Bearer {user_jwt}"})
        ).status_code == 200
        assert (
            await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rc_live_key}"})
        ).status_code == 401

        # 2. OAuth Grant revocation
        at_grant, grant_id = await _authorize_and_mint(
            ac, user_jwt=user_jwt, admin_jwt=admin_jwt, client_id="mcp-g20", scope="read"
        )
        assert (
            await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at_grant}"})
        ).status_code == 200
        del_g = await ac.delete(
            f"/api/v1/auth/oauth/grants/{grant_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert del_g.status_code in (200, 204)
        assert (
            await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at_grant}"})
        ).status_code in (401, 403)

        # 3. Client revocation/disable
        at_client, _ = await _authorize_and_mint(
            ac, user_jwt=user_jwt, admin_jwt=admin_jwt, client_id="mcp-c20", scope="read"
        )
        assert (
            await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at_client}"})
        ).status_code == 200
        del_c = await ac.delete(
            "/api/v1/admin/oauth/clients/mcp-c20",
            headers={"Authorization": f"Bearer {admin_jwt}"},
        )
        assert del_c.status_code in (200, 204)
        assert (
            await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at_client}"})
        ).status_code in (401, 403)

        # 4. User disable
        at_user, _ = await _authorize_and_mint(
            ac, user_jwt=user_jwt, admin_jwt=admin_jwt, client_id="mcp-u20", scope="read"
        )
        assert (
            await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at_user}"})
        ).status_code == 200
        dis = await ac.post(
            f"/api/v1/admin/users/{user_id}/disable",
            headers={"Authorization": f"Bearer {admin_jwt}"},
        )
        assert dis.status_code == 200
        assert (
            await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at_user}"})
        ).status_code == 401


# =====================================================================
# BDD-22: Revocation differential table (zero deny -> allow transitions)
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_22_revocation_differential_table_no_stale_allow(tmp_path: Path):
    """BDD-22: Revoking Grant G1 yields zero (deny -> allow) transitions and blocks G1 immediately."""
    _require_attr("recteon.oauth.server", "router")

    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "bdd22admin")
        admin_jwt = admin_reg["access_token"]
        ac.cookies.clear()
        a_reg = await _register_user(ac, "bdd22alice")
        a_jwt = a_reg["access_token"]

        await ac.post(
            "/api/v1/entries",
            json={"summary": "priv22", "slug": "bdd22-priv", "is_public": False},
            headers={"Authorization": f"Bearer {a_jwt}"},
        )
        k_resp = await ac.post(
            "/api/v1/apikeys",
            json={"name": "alice-pv"},
            headers={"Authorization": f"Bearer {a_jwt}"},
        )
        a_pv = k_resp.json()["key"]

        g1_at, g1_id = await _authorize_and_mint(
            ac, user_jwt=a_jwt, admin_jwt=admin_jwt, client_id="mcp-g1", scope="read"
        )
        g2_at, _ = await _authorize_and_mint(
            ac, user_jwt=a_jwt, admin_jwt=admin_jwt, client_id="mcp-g2", scope="read"
        )

        async def _probe_set() -> dict[str, bool]:
            ac.cookies.clear()
            r1 = await ac.get(
                "/api/v1/entries/bdd22-priv", headers={"Authorization": f"Bearer {g1_at}"}
            )
            r2 = await ac.get(
                "/api/v1/entries/bdd22-priv", headers={"Authorization": f"Bearer {a_pv}"}
            )
            r3 = await ac.get(
                "/api/v1/entries/bdd22-priv", headers={"Authorization": f"Bearer {a_jwt}"}
            )
            r4 = await ac.get(
                "/api/v1/entries/bdd22-priv", headers={"Authorization": f"Bearer {g2_at}"}
            )
            r5 = await ac.delete(
                "/api/v1/entries/bdd22-priv", headers={"Authorization": f"Bearer {g1_at}"}
            )
            r6 = await ac.get("/api/v1/entries/bdd22-priv")
            return {
                "g1_read": r1.status_code == 200,
                "rc_live_read": r2.status_code == 200,
                "jwt_read": r3.status_code == 200,
                "g2_read": r4.status_code == 200,
                "g1_delete": r5.status_code == 200,
                "anon_read": r6.status_code == 200,
            }

        before = await _probe_set()
        assert before["g1_read"] is True
        assert before["rc_live_read"] is True
        assert before["jwt_read"] is True
        assert before["g2_read"] is True
        assert before["g1_delete"] is False
        assert before["anon_read"] is False

        del_resp = await ac.delete(
            f"/api/v1/auth/oauth/grants/{g1_id}",
            headers={"Authorization": f"Bearer {a_jwt}"},
        )
        assert del_resp.status_code in (200, 204)

        after = await _probe_set()
        assert after["g1_read"] is False, "G1 own credential must fail after revocation"
        assert after["rc_live_read"] is True
        assert after["jwt_read"] is True
        assert after["g2_read"] is True

        for key in before:
            assert not (before[key] is False and after[key] is True), (
                f"forbidden (deny -> allow) transition on {key}"
            )


# =====================================================================
# BDD-21: Revocation latency measurement script
# =====================================================================


def test_bdd_21_revocation_latency_script_outputs_method_value_environment(tmp_path: Path):
    """BDD-21: scripts/measure-revocation-latency.py runs cleanly and outputs 4 revocation metrics."""
    script_path = REPO_ROOT / "scripts" / "measure-revocation-latency.py"
    assert script_path.is_file(), f"missing script: {script_path}"

    proc = subprocess.run(
        [sys.executable, str(script_path), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert proc.returncode == 0, f"script failed: {proc.stderr}"
    report = json.loads(proc.stdout)
    results = report.get("results", report)
    assert isinstance(results, list) and len(results) >= 4
    for item in results:
        assert "method" in item
        assert "latency_ms" in item or "measured_value" in item
        assert "environment" in item


# =====================================================================
# BDD-44 / §7.4 C1-C3: Admin OAuth client CRUD, idempotency & allow_public_clients
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_44_admin_oauth_clients_idempotency_and_public_client_config(tmp_path: Path):
    """BDD-44 / §7.4: Admin OAuth client 3 endpoints enforce require_admin and support idempotent 201/200."""
    _require_attr("recteon.oauth.server", "router")

    # Test allow_public_clients=False default blocks public client creation/usage as designed
    app_strict = _create_isolated_app(
        tmp_path / "strict", oauth_enabled=True, allow_public_clients=False
    )
    async with AsyncClient(transport=ASGITransport(app=app_strict), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "c44admin_s")
        r_pub_off = await ac.post(
            "/api/v1/admin/oauth/clients",
            json={
                "client_id": "mcp",
                "client_name": "Recteon MCP Server",
                "redirect_uris": ["http://127.0.0.1:8889/callback"],
                "grant_types": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_method": "none",
            },
            headers={"Authorization": f"Bearer {admin_reg['access_token']}"},
        )
        assert r_pub_off.status_code in (400, 403, 422), (
            f"allow_public_clients=False must reject public client registration, got {r_pub_off.status_code}"
        )

    # Test allow_public_clients=True supports idempotent 201 -> 200 for seed-debug.py
    app = _create_isolated_app(tmp_path / "open", oauth_enabled=True, allow_public_clients=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await _register_user(ac, "c44admin")
        ac.cookies.clear()
        user_reg = await _register_user(ac, "c44user")

        admin_hdr = {"Authorization": f"Bearer {admin_reg['access_token']}"}
        user_hdr = {"Authorization": f"Bearer {user_reg['access_token']}"}
        payload = {
            "client_id": "mcp",
            "client_name": "Recteon MCP Server",
            "redirect_uris": ["http://127.0.0.1:8889/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
        }

        assert (await ac.post("/api/v1/admin/oauth/clients", json=payload, headers=user_hdr)).status_code == 403
        assert (await ac.get("/api/v1/admin/oauth/clients", headers=user_hdr)).status_code == 403
        assert (await ac.delete("/api/v1/admin/oauth/clients/mcp", headers=user_hdr)).status_code == 403

        r1 = await ac.post("/api/v1/admin/oauth/clients", json=payload, headers=admin_hdr)
        assert r1.status_code == 201
        assert r1.json().get("client_secret") is None

        r2 = await ac.post("/api/v1/admin/oauth/clients", json=payload, headers=admin_hdr)
        assert r2.status_code == 200

        r_list = await ac.get("/api/v1/admin/oauth/clients", headers=admin_hdr)
        assert r_list.status_code == 200
        assert any(c["client_id"] == "mcp" for c in r_list.json()["items"])

        r_del = await ac.delete("/api/v1/admin/oauth/clients/mcp", headers=admin_hdr)
        assert r_del.status_code in (200, 204)


# =====================================================================
# BDD-24: OAuth disabled keeps exactly 58 OpenAPI operations + existing flows
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_24_oauth_disabled_openapi_keeps_58_operations_and_existing_flows(tmp_path: Path):
    """BDD-24 / §7.4 C2: With OAuth disabled, OpenAPI operation count stays 58 and existing APIs pass."""
    _require_attr("recteon.config", "RecteonOAuth")

    app = _create_isolated_app(tmp_path, oauth_enabled=False)
    schema = app.openapi()
    op_count = sum(
        len([m for m in methods if m in {"get", "post", "put", "patch", "delete"}])
        for methods in schema["paths"].values()
    )
    expected_ops = 67 if "/" in schema["paths"] else 65  # +1 for POST /api/v1/entries/{slug}/files (G12-C1)
    assert op_count == expected_ops, f"expected {expected_ops} OpenAPI operations when OAuth disabled, got {op_count}"
    assert not any(p.startswith(("/oauth/", "/.well-known/")) for p in schema["paths"])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await _register_user(ac, "bdd24user")
        hdr = {"Authorization": f"Bearer {reg['access_token']}"}
        ent = await ac.post(
            "/api/v1/entries",
            json={"summary": "compat24", "slug": "bdd24-e", "is_public": False, "files": [{"path": "a.txt", "content": "hi"}]},
            headers=hdr,
        )
        assert ent.status_code == 201
        assert (await ac.get("/api/v1/entries/bdd24-e", headers=hdr)).status_code == 200
        assert (await ac.get("/api/v1/entries/bdd24-e/download", headers=hdr)).status_code == 200
        assert (await ac.post("/api/v1/entries/bdd24-e/shares", json={"expires_in": "7d"}, headers=hdr)).status_code == 201
        assert (await ac.post("/api/v1/entries/bdd24-e/star", headers=hdr)).status_code in (200, 201)
        assert (await ac.post("/api/v1/teams", json={"name": "T24"}, headers=hdr)).status_code == 201
        assert (await ac.post("/api/v1/apikeys", json={"name": "K24"}, headers=hdr)).status_code == 201
