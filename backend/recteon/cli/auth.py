"""CLI commands for user management, login, identity, and API keys."""

# contract: G11-C5

import re
import sys
from datetime import datetime, timezone

import click
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from recteon.client import RecteonClient
from recteon.config import RecteonConfig
from recteon.database import check_schema, init_db
from recteon.models import User
from recteon.services.admin_service import AdminService
from recteon.storage import StorageManager

from .common import (
    _get_apikey_service_local,
    _get_backend,
    _is_remote_mode,
    _resolve_user_local,
    _run_browser_oauth_login,
)


def register_auth_commands(cli: click.Group) -> None:
    """Register user, login, whoami, and apikey commands on the root CLI group."""
    cli.add_command(user_cmd)
    cli.add_command(login)
    cli.add_command(whoami)
    cli.add_command(apikey_cmd)


@click.group(name="user")
def user_cmd():
    """Manage Recteon users.

    Examples:
        recteon user create alice       # Create user (interactive password)
        recteon user create bob -p pass # Create user with password
        recteon user list               # List users
    """
    pass


@user_cmd.command(name="create")
@click.argument("username")
@click.option("--password", "-p", default=None, help="User password (interactive if not provided)")
@click.option("--admin", is_flag=True, default=False, help="Create as admin user")
def user_create(username: str, password: str | None, admin: bool) -> None:
    """Create a new user (local database only).

    First user is always allowed. Creates user directly in local database.
    """
    from recteon.auth import hash_password
    from recteon.models import RESERVED_USERNAMES

    # Validate username
    if username.lower() in RESERVED_USERNAMES:
        click.echo(f"Error: Username '{username}' is reserved", err=True)
        sys.exit(1)
    if len(username) < 3 or len(username) > 32:
        click.echo("Error: Username must be 3-32 characters", err=True)
        sys.exit(1)
    if not re.match(r"^[a-zA-Z0-9_-]+$", username):
        click.echo(
            "Error: Username must contain only letters, digits, underscores, and hyphens", err=True
        )
        sys.exit(1)

    # Get password
    if password is None:
        password = click.prompt("Password", hide_input=True)
        confirm = click.prompt("Confirm password", hide_input=True)
        if password != confirm:
            click.echo("Error: Passwords do not match", err=True)
            sys.exit(1)

    if len(password) < 8:
        click.echo("Error: Password must be at least 8 characters", err=True)
        sys.exit(1)

    config = RecteonConfig()
    config.ensure_directories()
    engine = init_db(config.db_path)
    check_schema(engine)

    password_hash = hash_password(password)
    # First user is automatically admin
    with Session(engine) as session:
        is_first = session.exec(select(User)).first() is None
    is_admin = admin or is_first

    from recteon.database import allocate_monotonic_id

    try:
        with Session(engine) as session:
            user = User(
                id=allocate_monotonic_id(session, "users"),
                username=username,
                password_hash=password_hash,
                is_admin=is_admin,
            )
            session.add(user)
            session.commit()
            session.refresh(user)
        admin_label = " [admin]" if is_admin else ""
        click.echo(f"✓ Created user: {username} (id={user.id}){admin_label}")
    except IntegrityError:
        click.echo(f"Error: Username '{username}' already exists", err=True)
        sys.exit(1)


@user_cmd.command(name="list")
def user_list() -> None:
    """List all users (local database only)."""
    config = RecteonConfig()
    engine = init_db(config.db_path)
    check_schema(engine)

    with Session(engine) as session:
        users = session.exec(select(User)).all()

    if not users:
        click.echo("No users found")
        return

    click.echo(f"Users ({len(users)}):")
    for u in users:
        flags = []
        if u.is_admin:
            flags.append("admin")
        if not u.is_active:
            flags.append("disabled")
        status = ", ".join(flags) if flags else "active"
        click.echo(f"  {u.username} (id={u.id}) [{status}]")


