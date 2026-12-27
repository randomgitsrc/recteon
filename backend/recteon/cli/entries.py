"""CLI commands for entry CRUD and team listing."""

# contract: G11-C5

import json
import os
import sys
from pathlib import Path
from typing import Any

import click

from recteon.config import RecteonConfig
from recteon.database import init_db
from recteon.exceptions import RecteonError
from recteon.models import User
from recteon.timefmt import utc_iso_z

from .common import (
    _cli_attr,
    _emit_skipped_items_warning,
    _get_backend,
    _is_public_remote_url,
    _is_remote_mode,
    _read_file_entry,
    _resolve_user_local,
    _scan_directory_local,
)


def register_entry_commands(cli: click.Group) -> None:
    """Register entry and team commands on the root CLI group."""
    cli.add_command(create)
    cli.add_command(get)
    cli.add_command(list_entries)
    cli.add_command(teams_cmd)
    cli.add_command(delete)


CREATE_EXAMPLES = """
\b
Examples:

    recteon create file.txt -s "My code"

    recteon create ./dist -s "HTML bundle" --primary index.html

    recteon create index.html assets/app.js assets/style.css -s "Bundle" --preserve-paths

    recteon create -s "From stdin" --from-stdin < code.py

    echo "content" | recteon create -s "From pipe" --from-stdin

    recteon create file.txt -s "Remote" --remote-url https://example.com
"""


