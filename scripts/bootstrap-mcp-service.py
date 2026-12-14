#!/usr/bin/env python3
"""Idempotent bootstrap CLI for the dedicated non-admin `mcp-service` account.

Creates (or verifies) a dedicated non-admin service user (`is_admin=False`,
zero entries, zero teams) and provisions an unrestricted `rc_live_` API key
for `@recteon/mcp-server` to call `/api/v1/auth/oauth/introspect` and
`/api/v1/auth/oauth/exchange`.

Safe to run repeatedly:
  - First run creates the `mcp-service` user (if missing) and issues the API key.
  - Subsequent runs verify the non-admin / zero-entries / zero-teams invariants
    and exit 0 without creating duplicate users or duplicate API keys.
  - Pass `--rotate` to revoke the existing named service key and issue a new one.

Works both standalone against a local DB and piped into `docker exec`:
  python3 scripts/bootstrap-mcp-service.py --db-path /data/recteon.db
  docker compose ... exec -T recteon python3 - --print-key-only < scripts/bootstrap-mcp-service.py
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from pathlib import Path
from typing import Any


def _ensure_backend_on_path() -> None:
    try:
        import recteon  # noqa: F401
        return
    except ImportError:
        pass

    file_attr = globals().get("__file__")
    if file_attr and file_attr != "<stdin>":
        backend_dir = Path(file_attr).resolve().parent.parent / "backend"
        if backend_dir.is_dir():
            sys.path.insert(0, str(backend_dir))


def bootstrap_mcp_service(
    *,
    db_path: Path | None = None,
    username: str = "mcp-service",
    key_name: str = "mcp-service-introspect",
    rotate: bool = False,
) -> dict[str, Any]:
    """Idempotently provision the non-admin `mcp-service` user and API key."""
    _ensure_backend_on_path()

    from sqlalchemy import func
    from sqlmodel import Session, select

    from recteon.auth import hash_password
    from recteon.config import RecteonConfig
    from recteon.database import init_db
    from recteon.models import ApiKey, Entry, TeamMember, User
    from recteon.services.apikey_service import ApiKeyService

    resolved_db = db_path if db_path is not None else RecteonConfig().db_path
    resolved_db.parent.mkdir(parents=True, exist_ok=True)
    engine = init_db(resolved_db, run_migrations=False)

    created_user = False
    created_key = False
    api_key_plaintext: str | None = None

    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == username)).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(secrets.token_urlsafe(32)),
                display_name="MCP Service Account",
                is_active=True,
                is_admin=False,
            )
            session.add(user)
            session.commit()
            session.refresh(user)
            created_user = True
        else:
            if user.is_admin:
                raise RuntimeError(
                    f"Refusing to use admin account '{username}' as mcp-service "
                    "(dedicated non-admin user with is_admin=False is required)."
                )
            if not user.is_active:
                raise RuntimeError(
                    f"Service account '{username}' exists but is inactive."
                )

        assert user.id is not None
        user_id = int(user.id)

        entries_count = int(
            session.exec(
                select(func.count()).select_from(Entry).where(Entry.owner_id == user_id)
            ).one()
        )
        teams_count = int(
            session.exec(
                select(func.count()).select_from(TeamMember).where(TeamMember.user_id == user_id)
            ).one()
        )
        if entries_count != 0 or teams_count != 0:
            raise RuntimeError(
                f"Service account '{username}' must have 0 entries and 0 teams "
                f"(found entries={entries_count}, teams={teams_count})."
            )

        existing_key = session.exec(
            select(ApiKey).where(ApiKey.user_id == user_id, ApiKey.name == key_name)
        ).first()

        if existing_key is not None and rotate:
            session.delete(existing_key)
            session.commit()
            existing_key = None

        key_prefix = "" if existing_key is None else existing_key.key_prefix

    if existing_key is None:
        svc = ApiKeyService(engine=engine)
        # First-party /introspect and /exchange require an unrestricted rc_live_ key
        # (scopes=None) bound to a dedicated non-admin service user.
        created = svc.create_api_key(user_id=user_id, name=key_name, scopes=None)
        api_key_plaintext = created.key
        key_prefix = created.key_prefix
        created_key = True

    return {
        "username": username,
        "user_id": user_id,
        "is_admin": False,
        "entries_count": entries_count,
        "teams_count": teams_count,
        "key_name": key_name,
        "key_prefix": key_prefix,
        "created_user": created_user,
        "created_key": created_key,
        "api_key": api_key_plaintext,
        "db_path": str(resolved_db),
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Idempotently provision dedicated non-admin mcp-service user and API key."
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Path to Recteon SQLite database (defaults to RecteonConfig().db_path).",
    )
    parser.add_argument(
        "--username",
        default="mcp-service",
        help="Dedicated non-admin service username (default: mcp-service).",
    )
    parser.add_argument(
        "--key-name",
        default="mcp-service-introspect",
        help="API key name for MCP introspection/exchange (default: mcp-service-introspect).",
    )
    parser.add_argument(
        "--rotate",
        action="store_true",
        help="Revoke existing key with --key-name and issue a new rc_live_ key.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit machine-readable JSON output.",
    )
    parser.add_argument(
        "--print-key-only",
        action="store_true",
        help="Print only the newly generated rc_live_ API key (useful for shell capture).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        result = bootstrap_mcp_service(
            db_path=args.db_path,
            username=args.username,
            key_name=args.key_name,
            rotate=args.rotate,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps(result))
    elif args.print_key_only:
        if result["api_key"]:
            print(result["api_key"])
        else:
            print(
                f"ERROR: Key '{result['key_name']}' already exists (prefix={result['key_prefix']}); "
                "pass --rotate to issue a new key.",
                file=sys.stderr,
            )
            return 2
    else:
        status_user = "created" if result["created_user"] else "existing"
        if result["created_key"]:
            print(
                f"User '{result['username']}' ({status_user}, is_admin=False, "
                f"entries=0, teams=0) -> created API key '{result['key_name']}':"
            )
            print(f"MCP_INTROSPECTION_API_KEY={result['api_key']}")
        else:
            print(
                f"User '{result['username']}' ({status_user}, is_admin=False, "
                f"entries=0, teams=0) already has active API key '{result['key_name']}' "
                f"(prefix={result['key_prefix']}). Pass --rotate to issue a new key."
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
