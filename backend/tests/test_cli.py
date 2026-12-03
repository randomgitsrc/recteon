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