@click.command(epilog=CREATE_EXAMPLES)
@click.argument("paths", nargs=-1, required=False)
@click.option("--summary", "-s", required=True, help="Entry summary/description")
@click.option("--slug", help="Custom URL slug (auto-generated if not provided)")
@click.option("--tag", "-t", multiple=True, help="Tags (can be specified multiple times)")
@click.option(
    "--expires-in",
    help="Expiration duration (e.g., '7d', '1h', '30m'). Default: configured via limits.default_expires_in. Use '0' for no expiration.",
)
@click.option("--from-stdin", is_flag=True, help="Read file content from stdin")
@click.option("--base-url", "-b", default=None, help="External base URL for generated links")
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.option(
    "--visibility",
    "-v",
    type=click.Choice(["public", "private"]),
    default=None,
    help="Entry visibility (default: public unless --team is used)",
)
@click.option("--json-output", "-j", is_flag=True, help="Output as JSON")
@click.option("--team", multiple=True, help="Team slug to publish to (repeatable for multiple teams; team-visible)")
@click.option("--user", "-u", default=None, help="Username (required in local mode when --team is used)")
@click.option(
    "--allow-anonymous",
    is_flag=True,
    default=False,
    help="Allow unauthenticated upload to a public remote server (explicit opt-in)",
)
@click.option(
    "--primary",
    default=None,
    help="Primary file path or filename to display by default in multi-file entries",
)
@click.option(
    "--preserve-paths",
    is_flag=True,
    default=False,
    help="Preserve relative subdirectory paths for explicit file arguments instead of flattening to basenames",
)
@click.option(
    "--base-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Base directory used to compute relative paths for explicit file arguments (implies --preserve-paths)",
)
def create(
    paths: tuple[str, ...],
    summary: str,
    slug: str | None,
    tag: tuple[str, ...],
    expires_in: str | None,
    from_stdin: bool,
    base_url: str | None,
    remote_url: str | None,
    visibility: str,
    json_output: bool,
    team: tuple[str, ...],
    user: str | None,
    allow_anonymous: bool,
    primary: str | None,
    preserve_paths: bool,
    base_dir: Path | None,
) -> None:
    """Create a new entry."""
    config = RecteonConfig()

    # Get backend (local EntryService or remote RecteonClient)
    backend = _get_backend(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)
    effective_remote_url = (
        remote_url
        if remote_url is not None
        else (os.environ.get("RECTEON_REMOTE__URL") or config.remote.url or "")
    )

    # Prevent silent unauthenticated uploads to public remote servers
    if (
        is_remote
        and not allow_anonymous
        and not config.remote.api_key
        and not config.remote.token
        and _cli_attr("_is_public_remote_url", _is_public_remote_url)(effective_remote_url)
    ):
        click.echo(
            f"Error: Refusing unauthenticated upload to public remote server '{effective_remote_url}'. "
            "Run 'recteon login --remote-url <url> --provider github' (or set RECTEON_REMOTE__API_KEY) first, "
            "or pass --allow-anonymous if the target server explicitly allows anonymous writes.",
            err=True,
        )
        sys.exit(1)

    # Show remote mode indicator (only in non-JSON mode)
    if is_remote and not json_output:
        click.echo(f"→ Remote mode: {effective_remote_url}")

    team_list = list(dict.fromkeys(t.strip() for t in team if t and t.strip()))
    if team_list and visibility == "public":
        click.echo(
            "Error: --team and --visibility public are mutually exclusive — "
            "a team entry is always private to the team. Omit --visibility "
            "(or run 'recteon teams' to see your teams).",
            err=True,
        )
        sys.exit(1)
    # --visibility omitted: default public unless --team is used (then the
    # service forces team-private). Explicit --visibility private stays private.
    effective_visibility = visibility or ("private" if team_list else "public")

    # Local mode with --team requires an explicit owner user (team membership /
    # ownership is resolved against that user).
    local_user: User | None = None
    if not is_remote:
        if team_list and not user:
            click.echo(
                "Error: --user <username> is required in local mode when --team is used "
                "(team ownership/membership is resolved per user)",
                err=True,
            )
            sys.exit(1)
        if user:
            local_user = _resolve_user_local(config, user)

    # Set base_url from CLI if provided (for local mode URL generation)
    if base_url and not is_remote:
        config.server.base_url = base_url

    if not is_remote:
        # Local mode: ensure directories and init DB
        config.ensure_directories()

    # Collect files
    files_data: list[dict[str, Any]] = []
    dirs_data: list[dict[str, str]] = []
    flattened_nested_paths: list[str] = []
    explicit_default_files: list[tuple[str, Path]] = []

    if from_stdin:
        # Read from stdin
        content = sys.stdin.read()
        filename = "stdin.txt"
        files_data.append(
            {
                "path": filename,
                "filename": filename,
                "content": content,
            }
        )
    elif paths:
        # Process each path
        for path_str in paths:
            path = Path(path_str)

            if not path.exists():
                click.echo(f"Error: Path not found: {path_str}", err=True)
                sys.exit(1)

            if path.is_dir():
                if is_remote:
                    # Remote mode: scan directory locally and add files
                    scanned_files = _cli_attr("_scan_directory_local", _scan_directory_local)(path, config.ignored_dirs)
                    files_data.extend(scanned_files)
                else:
                    # Local mode: inspect skips with identical rules for stderr feedback, then pass directory to service
                    from recteon.services.file_service import scan_directory

                    local_skipped: list[str] = []
                    scan_directory(
                        str(path.resolve()),
                        allowed_dirs=config.allowed_dirs,
                        ignored_dirs=config.ignored_dirs,
                        skipped_out=local_skipped,
                    )
                    _emit_skipped_items_warning(local_skipped)
                    dirs_data.append({"path": str(path.resolve())})
            elif path.is_file():
                # Compute target relative path: --base-dir / --preserve-paths keep nested structure;
                # default keeps legacy basename behavior while tracking flattened nested paths for warning.
                rel_name = path.name
                if base_dir is not None:
                    try:
                        rel_name = path.resolve().relative_to(base_dir.resolve()).as_posix()
                    except ValueError:
                        click.echo(
                            f"Error: File '{path_str}' is outside --base-dir '{base_dir}'.",
                            err=True,
                        )
                        sys.exit(1)
                elif preserve_paths:
                    if not path.is_absolute():
                        norm_parts = [part for part in path.parts if part not in ("", ".")]
                        if ".." in norm_parts:
                            try:
                                rel_name = path.resolve().relative_to(Path.cwd().resolve()).as_posix()
                            except ValueError:
                                click.echo(
                                    f"Error: File '{path_str}' traverses outside current working directory; pass --base-dir explicitly.",
                                    err=True,
                                )
                                sys.exit(1)
                        elif norm_parts:
                            rel_name = "/".join(norm_parts)
                    else:
                        try:
                            rel_name = path.resolve().relative_to(Path.cwd().resolve()).as_posix()
                        except ValueError:
                            click.echo(
                                f"Error: Absolute file '{path_str}' is outside current working directory; pass --base-dir explicitly.",
                                err=True,
                            )
                            sys.exit(1)
                else:
                    explicit_default_files.append((path_str, path))
                    if not path.is_absolute():
                        norm_parts = [part for part in path.parts if part not in ("", ".")]
                        if len(norm_parts) > 1 and ".." not in norm_parts:
                            flattened_nested_paths.append("/".join(norm_parts))

                # Read raw bytes losslessly (preserves CRLF, GBK/non-UTF-8, and binary)
                try:
                    files_data.append(_cli_attr("_read_file_entry", _read_file_entry)(path, rel_name))
                except Exception as e:
                    click.echo(f"Error reading {path_str}: {e}", err=True)
                    sys.exit(1)
    else:
        # No paths provided - create empty entry
        pass

    if len(files_data) > 1 and len(explicit_default_files) > 1:
        resolved_explicit = [(raw_p, p.resolve()) for raw_p, p in explicit_default_files]
        try:
            common_parent = Path(os.path.commonpath([str(rp.parent) for _, rp in resolved_explicit]))
        except ValueError:
            common_parent = None
        if common_parent is not None:
            for _raw_p, rp in resolved_explicit:
                if rp.parent != common_parent:
                    rel_display = rp.relative_to(common_parent).as_posix()
                    if rel_display not in flattened_nested_paths:
                        flattened_nested_paths.append(rel_display)
        elif len({rp.parent for _, rp in resolved_explicit}) > 1:
            for raw_p, _rp in resolved_explicit:
                if raw_p not in flattened_nested_paths:
                    flattened_nested_paths.append(raw_p)

    if len(files_data) > 1 and flattened_nested_paths:
        preview = ", ".join(flattened_nested_paths[:3])
        if len(flattened_nested_paths) > 3:
            preview += f" (+{len(flattened_nested_paths) - 3} more)"
        click.echo(
            f"Warning: Explicit file path(s) with subdirectories ({preview}) were flattened to basenames. "
            "For multi-file bundles with relative assets (e.g. HTML + CSS/JS), pass the directory directly "
            "('recteon create <dir>') or add --preserve-paths / --base-dir.",
            err=True,
        )

    is_public = None if (is_remote and visibility is None and not team_list) else (effective_visibility == "public")

    def _norm_rel(raw: str) -> str:
        cleaned = raw.strip().replace("\\", "/")
        while True:
            if cleaned.startswith("./"):
                cleaned = cleaned[2:]
            elif cleaned.startswith("/"):
                cleaned = cleaned[1:]
            else:
                break
        return cleaned

    effective_primary: str | None = None
    if primary is not None and primary.strip():
        norm_p = _norm_rel(primary)
        primary_basename = Path(primary.strip()).name
        if is_remote:
            matched_idx: int | None = None
            for idx, fd in enumerate(files_data):
                fd_path = _norm_rel(str(fd.get("path") or fd.get("filename") or ""))
                if fd_path == norm_p:
                    matched_idx = idx
                    break
            if matched_idx is None:
                name_matches = [
                    idx
                    for idx, fd in enumerate(files_data)
                    if str(fd.get("filename") or "") == primary_basename
                ]
                if len(name_matches) == 1:
                    matched_idx = name_matches[0]
            if matched_idx is None:
                click.echo(f"Error: Primary file not found in entry files: {primary}", err=True)
                sys.exit(1)
            files_data[matched_idx]["is_primary"] = True
        else:
            if not dirs_data and files_data:
                if any(
                    _norm_rel(str(fd.get("path") or fd.get("filename") or "")) == norm_p
                    for fd in files_data
                ):
                    effective_primary = norm_p
                elif any(str(fd.get("filename") or "") == primary_basename for fd in files_data):
                    effective_primary = primary_basename
                else:
                    effective_primary = primary.strip()
            else:
                effective_primary = primary.strip()

    try:
        create_kwargs: dict[str, Any] = {}
        if is_remote:
            if len(team_list) > 1:
                create_kwargs["team_ids"] = team_list
            elif len(team_list) == 1:
                create_kwargs["team_id"] = team_list[0]
            else:
                create_kwargs["team_id"] = None
        else:
            if len(team_list) > 1:
                create_kwargs["team_ids"] = team_list
            elif len(team_list) == 1:
                create_kwargs["team_id"] = team_list[0]
            else:
                create_kwargs["team_id"] = None
            if effective_primary is not None:
                create_kwargs["primary_path"] = effective_primary
            if team_list and local_user is not None:
                # Team create requires owner attribution so membership/ownership
                # checks apply; non-team local create keeps legacy owner_id=NULL
                # behavior (P2 §3.4 — --user alone does not re-attribute).
                create_kwargs["current_user_id"] = local_user.id
        create_result = backend.create_entry(
            summary=summary,
            slug=slug,
            tags=list(tag),
            files_data=files_data if files_data else None,
            dirs_data=dirs_data if dirs_data else None,
            expires_in=expires_in,
            is_public=is_public,
            **create_kwargs,
        )
        result = create_result if _is_remote_mode(backend) else create_result[0]

        if json_output:
            click.echo(
                json.dumps(
                    {
                        "id": result.id,
                        "slug": result.slug,
                        "url": result.url,
                        "created_at": utc_iso_z(result.created_at),
                        "file_count": len(result.files),
                    },
                    indent=2,
                )
            )
        else:
            click.echo(f"✓ Created entry: {result.slug}")
            click.echo(f"  URL: {result.url}")
            click.echo(f"  Files: {len(result.files)}")
            if result.files:
                for f in result.files:
                    click.echo(f"    - {f.path or f.filename}")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@click.command()
