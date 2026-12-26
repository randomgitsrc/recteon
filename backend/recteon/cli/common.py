"""Shared CLI helpers for backend selection, OAuth, file scanning, and local services."""

# contract: G11-C5

import os
import sys
from pathlib import Path
from typing import Any

import click
from sqlmodel import Session, select

from recteon.client import RecteonClient
from recteon.config import RecteonConfig
from recteon.database import check_schema, init_db
from recteon.models import User
from recteon.services.admin_service import AdminService
from recteon.services.apikey_service import ApiKeyService
from recteon.services.entry_service import EntryService
from recteon.storage import StorageManager


def _cli_attr(name: str, default: Any) -> Any:
    """Resolve an attribute via recteon.cli so tests can patch recteon.cli.<name>."""
    pkg = sys.modules.get("recteon.cli")
    if pkg is not None and hasattr(pkg, name):
        return getattr(pkg, name)
    return default


def _get_backend(
    config: RecteonConfig,
    cli_remote_url: str | None = None,
) -> EntryService | RecteonClient:
    """Get backend for CLI operations.

    Returns RecteonClient for remote mode, EntryService for local mode.

    Priority:
    1. CLI --remote-url argument (empty string = explicit local mode)
    2. Environment variable RECTEON_REMOTE__URL
    3. Config file remote.url
    4. Local mode (default)
    """
    # Priority 1: CLI argument
    if cli_remote_url is not None:
        remote_url = cli_remote_url
    # Priority 2: Environment variable (empty string = explicit local mode)
    elif "RECTEON_REMOTE__URL" in os.environ:
        remote_url = os.environ["RECTEON_REMOTE__URL"]
    # Priority 3: Config file
    else:
        remote_url = config.remote.url

    # Empty string = explicit disable
    if remote_url:
        client_cls = _cli_attr("RecteonClient", RecteonClient)
        return client_cls(
            base_url=remote_url,
            api_key=config.remote.api_key,
            token=config.remote.token,
            timeout=config.remote.timeout,
            verify_ssl=config.remote.verify_ssl,
        )

    # Local mode
    engine = init_db(config.db_path, run_migrations=True)
    check_schema(engine)
    storage = StorageManager(config=config)
    return EntryService(engine=engine, storage=storage, config=config)


def _is_remote_mode(backend: EntryService | RecteonClient) -> bool:
    """Check if backend is remote RecteonClient."""
    client_cls = _cli_attr("RecteonClient", RecteonClient)
    if isinstance(client_cls, type) and isinstance(backend, client_cls):
        return True
    return isinstance(backend, RecteonClient)


def _is_public_remote_url(url: str) -> bool:
    """Return True if URL targets a public (non-loopback, non-private) remote host."""
    import ipaddress
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            return False
    except ValueError:
        pass
    return True


def _on_oauth_browser_url(auth_url: str) -> None:
    """Hook for opening or notifying the OAuth login URL (monkeypatchable in tests)."""
    import webbrowser

    webbrowser.open(auth_url)


def _run_browser_oauth_login(
    remote_url: str,
    provider: str,
    no_browser: bool = False,
    timeout: int = 120,
) -> dict[str, str]:
    """Start a localhost ephemeral callback server and wait for browser OAuth token callback."""
    import hmac
    import secrets
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlencode, urlparse

    expected_state = secrets.token_urlsafe(24)
    done_event = threading.Event()
    result_holder: dict[str, str] = {}

    class _CallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return

            qs = parse_qs(parsed.query)
            state = (qs.get("state") or [""])[0].strip()
            token = (qs.get("token") or qs.get("access_token") or [""])[0].strip()
            username = (qs.get("username") or [""])[0].strip()

            if not token or not state or not hmac.compare_digest(state, expected_state):
                body = b"<html><body><h2>Recteon CLI Login Failed</h2><p>Invalid or mismatched OAuth state.</p></body></html>"
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            result_holder["access_token"] = token
            if username:
                result_holder["username"] = username
            body = b"<html><body><h2>Recteon CLI Login Successful</h2><p>You may close this tab and return to your terminal.</p></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            done_event.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    callback_url = f"http://127.0.0.1:{port}/callback"
    auth_url = (
        f"{remote_url.rstrip('/')}/api/v1/auth/oauth/{provider.lower()}/login"
        f"?{urlencode({'cli_callback': callback_url, 'cli_state': expected_state})}"
    )

    server_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    server_thread.start()
    try:
        click.echo(f"Open this URL in your browser to authenticate ({provider}):")
        click.echo(f"  {auth_url}")
        if not no_browser:
            import contextlib

            with contextlib.suppress(Exception):
                _cli_attr("_on_oauth_browser_url", _on_oauth_browser_url)(auth_url)
        else:
            # Allow test hooks to observe URL even with --no-browser
            hook = _cli_attr("_on_oauth_browser_url", _on_oauth_browser_url)
            if hook is not _on_oauth_browser_url or hook.__module__ != __name__:
                hook(auth_url)

        if not done_event.wait(timeout=max(1, timeout)):
            raise TimeoutError(f"OAuth browser login timed out after {timeout}s")
        return result_holder
    finally:
        server.shutdown()
        server.server_close()


