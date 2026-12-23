"""Authentication service for Recteon.

Provides JWT token management, password hashing, and FastAPI dependencies
for user authentication.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import bcrypt as _bcrypt
from fastapi import Depends, Request
from jose import JWTError, jwt
from sqlmodel import Session, select

from recteon.models import User
from recteon.security.credential import (
    SESSION_AUDIENCE,
    SESSION_FULL_SCOPES,
    SESSION_TOKEN_TYPE,
    Credential,
    CredentialKind,
    classify,
    ensure_first_party_request,
    has_presented_auth_material,
    is_external_token_kind,
    resolve_external_token,
)

logger = logging.getLogger(__name__)

JWT_ALGORITHM = "HS256"
BCRYPT_ROUNDS = 12
SECRET_KEY_FILE = Path.home() / ".recteon" / ".secret_key"


def _load_or_generate_secret_key(config_secret: str = "") -> str:
    """Load secret key from file, or generate and persist one.

    Priority:
    1. Explicit config/env var (if non-empty)
    2. Persistent file at ~/.recteon/.secret_key (0600 permissions)
    3. Auto-generate and persist
    """
    if config_secret:
        return config_secret

    if SECRET_KEY_FILE.exists():
        try:
            key = SECRET_KEY_FILE.read_text().strip()
            if key:
                return key
        except OSError:
            pass

    # Generate new key and persist with 0600 permissions
    key = secrets.token_urlsafe(32)
    SECRET_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)

    # Atomic write with O_CREAT | O_EXCL to prevent race conditions
    try:
        fd = os.open(
            str(SECRET_KEY_FILE),
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            0o600,
        )
        with os.fdopen(fd, "w") as f:
            f.write(key)
        logger.info("Generated and persisted new secret key to %s", SECRET_KEY_FILE)
    except OSError:
        # File already exists from race condition — read it instead
        key = SECRET_KEY_FILE.read_text().strip()

    return key


def hash_password(password: str) -> str:
    """Hash a password using bcrypt (rounds=12).

    Args:
        password: Plain-text password (max 72 bytes for bcrypt).

    Returns:
        bcrypt hash string.
    """
    salt = _bcrypt.gensalt(rounds=BCRYPT_ROUNDS)
    return _bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(password: str, hash: str) -> bool:
    """Verify a password against a bcrypt hash.

    Args:
        password: Plain-text password.
        hash: bcrypt hash string.

    Returns:
        True if password matches, False otherwise.
    """
    return _bcrypt.checkpw(password.encode("utf-8"), hash.encode("utf-8"))


def create_access_token(
    user_id: int,
    secret_key: str,
    expire_days: int = 7,
) -> str:
    """Create a JWT access token.

    Args:
        user_id: User ID to encode in token (stored as string per JWT spec).
        secret_key: JWT signing key.
        expire_days: Token validity in days.

    Returns:
        Encoded JWT string.
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "exp": now + timedelta(days=expire_days),
        "iat": now,
        "typ": SESSION_TOKEN_TYPE,
        "aud": SESSION_AUDIENCE,
    }
    return jwt.encode(payload, secret_key, algorithm=JWT_ALGORITHM)


def decode_access_token(
    token: str,
    secret_key: str,
    audience: str | None = SESSION_AUDIENCE,
) -> dict[str, Any] | None:
    """Decode and validate a JWT access token.

    Args:
        token: JWT string.
        secret_key: JWT signing key.
        audience: Expected audience claim when present on token.

    Returns:
        Decoded payload dict, or None if token is invalid/expired.
    """
    try:
        payload = jwt.decode(
            token,
            secret_key,
            algorithms=[JWT_ALGORITHM],
            options={"verify_aud": False},
        )
    except JWTError:
        return None

    token_type = payload.get("typ")
    if token_type is not None and token_type != SESSION_TOKEN_TYPE:
        return None

    if audience is not None and "aud" in payload:
        aud_claim = payload.get("aud")
        if isinstance(aud_claim, list):
            if audience not in aud_claim:
                return None
        elif aud_claim != audience:
            return None

    return payload


