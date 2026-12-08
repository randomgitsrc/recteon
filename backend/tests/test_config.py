"""Tests for configuration management."""

from pathlib import Path

import pytest

from recteon.config import RecteonConfig, RecteonLimits, RecteonServer, RecteonStorage


class TestRecteonLimits:
    """Test RecteonLimits configuration."""

    def test_default_limits(self):
        """Default limits are reasonable."""
        limits = RecteonLimits()
        assert limits.max_file_size == 20_971_520  # 20MB
        assert limits.max_content_length == 1_048_576  # 1MB
        assert limits.max_entry_files == 50
        assert limits.max_entry_size == 104_857_600  # 100MB
        assert limits.max_slug_length == 64
        assert limits.max_summary_length == 500

    def test_custom_limits(self):
        """Custom limits can be set."""
        limits = RecteonLimits(
            max_file_size=5_242_880,
            max_entry_files=100,
        )
        assert limits.max_file_size == 5_242_880
        assert limits.max_entry_files == 100

    def test_positive_validation(self):
        """Limits must be positive."""
        with pytest.raises(ValueError):
            RecteonLimits(max_file_size=0)
        with pytest.raises(ValueError):
            RecteonLimits(max_file_size=-1)

    def test_entry_files_must_be_positive(self):
        """Entry file count must be positive."""
        with pytest.raises(ValueError):
            RecteonLimits(max_entry_files=0)

    def test_default_expires_in_default(self):
        """default_expires_in defaults to '15d'."""
        limits = RecteonLimits()
        assert limits.default_expires_in == "15d"

    def test_default_expires_in_custom(self):
        """default_expires_in can be set to a custom value."""
        limits = RecteonLimits(default_expires_in="30d")
        assert limits.default_expires_in == "30d"

    def test_default_expires_in_zero_is_valid(self):
        """default_expires_in='0' is valid (means never expire by default)."""
        limits = RecteonLimits(default_expires_in="0")
        assert limits.default_expires_in == "0"

    def test_default_expires_in_invalid_falls_back(self, caplog):
        """Invalid default_expires_in triggers WARNING and falls back to '15d'."""
        import logging

        caplog.set_level(logging.WARNING, logger="recteon.config")
        limits = RecteonLimits(default_expires_in="999999d")
        assert limits.default_expires_in == "15d"
        assert "Invalid RECTEON_LIMITS__DEFAULT_EXPIRES_IN" in caplog.text
        assert "Falling back to '15d'" in caplog.text

    def test_default_expires_in_env_var(self, monkeypatch):
        """RECTEON_LIMITS__DEFAULT_EXPIRES_IN env var flows through RecteonConfig."""
        monkeypatch.setenv("RECTEON_LIMITS__DEFAULT_EXPIRES_IN", "7d")
        config = RecteonConfig()
        assert config.limits.default_expires_in == "7d"


class TestRecteonStorage:
    """Test RecteonStorage configuration."""

    def test_default_paths(self, monkeypatch):
        """Default paths use home directory."""
        monkeypatch.delenv("RECTEON_STORAGE__DATA_DIR", raising=False)
        monkeypatch.delenv("RECTEON_STORAGE__DB_PATH", raising=False)
        storage = RecteonStorage()
        assert storage.data_dir == Path.home() / ".recteon" / "data"
        assert storage.db_path == Path.home() / ".recteon" / "recteon.db"

    def test_path_expansion(self):
        """Tilde expansion works in paths."""
        storage = RecteonStorage(data_dir="~/custom/data", db_path="~/custom/recteon.db")
        assert storage.data_dir == Path.home() / "custom" / "data"
        assert storage.db_path == Path.home() / "custom" / "recteon.db"

    def test_ignored_dirs(self, monkeypatch):
        """Default ignored directories."""
        monkeypatch.delenv("RECTEON_STORAGE__DATA_DIR", raising=False)
        monkeypatch.delenv("RECTEON_STORAGE__DB_PATH", raising=False)
        storage = RecteonStorage()
        assert ".git" in storage.ignored_dirs
        assert "__pycache__" in storage.ignored_dirs
        assert "node_modules" in storage.ignored_dirs


