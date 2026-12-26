"""CLI commands for administration, backups, exports, and API discovery."""

# contract: G11-C5

import json
import sys
from pathlib import Path

import click

from recteon.config import RecteonConfig
from recteon.exceptions import NotFoundError
from recteon.models import (
    AdminCleanupResponse,
    AdminStatsResponse,
    RestorePreview,
)
from recteon.timefmt import utc_iso_z

from .common import _get_admin_service, _is_remote_mode


def register_admin_commands(cli: click.Group) -> None:
    """Register admin and api command groups on the root CLI group."""
    cli.add_command(admin_cmd)
    cli.add_command(api_cmd)


@click.group(name="admin")
def admin_cmd():
    """Admin operations (requires admin privileges)."""
    pass


@admin_cmd.command(name="stats")
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.option("--json-output", "-j", is_flag=True, help="Output as JSON")
def admin_stats(remote_url: str | None, json_output: bool) -> None:
    """Show system statistics."""
    config = RecteonConfig()
    backend = _get_admin_service(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)

    if is_remote and not json_output:
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")

    try:
        result = backend.admin_stats() if is_remote else backend.get_stats()

        if json_output:
            if isinstance(result, AdminStatsResponse):
                data = {
                    "users": result.users,
                    "entries": {
                        "total": result.entries.total,
                        "public": result.entries.public,
                        "private": result.entries.private,
                        "expired": result.entries.expired,
                        "active": result.entries.active,
                        "latest_created_at": utc_iso_z(result.entries.latest_created_at),
                    },
                    "api_keys": {
                        "total": result.api_keys.total,
                        "expired": result.api_keys.expired,
                    },
                    "storage": {
                        "data_dir_mb": result.storage.data_dir_mb,
                        "db_mb": result.storage.db_mb,
                    },
                }
            else:
                data = result
            click.echo(json.dumps(data, indent=2, default=str))
        else:
            if isinstance(result, AdminStatsResponse):
                entries = result.entries
                api_keys = result.api_keys
                storage = result.storage
                click.echo("Recteon Admin Stats")
                click.echo("─" * 30)
                click.echo(f"Users:        {result.users}")
                click.echo("Entries:")
                click.echo(f"  Total:      {entries.total}")
                click.echo(f"  Public:     {entries.public}")
                click.echo(f"  Private:    {entries.private}")
                click.echo(f"  Expired:    {entries.expired}")
                click.echo(f"  Active:     {entries.active}")
                if entries.latest_created_at:
                    click.echo(f"  Latest:     {utc_iso_z(entries.latest_created_at)}")
                click.echo("API Keys:")
                click.echo(f"  Total:      {api_keys.total}")
                click.echo(f"  Expired:    {api_keys.expired}")
                click.echo("Storage:")
                click.echo(f"  Data Dir:   {storage.data_dir_mb} MB")
                click.echo(f"  Database:   {storage.db_mb} MB")
            else:
                entries = result.get("entries", {})
                api_keys = result.get("api_keys", {})
                storage = result.get("storage", {})
                click.echo("Recteon Admin Stats")
                click.echo("─" * 30)
                click.echo(f"Users:        {result.get('users', 0)}")
                click.echo("Entries:")
                click.echo(f"  Total:      {entries.get('total', 0)}")
                click.echo(f"  Public:     {entries.get('public', 0)}")
                click.echo(f"  Private:    {entries.get('private', 0)}")
                click.echo(f"  Expired:    {entries.get('expired', 0)}")
                click.echo(f"  Active:     {entries.get('active', 0)}")
                click.echo("API Keys:")
                click.echo(f"  Total:      {api_keys.get('total', 0)}")
                click.echo(f"  Expired:    {api_keys.get('expired', 0)}")
                click.echo("Storage:")
                click.echo(f"  Data Dir:   {storage.get('data_dir_mb', 0)} MB")
                click.echo(f"  Database:   {storage.get('db_mb', 0)} MB")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@admin_cmd.command(name="cleanup")
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.option("--json-output", "-j", is_flag=True, help="Output as JSON")
def admin_cleanup(remote_url: str | None, json_output: bool) -> None:
    """Cleanup expired entries."""
    config = RecteonConfig()
    backend = _get_admin_service(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)

    if is_remote and not json_output:
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")

    try:
        result = backend.admin_cleanup() if is_remote else backend.cleanup_expired()

        if json_output:
            if isinstance(result, AdminCleanupResponse):
                data = {
                    "archived_count": result.archived_count,
                    "archived_slugs": result.archived_slugs,
                    "deleted_count": result.deleted_count,
                    "deleted_slugs": result.deleted_slugs,
                    "freed_mb": result.freed_mb,
                }
            else:
                data = result
            click.echo(json.dumps(data, indent=2))
        else:
            if isinstance(result, AdminCleanupResponse):
                if result.archived_count:
                    click.echo(f"  Archived: {result.archived_count} entry(ies)")
                    if result.archived_slugs:
                        click.echo(f"  Archived: {', '.join(result.archived_slugs)}")
                if result.deleted_count:
                    click.echo(
                        f"  Deleted: {result.deleted_count} entry(ies), freed {result.freed_mb} MB"
                    )
                    if result.deleted_slugs:
                        click.echo(f"  Deleted: {', '.join(result.deleted_slugs)}")
                if not result.archived_count and not result.deleted_count:
                    click.echo("No expired entries found")
            else:
                count = result.get("deleted_count", 0)
                freed = result.get("freed_mb", 0)
                slugs = result.get("deleted_slugs", [])
                click.echo(f"Cleaned up {count} expired entry(ies), freed {freed} MB")
                if slugs:
                    click.echo(f"  Deleted: {', '.join(slugs)}")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@admin_cmd.command(name="backup")