@user_cmd.command(name="promote")
@click.argument("username")
def user_promote(username: str) -> None:
    """Promote user to admin."""
    config = RecteonConfig()
    engine = init_db(config.db_path)
    check_schema(engine)

    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == username)).first()
        if not user:
            click.echo(f"Error: User '{username}' not found", err=True)
            sys.exit(1)
        if user.is_admin:
            click.echo(f"User '{username}' is already admin")
            return
        user.is_admin = True
        session.add(user)
        session.commit()
    click.echo(f"✓ Promoted {username} to admin")


@user_cmd.command(name="demote")
@click.argument("username")
def user_demote(username: str) -> None:
    """Demote user from admin."""
    from sqlalchemy import func as sa_func

    config = RecteonConfig()
    engine = init_db(config.db_path)
    check_schema(engine)

    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == username)).first()
        if not user:
            click.echo(f"Error: User '{username}' not found", err=True)
            sys.exit(1)
        if not user.is_admin:
            click.echo(f"User '{username}' is not admin")
            return
        if user.is_admin and user.is_active:
            count = session.exec(
                select(sa_func.count()).where(
                    User.is_admin.is_(True), User.is_active.is_(True)
                )
            ).one()
            if count <= 1:
                click.echo("Error: cannot demote the last active admin", err=True)
                sys.exit(1)
        user.is_admin = False
        session.add(user)
        session.commit()
    click.echo(f"✓ Demoted {username} from admin")


@user_cmd.command(name="disable")
@click.argument("username")
@click.option("--reason", "-r", default=None, help="Disable reason")
def user_disable(username: str, reason: str | None) -> None:
    """Disable a user (cannot login while disabled)."""
    from sqlalchemy import func as sa_func

    config = RecteonConfig()
    engine = init_db(config.db_path)
    check_schema(engine)

    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == username)).first()
        if not user:
            click.echo(f"Error: User '{username}' not found", err=True)
            sys.exit(1)
        if not user.is_active:
            click.echo(f"User '{username}' is already disabled")
            return
        if user.is_admin and user.is_active:
            count = session.exec(
                select(sa_func.count()).where(
                    User.is_admin.is_(True), User.is_active.is_(True)
                )
            ).one()
            if count <= 1:
                click.echo("Error: cannot disable the last active admin", err=True)
                sys.exit(1)
        user.is_active = False
        user.disabled_at = datetime.now(timezone.utc).replace(tzinfo=None)
        user.disabled_by = None
        user.disabled_reason = reason
        session.add(user)
        session.commit()
    click.echo(f"✓ Disabled {username}")


@user_cmd.command(name="enable")
@click.argument("username")
def user_enable(username: str) -> None:
    """Enable a disabled user."""
    config = RecteonConfig()
    engine = init_db(config.db_path)
    check_schema(engine)

    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == username)).first()
        if not user:
            click.echo(f"Error: User '{username}' not found", err=True)
            sys.exit(1)
        if user.is_active:
            click.echo(f"User '{username}' is already active")
            return
        user.is_active = True
        user.disabled_at = None
        user.disabled_by = None
        user.disabled_reason = None
        session.add(user)
        session.commit()
    click.echo(f"✓ Enabled {username}")


@user_cmd.command(name="delete")
@click.argument("username")
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.confirmation_option(prompt="Are you sure you want to delete this user?")
def user_delete(username: str, remote_url: str | None) -> None:
    """Delete a user and all their data."""
    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)

    if is_remote:
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")
        try:
            users = backend.list_users(username=username)
            if not users:
                click.echo(f"Error: User '{username}' not found", err=True)
                sys.exit(1)
            user_id = users[0]["id"]
            backend.delete_user(user_id)
            click.echo(f"✓ Deleted user: {username}")
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
    else:
        config.ensure_directories()
        engine = init_db(config.db_path)
        check_schema(engine)
        storage = StorageManager(config=config)
        admin_svc = AdminService(engine=engine, storage=storage, config=config)

        with Session(engine) as session:
            user = session.exec(select(User).where(User.username == username)).first()
            if not user:
                click.echo(f"Error: User '{username}' not found", err=True)
                sys.exit(1)
            user_id = user.id

        try:
            admin_svc.delete_user(user_id=user_id, current_user_id=-1)
            click.echo(f"✓ Deleted user: {username}")
        except ValueError as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)


