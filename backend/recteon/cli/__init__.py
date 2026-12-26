"""CLI commands for Recteon.

Provides command-line interface for:
- Starting the server (`recteon serve`)
- Creating entries (`recteon create`)
- Getting entries (`recteon get`)
- Listing entries (`recteon list`)
- Deleting entries (`recteon delete`)
- Managing service (`recteon service`)
"""

# contract: G11-C5

import click

from recteon import __version__
from recteon.client import RecteonClient

from .admin import register_admin_commands
from .auth import register_auth_commands
from .common import (
    _emit_skipped_items_warning,
    _get_admin_service,
    _get_apikey_service_local,
    _get_backend,
    _is_public_remote_url,
    _is_remote_mode,
    _on_oauth_browser_url,
    _read_file_entry,
    _resolve_user_local,
    _run_browser_oauth_login,
    _scan_directory_local,
)
from .config import register_config_commands
from .entries import register_entry_commands
from .service import _install_systemd_service, register_service_commands


@click.group(
    name="recteon",
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.version_option(__version__, "-v", "--version", prog_name="recteon")
def cli() -> None:
    """Recteon - Instant Artifact Publishing Platform."""
    pass


register_service_commands(cli)
register_entry_commands(cli)
register_config_commands(cli)
register_auth_commands(cli)
register_admin_commands(cli)


__all__ = [
    "cli",
    "RecteonClient",
    "_emit_skipped_items_warning",
    "_get_admin_service",
    "_get_apikey_service_local",
    "_get_backend",
    "_install_systemd_service",
    "_is_public_remote_url",
    "_is_remote_mode",
    "_on_oauth_browser_url",
    "_read_file_entry",
    "_resolve_user_local",
    "_run_browser_oauth_login",
    "_scan_directory_local",
]