@click.argument("slug")
@click.option(
    "--remote-url", "-r", default=None, help="Remote server URL (e.g., https://example.com)"
)
@click.option("--json-output", "-j", is_flag=True, help="Output as JSON")
def get(slug: str, remote_url: str | None, json_output: bool) -> None:
    """Get entry details by slug.

    Examples:
        recteon get my-entry
        recteon get my-entry --json
        recteon get my-entry --remote-url https://example.com
    """
    config = RecteonConfig()

    # Get backend (local EntryService or remote RecteonClient)
    backend = _get_backend(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)

    # Show remote mode indicator (only in non-JSON mode)
    if is_remote and not json_output:
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")

    try:
        entry = backend.get_entry(slug)

        if json_output:
            click.echo(
                json.dumps(
                    {
                        "id": entry.id,
                        "slug": entry.slug,
                        "summary": entry.summary,
                        "status": entry.status,
                        "tags": entry.tags,
                        "files": [
                            {
                                "id": f.id,
                                "path": f.path,
                                "filename": f.filename,
                                "language": f.language,
                                "is_primary": getattr(f, "is_primary", False),
                                "size": f.size,
                            }
                            for f in entry.files
                        ],
                        "created_at": utc_iso_z(entry.created_at),
                        "updated_at": utc_iso_z(entry.updated_at),
                    },
                    indent=2,
                )
            )
        else:
            click.echo(f"Entry: {entry.slug}")
            click.echo(f"Summary: {entry.summary}")
            click.echo(f"Status: {entry.status}")
            if entry.tags:
                click.echo(f"Tags: {', '.join(entry.tags)}")
            click.echo(f"Files: {len(entry.files)}")
            for f in entry.files:
                lang_info = f" ({f.language})" if f.language else ""
                click.echo(f"  - {f.path or f.filename}{lang_info} - {f.size} bytes")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@click.command(name="list")