@user_cmd.command(name="reset-password")
@click.argument("username")
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
def user_reset_password(username: str, remote_url: str | None) -> None:
    """Reset a user's password."""
    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)

    if is_remote:
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")
        try:
            users = backend.list_users(username=username)
            if not users:
                click.echo(f"Error: User '{username}' not found", err=True)
                sys.exit(1)
            user_id = users[0]["id"]
            new_password = click.prompt("New password", hide_input=True)
            confirm = click.prompt("Confirm new password", hide_input=True)
            if new_password != confirm:
                click.echo("Error: Passwords do not match", err=True)
                sys.exit(1)
            if len(new_password) < 8:
                click.echo("Error: Password must be at least 8 characters", err=True)
                sys.exit(1)
            result = backend.reset_user_password(user_id, new_password)
            click.echo(f"✓ Password reset for {username}")
            if "new_password" in result:
                click.echo(f"  New password: {result['new_password']}")
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
    else:
        config.ensure_directories()
        engine = init_db(config.db_path)
        check_schema(engine)
        storage = StorageManager(config=config)
        admin_svc = AdminService(engine=engine, storage=storage, config=config)

        with Session(engine) as session:
            user = session.exec(select(User).where(User.username == username)).first()
            if not user:
                click.echo(f"Error: User '{username}' not found", err=True)
                sys.exit(1)
            user_id = user.id

        new_password = click.prompt("New password", hide_input=True)
        confirm = click.prompt("Confirm new password", hide_input=True)
        if new_password != confirm:
            click.echo("Error: Passwords do not match", err=True)
            sys.exit(1)
        if len(new_password) < 8:
            click.echo("Error: Password must be at least 8 characters", err=True)
            sys.exit(1)
        admin_svc.reset_password(user_id=user_id, new_password=new_password)
        click.echo(f"✓ Password reset for {username}")


@user_cmd.command(name="change-password")
@click.option("--remote-url", "-r", default=None, help="Remote server URL (required)")
def user_change_password(remote_url: str | None) -> None:
    """Change your own password (remote mode only)."""
    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)
    is_remote = _is_remote_mode(backend)

    if not is_remote:
        click.echo("Error: change-password only supports remote mode", err=True)
        sys.exit(1)

    click.echo(f"→ Remote mode: {remote_url or config.remote.url}")

    old_password = click.prompt("Old password", hide_input=True)
    new_password = click.prompt("New password", hide_input=True)
    confirm = click.prompt("Confirm new password", hide_input=True)
    if new_password != confirm:
        click.echo("Error: Passwords do not match", err=True)
        sys.exit(1)
    if len(new_password) < 8:
        click.echo("Error: Password must be at least 8 characters", err=True)
        sys.exit(1)

    try:
        backend.change_password(old_password=old_password, new_password=new_password)
        click.echo("✓ Password changed")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@click.command()
