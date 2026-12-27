"""T016 BDD tests: GHCR Docker publish workflow, Cloudflare Pages portal config, and robots.txt / security.txt."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from httpx import ASGITransport, AsyncClient

from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage
from recteon.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class TestT016ReleaseInfraAndSecurityTxt:
    """BDD verification for T016 (GHCR Docker workflow, Cloudflare Pages, robots.txt, security.txt)."""

    def test_bdd_1_ghcr_docker_workflow_and_dockerfile(self):
        """Given root Dockerfile and .github/workflows/docker-publish.yml, Then both exist and configure multi-arch GHCR builds."""
        dockerfile = REPO_ROOT / "Dockerfile"
        assert dockerfile.exists(), "Root Dockerfile must exist for GHCR recteon image"
        df_text = dockerfile.read_text(encoding="utf-8")
        assert ("FROM node:" in df_text) or ("FROM --platform=$BUILDPLATFORM node:" in df_text)
        assert "FROM python:3.12" in df_text
        assert "recteon" in df_text
        assert "HEALTHCHECK" in df_text

        wf_path = REPO_ROOT / ".github" / "workflows" / "docker-publish.yml"
        assert wf_path.exists(), ".github/workflows/docker-publish.yml must exist"
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        assert isinstance(wf, dict)
        # PyYAML parses bare `on:` as boolean True
        triggers = wf.get("on") or wf.get(True)
        assert triggers is not None
        assert "push" in triggers or "release" in triggers
        assert "workflow_dispatch" in triggers

        wf_raw = wf_path.read_text(encoding="utf-8")
        assert "ghcr.io" in wf_raw
        assert "linux/amd64,linux/arm64" in wf_raw
        assert "packages: write" in wf_raw
        assert "packages/mcp-server/Dockerfile" in wf_raw
        push_tags = triggers["push"]["tags"]
        assert any(tag.startswith("v[") for tag in push_tags), "docker-publish.yml must trigger on v* tags"
        assert any(tag.startswith("mcp-v[") for tag in push_tags), "docker-publish.yml must trigger on mcp-v* tags"
        jobs = wf["jobs"]
        assert "refs/tags/v" in jobs["publish-recteon"]["if"]
        assert "refs/tags/mcp-v" in jobs["publish-mcp-server"]["if"]

    def test_bdd_2_cloudflare_pages_portal_config(self):
        """Given Cloudflare Pages static portal config, Then wrangler.toml, independent portal, _headers, robots.txt, and security.txt exist."""
        wrangler = REPO_ROOT / "deploy" / "cloudflare-pages" / "wrangler.toml"
        assert wrangler.exists(), "deploy/cloudflare-pages/wrangler.toml must exist"
        wrangler_text = wrangler.read_text(encoding="utf-8")
        assert "pages_build_output_dir" in wrangler_text
        assert 'pages_build_output_dir = "./dist"' in wrangler_text
        assert "cp -R portal/." in wrangler_text
        assert "frontend/dist" not in wrangler_text
        assert (REPO_ROOT / "portal" / "index.html").exists()

        headers_file = REPO_ROOT / "portal" / "_headers"
        assert headers_file.exists(), "portal/_headers must exist"
        headers_text = headers_file.read_text(encoding="utf-8")
        assert "Referrer-Policy: no-referrer" in headers_text
        assert "X-Content-Type-Options: nosniff" in headers_text
        assert "X-Frame-Options: DENY" in headers_text

        # A static portal has no SPA fallback; unknown paths should not become the app.
        assert not (REPO_ROOT / "portal" / "_redirects").exists()

        static_robots = REPO_ROOT / "portal" / "robots.txt"
        assert static_robots.exists(), "portal/robots.txt must exist"
        assert "User-agent: *" in static_robots.read_text(encoding="utf-8")

        static_sec = REPO_ROOT / "portal" / ".well-known" / "security.txt"
        assert static_sec.exists(), "portal/.well-known/security.txt must exist"
        sec_text = static_sec.read_text(encoding="utf-8")
        assert "Contact:" in sec_text
        assert "Expires:" in sec_text
        assert "Preferred-Languages:" in sec_text

    @pytest.mark.asyncio
    async def test_bdd_3_backend_serves_robots_txt_and_security_txt_without_polluting_openapi(self, tmp_path: Path):
        """Given a running Recteon ASGI app, When GET /robots.txt and GET /.well-known/security.txt are called, Then 200 text/plain is returned and OpenAPI schema stays clean."""
        config = RecteonConfig(
            storage=RecteonStorage(data_dir=tmp_path / "data", db_path=tmp_path / "test.db"),
            server=RecteonServer(rate_limit_enabled=False, base_url="https://hub.recteon.com"),
            auth=RecteonAuth(captcha_enabled=False),
        )
        app = create_app(data_dir=config.data_dir, db_path=config.db_path, config=config)

        # OpenAPI schema must NOT include /robots.txt or /.well-known/security.txt
        schema_paths = app.openapi()["paths"]
        assert "/robots.txt" not in schema_paths
        assert "/.well-known/security.txt" not in schema_paths

        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://hub.recteon.com") as ac:
            robots = await ac.get("/robots.txt")
            assert robots.status_code == 200
            assert robots.headers["content-type"].startswith("text/plain")
            assert "User-agent: *" in robots.text
            assert "Disallow: /" in robots.text

            sec = await ac.get("/.well-known/security.txt")
            assert sec.status_code == 200
            assert sec.headers["content-type"].startswith("text/plain")
            assert "Contact:" in sec.text
            assert "Expires:" in sec.text
            assert "Preferred-Languages:" in sec.text
            assert "Canonical:" in sec.text
