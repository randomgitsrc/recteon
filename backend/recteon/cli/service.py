"""CLI commands for serving Recteon, managing OS services, and uninstalling."""

# contract: G11-C5

import os
import platform
import subprocess
import sys
from pathlib import Path

import click

from recteon.config import RecteonConfig
from recteon.database import init_db

from .common import _cli_attr


def register_service_commands(cli: click.Group) -> None:
    """Register serve, service, and uninstall commands on the root CLI group."""
    cli.add_command(serve)
    cli.add_command(service_cmd)
    cli.add_command(uninstall_cmd)


SERVE_EXAMPLES = """
\b
Examples:

    recteon serve                              # Start with default config

    recteon serve -p 3000                      # Start on port 3000

    recteon serve --reload                     # Development mode

    recteon serve --base-url https://example.com
"""


@click.command(epilog=SERVE_EXAMPLES)
@click.option(
    "--host",
    "-h",
    default=None,
    help="Server bind address (default: 127.0.0.1, use 0.0.0.0 for all interfaces)",
)
@click.option("--port", "-p", default=None, type=int, help="Server port (default: 8080)")
@click.option(
    "--base-url", "-b", default=None, help="External base URL (e.g., https://example.com)"
)
@click.option("--reload", is_flag=True, help="Enable auto-reload (development)")
@click.option("--workers", "-w", default=1, type=int, help="Number of worker processes")
@click.pass_context
def serve(
    ctx: click.Context,
    host: str | None,
    port: int | None,
    base_url: str | None,
    reload: bool,
    workers: int,
) -> None:
    """Start the Recteon server."""
    import uvicorn

    config = RecteonConfig()

    # Override with CLI args
    bind_host = host or config.server.host
    bind_port = port or config.server.port

    # Set base_url from CLI if provided (takes precedence over env var)
    if base_url:
        config.server.base_url = base_url

    # Ensure data directory exists
    config.ensure_directories()

    # Initialize database
    init_db(config.db_path, run_migrations=True)

    click.echo(f"Starting Recteon server on http://{bind_host}:{bind_port}")
    click.echo(f"Data directory: {config.data_dir}")
    click.echo(f"Database: {config.db_path}")
    if config.server.base_url:
        click.echo(f"Base URL: {config.server.base_url}")

    # Propagate CLI server overrides into env vars so get_app() picks them up
    # in single-process, reload, and multi-worker modes.
    env_overrides: dict[str, str] = {}
    if host is not None:
        env_overrides["RECTEON_SERVER__HOST"] = bind_host
    if port is not None:
        env_overrides["RECTEON_SERVER__PORT"] = str(bind_port)
    if base_url is not None:
        env_overrides["RECTEON_SERVER__BASE_URL"] = base_url

    previous_env: dict[str, str | None] = {
        key: os.environ.get(key) for key in env_overrides
    }
    os.environ.update(env_overrides)
    try:
        uvicorn.run(
            "recteon.main:get_app",
            host=bind_host,
            port=bind_port,
            reload=reload,
            workers=1 if reload else workers,
            factory=True,
        )
    finally:
        for key, prev_value in previous_env.items():
            if prev_value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev_value


SERVICE_EXAMPLES = """
\b
Examples:

    recteon service install              # Install as user service (auto-detected)

    recteon service install --system     # Install as system service (requires sudo)

    recteon service status               # Check service status (auto-detected)

    recteon service start                # Start the service (auto-detected)

    recteon service stop                 # Stop the service (auto-detected)

    recteon service restart              # Restart the service (auto-detected)

    recteon service uninstall            # Remove the service (auto-detected)

Service mode (auto-detected):
    By default, commands auto-detect which service exists (user or system).
    If both exist, user service is preferred.

    --user    Force user service mode
    --system  Force system service mode (requires sudo)
"""