@click.option(
    "--remote-url",
    "-r",
    default=None,
    help="Remote server URL (defaults to configured remote.url or https://hub.recteon.com when using --provider)",
)
@click.option("--username", "-u", default=None, help="Username (password login mode)")
@click.option("--password", "-p", default=None, help="Password (password login mode)")
@click.option(
    "--provider",
    type=click.Choice(["github", "google"], case_sensitive=False),
    default=None,
    help="Browser OAuth login provider (github or google)",
)
@click.option("--no-browser", is_flag=True, default=False, help="Print OAuth URL instead of opening browser")
@click.option("--timeout", default=120, type=int, help="OAuth callback timeout in seconds (default: 120)")
def login(
    remote_url: str | None,
    username: str | None,
    password: str | None,
    provider: str | None,
    no_browser: bool,
    timeout: int,
) -> None:
    """Login to a remote Recteon server via browser OAuth or username/password.

    Stores JWT token in ~/.recteon/config.yaml (0600 permissions) for subsequent remote CLI operations.
    """
    from recteon.config import load_config_file, save_config_file

    config_data = load_config_file()
    configured_url = (config_data.get("remote") or {}).get("url") or ""
    target_url = (remote_url or configured_url or ("https://hub.recteon.com" if provider else "")).strip()
    if not target_url:
        click.echo("Error: --remote-url is required (or pass --provider github/google for https://hub.recteon.com)", err=True)
        sys.exit(1)

    if provider:
        try:
            oauth_res = _run_browser_oauth_login(
                remote_url=target_url,
                provider=provider.lower(),
                no_browser=no_browser,
                timeout=timeout,
            )
            token = oauth_res["access_token"]
            if "remote" not in config_data or not isinstance(config_data["remote"], dict):
                config_data["remote"] = {}
            config_data["remote"]["url"] = target_url
            config_data["remote"]["token"] = token
            save_config_file(config_data)

            logged_user = oauth_res.get("username") or provider.lower()
            click.echo(f"✓ Logged in via {provider.lower()} as: {logged_user}")
            click.echo("  Credentials saved to ~/.recteon/config.yaml (0600)")
        except Exception as e:
            click.echo(f"Error: OAuth login failed - {e}", err=True)
            sys.exit(1)
        return

    if username is None:
        username = click.prompt("Username")
    if password is None:
        password = click.prompt("Password", hide_input=True)

    client = RecteonClient(base_url=target_url)

    try:
        result = client.login(username, password)
        token = result["access_token"]

        # Save token to config
        if "remote" not in config_data or not isinstance(config_data["remote"], dict):
            config_data["remote"] = {}
        config_data["remote"]["url"] = target_url
        config_data["remote"]["token"] = token
        save_config_file(config_data)

        user_info = result["user"]
        click.echo(f"✓ Logged in as: {user_info['username']}")
        click.echo("  Token saved to config")
        click.echo("  Tip: Use 'recteon apikey create <name>' to create an API key")
    except Exception as e:
        click.echo(f"Error: Login failed - {e}", err=True)
        sys.exit(1)


@click.command()
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
def whoami(remote_url: str | None) -> None:
    """Show current user info (remote mode only)."""
    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)

    if not _is_remote_mode(backend):
        click.echo("Error: whoami only supports remote mode", err=True)
        sys.exit(1)

    click.echo(f"→ Remote mode: {remote_url or config.remote.url}")

    try:
        info = backend.whoami()
        click.echo(f"Username:  {info.get('username', 'N/A')}")
        click.echo(f"Admin:     {'Yes' if info.get('is_admin') else 'No'}")
        click.echo(f"Created:   {info.get('created_at', 'N/A')}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


APIKEY_EXAMPLES = """
\b
Examples:

    recteon apikey create "CI Bot"

    recteon apikey create "Temp" --expires 30d

    recteon apikey list

    recteon apikey revoke 3

    recteon apikey cleanup
"""


@click.group(name="apikey", epilog=APIKEY_EXAMPLES)
def apikey_cmd():
    """Manage API keys."""
    pass


@apikey_cmd.command(name="create")
@click.argument("name")
@click.option("--expires", "-e", default=None, help="Expiration (e.g., '7d', '30d', '90d')")
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.option("--user", "-u", default=None, help="Username (required in local mode)")
def apikey_create(name: str, expires: str | None, remote_url: str | None, user: str | None) -> None:
    """Create a new API key.

    The full key is shown only once — save it securely.
    """
    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)

    if _is_remote_mode(backend):
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")
        try:
            result = backend.create_api_key(name=name, expires_in=expires)
            click.echo(f"✓ Created API key: {name}")
            click.echo(f"  Key: {result['key']}")
            click.echo(f"  Prefix: {result['key_prefix']}")
            click.echo(f"  Expires: {result['expires_at'] or 'Never'}")
            click.echo()
            click.echo("  ⚠ Save this key now — it won't be shown again!")
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
    else:
        if not user:
            click.echo("Error: --user <username> is required in local mode", err=True)
            sys.exit(1)
        db_user = _resolve_user_local(config, user)
        svc = _get_apikey_service_local(config)
        try:
            result = svc.create_api_key(user_id=db_user.id, name=name, expires_in=expires)
            click.echo(f"✓ Created API key: {name}")
            click.echo(f"  Key: {result.key}")
            click.echo(f"  Prefix: {result.key_prefix}")
            click.echo(f"  Expires: {result.expires_at or 'Never'}")
            click.echo()
            click.echo("  ⚠ Save this key now — it won't be shown again!")
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)