def resolve_principal(request: Request) -> Credential | None:
    """Classify and resolve the primary request credential onto request.state."""
    credential = classify(request)
    request.state.credential = None
    request.state.auth_invalid = False

    if credential is None:
        if has_presented_auth_material(request):
            request.state.auth_invalid = True
        return None

    if is_external_token_kind(credential.kind):
        resolved = resolve_external_token(request, credential)
        request.state.credential = resolved
        return resolved

    if credential.kind is CredentialKind.SESSION_JWT:
        config = request.app.state.config
        secret_key = _load_or_generate_secret_key(config.auth.secret_key)
        payload = decode_access_token(
            credential.material,
            secret_key,
            audience=SESSION_AUDIENCE,
        )
        if payload is not None:
            try:
                user_id = int(payload["sub"])
            except (ValueError, KeyError, TypeError):
                pass
            else:
                engine = request.app.state.engine
                with Session(engine) as session:
                    user = session.exec(select(User).where(User.id == user_id)).first()
                    if user is not None and user.is_active:
                        iat_claim = payload.get("iat")
                        if iat_claim is not None and user.created_at is not None:
                            created_utc = (
                                user.created_at.replace(tzinfo=timezone.utc)
                                if user.created_at.tzinfo is None
                                else user.created_at.astimezone(timezone.utc)
                            )
                            try:
                                if float(iat_claim) < created_utc.timestamp() - 5.0:
                                    request.state.auth_invalid = True
                                    return None
                            except (TypeError, ValueError):
                                request.state.auth_invalid = True
                                return None
                        credential.user_id = user.id
                        credential.user = user
                        credential.scopes = SESSION_FULL_SCOPES
                        request.state.credential = credential
                        return credential
        request.state.auth_invalid = True
        return None

    if credential.kind is CredentialKind.API_KEY:
        service = request.app.state.apikey_service
        user, api_key_obj = service.verify_api_key(credential.material)
        if user is not None and api_key_obj is not None:
            from sqlalchemy import inspect as sa_inspect
            from sqlalchemy.orm.exc import DetachedInstanceError

            try:
                api_key_id = api_key_obj.id
                scopes = getattr(api_key_obj, "scopes", None)
            except DetachedInstanceError:
                identity = sa_inspect(api_key_obj).identity
                api_key_id = identity[0] if identity else None
                scopes = None
                if api_key_id is not None:
                    from recteon.models import ApiKey

                    with Session(request.app.state.engine) as session:
                        fresh_key = session.get(ApiKey, api_key_id)
                        if fresh_key is not None:
                            scopes = getattr(fresh_key, "scopes", None)
            credential.user_id = user.id
            credential.user = user
            credential.api_key_id = api_key_id
            credential.scopes = scopes
            request.state.credential = credential
            return credential
        request.state.auth_invalid = True
        return None

    if credential.kind is CredentialKind.MASTER_KEY:
        credential.scopes = SESSION_FULL_SCOPES
        request.state.credential = credential
        return credential

    request.state.credential = credential
    return credential


def get_current_user(request: Request) -> User | None:
    """Extract current user from request credential, or None for anonymous."""
    credential = resolve_principal(request)
    if credential is None:
        return None
    return credential.user


def _get_request(request: Request) -> Request:
    return request


def require_auth(
    user: User | None = Depends(get_current_user),
    request: Request | None = Depends(_get_request),
) -> User:
    """FastAPI dependency that requires authentication.

    Returns 401 if user is not authenticated or credentials are invalid.
    """
    if user is None:
        from recteon.exceptions import AuthenticationError

        if isinstance(request, Request) and getattr(request.state, "auth_invalid", False):
            err = AuthenticationError("Invalid or expired credentials")
            err.error_code = "UNAUTHORIZED"
            raise err
        raise AuthenticationError("Authentication required")
    return user


def require_admin(
    user: User = Depends(require_auth),
    request: Request | None = Depends(_get_request),
) -> User:
    """FastAPI dependency that requires authenticated admin user.

    require_admin = "must be logged in AND must be admin".
    """
    if isinstance(request, Request):
        ensure_first_party_request(request)
    if not user.is_admin:
        from recteon.exceptions import ForbiddenError

        raise ForbiddenError("Admin access required")
    return user