@click.option("--query", "-q", help="Search query (FTS5 search)")
@click.option("--tag", "-t", multiple=True, help="Filter by tag")
@click.option("--status", "-s", help="Filter by status")
@click.option("--page", "-p", default=1, type=int, help="Page number")
@click.option("--per-page", default=20, type=int, help="Items per page")
@click.option(
    "--remote-url", "-r", default=None, help="Remote server URL (e.g., https://example.com)"
)
@click.option("--json-output", "-j", is_flag=True, help="Output as JSON")
@click.option("--team", default=None, help="Team slug to filter by")
@click.option("--user", "-u", default=None, help="Username (required in local mode when --team is used)")
def list_entries(
    query: str | None,
    tag: tuple[str, ...],
    status: str | None,
    page: int,
    per_page: int,
    remote_url: str | None,
    json_output: bool,
    team: str | None,
    user: str | None,
) -> None:
    """List entries with optional filters.

    Examples:
        recteon list
        recteon list -q "python"
        recteon list -t cli -t python
        recteon list --status active
        recteon list --team proj-a --user alice
        recteon list --remote-url https://example.com
    """
    config = RecteonConfig()

    # Get backend (local EntryService or remote RecteonClient)
    backend = _get_backend(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)

    # Show remote mode indicator (only in non-JSON mode)
    if is_remote and not json_output:
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")

    if team and not is_remote and not user:
        click.echo(
            "Error: --user <username> is required in local mode when --team is used",
            err=True,
        )
        sys.exit(1)

    try:
        tag_list = list(tag) if tag else None
        list_kwargs: dict[str, Any] = {}
        if team is not None:
            list_kwargs["team"] = team
        if not is_remote and user:
            list_kwargs["current_user_id"] = _resolve_user_local(config, user).id
        result = backend.list_entries(
            q=query,
            tags=tag_list,
            status=status,
            page=page,
            per_page=per_page,
            **list_kwargs,
        )

        # Handle both local (EntryListResponse) and remote (dict) results
        if is_remote:
            items = result.get("items", [])
            total = result.get("total", 0)
            page_num = result.get("page", page)
            per_page_num = result.get("per_page", per_page)
        else:
            items = result.items
            total = result.total
            page_num = result.page
            per_page_num = result.per_page

        if json_output:
            click.echo(
                json.dumps(
                    {
                        "items": [
                            {
                                "id": item.get("id") if isinstance(item, dict) else item.id,
                                "slug": item.get("slug") if isinstance(item, dict) else item.slug,
                                "summary": item.get("summary")
                                if isinstance(item, dict)
                                else item.summary,
                                "tags": item.get("tags") if isinstance(item, dict) else item.tags,
                                "status": item.get("status")
                                if isinstance(item, dict)
                                else item.status,
                                "file_count": item.get("file_count")
                                if isinstance(item, dict)
                                else item.file_count,
                                "created_at": (
                                    item.get("created_at")
                                    if isinstance(item, dict)
                                    else utc_iso_z(item.created_at)
                                ),
                                "updated_at": (
                                    item.get("updated_at")
                                    if isinstance(item, dict)
                                    else utc_iso_z(item.updated_at)
                                ),
                            }
                            for item in items
                        ],
                        "total": total,
                        "page": page_num,
                        "per_page": per_page_num,
                    },
                    indent=2,
                )
            )
        else:
            click.echo(f"Entries ({total} total, page {page_num}):")
            click.echo()
            for item in items:
                item_slug = item.get("slug") if isinstance(item, dict) else item.slug
                item_summary = item.get("summary") if isinstance(item, dict) else item.summary
                item_tags = item.get("tags") if isinstance(item, dict) else item.tags
                item_file_count = (
                    item.get("file_count") if isinstance(item, dict) else item.file_count
                )
                item_status = item.get("status") if isinstance(item, dict) else item.status

                tags_str = f" [{', '.join(item_tags)}]" if item_tags else ""
                click.echo(f"  {item_slug}{tags_str}")
                click.echo(f"    {item_summary[:60]}{'...' if len(item_summary) > 60 else ''}")
                click.echo(f"    {item_file_count} files | {item_status}")
                click.echo()

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


