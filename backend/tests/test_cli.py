"""CLI tests for Recteon.

Tests for the recteon CLI commands including:
- serve (mocked)
- create
- get
- list
- delete
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from recteon.cli import cli


@pytest.fixture
def runner():
    """CLI test runner."""
    return CliRunner()


@pytest.fixture
def isolated_fs(runner, monkeypatch, tmp_path):
    """Run in isolated filesystem with temporary database."""
    # Set temporary database path for CLI tests
    monkeypatch.setenv("RECTEON_STORAGE__DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("RECTEON_STORAGE__DB_PATH", str(tmp_path / "recteon.db"))
    # Force local mode (empty string = no remote URL)
    monkeypatch.setenv("RECTEON_REMOTE__URL", "")
    monkeypatch.setenv("RECTEON_REMOTE__API_KEY", "")
    # Set temporary config directory
    config_dir = tmp_path / ".recteon"
    config_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("recteon.config.CONFIG_FILE", config_dir / "config.yaml")
    with runner.isolated_filesystem() as fs:
        yield fs


class TestCliBasics:
    """Basic CLI functionality tests."""

    def test_cli_version(self, runner):
        """CLI should report version."""
        from recteon import __version__

        result = runner.invoke(cli, ["--version"])
        assert result.exit_code == 0
        assert "recteon" in result.output.lower()
        assert __version__ in result.output

    def test_cli_help(self, runner):
        """CLI help should list all commands."""
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "create" in result.output
        assert "get" in result.output
        assert "list" in result.output
        assert "delete" in result.output
        assert "serve" in result.output


class TestServeCommand:
    """Tests for `recteon serve` command."""

    @patch("uvicorn.run")
    def test_serve_basic(self, mock_uvicorn, runner):
        """Basic serve command should start uvicorn."""
        runner.invoke(cli, ["serve"])
        # Should call uvicorn.run
        assert mock_uvicorn.called

    @patch("uvicorn.run")
    def test_serve_with_host_port(self, mock_uvicorn, runner):
        """Serve with custom host and port."""
        runner.invoke(cli, ["serve", "-h", "0.0.0.0", "-p", "3000"])
        assert mock_uvicorn.called
        call_kwargs = mock_uvicorn.call_args[1]
        assert call_kwargs["host"] == "0.0.0.0"
        assert call_kwargs["port"] == 3000

    @patch("uvicorn.run")
    def test_serve_reload_mode(self, mock_uvicorn, runner):
        """Serve with reload flag."""
        runner.invoke(cli, ["serve", "--reload"])
        assert mock_uvicorn.called
        assert mock_uvicorn.call_args[1]["reload"] is True


class TestCreateCommand:
    """Tests for `recteon create` command."""

    def test_create_requires_summary(self, runner):
        """Create without summary should fail."""
        result = runner.invoke(cli, ["create"])
        assert result.exit_code != 0
        assert "Missing option" in result.output or "required" in result.output.lower()

    def test_create_basic(self, runner, isolated_fs):
        """Create with summary should work."""
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Test entry",
            ],
        )
        assert result.exit_code == 0
        assert "Created" in result.output
        assert "entry:" in result.output.lower()

    def test_create_with_slug(self, runner, isolated_fs):
        """Create with custom slug."""
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Test entry",
                "--slug",
                "my-custom-slug",
            ],
        )
        assert result.exit_code == 0
        assert "my-custom-slug" in result.output

    def test_create_with_tags(self, runner, isolated_fs):
        """Create with multiple tags."""
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Test entry",
                "-t",
                "python",
                "-t",
                "cli",
                "-t",
                "test",
            ],
        )
        assert result.exit_code == 0
        assert "Created" in result.output

    def test_create_with_expires_in(self, runner, isolated_fs):
        """Create with expiration."""
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Test entry",
                "--expires-in",
                "1h",
            ],
        )
        assert result.exit_code == 0

    def test_create_json_output(self, runner, isolated_fs):
        """Create with JSON output."""
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Test entry",
                "--slug",
                "json-test-cli",
                "-j",
            ],
        )
        assert result.exit_code == 0
        # Parse JSON output
        data = json.loads(result.output)
        assert "slug" in data
        assert "url" in data
        # Slug may have suffix if conflict, but should start with our slug
        assert data["slug"].startswith("json-test-cli")

    def test_create_from_file(self, runner, isolated_fs):
        """Create from file."""
        # Create a test file
        test_file = Path("test.py")
        test_file.write_text("print('hello')")

        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Test from file",
                str(test_file),
            ],
        )
        assert result.exit_code == 0
        assert "Created" in result.output

    def test_create_from_multiple_files(self, runner, isolated_fs):
        """Create from multiple files."""
        # Create test files
        Path("file1.py").write_text("x = 1")
        Path("file2.py").write_text("y = 2")

        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Multiple files",
                "file1.py",
                "file2.py",
            ],
        )
        assert result.exit_code == 0
        assert "Files: 2" in result.output

    def test_create_from_directory(self, runner, isolated_fs):
        """Create from directory."""
        # Create test directory with files
        test_dir = Path("test_dir")
        test_dir.mkdir()
        (test_dir / "main.py").write_text("print('hello')")
        (test_dir / "utils.py").write_text("def util(): pass")

        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "From directory",
                str(test_dir),
            ],
        )
        assert result.exit_code == 0
        assert "Created" in result.output

    def test_create_nonexistent_file(self, runner, isolated_fs):
        """Create from non-existent file should fail."""
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Test",
                "nonexistent.py",
            ],
        )
        assert result.exit_code != 0
        assert "not found" in result.output.lower() or "Path not found" in result.output

    def test_create_from_stdin(self, runner, isolated_fs):
        """Create from stdin."""
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "From stdin",
                "--from-stdin",
            ],
            input="print('from stdin')",
        )

        assert result.exit_code == 0
        assert "Created" in result.output


class TestGetCommand:
    """Tests for `recteon get` command."""

    def test_get_nonexistent_entry(self, runner, isolated_fs):
        """Get non-existent entry should fail."""
        result = runner.invoke(cli, ["get", "nonexistent123"])
        assert result.exit_code != 0
        assert "not found" in result.output.lower() or "Error" in result.output

    def test_get_existing_entry(self, runner, isolated_fs):
        """Get existing entry should succeed."""
        # First create an entry
        runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Test entry",
                "--slug",
                "get-test-entry",
            ],
        )

        # Now get it
        result = runner.invoke(cli, ["get", "get-test-entry"])
        assert result.exit_code == 0
        assert "Test entry" in result.output
        assert "get-test-entry" in result.output

    def test_get_json_output(self, runner, isolated_fs):
        """Get with JSON output."""
        # Create entry
        runner.invoke(
            cli,
            [
                "create",
                "-s",
                "JSON test",
                "--slug",
                "json-get-test",
            ],
        )

        result = runner.invoke(cli, ["get", "json-get-test", "-j"])
        assert result.exit_code == 0

        data = json.loads(result.output)
        assert data["slug"] == "json-get-test"
        assert data["summary"] == "JSON test"
        assert "files" in data


class TestListCommand:
    """Tests for `recteon list` command."""

    def test_list_empty(self, runner, isolated_fs):
        """List with no entries."""
        result = runner.invoke(cli, ["list"])
        assert result.exit_code == 0
        # Should show 0 total
        assert "0 total" in result.output or "total" in result.output.lower()

    def test_list_with_entries(self, runner, isolated_fs):
        """List with entries."""
        # Create a few entries
        runner.invoke(cli, ["create", "-s", "Entry 1", "--slug", "list-1"])
        runner.invoke(cli, ["create", "-s", "Entry 2", "--slug", "list-2"])

        result = runner.invoke(cli, ["list"])
        assert result.exit_code == 0
        assert "list-1" in result.output or "list-2" in result.output

    def test_list_with_query(self, runner, isolated_fs):
        """List with search query."""
        # Create entries
        runner.invoke(cli, ["create", "-s", "Python code", "--slug", "py-search"])
        runner.invoke(cli, ["create", "-s", "JavaScript code", "--slug", "js-search"])

        result = runner.invoke(cli, ["list", "-q", "Python"])
        assert result.exit_code == 0

    def test_list_with_tag_filter(self, runner, isolated_fs):
        """List with tag filter."""
        # Create entry with tags
        runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Tagged entry",
                "--slug",
                "tagged",
                "-t",
                "important",
            ],
        )

        result = runner.invoke(cli, ["list", "-t", "important"])
        assert result.exit_code == 0

    def test_list_json_output(self, runner, isolated_fs):
        """List with JSON output."""
        runner.invoke(cli, ["create", "-s", "JSON list test", "--slug", "json-list"])

        result = runner.invoke(cli, ["list", "-j"])
        assert result.exit_code == 0

        data = json.loads(result.output)
        assert "items" in data
        assert "total" in data
        assert isinstance(data["items"], list)

    def test_list_pagination(self, runner, isolated_fs):
        """List with pagination."""
        result = runner.invoke(cli, ["list", "--page", "1", "--per-page", "10"])
        assert result.exit_code == 0


class TestDeleteCommand:
    """Tests for `recteon delete` command."""

    def test_delete_nonexistent_entry(self, runner, isolated_fs):
        """Delete non-existent entry should fail."""
        result = runner.invoke(cli, ["delete", "--yes", "nonexistent123"])
        assert result.exit_code != 0
        assert "not found" in result.output.lower() or "Error" in result.output

    def test_delete_with_confirmation(self, runner, isolated_fs):
        """Delete should prompt for confirmation."""
        # Create entry
        runner.invoke(
            cli,
            [
                "create",
                "-s",
                "To delete",
                "--slug",
                "delete-test",
            ],
        )

        # Delete with confirmation (input 'y')
        result = runner.invoke(cli, ["delete", "delete-test"], input="y\n")
        assert result.exit_code == 0
        assert "Deleted" in result.output or "delete" in result.output.lower()

    def test_delete_requires_confirmation(self, runner, isolated_fs):
        """Delete without confirmation should prompt."""
        # Create entry
        runner.invoke(
            cli,
            [
                "create",
                "-s",
                "To delete",
                "--slug",
                "delete-confirm-test",
            ],
        )

        # Try to delete without confirmation
        result = runner.invoke(cli, ["delete", "delete-confirm-test"], input="n\n")
        # Should abort or require confirmation
        assert result.exit_code != 0 or "Aborted" in result.output or "Error" in result.output

    def test_delete_after_deletion_not_found(self, runner, isolated_fs):
        """After delete, entry should not be found."""
        # Create entry
        runner.invoke(
            cli,
            [
                "create",
                "-s",
                "To delete",
                "--slug",
                "delete-verify",
            ],
        )

        # Delete it
        runner.invoke(cli, ["delete", "delete-verify", "--yes"])

        # Try to get it - should fail
        result = runner.invoke(cli, ["get", "delete-verify"])
        assert result.exit_code != 0 or "not found" in result.output.lower()


class TestIntegrationWorkflow:
    """Integration tests - full CLI workflows."""

    def test_full_workflow(self, runner, isolated_fs):
        """Full workflow: create, list, get, delete."""
        # 1. Create
        create_result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Integration test entry",
                "--slug",
                "workflow-test",
            ],
        )
        assert create_result.exit_code == 0
        assert "workflow-test" in create_result.output

        # 2. List
        list_result = runner.invoke(cli, ["list"])
        assert list_result.exit_code == 0
        assert "workflow-test" in list_result.output

        # 3. Get
        get_result = runner.invoke(cli, ["get", "workflow-test"])
        assert get_result.exit_code == 0
        assert "Integration test entry" in get_result.output

        # 4. Delete
        delete_result = runner.invoke(cli, ["delete", "workflow-test", "--yes"])
        assert delete_result.exit_code == 0

        # 5. Verify deleted
        get_after = runner.invoke(cli, ["get", "workflow-test"])
        assert get_after.exit_code != 0 or "not found" in get_after.output.lower()

    def test_create_with_files_workflow(self, runner, isolated_fs):
        """Workflow with file creation."""
        # Create files
        Path("main.py").write_text("print('Hello, Peek!')")
        Path("README.md").write_text("# My Project")

        # Create entry with files
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Project with files",
                "--slug",
                "files-workflow",
                "-t",
                "python",
                "main.py",
                "README.md",
            ],
        )
        assert result.exit_code == 0
        assert "Files: 2" in result.output

        # Get and verify files
        get_result = runner.invoke(cli, ["get", "files-workflow"])
        assert get_result.exit_code == 0
        assert "main.py" in get_result.output
        assert "README.md" in get_result.output

    def test_create_from_stdin_workflow(self, runner, isolated_fs):
        """Workflow with stdin input."""
        result = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "Code from stdin",
                "--slug",
                "stdin-workflow",
                "--from-stdin",
            ],
            input="def hello():\n    print('world')",
        )

        assert result.exit_code == 0

        # Verify entry was created
        get_result = runner.invoke(cli, ["get", "stdin-workflow", "-j"])
        assert get_result.exit_code == 0
        data = json.loads(get_result.output)
        assert data["slug"] == "stdin-workflow"


class TestConfigCommand:
    """Tests for `recteon config` command."""

    def test_config_set_server_port(self, runner, isolated_fs):
        """config set server.port should work."""
        result = runner.invoke(cli, ["config", "set", "server.port", "3000"])
        assert result.exit_code == 0
        assert "Set server.port = 3000" in result.output

    def test_config_get_server_port(self, runner, isolated_fs):
        """config get server.port should return value."""
        # First set the value
        runner.invoke(cli, ["config", "set", "server.port", "3000"])
        # Then get it
        result = runner.invoke(cli, ["config", "get", "server.port"])
        assert result.exit_code == 0
        assert "3000" in result.output

    def test_config_set_server_host(self, runner, isolated_fs):
        """config set server.host should work."""
        result = runner.invoke(cli, ["config", "set", "server.host", "0.0.0.0"])
        assert result.exit_code == 0
        assert "Set server.host = 0.0.0.0" in result.output

    def test_config_set_storage_data_dir(self, runner, isolated_fs):
        """config set storage.data_dir should work."""
        result = runner.invoke(cli, ["config", "set", "storage.data_dir", "/tmp/recteon"])
        assert result.exit_code == 0
        assert "Set storage.data_dir = /tmp/recteon" in result.output

    def test_config_set_auth_allow_registration(self, runner, isolated_fs):
        """config set auth.allow_registration should work with bool conversion."""
        result = runner.invoke(cli, ["config", "set", "auth.allow_registration", "false"])
        assert result.exit_code == 0
        assert "Set auth.allow_registration = False" in result.output

    def test_config_set_limits_max_file_size(self, runner, isolated_fs):
        """config set limits.max_file_size should work."""
        result = runner.invoke(cli, ["config", "set", "limits.max_file_size", "20971520"])
        assert result.exit_code == 0
        assert "Set limits.max_file_size = 20971520" in result.output

    def test_config_get_shows_default(self, runner, isolated_fs):
        """config get should show default value when not set."""
        result = runner.invoke(cli, ["config", "get", "server.port"])
        assert result.exit_code == 0
        assert "8080" in result.output  # default value

    def test_config_get_shows_set_value(self, runner, isolated_fs):
        """config get should show set value."""
        runner.invoke(cli, ["config", "set", "server.port", "3000"])
        result = runner.invoke(cli, ["config", "get", "server.port"])
        assert result.exit_code == 0
        assert "3000" in result.output
        assert "(not set" not in result.output

    def test_config_list_shows_all(self, runner, isolated_fs):
        """config list should show all configured values."""
        runner.invoke(cli, ["config", "set", "server.port", "3000"])
        runner.invoke(cli, ["config", "set", "auth.allow_registration", "false"])
        result = runner.invoke(cli, ["config", "list"])
        assert result.exit_code == 0
        assert "3000" in result.output
        assert "False" in result.output


class TestCliShortOptions:
    """Tests for -h and -v short options."""

    def test_cli_version_short(self, runner):
        """CLI should report version with -v."""
        from recteon import __version__

        result = runner.invoke(cli, ["-v"])
        assert result.exit_code == 0
        assert "recteon" in result.output.lower()
        assert __version__ in result.output

    def test_cli_help_short(self, runner):
        """CLI should show help with -h."""
        result = runner.invoke(cli, ["-h"])
        assert result.exit_code == 0
        assert "create" in result.output
        assert "get" in result.output

    def test_config_help_short(self, runner):
        """config subcommand should show help with -h."""
        result = runner.invoke(cli, ["config", "-h"])
        assert result.exit_code == 0
        assert "set" in result.output
        assert "get" in result.output


class TestServiceInstallNoEnvVars:
    """Tests for service install NOT writing env vars to service file."""

    @patch("recteon.cli._install_systemd_service")
    def test_service_install_no_host_port_in_env(self, mock_install, runner, isolated_fs):
        """service install should not pass host/port/data_dir to service file."""
        with patch("platform.system", return_value="Linux"):
            runner.invoke(cli, ["service", "install", "--user"])
            assert mock_install.called
            call_args = mock_install.call_args
            # Should only pass user_mode and force
            assert call_args[0][0] is True  # user_mode
            assert call_args[0][1] is False  # force


class TestServiceInstallWithConfig:
    """[DEPRECATED] Tests for service install reading from config file."""

    @patch("recteon.cli._install_systemd_service")
    def test_service_install_reads_config_port(self, mock_install, runner, isolated_fs):
        """service install should not read port from config for env vars."""
        # Set config port
        runner.invoke(cli, ["config", "set", "server.port", "3000"])
        # Install service
        with patch("platform.system", return_value="Linux"):
            runner.invoke(cli, ["service", "install", "--user"])
            # Should call _install_systemd_service with just user_mode and force
            assert mock_install.called
            call_args = mock_install.call_args
            assert call_args[0][0] is True  # user_mode
            assert call_args[0][1] is False  # force


class TestT014CliOAuthLoginAndPublicUploadGuard:
    """T014 BDD tests: browser OAuth CLI login callback + 0600 credentials + unauthenticated public upload guard."""

    def test_bdd_1_browser_oauth_login_writes_0600_credentials(self, runner, isolated_fs, monkeypatch, tmp_path):
        """Given recteon login --provider github --no-browser, When browser hits local callback with valid state & token, Then config.yaml saves token with 0600 permissions."""
        import stat
        import threading
        import urllib.request
        from urllib.parse import parse_qs, urlencode, urlparse

        import yaml

        from recteon import config as cfg_mod

        config_path = cfg_mod.CONFIG_FILE
        callback_result = {}
        threads = []

        def fake_on_auth_url(auth_url: str) -> None:
            parsed = urlparse(auth_url)
            qs = parse_qs(parsed.query)
            cb_url = qs["cli_callback"][0]
            cli_state = qs["cli_state"][0]
            callback_result["auth_url"] = auth_url

            def _hit_callback():
                target = f"{cb_url}?{urlencode({'token': 'jwt_cli_oauth_token', 'state': cli_state, 'username': 'alice_oauth'})}"
                with urllib.request.urlopen(target, timeout=5) as resp:
                    callback_result["status"] = resp.status
                    callback_result["body"] = resp.read().decode("utf-8")

            t = threading.Thread(target=_hit_callback, daemon=True)
            threads.append(t)
            t.start()

        monkeypatch.setattr("recteon.cli._on_oauth_browser_url", fake_on_auth_url)

        result = runner.invoke(
            cli,
            [
                "login",
                "--remote-url",
                "https://hub.recteon.com",
                "--provider",
                "github",
                "--no-browser",
                "--timeout",
                "10",
            ],
        )
        for t in threads:
            t.join(timeout=5)
        assert result.exit_code == 0, f"CLI login failed: {result.output}"
        assert callback_result.get("status") == 200
        assert "alice_oauth" in result.output

        saved = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert saved["remote"]["url"] == "https://hub.recteon.com"
        assert saved["remote"]["token"] == "jwt_cli_oauth_token"
        assert stat.S_IMODE(config_path.stat().st_mode) == 0o600

    def test_bdd_2_browser_oauth_callback_rejects_mismatched_state(self, runner, isolated_fs, monkeypatch):
        """Given mismatched state in local callback, Then callback returns 400 and CLI does not save credentials."""
        import threading
        import urllib.error
        import urllib.request
        from urllib.parse import parse_qs, urlencode, urlparse

        from recteon import config as cfg_mod

        callback_status = {}
        threads = []

        def fake_on_auth_url(auth_url: str) -> None:
            parsed = urlparse(auth_url)
            qs = parse_qs(parsed.query)
            cb_url = qs["cli_callback"][0]

            def _hit_bad_callback():
                target = f"{cb_url}?{urlencode({'token': 'stolen_token', 'state': 'wrong-state'})}"
                try:
                    urllib.request.urlopen(target, timeout=5)
                except urllib.error.HTTPError as e:
                    callback_status["status"] = e.code

            t = threading.Thread(target=_hit_bad_callback, daemon=True)
            threads.append(t)
            t.start()

        monkeypatch.setattr("recteon.cli._on_oauth_browser_url", fake_on_auth_url)

        result = runner.invoke(
            cli,
            [
                "login",
                "--remote-url",
                "https://hub.recteon.com",
                "--provider",
                "google",
                "--no-browser",
                "--timeout",
                "2",
            ],
        )
        for t in threads:
            t.join(timeout=5)
        assert result.exit_code != 0
        assert callback_status.get("status") == 400
        if cfg_mod.CONFIG_FILE.exists():
            assert "stolen_token" not in cfg_mod.CONFIG_FILE.read_text(encoding="utf-8")

    def test_bdd_3_unauthenticated_public_remote_create_is_blocked_unless_authenticated_or_explicit(
        self, runner, isolated_fs, monkeypatch
    ):
        """Given no token/api_key and public remote URL, When recteon create runs, Then blocked before upload; allowed with token or --allow-anonymous or localhost."""
        from datetime import datetime, timezone

        from recteon.client import RecteonClient, RemoteEntry

        called = []

        class StubClient(RecteonClient):
            def create_entry(self, *args, **kwargs):
                called.append(self.base_url)
                now = datetime.now(timezone.utc)
                return RemoteEntry(
                    id=1,
                    slug="demo-slug",
                    url=f"{self.base_url}/demo-slug",
                    summary="ok",
                    status="active",
                    tags=[],
                    files=[],
                    expires_at=None,
                    created_at=now,
                    updated_at=now,
                )

        monkeypatch.setattr("recteon.cli.RecteonClient", StubClient)
        monkeypatch.delenv("RECTEON_REMOTE__TOKEN", raising=False)
        monkeypatch.setenv("RECTEON_REMOTE__API_KEY", "")

        # 1. Public remote URL without credentials -> blocked before network call
        res_blocked = runner.invoke(
            cli,
            ["create", "-s", "secret doc", "--remote-url", "https://hub.recteon.com"],
        )
        assert res_blocked.exit_code != 0
        assert "recteon login" in res_blocked.output
        assert len(called) == 0

        # 2. Explicit --allow-anonymous -> allowed
        res_anon = runner.invoke(
            cli,
            [
                "create",
                "-s",
                "public doc",
                "--remote-url",
                "https://hub.recteon.com",
                "--allow-anonymous",
            ],
        )
        assert res_anon.exit_code == 0, res_anon.output
        assert len(called) == 1

        # 3. Localhost/loopback remote URL without credentials -> allowed
        res_local_http = runner.invoke(
            cli,
            ["create", "-s", "local dev", "--remote-url", "http://127.0.0.1:8080"],
        )
        assert res_local_http.exit_code == 0, res_local_http.output
        assert len(called) == 2

        # 4. Authenticated with API key -> allowed on public URL
        monkeypatch.setenv("RECTEON_REMOTE__API_KEY", "rc_live_test_key")
        res_auth = runner.invoke(
            cli,
            ["create", "-s", "authed doc", "--remote-url", "https://hub.recteon.com"],
        )
        assert res_auth.exit_code == 0, res_auth.output
        assert len(called) == 3

    def test_bdd_4_is_public_remote_url_helper_classifies_hosts_safely(self):
        """Given various URLs, _is_public_remote_url distinguishes public hosts from loopback/private hosts."""
        from recteon.cli import _is_public_remote_url

        assert _is_public_remote_url("https://hub.recteon.com") is True
        assert _is_public_remote_url("https://example.org/recteon") is True
        assert _is_public_remote_url("http://127.0.0.1:8080") is False
        assert _is_public_remote_url("http://localhost:8080") is False
        assert _is_public_remote_url("http://[::1]:8080") is False
        assert _is_public_remote_url("http://192.168.1.10:8080") is False
        assert _is_public_remote_url("http://10.0.0.5:8080") is False

    def test_bdd_5_backend_cli_callback_rejects_non_loopback_open_redirect(self):
        """Given a non-loopback cli_callback URL, _validate_cli_callback_url raises ValidationError to prevent open redirect."""
        from recteon.api.auth import _validate_cli_callback_url
        from recteon.exceptions import ValidationError

        assert _validate_cli_callback_url("http://127.0.0.1:45678/callback") == "http://127.0.0.1:45678/callback"
        assert _validate_cli_callback_url("http://localhost:45678/callback") == "http://localhost:45678/callback"
        with pytest.raises(ValidationError):
            _validate_cli_callback_url("https://evil.example/callback")
        with pytest.raises(ValidationError):
            _validate_cli_callback_url("http://127.0.0.1:45678/other")

    @pytest.mark.asyncio
    async def test_bdd_6_backend_oauth_callback_redirects_to_cli_loopback_with_token(self, tmp_path, monkeypatch):
        """Given a login started with cli_callback/cli_state, When the provider callback completes, Then the server 302-redirects to the loopback callback carrying token+state instead of returning JSON.

        Also covers the register path, which must use the same CLI handoff.
        """
        from urllib.parse import parse_qs, urlparse

        from httpx import ASGITransport, AsyncClient

        import recteon.api.auth as auth_api
        from recteon.config import RecteonAuth, RecteonConfig, RecteonStorage
        from recteon.main import create_app

        async def fake_exchange(provider: str, code: str, redirect_uri: str, auth_cfg):
            return {
                "provider": provider,
                "provider_user_id": "98765",
                "username": "octocat",
                "display_name": "Mona Octocat",
            }

        monkeypatch.setattr(auth_api, "_exchange_social_oauth_code", fake_exchange)

        config = RecteonConfig(
            mode="cloud",
            storage=RecteonStorage(data_dir=tmp_path / "data", db_path=tmp_path / "test.db"),
            auth=RecteonAuth(
                secret_key="test-cloud-oauth-secret",
                github_client_id="gh-client-123",
                github_client_secret="gh-secret-456",
            ),
        )
        app = create_app(data_dir=config.data_dir, db_path=config.db_path, config=config)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as ac:
            start = await ac.get(
                "/api/v1/auth/oauth/github/login",
                params={"cli_callback": "http://127.0.0.1:45678/callback", "cli_state": "CLISTATE123"},
                follow_redirects=False,
            )
            assert start.status_code == 302
            assert "__Host-recteon_oauth_cli" in start.headers.get("set-cookie", "")
            state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]

            cb = await ac.get(
                f"/api/v1/auth/oauth/github/callback?code=gh_code&state={state}",
                follow_redirects=False,
            )
            assert cb.status_code == 302, f"expected CLI loopback redirect, got {cb.status_code} {cb.text[:200]}"
            location = cb.headers["location"]
            parsed = urlparse(location)
            assert f"{parsed.scheme}://{parsed.hostname}:{parsed.port}{parsed.path}" == "http://127.0.0.1:45678/callback"
            forwarded = parse_qs(parsed.query)
            assert forwarded["state"][0] == "CLISTATE123"
            assert forwarded["token"][0]
            assert forwarded["username"][0] == "octocat"

    @pytest.mark.asyncio
    async def test_bdd_7_backend_oauth_callback_without_cli_cookie_stays_json(self, tmp_path, monkeypatch):
        """Given a normal browser login without cli_callback, When the provider callback completes, Then it still returns the JSON AuthResponse (no regression)."""
        from urllib.parse import parse_qs, urlparse

        from httpx import ASGITransport, AsyncClient

        import recteon.api.auth as auth_api
        from recteon.config import RecteonAuth, RecteonConfig, RecteonStorage
        from recteon.main import create_app

        async def fake_exchange(provider: str, code: str, redirect_uri: str, auth_cfg):
            return {
                "provider": provider,
                "provider_user_id": "98765",
                "username": "octocat",
                "display_name": "Mona Octocat",
            }

        monkeypatch.setattr(auth_api, "_exchange_social_oauth_code", fake_exchange)

        config = RecteonConfig(
            mode="cloud",
            storage=RecteonStorage(data_dir=tmp_path / "data", db_path=tmp_path / "test.db"),
            auth=RecteonAuth(
                secret_key="test-cloud-oauth-secret",
                github_client_id="gh-client-123",
                github_client_secret="gh-secret-456",
            ),
        )
        app = create_app(data_dir=config.data_dir, db_path=config.db_path, config=config)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as ac:
            start = await ac.get("/api/v1/auth/oauth/github/login", follow_redirects=False)
            state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
            cb = await ac.get(
                f"/api/v1/auth/oauth/github/callback?code=gh_code&state={state}",
                follow_redirects=False,
            )
            assert cb.status_code == 200
            assert cb.json()["access_token"]


class TestG3C2ServePropagationAndDeployConfig:
    """# contract: G3-C2 — serve CLI flag propagation, Docker build fallback/CORS, Node engines."""

    def test_serve_propagates_host_port_base_url_to_get_app(
        self, runner, isolated_fs, monkeypatch
    ):
        """# contract: G3-C2"""
        import os

        from recteon.main import get_app

        monkeypatch.delenv("RECTEON_SERVER__HOST", raising=False)
        monkeypatch.delenv("RECTEON_SERVER__PORT", raising=False)
        monkeypatch.delenv("RECTEON_SERVER__BASE_URL", raising=False)

        captured: dict[str, object] = {}

        def fake_uvicorn_run(app_target, **kwargs):
            assert app_target == "recteon.main:get_app"
            assert kwargs.get("factory") is True
            app = get_app()
            captured["host"] = app.state.config.server.host
            captured["port"] = app.state.config.server.port
            captured["base_url"] = app.state.config.server.base_url
            captured["share_url"] = app.state.share_service._build_share_url(
                "demo-slug", "tok123"
            )
            captured["view_url"] = app.state.config.build_view_url("demo-slug")

        with patch("uvicorn.run", side_effect=fake_uvicorn_run) as mock_uvicorn:
            result = runner.invoke(
                cli,
                [
                    "serve",
                    "--host",
                    "0.0.0.0",
                    "--port",
                    "9090",
                    "--base-url",
                    "http://192.168.1.10:9090",
                ],
            )

        assert result.exit_code == 0, result.output
        assert mock_uvicorn.called
        assert captured["host"] == "0.0.0.0"
        assert captured["port"] == 9090
        assert captured["base_url"] == "http://192.168.1.10:9090"
        assert captured["share_url"] == "http://192.168.1.10:9090/demo-slug?share=tok123"
        assert captured["view_url"] == "http://192.168.1.10:9090/demo-slug"
        # Env vars should be restored cleanly after uvicorn.run returns
        assert "RECTEON_SERVER__HOST" not in os.environ
        assert "RECTEON_SERVER__PORT" not in os.environ
        assert "RECTEON_SERVER__BASE_URL" not in os.environ

    def test_root_docker_compose_has_build_fallback_and_mcp_cors_origins(self):
        """# contract: G3-C2"""
        import yaml

        repo_root = Path(__file__).resolve().parents[2]
        compose_data = yaml.safe_load(
            (repo_root / "docker-compose.yml").read_text(encoding="utf-8")
        )
        services = compose_data["services"]

        recteon_svc = services["recteon"]
        assert "image" in recteon_svc
        assert "build" in recteon_svc
        if isinstance(recteon_svc["build"], dict):
            assert recteon_svc["build"].get("context") == "."
            assert recteon_svc["build"].get("dockerfile") == "Dockerfile"
        else:
            assert recteon_svc["build"] == "."

        mcp_env = services["mcp-server"]["environment"]
        cors_entries = [
            item.split("=", 1)[1]
            for item in mcp_env
            if isinstance(item, str) and item.startswith("MCP_CORS_ORIGINS=")
        ]
        assert cors_entries, "MCP_CORS_ORIGINS not found in mcp-server environment"
        origins = {origin.strip() for origin in cors_entries[0].split(",")}
        for expected in (
            "https://claude.ai",
            "https://cursor.sh",
            "https://chatgpt.com",
            "https://gemini.google.com",
        ):
            assert expected in origins

    def test_frontend_package_json_declares_node_engine(self):
        """# contract: G3-C2"""
        repo_root = Path(__file__).resolve().parents[2]
        pkg = json.loads(
            (repo_root / "frontend" / "package.json").read_text(encoding="utf-8")
        )
        assert pkg.get("engines", {}).get("node") == ">=20.19.0"