def _read_file_entry(file_path: Path, rel_path: str) -> dict[str, Any]:
    """Read raw file bytes losslessly for local or remote entry creation.

    Preserves exact CRLF, GBK/non-UTF-8 bytes, and binary content without
    lossy decoding or universal-newline conversion.
    """
    import base64

    from recteon.language import is_binary_content

    raw_bytes = file_path.read_bytes()
    if is_binary_content(raw_bytes):
        return {
            "path": rel_path,
            "filename": file_path.name,
            "content_base64": base64.b64encode(raw_bytes).decode("ascii"),
        }
    return {
        "path": rel_path,
        "filename": file_path.name,
        "content": raw_bytes.decode("utf-8"),
    }


def _emit_skipped_items_warning(skipped_items: list[str]) -> None:
    """Emit a consistent stderr warning when directory scanning skips items."""
    if not skipped_items:
        return
    click.echo(
        f"⚠ Warning: Skipped {len(skipped_items)} item(s) during directory scan: "
        + ", ".join(skipped_items[:10])
        + (" ..." if len(skipped_items) > 10 else ""),
        err=True,
    )


def _scan_directory_local(base_path: Path, ignored_dirs: set[str]) -> list[dict[str, Any]]:
    """Recursively scan directory and return byte-faithful files_data for remote upload.

    Enforces identical dotfile/ignored_dir/symlink/symlink-dir/hardlink filtering
    as local FileService and emits explicit stderr warnings whenever items are skipped.
    """
    files_data: list[dict[str, Any]] = []
    skipped_items: list[str] = []

    for root, dirs, filenames in os.walk(base_path, followlinks=False):
        root_path = Path(root)
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            d_path = root_path / d
            rel_dir = d_path.relative_to(base_path).as_posix()
            if d_path.is_symlink():
                skipped_items.append(f"{rel_dir}/ (symlink directory)")
                continue
            if d in ignored_dirs or d.startswith("."):
                skipped_items.append(f"{rel_dir}/")
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for name in sorted(filenames):
            file_path = root_path / name
            rel_path = file_path.relative_to(base_path).as_posix()
            if name.startswith("."):
                skipped_items.append(f"{rel_path} (dotfile)")
                continue
            if file_path.is_symlink():
                skipped_items.append(f"{rel_path} (symlink)")
                continue
            try:
                st = file_path.lstat()
            except OSError as exc:
                skipped_items.append(f"{rel_path} ({exc})")
                continue
            if st.st_nlink > 1:
                skipped_items.append(f"{rel_path} (hardlink)")
                continue
            try:
                files_data.append(_read_file_entry(file_path, rel_path))
            except OSError as exc:
                skipped_items.append(f"{rel_path} ({exc})")

    _emit_skipped_items_warning(skipped_items)
    return files_data


def _resolve_user_local(config: RecteonConfig, username: str) -> "User":
    """Local mode: resolve username → User. Exits with error if not found."""
    engine = init_db(config.db_path, run_migrations=True)
    check_schema(engine)
    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == username)).first()
        if not user:
            click.echo(f"Error: User '{username}' not found", err=True)
            sys.exit(1)
        return user


def _get_apikey_service_local(config: RecteonConfig) -> ApiKeyService:
    """Local mode: return ApiKeyService instance."""
    engine = init_db(config.db_path)
    check_schema(engine)
    return ApiKeyService(engine=engine)


def _get_admin_service(
    config: RecteonConfig, cli_remote_url: str | None = None
) -> AdminService | RecteonClient:
    if cli_remote_url is not None:
        remote_url = cli_remote_url
    elif "RECTEON_REMOTE__URL" in os.environ:
        remote_url = os.environ["RECTEON_REMOTE__URL"]
    else:
        remote_url = config.remote.url

    if remote_url:
        client_cls = _cli_attr("RecteonClient", RecteonClient)
        return client_cls(
            base_url=remote_url,
            api_key=config.remote.api_key,
            token=config.remote.token,
            timeout=config.remote.timeout,
            verify_ssl=config.remote.verify_ssl,
        )

    engine = init_db(config.db_path)
    check_schema(engine)
    storage = StorageManager(config=config)
    return AdminService(engine=engine, storage=storage, config=config)
