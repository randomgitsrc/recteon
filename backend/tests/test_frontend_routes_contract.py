"""Contract tests keeping backend FRONTEND_ROUTES in sync with frontend/src/router.ts.

# contract: G11-C1
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from recteon.exceptions import InvalidSlugError
from recteon.main import FRONTEND_ROUTES, _is_frontend_route, create_app

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ROUTER_TS_PATH = REPO_ROOT / "frontend" / "src" / "router.ts"


def _extract_static_frontend_routes(router_ts: str) -> frozenset[str]:
    """Parse frontend/src/router.ts and return all static route paths (leading '/' stripped)."""
    # Extract the `const routes: RouteRecordRaw[] = [ ... ]` block so redirects or guard strings
    # elsewhere in router.ts are not mistaken for route definitions.
    block_match = re.search(
        r"const\s+routes\s*:\s*RouteRecordRaw\[\]\s*=\s*\[(.*?)\n\]",
        router_ts,
        re.DOTALL,
    )
    assert block_match is not None, "Could not locate `const routes: RouteRecordRaw[] = [...]` in router.ts"
    routes_block = block_match.group(1)

    static_routes: set[str] = set()
    for match in re.finditer(r"^\s*path:\s*['\"]([^'\"]+)['\"]", routes_block, re.MULTILINE):
        raw_path = match.group(1)
        # Exclude dynamic routes (`:slug`, `:username`, `:pathMatch(.*)*`)
        if ":" in raw_path or "*" in raw_path:
            continue
        static_routes.add(raw_path.lstrip("/"))
    return frozenset(static_routes)


# contract: G11-C1
def test_frontend_routes_matches_router_ts():
    """FRONTEND_ROUTES in backend/recteon/main.py must exactly match static routes in router.ts."""
    assert ROUTER_TS_PATH.is_file(), f"Missing router file: {ROUTER_TS_PATH}"
    expected = _extract_static_frontend_routes(ROUTER_TS_PATH.read_text(encoding="utf-8"))

    assert expected == FRONTEND_ROUTES, (
        f"FRONTEND_ROUTES drifted from frontend/src/router.ts:\n"
        f"  missing in backend: {sorted(expected - FRONTEND_ROUTES)}\n"
        f"  extra in backend:   {sorted(FRONTEND_ROUTES - expected)}"
    )
    for required in ("", "explore", "publish", "settings", "settings/apikeys", "stars", "teams", "admin", "oauth/authorize"):
        assert required in FRONTEND_ROUTES
    assert "login" not in FRONTEND_ROUTES


# contract: G11-C1
@pytest.mark.parametrize(
    "reserved_slug",
    sorted(route for route in FRONTEND_ROUTES if route and "/" not in route),
)
def test_create_entry_rejects_reserved_frontend_route_slug(tmp_path: Path, reserved_slug: str):
    """Reserved single-segment slugs matching FRONTEND_ROUTES must raise InvalidSlugError."""
    app = create_app(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "recteon.db",
        rate_limit_enabled=False,
    )
    entry_service = app.state.entry_service

    with pytest.raises(InvalidSlugError, match="reserved"):
        entry_service.create_entry(
            summary="reserved slug check",
            slug=reserved_slug,
            files_data=[{"filename": "note.md", "content": "# test"}],
        )


# contract: G11-C1
@pytest.mark.parametrize("route", sorted(route for route in FRONTEND_ROUTES if route))
def test_spa_catchall_skips_db_lookup_and_og_injection_for_frontend_routes(
    tmp_path: Path, route: str
):
    """SPA catchall must treat every FRONTEND_ROUTES path as a frontend route without DB lookup."""
    assert _is_frontend_route(route), f"_is_frontend_route({route!r}) returned False"

    dist_dir = tmp_path / "frontend" / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><head><title>Recteon</title></head><body><div id='app'></div></body></html>",
        encoding="utf-8",
    )

    fake_main_file = tmp_path / "backend" / "recteon" / "main.py"
    with (
        patch("recteon.main.__file__", str(fake_main_file)),
        patch("recteon.main._get_live_entry") as mock_get_live_entry,
    ):
        app = create_app(
            data_dir=tmp_path / "data",
            db_path=tmp_path / "data" / "recteon.db",
            rate_limit_enabled=False,
        )
        route_paths = {r.path for r in app.routes if hasattr(r, "path")}
        assert "/{path:path}" in route_paths, "SPA catchall route was not registered"

        client = TestClient(app)
        resp = client.get(f"/{route}", headers={"Accept": "text/html"})

    assert resp.status_code == 200, f"GET /{route} returned {resp.status_code}"
    assert "Private Artifact on Recteon" not in resp.text
    mock_get_live_entry.assert_not_called()
