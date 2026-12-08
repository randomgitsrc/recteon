"""G2-C1 & G2-C2 contract tests: Production Operational Reliability & Deployment Boundary."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from recteon.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DOCKERFILE = REPO_ROOT / "Dockerfile"
ROOT_COMPOSE = REPO_ROOT / "docker-compose.yml"
CLOUD_COMPOSE = REPO_ROOT / "deploy" / "docker-compose.cloud.yml"
SMOKE_SCRIPT = REPO_ROOT / "scripts" / "smoke-cloud.sh"
DEPLOYMENT_DOC = REPO_ROOT / "docs" / "guides" / "DEPLOYMENT.md"
MAIN_PY = REPO_ROOT / "backend" / "recteon" / "main.py"


# contract: G2-C1
class TestG2C1ProductionOpsHealthAndCompose:
    """Verify healthcheck path consistency, compose alignment, and ops hardening."""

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

    def test_dockerfile_probes_health_not_nonexistent_api_v1_health(self) -> None:
        text = DOCKERFILE.read_text(encoding="utf-8")
        assert "/api/v1/health" not in text
        assert "http://127.0.0.1:8080/health" in text

    def test_smoke_script_probes_health_and_passes_bash_syntax_check(self) -> None:
        text = SMOKE_SCRIPT.read_text(encoding="utf-8")
        assert "/api/v1/health" not in text
        assert "$HUB_URL/health" in text
        res = subprocess.run(["bash", "-n", str(SMOKE_SCRIPT)], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr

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

    def test_cloud_compose_healthchecks_and_log_rotation(self) -> None:
        cfg = yaml.safe_load(CLOUD_COMPOSE.read_text(encoding="utf-8"))
        services = cfg["services"]

        recteon_hc = " ".join(services["recteon"]["healthcheck"]["test"])
        assert "/api/v1/health" not in recteon_hc
        assert "http://127.0.0.1:8080/health" in recteon_hc

        mcp_hc = " ".join(services["mcp-server"]["healthcheck"]["test"])
        assert "http://127.0.0.1:33333/health" in mcp_hc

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
        assert "docker-compose.yml` 中的 `build.context` 指向 `./backend`" not in text