def _detect_service_mode(prefer_system: bool = False) -> tuple[bool, list[str]]:
    """Detect which service mode to use. Priority: user service > system service.

    Returns:
        Tuple of (is_user_mode, warnings)
    """
    warnings: list[str] = []
    system = platform.system()

    if system == "Linux":
        user_path = Path.home() / ".config" / "systemd" / "user" / "recteon.service"
        system_path = Path("/etc/systemd/system") / "recteon.service"
    elif system == "Darwin":
        user_path = Path.home() / "Library" / "LaunchAgents" / "com.recteon.plist"
        system_path = Path("/Library") / "LaunchDaemons" / "com.recteon.plist"
    else:
        # Unsupported system, default to user mode
        return True, []

    has_user = user_path.exists()
    has_system = system_path.exists()

    if prefer_system:
        if has_system:
            return False, warnings
        warnings.append("System service not found, falling back to user service")
        return True, warnings

    # Default: prefer user service
    if has_user and has_system:
        warnings.append("Both user and system services exist. Using user service (recommended).")
        warnings.append("To use system service, add --system flag")
        return True, warnings

    if has_user:
        return True, warnings

    if has_system:
        return False, warnings

    # Neither exists, default to user mode for install
    return True, warnings


@click.group(name="service", epilog=SERVICE_EXAMPLES)
def service_cmd():
    """Manage Recteon as a system service (systemd/launchd)."""
    pass


@service_cmd.command(name="install")
@click.option(
    "--user",
    "user_mode",
    is_flag=True,
    help="Install as user service (no sudo needed) [default if neither exists]",
)
@click.option(
    "--system", "system_mode", is_flag=True, help="Install as system service (requires sudo)"
)
@click.option("--force", is_flag=True, help="Overwrite existing service")
def install_service(user_mode: bool, system_mode: bool, force: bool) -> None:
    """Install Recteon as a system service.

    Configuration is read from ~/.recteon/config.yaml at runtime.
    Use `recteon config` command to manage settings.
    """
    if user_mode and system_mode:
        click.echo("Error: Cannot use both --user and --system", err=True)
        sys.exit(1)

    # Determine mode
    if system_mode:
        is_user = False
        warnings: list[str] = []
    elif user_mode:
        is_user = True
        warnings = []
    else:
        is_user, warnings = _detect_service_mode(False)

    # Show warnings
    for warning in warnings:
        click.echo(f"⚠ {warning}")
    if warnings:
        click.echo("")

    system = platform.system()

    if system == "Linux":
        _cli_attr("_install_systemd_service", _install_systemd_service)(is_user, force)
    elif system == "Darwin":
        _install_launchd_service(is_user, force)
    else:
        click.echo(f"Service installation not supported on {system}", err=True)
        sys.exit(1)


def _install_systemd_service(user_mode: bool, force: bool) -> None:
    """Install systemd service on Linux."""
    import getpass

    RecteonConfig()
    recteon_path = subprocess.run(
        ["which", "recteon"], capture_output=True, text=True
    ).stdout.strip()

    if not recteon_path:
        click.echo("Error: recteon not found in PATH", err=True)
        sys.exit(1)

    # Build service name and path
    service_name = "recteon.service"
    if user_mode:
        service_path = Path.home() / ".config" / "systemd" / "user" / service_name
        service_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        service_path = Path("/etc/systemd/system") / service_name

    # Check if service exists
    if service_path.exists() and not force:
        click.echo(f"Service already exists: {service_path}", err=True)
        click.echo("Use --force to overwrite")
        sys.exit(1)

    # Get current user for service file
    current_user = getpass.getuser()

    # Create service file - NO environment variables, config is read from file at runtime
    service_content = f"""[Unit]
Description=Recteon - Code & Document Formatting Service
After=network.target

[Service]
Type=simple
User={current_user}
ExecStart={recteon_path} serve
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
"""

    try:
        if user_mode:
            service_path.write_text(service_content)
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
            subprocess.run(["systemctl", "--user", "enable", "recteon"], check=True)
            subprocess.run(["systemctl", "--user", "start", "recteon"], check=True)
            click.echo(f"✓ User service installed: {service_path}")
            click.echo("  Use 'recteon service status' to check status")
            click.echo("  Use 'systemctl --user stop recteon' to stop")
        else:
            # Write to temp file and use sudo
            temp_path = Path("/tmp/recteon.service")
            temp_path.write_text(service_content)
            subprocess.run(["sudo", "cp", str(temp_path), str(service_path)], check=True)
            subprocess.run(["sudo", "systemctl", "daemon-reload"], check=True)
            subprocess.run(["sudo", "systemctl", "enable", "recteon"], check=True)
            subprocess.run(["sudo", "systemctl", "start", "recteon"], check=True)
            click.echo(f"✓ System service installed: {service_path}")
            click.echo("  Use 'recteon service status' to check status")
            click.echo("  Use 'sudo systemctl stop recteon' to stop")
    except subprocess.CalledProcessError as e:
        click.echo(f"Error installing service: {e}", err=True)
        sys.exit(1)


