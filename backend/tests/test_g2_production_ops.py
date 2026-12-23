"""G2-C1, G2-C1.1, G2-C2 & G3-C5 contract tests: Production Operational Reliability, Cloud Stack Integration & OAuth/MCP Alignment."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import namedtuple
from pathlib import Path
from unittest.mock import MagicMock

import yaml
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from recteon.database import init_db
from recteon.main import create_app
from recteon.models import ApiKey, Entry, TeamMember, User
from recteon.security.credential import (
    HOST_COOKIE_PREFIX,
    SESSION_COOKIE_BASE_NAME,
    SESSION_COOKIE_NAME,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DOCKERFILE = REPO_ROOT / "Dockerfile"
MCP_DOCKERFILE = REPO_ROOT / "packages" / "mcp-server" / "Dockerfile"
ROOT_COMPOSE = REPO_ROOT / "docker-compose.yml"
CLOUD_COMPOSE = REPO_ROOT / "deploy" / "docker-compose.cloud.yml"
CADDYFILE = REPO_ROOT / "deploy" / "Caddyfile"
ENV_CLOUD_EXAMPLE = REPO_ROOT / "deploy" / ".env.cloud.example"
SMOKE_SCRIPT = REPO_ROOT / "scripts" / "smoke-cloud.sh"
VERIFY_CLOUD_STACK_SCRIPT = REPO_ROOT / "scripts" / "verify-cloud-stack.sh"
BOOTSTRAP_MCP_SCRIPT = REPO_ROOT / "scripts" / "bootstrap-mcp-service.py"
DEPLOYMENT_DOC = REPO_ROOT / "docs" / "guides" / "DEPLOYMENT.md"
OAUTH_DEPLOYMENT_DOC = REPO_ROOT / "docs" / "guides" / "oauth-deployment.md"
MAIN_PY = REPO_ROOT / "backend" / "recteon" / "main.py"


# contract: G2-C1
# contract: G2-C1.1
class TestG2C1ProductionOpsHealthAndCompose:
    """Verify healthcheck path/status semantics, Cloud Compose/Caddy/OAuth-MCP wiring, and ops hardening."""

    def test_backend_exposes_health_route_and_rejects_api_v1_health(self, tmp_path: Path) -> None:
        src = MAIN_PY.read_text(encoding="utf-8")
        assert '@app.get("/health")' in src

        app = create_app(data_dir=tmp_path / "data", db_path=tmp_path / "test.db")
        with TestClient(app) as client:
            ok_resp = client.get("/health")
            assert ok_resp.status_code == 200
            assert ok_resp.json()["status"] in {"ok", "degraded"}
            missing_resp = client.get("/api/v1/health")
            assert missing_resp.status_code == 404

    def test_g2_c1_1_health_returns_503_on_database_or_storage_failure_and_200_on_low_disk_only(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        app = create_app(data_dir=tmp_path / "data", db_path=tmp_path / "test.db")
        with TestClient(app) as client:
            # 1. Database failure -> HTTP 503 unhealthy
            orig_engine = app.state.engine
            broken_engine = MagicMock()
            broken_engine.connect.side_effect = RuntimeError("db unavailable")
            app.state.engine = broken_engine
            try:
                resp = client.get("/health")
                assert resp.status_code == 503, resp.text
                body = resp.json()
                assert body["status"] == "unhealthy"
                assert "database_error" in body.get("warnings", [])
            finally:
                app.state.engine = orig_engine

            # 2. Storage failure -> HTTP 503 unhealthy
            orig_data_dir = app.state.config.storage.data_dir
            app.state.config.storage.data_dir = tmp_path / "nonexistent-storage-dir"
            try:
                resp = client.get("/health")
                assert resp.status_code == 503, resp.text
                body = resp.json()
                assert body["status"] == "unhealthy"
                assert "storage_error" in body.get("warnings", [])
            finally:
                app.state.config.storage.data_dir = orig_data_dir

            # 3. Low disk warning only -> HTTP 200 degraded (non-fatal)
            disk_usage_tuple = namedtuple("usage", ["total", "used", "free"])
            monkeypatch.setattr(
                "recteon.main.shutil.disk_usage",
                lambda _path: disk_usage_tuple(1000, 999, 1024),
            )
            resp = client.get("/health")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["status"] == "degraded"
            assert body.get("warnings") == ["disk_space_low"]

    def test_dockerfile_probes_health_not_nonexistent_api_v1_health(self) -> None:
        text = DOCKERFILE.read_text(encoding="utf-8")
        assert "/api/v1/health" not in text
        assert "http://127.0.0.1:8080/health" in text

    def test_g2_c1_1_mcp_dockerfile_uses_serve_subcommand(self) -> None:
        text = MCP_DOCKERFILE.read_text(encoding="utf-8")
        assert 'CMD ["node", "dist/index.js", "serve"]' in text

    def test_g2_c1_1_caddyfile_routes_protected_resource_metadata_root_and_subpaths_to_mcp(
        self,
    ) -> None:
        text = CADDYFILE.read_text(encoding="utf-8")
        assert "/.well-known/oauth-protected-resource" in text
        assert "/.well-known/oauth-protected-resource/*" in text
        assert "reverse_proxy mcp-server:33333" in text
        assert "respond 403" in text

    def test_smoke_and_verify_cloud_scripts_pass_bash_syntax_check(self) -> None:
        smoke_text = SMOKE_SCRIPT.read_text(encoding="utf-8")
        assert "/api/v1/health" not in smoke_text
        assert "$HUB_URL/health" in smoke_text
        assert "/.well-known/oauth-protected-resource" in smoke_text

        verify_text = VERIFY_CLOUD_STACK_SCRIPT.read_text(encoding="utf-8")
        assert "docker-compose.cloud.yml" in verify_text
        assert "503" in verify_text

        for script in (SMOKE_SCRIPT, VERIFY_CLOUD_STACK_SCRIPT):
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            assert res.returncode == 0, f"{script.name}: {res.stderr}"

    def test_root_compose_aligns_with_root_dockerfile_and_healthcheck(self) -> None:
        cfg = yaml.safe_load(ROOT_COMPOSE.read_text(encoding="utf-8"))
        recteon = cfg["services"]["recteon"]
        mcp = cfg["services"]["mcp-server"]

        assert recteon["build"]["context"] == "."
        assert recteon["build"]["dockerfile"] == "Dockerfile"
        assert ":latest" not in str(recteon.get("image", ""))
        assert ":latest" not in str(mcp.get("image", ""))

        hc_cmd = " ".join(recteon["healthcheck"]["test"])
        assert "/api/v1/health" not in hc_cmd
        assert "http://127.0.0.1:8080/health" in hc_cmd

        mcp_hc = " ".join(mcp["healthcheck"]["test"])
        assert "http://127.0.0.1:33333/health" in mcp_hc
        assert mcp["depends_on"]["recteon"]["condition"] == "service_healthy"

    def test_cloud_compose_healthchecks_oauth_mcp_wiring_and_log_rotation(self) -> None:
        cfg = yaml.safe_load(CLOUD_COMPOSE.read_text(encoding="utf-8"))
        services = cfg["services"]

        recteon_hc = " ".join(services["recteon"]["healthcheck"]["test"])
        assert "/api/v1/health" not in recteon_hc
        assert "http://127.0.0.1:8080/health" in recteon_hc

        mcp_hc = " ".join(services["mcp-server"]["healthcheck"]["test"])
        assert "http://127.0.0.1:33333/health" in mcp_hc

        mcp_env_list = services["mcp-server"].get("environment", [])
        mcp_env = {
            item.split("=", 1)[0]: item.split("=", 1)[1]
            for item in mcp_env_list
            if isinstance(item, str) and "=" in item
        }
        assert "MCP_OAUTH_ENABLED" in mcp_env
        assert "MCP_OAUTH_ISSUER_URL" in mcp_env
        assert "MCP_PUBLIC_URL" in mcp_env
        assert "RECTEON_API_KEY" in mcp_env
        assert "MCP_LOG_LEVEL" in mcp_env

        env_template = ENV_CLOUD_EXAMPLE.read_text(encoding="utf-8")
        assert "MCP_OAUTH_ENABLED=true" in env_template
        assert "MCP_INTROSPECTION_API_KEY=" in env_template

        for svc_name in ("recteon", "mcp-server", "caddy", "litestream"):
            logging_cfg = services[svc_name].get("logging", {})
            assert logging_cfg.get("driver") == "json-file", f"{svc_name} missing json-file logging"
            opts = logging_cfg.get("options", {})
            assert "max-size" in opts and "max-file" in opts, f"{svc_name} missing log rotation options"


# contract: G2-C2
class TestG2C2DeploymentPlanAndExternalResourceBoundary:
    """Verify executable Cloud deployment plan, external resource checklist, and R&D vs go-live boundary."""

    def test_deployment_doc_has_cloud_plan_and_external_resource_checklist(self) -> None:
        text = DEPLOYMENT_DOC.read_text(encoding="utf-8")
        assert "Cloud 生产就绪部署方案与外部资源治理" in text
        assert "外部资源需求清单" in text
        assert "研发验收" in text and "正式公网上线" in text
        for resource_keyword in ("DNS", "TLS", "OAuth", "Cloudflare R2", "GHCR"):
            assert resource_keyword in text, f"Missing external resource item: {resource_keyword}"
        assert "scripts/init-cloud-env.sh" in text
        assert "deploy/docker-compose.cloud.yml" in text
        assert "scripts/smoke-cloud.sh" in text
        assert "scripts/verify-cloud-stack.sh" in text
        assert "docker-compose.yml` 中的 `build.context` 指向 `./backend`" not in text


# contract: G3-C5
class TestG3C5CloudOAuthMcpAlignmentAndBootstrap:
    """Verify Cloud OAuth/MCP defaults, idempotent mcp-service bootstrap, and full OAuth 2.1 + MCP verification loop."""

    def test_g3_c5_cloud_compose_and_env_example_align_oauth_mcp_defaults(self) -> None:
        cfg = yaml.safe_load(CLOUD_COMPOSE.read_text(encoding="utf-8"))
        services = cfg["services"]

        recteon_env = {
            item.split("=", 1)[0]: item.split("=", 1)[1]
            for item in services["recteon"].get("environment", [])
            if isinstance(item, str) and "=" in item
        }
        assert "RECTEON_OAUTH__REFRESH_TOKEN_ROTATION" in recteon_env
        assert "persistent" in recteon_env["RECTEON_OAUTH__REFRESH_TOKEN_ROTATION"]
        assert "RECTEON_OAUTH__ALLOWED_SCOPES" in recteon_env
        for scope in ("read", "write", "delete"):
            assert scope in recteon_env["RECTEON_OAUTH__ALLOWED_SCOPES"]

        mcp_env = {
            item.split("=", 1)[0]: item.split("=", 1)[1]
            for item in services["mcp-server"].get("environment", [])
            if isinstance(item, str) and "=" in item
        }
        assert "MCP_OAUTH_SCOPES" in mcp_env
        assert "read,write,delete" in mcp_env["MCP_OAUTH_SCOPES"]

        cors_origins = mcp_env.get("MCP_CORS_ORIGINS", "")
        for origin in (
            "https://claude.ai",
            "https://cursor.sh",
            "https://chatgpt.com",
            "https://gemini.google.com",
        ):
            assert origin in cors_origins, f"Missing {origin} in Cloud Compose MCP_CORS_ORIGINS: {cors_origins}"

        env_template = ENV_CLOUD_EXAMPLE.read_text(encoding="utf-8")
        assert "RECTEON_OAUTH__REFRESH_TOKEN_ROTATION=persistent" in env_template
        assert 'RECTEON_OAUTH__ALLOWED_SCOPES=["read","write","delete"]' in env_template
        assert "MCP_OAUTH_SCOPES=read,write,delete" in env_template
        assert "https://gemini.google.com" in env_template
        assert "scripts/bootstrap-mcp-service.py" in env_template

        oauth_doc = OAUTH_DEPLOYMENT_DOC.read_text(encoding="utf-8")
        assert "scripts/bootstrap-mcp-service.py" in oauth_doc
        assert "RECTEON_OAUTH__REFRESH_TOKEN_ROTATION=persistent" in oauth_doc
        assert "MCP_OAUTH_SCOPES=read,write,delete" in oauth_doc
        assert "https://gemini.google.com" in oauth_doc
        assert "scripts/verify-cloud-stack.sh" in oauth_doc

    def test_g3_c5_bootstrap_mcp_service_is_idempotent_and_non_admin(self, tmp_path: Path) -> None:
        db_path = tmp_path / "recteon.db"
        assert BOOTSTRAP_MCP_SCRIPT.is_file()

        first = subprocess.run(
            [sys.executable, str(BOOTSTRAP_MCP_SCRIPT), "--db-path", str(db_path), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert first.returncode == 0, f"First run failed: {first.stderr}"
        first_data = json.loads(first.stdout)
        assert first_data["username"] == "mcp-service"
        assert first_data["is_admin"] is False
        assert first_data["entries_count"] == 0
        assert first_data["teams_count"] == 0
        assert first_data["created_user"] is True
        assert first_data["created_key"] is True
        assert str(first_data["api_key"]).startswith("rc_live_")

        second = subprocess.run(
            [sys.executable, str(BOOTSTRAP_MCP_SCRIPT), "--db-path", str(db_path), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert second.returncode == 0, f"Second run failed: {second.stderr}"
        second_data = json.loads(second.stdout)
        assert second_data["username"] == "mcp-service"
        assert second_data["is_admin"] is False
        assert second_data["entries_count"] == 0
        assert second_data["teams_count"] == 0
        assert second_data["created_user"] is False
        assert second_data["created_key"] is False
        assert second_data["api_key"] is None
        assert second_data["key_prefix"] == first_data["key_prefix"]

        # Verify DB state directly: single non-admin user, single key, 0 entries, 0 teams
        engine = init_db(db_path, run_migrations=False)
        with Session(engine) as session:
            users = session.exec(select(User).where(User.username == "mcp-service")).all()
            assert len(users) == 1
            svc_user = users[0]
            assert svc_user.is_admin is False
            assert svc_user.is_active is True

            keys = session.exec(select(ApiKey).where(ApiKey.user_id == svc_user.id)).all()
            assert len(keys) == 1
            assert keys[0].scopes is None

            entries = session.exec(select(Entry).where(Entry.owner_id == svc_user.id)).all()
            teams = session.exec(select(TeamMember).where(TeamMember.user_id == svc_user.id)).all()
            assert len(entries) == 0
            assert len(teams) == 0

    def test_g3_c5_verify_cloud_stack_contains_full_oauth_mcp_loop_and_valid_syntax(self) -> None:
        res = subprocess.run(
            ["bash", "-n", str(VERIFY_CLOUD_STACK_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"bash -n failed: {res.stderr}"

        text = VERIFY_CLOUD_STACK_SCRIPT.read_text(encoding="utf-8")
        for required_snippet in (
            "scripts/bootstrap-mcp-service.py",
            "/oauth/register",
            "code_challenge_method",
            "S256",
            "resource",
            "/api/v1/oauth/consent-context",
            "/api/v1/oauth/authorize/consent",
            "X-CSRF-Token",
            '"iss"',
            "/oauth/token",
            "code_verifier",
            "create_entry",
            "get_entry",
            "delete_entry",
            "isError",
            "/api/v1/auth/oauth/grants",
            "assert st == 401",
        ):
            assert required_snippet in text, f"Missing {required_snippet!r} in verify-cloud-stack.sh"

    def test_g3_c5_verify_cloud_stack_uses_canonical_session_cookie_name(self) -> None:
        text = VERIFY_CLOUD_STACK_SCRIPT.read_text(encoding="utf-8")
        expected_cookie = f"{HOST_COOKIE_PREFIX}{SESSION_COOKIE_BASE_NAME}"
        assert expected_cookie == SESSION_COOKIE_NAME == "__Host-recteon_token"
        assert f"{expected_cookie}=" in text
        assert "__Host-recteon_session" not in text

    def test_g3_c5_verify_cloud_stack_never_pipes_into_python_heredoc_stdin(self) -> None:
        text = VERIFY_CLOUD_STACK_SCRIPT.read_text(encoding="utf-8")
        assert not re.search(r"\|\s*python3\s+-\s+<<", text), (
            "verify-cloud-stack.sh must not pipe into `python3 - <<` (heredoc overrides stdin)"
        )
        assert "json.load(sys.stdin)" not in text, (
            "verify-cloud-stack.sh must pass captured JSON via argv and parse with json.loads(sys.argv[1])"
        )