TEAMS_EXAMPLES = """
Examples:

  recteon teams --user alice                List alice's teams (owned + joined)
  recteon teams --user alice --json         JSON: {owned: [...], joined: [...]}
  recteon teams --remote-url https://...    Remote mode teams (configured identity)
"""


@click.command(name="teams", epilog=TEAMS_EXAMPLES)
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.option("--user", "-u", default=None, help="Username (required in local mode)")
@click.option("--json", "-j", "json_output", is_flag=True, help="Output as JSON")
def teams_cmd(remote_url: str | None, user: str | None, json_output: bool) -> None:
    """List owned + joined team partitions for the current user."""
    from recteon.services.team_service import TeamService

    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)

    if _is_remote_mode(backend):
        if not json_output:
            click.echo(f"→ Remote mode: {remote_url or config.remote.url}")
        try:
            result = backend.list_teams()
        except RecteonError as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
        owned = result.get("owned", [])
        joined = result.get("joined", [])
    else:
        if not user:
            click.echo("Error: --user <username> is required in local mode", err=True)
            sys.exit(1)
        db_user = _resolve_user_local(config, user)
        engine = init_db(config.db_path, run_migrations=True)
        team_service = TeamService(engine=engine)
        result = team_service.list_teams(db_user.id)
        owned = result.owned
        joined = result.joined

    if json_output:
        click.echo(
            json.dumps(
                {
                    "owned": [
                        {"slug": t.get("slug") if isinstance(t, dict) else t.slug,
                         "name": t.get("name") if isinstance(t, dict) else t.name}
                        for t in owned
                    ],
                    "joined": [
                        {"slug": t.get("slug") if isinstance(t, dict) else t.slug,
                         "name": t.get("name") if isinstance(t, dict) else t.name}
                        for t in joined
                    ],
                },
                indent=2,
            )
        )
        return

    click.echo("Owned:")
    if owned:
        for t in owned:
            slug = t.get("slug") if isinstance(t, dict) else t.slug
            name = t.get("name") if isinstance(t, dict) else t.name
            click.echo(f"  {slug}  ({name})")
    else:
        click.echo("  (none)")
    click.echo()
    click.echo("Joined:")
    if joined:
        for t in joined:
            slug = t.get("slug") if isinstance(t, dict) else t.slug
            name = t.get("name") if isinstance(t, dict) else t.name
            click.echo(f"  {slug}  ({name})")
    else:
        click.echo("  (none)")


@click.command()
@click.argument("slug")
@click.option(
    "--remote-url", "-r", default=None, help="Remote server URL (e.g., https://example.com)"
)
@click.confirmation_option(prompt="Are you sure you want to delete this entry?")
def delete(slug: str, remote_url: str | None) -> None:
    """Delete an entry by slug.

    Examples:
        recteon delete my-entry
        recteon delete my-entry --yes  # Skip confirmation
        recteon delete my-entry --remote-url https://example.com
    """
    config = RecteonConfig()

    # Get backend (local EntryService or remote RecteonClient)
    backend = _get_backend(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)

    # Show remote mode indicator
    if is_remote:
        click.echo(f"→ Remote mode: {config.remote.url or remote_url}")

    try:
        if is_remote:
            backend.delete_entry(slug)
        else:
            # Local mode: CLI operates as admin, bypass auth checks
            backend.delete_entry(slug, current_user_id=None, is_api_key_auth=True, allow_local=True)
        click.echo(f"✓ Deleted entry: {slug}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