def _install_launchd_service(user_mode: bool, force: bool) -> None:
    """Install launchd service on macOS."""
    import shutil

    plist_name = "com.recteon.plist"

    if user_mode:
        plist_path = Path.home() / "Library" / "LaunchAgents" / plist_name
    else:
        plist_path = Path("/Library/LaunchDaemons") / plist_name

    plist_path.parent.mkdir(parents=True, exist_ok=True)

    # Check if service exists
    if plist_path.exists() and not force:
        click.echo(f"Service already exists: {plist_path}", err=True)
        click.echo("Use --force to overwrite")
        sys.exit(1)

    # Find recteon executable
    recteon_path = shutil.which("recteon")
    if not recteon_path:
        click.echo("Error: recteon not found in PATH", err=True)
        sys.exit(1)

    # Create plist content - NO environment variables, config is read from file at runtime
    plist_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.recteon</string>
    <key>ProgramArguments</key>
    <array>
        <string>{recteon_path}</string>
        <string>serve</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/var/log/recteon.log</string>
    <key>StandardErrorPath</key>
    <string>/var/log/recteon.error.log</string>
</dict>
</plist>
"""

    try:
        plist_path.write_text(plist_content)
        if user_mode:
            subprocess.run(["launchctl", "load", str(plist_path)], check=True)
            click.echo(f"✓ User service installed: {plist_path}")
        else:
            subprocess.run(["sudo", "launchctl", "load", str(plist_path)], check=True)
            click.echo(f"✓ System service installed: {plist_path}")
        click.echo("  Use 'recteon service status' to check status")
    except subprocess.CalledProcessError as e:
        click.echo(f"Error installing service: {e}", err=True)
        sys.exit(1)


@service_cmd.command(name="uninstall")
@click.option("--user", "user_mode", is_flag=True, help="Uninstall user service")
@click.option("--system", "system_mode", is_flag=True, help="Uninstall system service")
def uninstall_service(user_mode: bool, system_mode: bool) -> None:
    """Uninstall the Recteon service."""
    if user_mode and system_mode:
        click.echo("Error: Cannot use both --user and --system", err=True)
        sys.exit(1)

    # Determine mode
    if system_mode:
        is_user = False
        warnings: list[str] = []
    elif user_mode:
        is_user = True
        warnings = []
    else:
        is_user, warnings = _detect_service_mode(False)

    for warning in warnings:
        click.echo(f"⚠ {warning}")

    system = platform.system()

    if system == "Linux":
        _uninstall_systemd_service(is_user)
    elif system == "Darwin":
        _uninstall_launchd_service(is_user)
    else:
        click.echo(f"Service uninstallation not supported on {system}", err=True)
        sys.exit(1)


def _uninstall_systemd_service(user_mode: bool) -> None:
    """Uninstall systemd service."""
    service_name = "recteon"

    try:
        if user_mode:
            service_path = Path.home() / ".config" / "systemd" / "user" / f"{service_name}.service"
            subprocess.run(["systemctl", "--user", "stop", service_name], capture_output=True)
            subprocess.run(["systemctl", "--user", "disable", service_name], capture_output=True)
            if service_path.exists():
                service_path.unlink()
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
        else:
            service_path = Path("/etc/systemd/system") / f"{service_name}.service"
            subprocess.run(["sudo", "systemctl", "stop", service_name], capture_output=True)
            subprocess.run(["sudo", "systemctl", "disable", service_name], capture_output=True)
            if service_path.exists():
                subprocess.run(["sudo", "rm", str(service_path)], check=True)
            subprocess.run(["sudo", "systemctl", "daemon-reload"], check=True)

        click.echo("✓ Service uninstalled")
    except subprocess.CalledProcessError as e:
        click.echo(f"Error uninstalling service: {e}", err=True)
        sys.exit(1)


def _uninstall_launchd_service(user_mode: bool) -> None:
    """Uninstall launchd service."""
    plist_name = "com.recteon.plist"

    if user_mode:
        plist_path = Path.home() / "Library" / "LaunchAgents" / plist_name
    else:
        plist_path = Path("/Library/LaunchDaemons") / plist_name

    try:
        if user_mode:
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
        else:
            subprocess.run(["sudo", "launchctl", "unload", str(plist_path)], capture_output=True)

        if plist_path.exists():
            if user_mode:
                plist_path.unlink()
            else:
                subprocess.run(["sudo", "rm", str(plist_path)], check=True)

        click.echo("✓ Service uninstalled")
    except subprocess.CalledProcessError as e:
        click.echo(f"Error uninstalling service: {e}", err=True)
        sys.exit(1)


@service_cmd.command(name="status")
@click.option("--user", "user_mode", is_flag=True, help="Check user service status")
@click.option("--system", "system_mode", is_flag=True, help="Check system service status")
def service_status(user_mode: bool, system_mode: bool) -> None:
    """Check the service status."""
    if user_mode and system_mode:
        click.echo("Error: Cannot use both --user and --system", err=True)
        sys.exit(1)

    # Determine mode
    if system_mode:
        is_user = False
        warnings: list[str] = []
    elif user_mode:
        is_user = True
        warnings = []
    else:
        is_user, warnings = _detect_service_mode(False)

    for warning in warnings:
        click.echo(f"⚠ {warning}")
    if warnings:
        click.echo("")

    system = platform.system()

    if system == "Linux":
        try:
            if is_user:
                result = subprocess.run(
                    ["systemctl", "--user", "status", "recteon"], capture_output=True, text=True
                )
            else:
                result = subprocess.run(
                    ["systemctl", "status", "recteon"], capture_output=True, text=True
                )
            click.echo(result.stdout if result.stdout else result.stderr)
        except subprocess.CalledProcessError as e:
            click.echo(e.output if e.output else "Service not found or not running")
    elif system == "Darwin":
        try:
            result = subprocess.run(
                ["launchctl", "list", "com.recteon"], capture_output=True, text=True
            )
            click.echo(result.stdout if result.stdout else "Service not loaded")
        except subprocess.CalledProcessError:
            click.echo("Service not found or not running")
    else:
        click.echo(f"Service status check not supported on {system}")


@service_cmd.command(name="start")
@click.option("--user", "user_mode", is_flag=True, help="Start user service")
@click.option("--system", "system_mode", is_flag=True, help="Start system service")
def start_service(user_mode: bool, system_mode: bool) -> None:
    """Start the service."""
    if user_mode and system_mode:
        click.echo("Error: Cannot use both --user and --system", err=True)
        sys.exit(1)

    # Determine mode
    if system_mode:
        is_user = False
        warnings: list[str] = []
    elif user_mode:
        is_user = True
        warnings = []
    else:
        is_user, warnings = _detect_service_mode(False)

    for warning in warnings:
        click.echo(f"⚠ {warning}")

    system = platform.system()

    if system == "Linux":
        try:
            if is_user:
                subprocess.run(["systemctl", "--user", "start", "recteon"], check=True)
            else:
                subprocess.run(["sudo", "systemctl", "start", "recteon"], check=True)
            click.echo("✓ Service started")
        except subprocess.CalledProcessError as e:
            click.echo(f"Error starting service: {e}", err=True)
            sys.exit(1)
    elif system == "Darwin":
        plist_path = Path.home() / "Library" / "LaunchAgents" / "com.recteon.plist"
        if not is_user:
            plist_path = Path("/Library/LaunchDaemons") / "com.recteon.plist"
        try:
            if is_user:
                subprocess.run(["launchctl", "load", str(plist_path)], check=True)
            else:
                subprocess.run(["sudo", "launchctl", "load", str(plist_path)], check=True)
            click.echo("✓ Service started")
        except subprocess.CalledProcessError as e:
            click.echo(f"Error starting service: {e}", err=True)
            sys.exit(1)
    else:
        click.echo(f"Service start not supported on {system}", err=True)
        sys.exit(1)


@service_cmd.command(name="stop")
@click.option("--user", "user_mode", is_flag=True, help="Stop user service")
@click.option("--system", "system_mode", is_flag=True, help="Stop system service")
def stop_service(user_mode: bool, system_mode: bool) -> None:
    """Stop the service."""
    if user_mode and system_mode:
        click.echo("Error: Cannot use both --user and --system", err=True)
        sys.exit(1)

    # Determine mode
    if system_mode:
        is_user = False
        warnings: list[str] = []
    elif user_mode:
        is_user = True
        warnings = []
    else:
        is_user, warnings = _detect_service_mode(False)

    for warning in warnings:
        click.echo(f"⚠ {warning}")

    system = platform.system()

    if system == "Linux":
        try:
            if is_user:
                subprocess.run(["systemctl", "--user", "stop", "recteon"], check=True)
            else:
                subprocess.run(["sudo", "systemctl", "stop", "recteon"], check=True)
            click.echo("✓ Service stopped")
        except subprocess.CalledProcessError as e:
            click.echo(f"Error stopping service: {e}", err=True)
            sys.exit(1)
    elif system == "Darwin":
        try:
            if is_user:
                subprocess.run(["launchctl", "unload", "com.recteon"], check=True)
            else:
                subprocess.run(["sudo", "launchctl", "unload", "com.recteon"], check=True)
            click.echo("✓ Service stopped")
        except subprocess.CalledProcessError as e:
            click.echo(f"Error stopping service: {e}", err=True)
            sys.exit(1)
    else:
        click.echo(f"Service stop not supported on {system}", err=True)
        sys.exit(1)


@service_cmd.command(name="restart")
@click.option("--user", "user_mode", is_flag=True, help="Restart user service")
@click.option("--system", "system_mode", is_flag=True, help="Restart system service")
def restart_service(user_mode: bool, system_mode: bool) -> None:
    """Restart the service."""
    if user_mode and system_mode:
        click.echo("Error: Cannot use both --user and --system", err=True)
        sys.exit(1)

    # Determine mode
    if system_mode:
        is_user = False
        warnings: list[str] = []
    elif user_mode:
        is_user = True
        warnings = []
    else:
        is_user, warnings = _detect_service_mode(False)

    for warning in warnings:
        click.echo(f"⚠ {warning}")

    system = platform.system()

    if system == "Linux":
        try:
            if is_user:
                subprocess.run(["systemctl", "--user", "restart", "recteon"], check=True)
            else:
                subprocess.run(["sudo", "systemctl", "restart", "recteon"], check=True)
            click.echo("✓ Service restarted")
        except subprocess.CalledProcessError as e:
            click.echo(f"Error restarting service: {e}", err=True)
            sys.exit(1)
    elif system == "Darwin":
        plist_path = Path.home() / "Library" / "LaunchAgents" / "com.recteon.plist"
        if not is_user:
            plist_path = Path("/Library/LaunchDaemons") / "com.recteon.plist"
        try:
            # Darwin doesn't have restart, use stop then start
            if is_user:
                subprocess.run(["launchctl", "unload", str(plist_path)], check=True)
                subprocess.run(["launchctl", "load", str(plist_path)], check=True)
            else:
                subprocess.run(["sudo", "launchctl", "unload", str(plist_path)], check=True)
                subprocess.run(["sudo", "launchctl", "load", str(plist_path)], check=True)
            click.echo("✓ Service restarted")
        except subprocess.CalledProcessError as e:
            click.echo(f"Error restarting service: {e}", err=True)
            sys.exit(1)
    else:
        click.echo(f"Service restart not supported on {system}", err=True)
        sys.exit(1)


@click.command(name="uninstall")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt")
@click.option("--keep-data", is_flag=True, help="Keep data directory (~/.recteon/)")
def uninstall_cmd(yes: bool, keep_data: bool) -> None:
    """Uninstall Recteon and optionally remove data.

    Examples:
        recteon uninstall              # Interactive uninstall
        recteon uninstall -y           # Skip confirmation
        recteon uninstall -y --keep-data # Uninstall but keep data
    """
    import shutil

    click.echo("=== Recteon Uninstall ===")
    click.echo("")

    # Check if installed via pipx
    pipx_installed = shutil.which("pipx") is not None
    pip_installed = False
    try:
        import subprocess

        result = subprocess.run(
            [sys.executable, "-m", "pip", "show", "recteon"],
            capture_output=True,
            text=True,
            check=False,
        )
        pip_installed = result.returncode == 0
    except Exception:
        pass

    # Show what will be removed
    click.echo("The following will be removed:")
    if pipx_installed:
        click.echo("  - pipx package: recteon")
    elif pip_installed:
        click.echo("  - pip package: recteon")
    else:
        click.echo("  - Installation method unknown (pipx/pip not found)")

    if not keep_data:
        data_dir = Path.home() / ".recteon"
        click.echo(f"  - Data directory: {data_dir}")
    else:
        click.echo("  - Data directory: will be preserved (--keep-data)")

    click.echo("")

    # Confirm
    if not yes and not click.confirm("Proceed with uninstall?"):
        click.echo("Cancelled.")
        return

    # Stop services first
    click.echo("→ Stopping services...")
    try:
        subprocess.run(["systemctl", "stop", "recteon"], capture_output=True, check=False)
        subprocess.run(["systemctl", "disable", "recteon"], capture_output=True, check=False)
    except Exception:
        pass

    # Uninstall
    click.echo("→ Uninstalling Recteon...")
    try:
        if pipx_installed:
            # pipx uninstall doesn't support -y flag
            result = subprocess.run(
                ["pipx", "uninstall", "recteon"], capture_output=True, text=True, check=False
            )
            if result.returncode == 0:
                click.echo("✓ Recteon uninstalled via pipx")
            else:
                click.echo(f"⚠ pipx uninstall output: {result.stderr}", err=True)
        elif pip_installed:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "uninstall", "-y", "recteon"],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode == 0:
                click.echo("✓ Recteon uninstalled via pip")
            else:
                click.echo(f"⚠ pip uninstall output: {result.stderr}", err=True)
    except Exception as e:
        click.echo(f"✗ Error uninstalling: {e}", err=True)
        click.echo("You may need to manually uninstall with:")
        click.echo("  pipx uninstall recteon")
        click.echo("  # or")
        click.echo("  pip uninstall recteon")

    # Remove data
    if not keep_data:
        data_dir = Path.home() / ".recteon"
        if data_dir.exists():
            click.echo(f"→ Removing data directory: {data_dir}")
            try:
                shutil.rmtree(data_dir)
                click.echo("✓ Data directory removed")
            except Exception as e:
                click.echo(f"⚠ Could not remove data directory: {e}", err=True)
                click.echo(f"   You may need to manually remove: rm -rf {data_dir}")

    click.echo("")
    click.echo("=== Uninstall Complete ===")
    if keep_data:
        click.echo(f"Data preserved at: {Path.home() / '.recteon'}")
        click.echo("To remove data: rm -rf ~/.recteon")