class TestRecteonServer:
    """Test RecteonServer configuration."""

    def test_defaults(self):
        """Default server settings."""
        server = RecteonServer()
        assert server.host == "127.0.0.1"
        assert server.port == 8080
        assert server.base_url == ""
        assert server.api_key == ""

    def test_custom_port(self):
        """Custom port can be set."""
        server = RecteonServer(port=3000)
        assert server.port == 3000

    def test_port_validation(self):
        """Port must be valid."""
        with pytest.raises(ValueError):
            RecteonServer(port=0)
        with pytest.raises(ValueError):
            RecteonServer(port=70000)


class TestRecteonConfig:
    """Test main RecteonConfig."""

    def test_defaults(self):
        """Default configuration."""
        config = RecteonConfig()
        assert isinstance(config.limits, RecteonLimits)
        assert isinstance(config.storage, RecteonStorage)
        assert isinstance(config.server, RecteonServer)

    def test_data_dir_shortcut(self):
        """data_dir property works."""
        config = RecteonConfig()
        assert config.data_dir == config.storage.data_dir

    def test_db_path_shortcut(self):
        """db_path property works."""
        config = RecteonConfig()
        assert config.db_path == config.storage.db_path

    def test_build_view_url_auto(self):
        """Build view URL with auto-detected base."""
        config = RecteonConfig(server=RecteonServer(host="localhost", port=8080))
        assert config.build_view_url("test-slug") == "http://localhost:8080/test-slug"

    def test_build_view_url_custom(self):
        """Build view URL with custom base."""
        config = RecteonConfig(server=RecteonServer(base_url="https://recteon.example.com"))
        assert config.build_view_url("test-slug") == "https://recteon.example.com/test-slug"

    def test_ensure_directories(self, tmp_path):
        """Ensure directories creates paths."""
        config = RecteonConfig(storage=RecteonStorage(data_dir=tmp_path / "data"))
        config.ensure_directories()
        assert config.data_dir.exists()


class TestEnvironmentVariables:
    """Test configuration via environment variables."""

    def test_server_host_env(self, monkeypatch):
        """RECTEON_SERVER__HOST sets host."""
        monkeypatch.setenv("RECTEON_SERVER__HOST", "0.0.0.0")
        config = RecteonConfig()
        assert config.server.host == "0.0.0.0"

    def test_server_port_env(self, monkeypatch):
        """RECTEON_SERVER__PORT sets port."""
        monkeypatch.setenv("RECTEON_SERVER__PORT", "3000")
        config = RecteonConfig()
        assert config.server.port == 3000

    def test_limits_max_file_size_env(self, monkeypatch):
        """RECTEON_LIMITS__MAX_FILE_SIZE sets limit."""
        monkeypatch.setenv("RECTEON_LIMITS__MAX_FILE_SIZE", "20971520")
        config = RecteonConfig()
        assert config.limits.max_file_size == 20971520

    def test_api_key_env(self, monkeypatch):
        """RECTEON_SERVER__API_KEY sets auth key."""
        monkeypatch.setenv("RECTEON_SERVER__API_KEY", "secret123")
        config = RecteonConfig()
        assert config.server.api_key == "secret123"


class TestLocalPathAllowlist:
    """Test local_path allowlist functionality."""

    def test_no_allowlist_denies_all(self, monkeypatch):
        """Empty allowlist denies all local paths."""
        monkeypatch.delenv("RECTEON_STORAGE__DATA_DIR", raising=False)
        monkeypatch.delenv("RECTEON_STORAGE__DB_PATH", raising=False)
        config = RecteonConfig()
        assert not config.is_local_path_allowed(Path("/tmp/test.py"))

    def test_path_in_allowlist(self, tmp_path):
        """Path within allowed directory is allowed."""
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        config = RecteonConfig(storage=RecteonStorage(allowed_paths=[allowed]))
        test_file = allowed / "test.py"
        test_file.write_text("# test")
        assert config.is_local_path_allowed(test_file)

    def test_path_outside_allowlist(self, tmp_path):
        """Path outside allowed directory is denied."""
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        outside = tmp_path / "outside" / "test.py"
        outside.parent.mkdir()
        outside.write_text("# test")
        config = RecteonConfig(storage=RecteonStorage(allowed_paths=[allowed]))
        assert not config.is_local_path_allowed(outside)

    def test_nested_path_in_allowlist(self, tmp_path):
        """Nested path within allowed directory is allowed."""
        allowed = tmp_path / "allowed"
        nested = allowed / "subdir" / "test.py"
        nested.parent.mkdir(parents=True)
        nested.write_text("# test")
        config = RecteonConfig(storage=RecteonStorage(allowed_paths=[allowed]))
        assert config.is_local_path_allowed(nested)

    def test_symlink_resolved_path(self, tmp_path):
        """Symlink is resolved before checking."""
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        actual = allowed / "actual.py"
        actual.write_text("# actual")
        link = tmp_path / "link.py"
        link.symlink_to(actual)
        config = RecteonConfig(storage=RecteonStorage(allowed_paths=[allowed]))
        # Note: is_local_path_allowed resolves the path
        # so symlinks pointing to allowed paths are allowed
        assert config.is_local_path_allowed(link)