@apikey_cmd.command(name="list")
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.option("--user", "-u", default=None, help="Username (required in local mode)")
def apikey_list(remote_url: str | None, user: str | None) -> None:
    """List API keys."""
    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)

    if _is_remote_mode(backend):
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")
        try:
            result = backend.list_api_keys()
            items = result.get("items", [])
            if not items:
                click.echo("No API keys found")
                return
            click.echo(f"API Keys ({len(items)}):")
            click.echo()
            for k in items:
                expires = k.get("expires_at", "Never") or "Never"
                last_used = k.get("last_used_at", "Never") or "Never"
                click.echo(f"  [{k['id']}] {k['name']}")
                click.echo(f"      Prefix: {k['key_prefix']}")
                click.echo(f"      Expires: {expires}")
                click.echo(f"      Last used: {last_used}")
                click.echo(f"      Created: {k['created_at']}")
                click.echo()
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
    else:
        if not user:
            click.echo("Error: --user <username> is required in local mode", err=True)
            sys.exit(1)
        db_user = _resolve_user_local(config, user)
        svc = _get_apikey_service_local(config)
        try:
            items = svc.list_api_keys(user_id=db_user.id)
            if not items:
                click.echo("No API keys found")
                return
            click.echo(f"API Keys ({len(items)}):")
            click.echo()
            for k in items:
                click.echo(f"  [{k.id}] {k.name}")
                click.echo(f"      Prefix: {k.key_prefix}")
                click.echo(f"      Expires: {k.expires_at or 'Never'}")
                click.echo(f"      Created: {k.created_at}")
                click.echo()
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)


@apikey_cmd.command(name="revoke")
@click.argument("key_id", type=int)
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.option("--user", "-u", default=None, help="Username (required in local mode)")
@click.confirmation_option(prompt="Are you sure you want to revoke this API key?")
def apikey_revoke(key_id: int, remote_url: str | None, user: str | None) -> None:
    """Revoke an API key by ID."""
    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)

    if _is_remote_mode(backend):
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")
        try:
            backend.revoke_api_key(key_id)
            click.echo(f"✓ Revoked API key: {key_id}")
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
    else:
        if not user:
            click.echo("Error: --user <username> is required in local mode", err=True)
            sys.exit(1)
        db_user = _resolve_user_local(config, user)
        svc = _get_apikey_service_local(config)
        try:
            svc.revoke_api_key(key_id=key_id, user_id=db_user.id)
            click.echo(f"✓ Revoked API key: {key_id}")
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)


@apikey_cmd.command(name="cleanup")
@click.option("--remote-url", "-r", default=None, help="Remote server URL")
@click.option("--user", "-u", default=None, help="Username (required in local mode)")
def apikey_cleanup(remote_url: str | None, user: str | None) -> None:
    """Delete all expired API keys."""
    config = RecteonConfig()
    backend = _get_backend(config, cli_remote_url=remote_url)

    if _is_remote_mode(backend):
        click.echo(f"→ Remote mode: {remote_url or config.remote.url}")
        try:
            result = backend.cleanup_expired_keys()
            click.echo(f"✓ Cleaned up {result['deleted']} expired key(s)")
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
    else:
        if not user:
            click.echo("Error: --user <username> is required in local mode", err=True)
            sys.exit(1)
        db_user = _resolve_user_local(config, user)
        svc = _get_apikey_service_local(config)
        try:
            deleted = svc.cleanup_expired_keys(user_id=db_user.id)
            click.echo(f"✓ Cleaned up {deleted} expired key(s)")
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
