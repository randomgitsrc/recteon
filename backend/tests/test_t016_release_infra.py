"""T016 BDD tests: GHCR Docker publish workflow, Cloudflare Pages portal config, and robots.txt / security.txt."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from httpx import ASGITransport, AsyncClient

from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage
from recteon.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _run_workflow_version_resolver(
    job_name: str,
    *,
    github_ref: str,
    github_ref_name: str,
    input_tag: str,
    tmp_path: Path,
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """Execute the exact Resolve * image version shell step from docker-publish.yml."""
    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "docker-publish.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"][job_name]["steps"]
    ver_step = next(step for step in steps if step.get("id") == "ver")
    out_file = tmp_path / f"{job_name}-github-output.txt"
    out_file.write_text("", encoding="utf-8")

    env = os.environ.copy()
    env.pop("BASH_ENV", None)
    env.update(
        {
            "GITHUB_REF": github_ref,
            "GITHUB_REF_NAME": github_ref_name,
            "INPUT_TAG": input_tag,
            "GITHUB_OUTPUT": str(out_file),
        }
    )
    script = f'cd "{REPO_ROOT}"\n{ver_step["run"]}'
    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", "-euo", "pipefail", "-c", script],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    outputs: dict[str, str] = {}
    for line in out_file.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            outputs[k] = v
    return proc, outputs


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

    def test_bdd_1b_docker_workflow_dispatch_rejects_mismatched_semver_tags(self, tmp_path: Path):
        """Given workflow_dispatch tag overrides, Then mismatched semver tags fail loudly while exact semver and non-semver tags succeed safely."""
        versions = json.loads((REPO_ROOT / "VERSIONS.json").read_text(encoding="utf-8"))
        recteon_ver = versions["recteon"]
        mcp_ver = versions["mcp_server"]

        # Mismatched semver must be rejected for both jobs
        proc_r_bad, _ = _run_workflow_version_resolver(
            "publish-recteon",
            github_ref="refs/heads/main",
            github_ref_name="main",
            input_tag="9.9.9",
            tmp_path=tmp_path,
        )
        assert proc_r_bad.returncode != 0
        assert "workflow_dispatch semver tag" in proc_r_bad.stdout

        proc_m_bad, _ = _run_workflow_version_resolver(
            "publish-mcp-server",
            github_ref="refs/heads/main",
            github_ref_name="main",
            input_tag=recteon_ver,  # cross-component semver override must fail
            tmp_path=tmp_path,
        )
        assert proc_m_bad.returncode != 0
        assert "workflow_dispatch semver tag" in proc_m_bad.stdout

        # Exact semver succeeds and emits matching minor tag
        proc_r_ok, out_r_ok = _run_workflow_version_resolver(
            "publish-recteon",
            github_ref="refs/heads/main",
            github_ref_name="main",
            input_tag=recteon_ver,
            tmp_path=tmp_path,
        )
        assert proc_r_ok.returncode == 0
        assert out_r_ok["version"] == recteon_ver
        assert out_r_ok["minor"] == ("" if "-" in recteon_ver else ".".join(recteon_ver.split(".")[:2]))

        proc_m_ok, out_m_ok = _run_workflow_version_resolver(
            "publish-mcp-server",
            github_ref="refs/heads/main",
            github_ref_name="main",
            input_tag=mcp_ver,
            tmp_path=tmp_path,
        )
        assert proc_m_ok.returncode == 0
        assert out_m_ok["version"] == mcp_ver
        assert out_m_ok["minor"] == ("" if "-" in mcp_ver else ".".join(mcp_ver.split(".")[:2]))

        # Non-semver tag (e.g. edge) succeeds without emitting a minor tag
        proc_m_edge, out_m_edge = _run_workflow_version_resolver(
            "publish-mcp-server",
            github_ref="refs/heads/main",
            github_ref_name="main",
            input_tag="edge",
            tmp_path=tmp_path,
        )
        assert proc_m_edge.returncode == 0
        assert out_m_edge["version"] == "edge"
        assert out_m_edge["minor"] == ""

    def test_bdd_1c_init_cloud_env_existing_file_prints_lossless_migration_hint(self, tmp_path: Path):
        """Given an existing deploy/.env.cloud lacking MCP_IMAGE_TAG, When init-cloud-env.sh runs, Then secrets stay untouched and lossless append hint is shown."""
        fake_repo = tmp_path / "repo"
        (fake_repo / "scripts").mkdir(parents=True)
        (fake_repo / "deploy").mkdir(parents=True)
        shutil.copy2(REPO_ROOT / "scripts" / "init-cloud-env.sh", fake_repo / "scripts" / "init-cloud-env.sh")
        shutil.copy2(REPO_ROOT / "deploy" / ".env.cloud.example", fake_repo / "deploy" / ".env.cloud.example")
        shutil.copy2(REPO_ROOT / "VERSIONS.json", fake_repo / "VERSIONS.json")

        existing_env = fake_repo / "deploy" / ".env.cloud"
        original_content = "RECTEON_IMAGE_TAG=0.1.13\nRECTEON_AUTH__SECRET_KEY=keep_existing_secret\n"
        existing_env.write_text(original_content, encoding="utf-8")

        proc = subprocess.run(
            ["bash", "--noprofile", "--norc", str(fake_repo / "scripts" / "init-cloud-env.sh")],
            cwd=fake_repo,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0
        assert existing_env.read_text(encoding="utf-8") == original_content
        assert "MCP_IMAGE_TAG=" in proc.stdout
        assert "Lossless upgrade hint" in proc.stdout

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
