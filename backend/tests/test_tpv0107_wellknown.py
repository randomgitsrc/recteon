"""TPV0107 P3 TDD tests — .well-known Discovery & SPA Route Precedence (b8 / b10).

Covers BDD-16, BDD-17, BDD-18, BDD-19, BDD-43.
Verifies .well-known/* across both master-key configurations and 3 Accept headers,
plus route index ordering before serve_spa_catchall, and SPA HTML on /settings and
/oauth/authorize.

[PROD_NOT_TOUCHED] — isolated tmp_path create_app instances only.
"""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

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
    server_api_key: str = "",
    oauth_enabled: bool = True,
    client_registration: str = "disabled",
):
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
        recteon_oauth_cls = _require_attr("recteon.config", "RecteonOAuth")
        cfg_kwargs["oauth"] = recteon_oauth_cls(
            enabled=True,
            client_registration=client_registration,
        )
    config = RecteonConfig(**cfg_kwargs)
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


# =====================================================================
# BDD-16 & BDD-17: .well-known/* across 2 master key configs x 3 Accepts
# =====================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("master_key", ["", "master-secret-wellknown"])
@pytest.mark.parametrize("accept_header", ["*/*", "application/json", "text/html"])
async def test_bdd_16_17_wellknown_oauth_metadata_both_master_key_configs(
    tmp_path: Path, master_key: str, accept_header: str
):
    """BDD-16/17: .well-known endpoints return 200 JSON under both master key states and 3 Accepts."""
    app = _create_isolated_app(
        tmp_path, server_api_key=master_key, oauth_enabled=True, client_registration="disabled"
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_as = await ac.get(
            "/.well-known/oauth-authorization-server",
            headers={"Accept": accept_header},
        )
        assert r_as.status_code == 200, (
            f"AS metadata failed ({master_key!r}, {accept_header}): {r_as.status_code} {r_as.text}"
        )
        assert "application/json" in r_as.headers.get("content-type", "")
        as_body = r_as.json()
        for field in [
            "issuer",
            "authorization_endpoint",
            "token_endpoint",
            "response_types_supported",
            "code_challenge_methods_supported",
        ]:
            assert field in as_body, f"missing AS metadata field {field}"
        assert "registration_endpoint" not in as_body

        r_prm = await ac.get(
            "/.well-known/oauth-protected-resource",
            headers={"Accept": accept_header},
        )
        assert r_prm.status_code == 200, (
            f"PRM metadata failed ({master_key!r}, {accept_header}): {r_prm.status_code} {r_prm.text}"
        )
        assert "application/json" in r_prm.headers.get("content-type", "")
        prm_body = r_prm.json()
        assert "resource" in prm_body
        assert "authorization_servers" in prm_body


# =====================================================================
# BDD-18: Unknown .well-known path never falls into Entry slug lookup
# =====================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("master_key", ["", "master-secret-wellknown"])
async def test_bdd_18_unknown_wellknown_subpath_not_treated_as_entry_slug(
    tmp_path: Path, master_key: str
):
    """BDD-18: Unknown .well-known subpath returns consistent 404 without 'Entry not found'."""
    app = _create_isolated_app(tmp_path, server_api_key=master_key, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_json = await ac.get(
            "/.well-known/does-not-exist", headers={"Accept": "application/json"}
        )
        r_star = await ac.get("/.well-known/does-not-exist", headers={"Accept": "*/*"})
        assert r_json.status_code == 404
        assert r_star.status_code == 404
        assert "Entry not found" not in r_json.text
        assert "Entry not found" not in r_star.text


# =====================================================================
# BDD-19: .well-known route registration strictly before SPA catch-all
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_19_wellknown_routes_registered_before_spa_catchall(tmp_path: Path):
    """BDD-19: .well-known route indices are strictly less than serve_spa_catchall."""
    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    route_paths = [getattr(r, "path", None) for r in app.routes]
    route_names = [getattr(r, "name", None) for r in app.routes]

    assert "/.well-known/oauth-authorization-server" in route_paths
    assert "/.well-known/oauth-protected-resource" in route_paths
    assert "serve_spa_catchall" in route_names

    catchall_idx = route_names.index("serve_spa_catchall")
    as_idx = route_paths.index("/.well-known/oauth-authorization-server")
    prm_idx = route_paths.index("/.well-known/oauth-protected-resource")
    assert as_idx < catchall_idx
    assert prm_idx < catchall_idx


# =====================================================================
# BDD-43: /settings and /oauth/authorize return 200 text/html for both Accepts
# =====================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("accept_header", ["application/json", "*/*"])
async def test_bdd_43_spa_routes_settings_and_oauth_authorize_return_html(
    tmp_path: Path, accept_header: str
):
    """BDD-43: /settings and /oauth/authorize return 200 text/html under both Accept headers."""
    app = _create_isolated_app(tmp_path, oauth_enabled=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        for path in [
            "/settings",
            "/oauth/authorize?client_id=mcp&response_type=code",
        ]:
            resp = await ac.get(path, headers={"Accept": accept_header})
            assert resp.status_code == 200, (
                f"{path} ({accept_header}) returned {resp.status_code}: {resp.text}"
            )
            assert "text/html" in resp.headers.get("content-type", "")
            assert "Entry not found" not in resp.text