@click.option(
    "--output",
    "-o",
    default=None,
    help="Output path for backup tar.gz (default: recteon-backup-YYYYMMDD-HHMMSS.tar.gz in CWD)",
)
def admin_backup(output: str | None) -> None:
    """Create a full backup of Recteon data (DB + files + config + secrets)."""
    config = RecteonConfig()
    backend = _get_admin_service(config)

    if _is_remote_mode(backend):
        click.echo("Error: backup does not support remote mode", err=True)
        sys.exit(1)

    try:
        output_path = Path(output) if output else None
        if output_path and not output_path.parent.exists():
            click.echo(f"Error: Output directory not found: {output_path.parent}", err=True)
            sys.exit(1)
        result_path = backend.backup(output_path=output_path)
        click.echo(str(result_path))
    except FileNotFoundError as e:
        click.echo(f"Error: Path not found: {e}", err=True)
        sys.exit(1)
    except OSError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@admin_cmd.command(name="export")
@click.option("--slug", "-s", required=True, help="Entry slug to export")
@click.option(
    "--format",
    "-f",
    "fmt",
    type=click.Choice(["json", "zip"]),
    default="json",
    help="Export format (default: json)",
)
@click.option(
    "--output", "-o", default=None, help="Output path (for zip format; default: {slug}.zip in CWD)"
)
def admin_export(slug: str, fmt: str, output: str | None) -> None:
    """Export a single entry to JSON or ZIP format."""
    config = RecteonConfig()
    backend = _get_admin_service(config)

    if _is_remote_mode(backend):
        click.echo("Error: export does not support remote mode", err=True)
        sys.exit(1)

    try:
        output_path = Path(output) if output else None
        result = backend.export_entry(slug=slug, fmt=fmt, output_path=output_path)
        if isinstance(result, Path):
            click.echo(str(result))
        else:
            click.echo(result)
    except NotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@admin_cmd.command(name="restore")
