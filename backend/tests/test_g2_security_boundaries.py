"""G2-C3 contract tests: Security & Access Boundaries (/metrics isolation + api_key_auth hardening)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from recteon.config import RecteonConfig
from recteon.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CADDYFILE = REPO_ROOT / "deploy" / "Caddyfile"
CLOUD_ENV_EXAMPLE = REPO_ROOT / "deploy" / ".env.cloud.example"
MAIN_PY = REPO_ROOT / "backend" / "recteon" / "main.py"
CONFIG_PY = REPO_ROOT / "backend" / "recteon" / "config.py"


def _make_protected_app(tmp_path: Path, master_key: str = "master-secret-g2-key"):
    cfg = RecteonConfig()
    cfg.storage.data_dir = tmp_path / "data"
    cfg.storage.db_path = tmp_path / "test.db"
    cfg.server.api_key = master_key
    cfg.auth.secret_key = "test-jwt-secret-key-for-g2-c3"
    cfg.auth.captcha_enabled = False
    return create_app(config=cfg)


# contract: G2-C3
class TestG2C3SecurityBoundaries:
    """Verify Cloud /metrics public denial and global api_key_auth hardening."""

    def test_cloud_caddyfile_blocks_public_metrics(self) -> None:
        text = CADDYFILE.read_text(encoding="utf-8")
        assert "/metrics" in text
        assert ("respond 403" in text) or ("respond 404" in text)

    def test_cloud_env_example_disables_metrics_by_default(self) -> None:
        text = CLOUD_ENV_EXAMPLE.read_text(encoding="utf-8")
        assert "RECTEON_METRICS__ENABLED=false" in text

    def test_main_uses_constant_time_compare_digest_for_master_api_key(self) -> None:
        src = MAIN_PY.read_text(encoding="utf-8")
        assert "hmac.compare_digest" in src
        assert "if x_api_key == api_key:" not in src
        assert "token == api_key" not in src

    def test_config_py_has_no_duplicate_dead_return(self) -> None:
        src = CONFIG_PY.read_text(encoding="utf-8")
        assert "\n    return {}\n    return {}\n" not in src

    def test_arbitrary_three_segment_bearer_cannot_bypass_master_api_key(self, tmp_path: Path) -> None:
        app = _make_protected_app(tmp_path)
        with TestClient(app) as client:
            assert client.get("/api/v1/entries").status_code == 401

            # Forged 3-segment Bearer tokens must NOT bypass master api_key_auth
            for fake in ("a.b.c", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.invalid_sig"):
                resp = client.get(
                    "/api/v1/entries",
                    headers={"Authorization": f"Bearer {fake}"},
                )
                assert resp.status_code == 401, f"Fake Bearer {fake!r} bypassed api_key_auth"

            # Valid master key via X-API-Key or Bearer succeeds
            assert (
                client.get("/api/v1/entries", headers={"X-API-Key": "master-secret-g2-key"}).status_code
                == 200
            )
            assert (
                client.get(
                    "/api/v1/entries",
                    headers={"Authorization": "Bearer master-secret-g2-key"},
                ).status_code
                == 200
            )

    def test_valid_jwt_and_user_api_key_still_work_with_master_key_enabled(self, tmp_path: Path) -> None:
        app = _make_protected_app(tmp_path)
        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/auth/register",
                json={"username": "alice_g2", "password": "Password123!"},
            )
            assert reg.status_code == 201
            jwt_token = reg.json()["access_token"]

            assert (
                client.get(
                    "/api/v1/entries",
                    headers={"Authorization": f"Bearer {jwt_token}"},
                ).status_code
                == 200
            )

            key_resp = client.post(
                "/api/v1/apikeys",
                json={"name": "g2-key"},
                headers={"Authorization": f"Bearer {jwt_token}"},
            )
            assert key_resp.status_code == 201
            user_key = key_resp.json()["key"]
            assert user_key.startswith("rc_live_")

            assert (
                client.get("/api/v1/entries", headers={"X-API-Key": user_key}).status_code == 200
            )
            assert (
                client.get(
                    "/api/v1/entries",
                    headers={"Authorization": f"Bearer {user_key}"},
                ).status_code
                == 200
            )
