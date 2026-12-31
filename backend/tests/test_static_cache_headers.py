"""Tests for Cache-Control headers on /assets/* and public static files."""

from pathlib import Path

from fastapi.testclient import TestClient

from recteon.main import create_app


def _find_static_root() -> Path | None:
    dist_root = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    pkg_root = Path(__file__).resolve().parents[1] / "recteon" / "static"
    if (dist_root / "index.html").exists():
        return dist_root
    if (pkg_root / "index.html").exists():
        return pkg_root
    return None


def test_assets_return_immutable_cache_control(tmp_path):
    """Hashed Vite assets served under /assets/* must return immutable long-term caching."""
    dist_assets = Path(__file__).resolve().parents[2] / "frontend" / "dist" / "assets"
    pkg_assets = Path(__file__).resolve().parents[1] / "recteon" / "static" / "assets"
    assets_dir = dist_assets if dist_assets.exists() else pkg_assets
    if not assets_dir.exists():
        # Fallback: skip only if no full Vite build exists in the test environment
        return

    sample_js = next(assets_dir.glob("index-*.js"), None)
    if sample_js is None:
        return

    app = create_app(data_dir=tmp_path)
    with TestClient(app) as client:
        resp = client.get(f"/assets/{sample_js.name}")
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "public, max-age=31536000, immutable"

        # 404 under /assets/ must not be marked immutable
        missing = client.get("/assets/does-not-exist-12345.js")
        assert missing.status_code == 404
        assert "immutable" not in missing.headers.get("cache-control", "")

        # HTML SPA shell must not be marked immutable or long-term cached
        for html_path in ("/", "/explore"):
            html = client.get(html_path)
            assert html.status_code == 200
            cc = html.headers.get("cache-control", "")
            assert "immutable" not in cc
            assert "max-age=86400" not in cc


def test_public_static_assets_return_swr_cache_control(tmp_path):
    """Non-hashed public static files (/js, /css, /fonts, /logo.svg) return 24h SWR caching."""
    static_root = _find_static_root()
    if static_root is None:
        return

    expected_cc = "public, max-age=86400, stale-while-revalidate=604800"
    app = create_app(data_dir=tmp_path)
    with TestClient(app) as client:
        for asset_path in (
            "/js/theme-init.js",
            "/css/github-markdown.css",
            "/fonts/inter.css",
            "/logo.svg",
        ):
            if (static_root / asset_path.lstrip("/")).exists():
                resp = client.get(asset_path)
                assert resp.status_code == 200, asset_path
                assert resp.headers.get("cache-control") == expected_cc, asset_path

        # Missing path under /js/ falls back to SPA HTML and must not be cached as a static file
        missing_js = client.get("/js/does-not-exist-12345.js")
        assert missing_js.headers.get("content-type", "").startswith("text/html")
        assert "max-age=86400" not in missing_js.headers.get("cache-control", "")

        # API and health endpoints must retain no-store
        health = client.get("/health")
        assert health.status_code == 200
        assert health.headers.get("cache-control") == "no-store"