class TestConfigLimitsEndpoint:
    """Test GET /api/v1/config/limits endpoint."""

    async def test_config_limits_returns_200(self, client):
        """GET /api/v1/config/limits returns 200 with expected fields."""
        resp = await client.get("/api/v1/config/limits")
        assert resp.status_code == 200
        data = resp.json()
        assert "default_expires_in" in data
        assert data["default_expires_in"] == "15d"
        assert "max_file_size" in data
        assert "max_entry_files" in data
        assert "max_entry_size" in data
        assert "max_slug_length" in data
        assert "max_summary_length" in data

    async def test_config_limits_no_auth_required(self, client):
        """GET /api/v1/config/limits does not require authentication."""
        resp = await client.get("/api/v1/config/limits")
        assert resp.status_code == 200

    async def test_config_limits_respects_env_var(self, monkeypatch, temp_data_dir, temp_db_path):
        """GET /api/v1/config/limits reflects RECTEON_LIMITS__DEFAULT_EXPIRES_IN."""
        from recteon.main import create_app

        monkeypatch.setenv("RECTEON_LIMITS__DEFAULT_EXPIRES_IN", "7d")

        # Use create_app with special env that doesn't read config file
        app = create_app(data_dir=temp_data_dir, db_path=temp_db_path)

        from httpx import ASGITransport, AsyncClient

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/v1/config/limits")
            assert resp.status_code == 200
            data = resp.json()
            assert data["default_expires_in"] == "7d"


class TestRecteonModeConfig:
    """BDD/TDD for T002: RECTEON_MODE (self-hosted/cloud) and cloud write guard."""

    def test_mode_defaults_to_self_hosted(self, monkeypatch):
        """Given RECTEON_MODE is unset, When RecteonConfig loads, Then mode is 'self-hosted'."""
        monkeypatch.delenv("RECTEON_MODE", raising=False)
        from recteon.config import RecteonConfig

        cfg = RecteonConfig()
        assert cfg.mode == "self-hosted"
        assert cfg.auth.allow_anonymous_create is True

    def test_mode_cloud_disables_anonymous_create(self, monkeypatch):
        """Given RECTEON_MODE=cloud, When RecteonConfig loads, Then mode='cloud' and allow_anonymous_create=False."""
        monkeypatch.setenv("RECTEON_MODE", "CLOUD")
        from recteon.config import RecteonConfig

        cfg = RecteonConfig()
        assert cfg.mode == "cloud"
        assert cfg.auth.allow_anonymous_create is False

    def test_mode_invalid_raises_error(self, monkeypatch):
        """Given invalid RECTEON_MODE, When RecteonConfig loads, Then ValidationError is raised."""
        from pydantic import ValidationError as PydanticValidationError

        from recteon.config import RecteonConfig

        monkeypatch.setenv("RECTEON_MODE", "enterprise")
        with pytest.raises(PydanticValidationError):
            RecteonConfig()

    async def test_cloud_mode_rejects_anonymous_entry_create_and_exposes_mode(
        self, monkeypatch, temp_data_dir, temp_db_path
    ):
        """Given RECTEON_MODE=cloud, When unauthenticated POST /api/v1/entries, Then 401; GET /api/v1/config/mode returns cloud."""
        from httpx import ASGITransport, AsyncClient

        from recteon.main import create_app

        monkeypatch.setenv("RECTEON_MODE", "cloud")
        app = create_app(data_dir=temp_data_dir, db_path=temp_db_path)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            mode_resp = await ac.get("/api/v1/config/mode")
            assert mode_resp.status_code == 200
            assert mode_resp.json() == {
                "mode": "cloud",
                "allow_anonymous_create": False,
            }

            create_resp = await ac.post(
                "/api/v1/entries",
                json={"summary": "anon cloud test", "files": [{"filename": "a.md", "content": "hi"}]},
            )
            assert create_resp.status_code == 401
