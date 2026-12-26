"""Tests for immutable Cache-Control headers on hashed /assets/* static files."""

from pathlib import Path

from fastapi.testclient import TestClient

from recteon.main import create_app


def test_assets_return_immutable_cache_control(tmp_path):
    """Hashed Vite assets served under /assets/* must return immutable long-term caching."""
    app = create_app(data_dir=tmp_path)
    # Locate mounted /assets directory from built frontend/dist (or package static)
    dist_assets = Path(__file__).resolve().parents[2] / "frontend" / "dist" / "assets"
    pkg_assets = Path(__file__).resolve().parents[1] / "recteon" / "static" / "assets"
    assets_dir = dist_assets if dist_assets.exists() else pkg_assets
    if not assets_dir.exists():
        # Fallback: skip only if no frontend build exists in the test environment
        return

    sample_js = next(assets_dir.glob("index-*.js"), None)
    assert sample_js is not None, "Expected built index-*.js asset"

    with TestClient(app) as client:
        resp = client.get(f"/assets/{sample_js.name}")
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "public, max-age=31536000, immutable"

        # 404 under /assets/ must not be marked immutable
        missing = client.get("/assets/does-not-exist-12345.js")
        assert missing.status_code == 404
        assert "immutable" not in missing.headers.get("cache-control", "")

        # HTML SPA shell must not be marked immutable
        html = client.get("/explore")
        assert html.status_code == 200
        assert "immutable" not in html.headers.get("cache-control", "")