@click.argument("backup_file")
@click.option("--dry-run", is_flag=True, help="Preview restore without modifying data")
@click.option("--replace", is_flag=True, help="Replace all target data with backup (destructive)")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt for replace mode")
def admin_restore(backup_file: str, dry_run: bool, replace: bool, yes: bool) -> None:
    """Restore Recteon data from a backup tar.gz file."""
    config = RecteonConfig()
    backend = _get_admin_service(config)

    if _is_remote_mode(backend):
        click.echo("Error: restore does not support remote mode", err=True)
        sys.exit(1)

    backup_path = Path(backup_file)
    if not backup_path.exists():
        click.echo(f"Error: Backup file not found: {backup_file}", err=True)
        sys.exit(1)

    if replace and not yes:
        click.echo(
            "WARNING: Replace mode will DELETE ALL existing data and replace with backup contents."
        )
        confirm = input("Type 'yes' to confirm: ")
        if confirm.strip().lower() != "yes":
            click.echo("Restore cancelled.")
            return

    try:
        result = backend.restore(
            backup_path=backup_path,
            dry_run=dry_run,
            replace=replace,
            yes=yes,
        )

        if isinstance(result, RestorePreview):
            click.echo("Dry-run preview:")
            click.echo(f"  entry_count:  {result.entry_count}")
            click.echo(f"  user_count:   {result.user_count}")
            click.echo(f"  api_key_count: {result.api_key_count}")
            click.echo(f"  share_count:  {result.share_count}")
            click.echo(f"  read_count:   {result.read_count}")
            if result.conflicts:
                click.echo(f"  conflicts:    {len(result.conflicts)}")
                for c in result.conflicts:
                    click.echo(f"    - {c.type}: {c.value}")
            else:
                click.echo("  conflicts:    none")
            click.echo(f"  version_check: {result.version_check}")
        else:
            if result.version_check == "downgrade_warning":
                click.echo(
                    "Warning: Backup is from a lower version. Some features may not work as expected."
                )
            if result.entries_imported > 0 or result.users_imported > 0:
                click.echo("Restore completed:")
                click.echo(f"  Users imported:     {result.users_imported}")
                click.echo(f"  Entries imported:   {result.entries_imported}")
                click.echo(f"  Files imported:     {result.files_imported}")
                click.echo(f"  API keys imported:  {result.api_keys_imported}")
                click.echo(f"  Shares imported:    {result.shares_imported}")
                click.echo(f"  Reads imported:     {result.reads_imported}")
                click.echo(f"  Conflicts resolved: {result.conflicts_resolved}")
                click.echo(f"  FTS rebuilt:        {result.fts_rebuilt}")
            else:
                click.echo("Restore completed: no new data imported")

    except ValueError as e:
        error_msg = str(e).lower()
        if "version" in error_msg or "incompat" in error_msg:
            click.echo(f"Error: {e}", err=True)
            click.echo(
                "No changes were made to the database (rollback/transaction intact).", err=True
            )
        elif "checksum" in error_msg or "integrity" in error_msg or "corrupt" in error_msg:
            click.echo(f"Error: {e}", err=True)
        else:
            click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        click.echo("No changes were made to the database (rollback/transaction intact).", err=True)
        sys.exit(1)


@click.group(name="api")
def api_cmd():
    """Show API documentation and endpoints.

    Examples:
        recteon api              # Show API overview
        recteon api --endpoints  # List all API endpoints
        recteon api --openapi    # Show OpenAPI schema URL
    """
    pass


@api_cmd.command(name="endpoints")
@click.option("--base-url", "-b", default=None, help="Base URL (e.g., http://localhost:8080)")
def api_endpoints(base_url: str | None) -> None:
    """List all REST API endpoints."""
    config = RecteonConfig()
    url = base_url or config.server.base_url or f"http://{config.server.host}:{config.server.port}"

    click.echo(f"API Base URL: {url}")
    click.echo("")
    click.echo("Health Check:")
    click.echo(f"  GET    {url}/health")
    click.echo("")
    click.echo("Entries API:")
    click.echo(f"  POST   {url}/api/v1/entries        - Create new entry")
    click.echo(f"  GET    {url}/api/v1/entries        - List entries (with search/filter)")
    click.echo(f"  GET    {url}/api/v1/entries/<slug> - Get entry details")
    click.echo(f"  PATCH  {url}/api/v1/entries/<slug> - Update entry")
    click.echo(f"  DELETE {url}/api/v1/entries/<slug> - Delete entry")
    click.echo("")
    click.echo("Files API:")
    click.echo(f"  GET    {url}/api/v1/entries/<slug>/files/<file_id> - Download file")
    click.echo(f"  GET    {url}/api/v1/entries/<slug>/files/<file_id>/content - Get file content")
    click.echo(f"  GET    {url}/api/v1/entries/<slug>/download - Download entry as ZIP pack")
    click.echo("")
    click.echo("Query Parameters:")
    click.echo("  /api/v1/entries?q=keyword          - Full-text search")
    click.echo("  /api/v1/entries?tags=python,cli    - Filter by tags")
    click.echo("  /api/v1/entries?page=1&per_page=20 - Pagination")


@api_cmd.command(name="openapi")
@click.option("--base-url", "-b", default=None, help="Base URL (e.g., http://localhost:8080)")
def api_openapi(base_url: str | None) -> None:
    """Show OpenAPI/Swagger UI URLs."""
    config = RecteonConfig()
    url = base_url or config.server.base_url or f"http://{config.server.host}:{config.server.port}"

    click.echo("OpenAPI Documentation:")
    click.echo(f"  Swagger UI:    {url}/docs")
    click.echo(f"  ReDoc:         {url}/redoc")
    click.echo(f"  OpenAPI JSON:  {url}/openapi.json")
