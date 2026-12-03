"""Authentication API endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from recteon.api.captcha import enforce_captcha
from recteon.api.rate_limit import (
    limiter,
    login_rate_limit,
    oauth_introspect_rate_limit,
)
from recteon.auth import (
    create_access_token,
    hash_password,
    require_auth,
    verify_password,
)
from recteon.exceptions import (
    InvalidCredentialsError,
    InvalidPasswordError,
    LastAdminError,
    NotFoundError,
    RegistrationError,
)
from recteon.models import (
    RESERVED_USERNAMES,
    AuthResponse,
    ChangePasswordRequest,
    UpdateProfileRequest,
    User,
    UserLogin,
    UserRegister,
    UserResponse,
)
from recteon.security.credential import SESSION_COOKIE_NAME
from recteon.security.credential_limit import require_non_oauth_auth

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/register", status_code=201)
@limiter.limit(login_rate_limit)
async def register(data: UserRegister, request: Request, response: Response) -> AuthResponse:
    """Register a new user.

    First user can always register (even if allow_registration=False).
    Returns REGISTRATION_FAILED (400) on failure to prevent username enumeration.
    """
    engine = request.app.state.engine
    config = request.app.state.config

    # Check if registration is allowed
    with Session(engine) as session:
        user_count = session.exec(select(User)).first()

        # First user exception: always allowed (and will be admin)
        is_first_user = user_count is None
        if not is_first_user and not config.auth.allow_registration:
            from recteon.exceptions import RecteonError

            class RegistrationDisabledError(RecteonError):
                status_code = 403
                error_code = "REGISTRATION_DISABLED"

            raise RegistrationDisabledError("Registration is disabled")

    # Captcha verification (skipped for first user if exempt_first_user=True)
    await enforce_captcha(
        token=data.captcha_token,
        auth_config=config.auth,
        is_first_user=is_first_user,
    )

    # Validate reserved usernames
    if data.username.lower() in RESERVED_USERNAMES:
        raise RegistrationError("Registration failed. Please try a different username.")

    # Hash password
    password_hash = hash_password(data.password)

    # Create user (first user is automatically admin)
    user = User(
        username=data.username,
        password_hash=password_hash,
        display_name=data.display_name,
        is_admin=is_first_user,
    )

    try:
        with Session(engine) as session:
            session.add(user)
            session.commit()
            session.refresh(user)
    except IntegrityError:
        # Username already taken - return generic error to prevent enumeration
        raise RegistrationError("Registration failed. Please try a different username.") from None

    # Generate JWT
    from recteon.auth import _load_or_generate_secret_key

    secret_key = _load_or_generate_secret_key(config.auth.secret_key)
    token = create_access_token(user.id, secret_key, config.auth.token_expire_days)

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=config.auth.token_expire_days * 86400,
        path="/",
    )

    return AuthResponse(
        access_token=token,
        user=UserResponse(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            is_active=user.is_active,
            is_admin=user.is_admin,
            created_at=user.created_at,
        ),
    )


@router.post("/login")
@limiter.limit(login_rate_limit)
async def login(data: UserLogin, request: Request, response: Response) -> AuthResponse:
    """Login with username and password.

    Returns INVALID_CREDENTIALS (401) on failure (generic, prevents enumeration).
    """
    engine = request.app.state.engine
    config = request.app.state.config

    # Captcha verification (required when enabled; no first-user exempt for login)
    await enforce_captcha(
        token=data.captcha_token,
        auth_config=config.auth,
        is_first_user=False,  # login never exempts
    )

    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == data.username)).first()

    # Generic error: don't reveal whether username exists or password is wrong
    if user is None or not user.is_active:
        raise InvalidCredentialsError("Invalid username or password")

    from recteon.auth import verify_password

    if not verify_password(data.password, user.password_hash):
        raise InvalidCredentialsError("Invalid username or password")

    # Generate JWT
    from recteon.auth import _load_or_generate_secret_key

    secret_key = _load_or_generate_secret_key(config.auth.secret_key)
    token = create_access_token(user.id, secret_key, config.auth.token_expire_days)

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=config.auth.token_expire_days * 86400,
        path="/",
    )

    return AuthResponse(
        access_token=token,
        user=UserResponse(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            is_active=user.is_active,
            is_admin=user.is_admin,
            created_at=user.created_at,
        ),
    )


@router.post("/logout", status_code=204)
async def logout(response: Response):
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


@router.get("/me")
async def get_me(user: User = Depends(require_auth)) -> UserResponse:
    """Get current authenticated user info."""
    return UserResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_active=user.is_active,
        is_admin=user.is_admin,
        created_at=user.created_at,
    )


@router.patch("/me")
async def update_profile(
    data: UpdateProfileRequest,
    request: Request,
    current_user: User = Depends(require_non_oauth_auth),
) -> UserResponse:
    engine = request.app.state.engine
    with Session(engine) as session:
        user = session.get(User, current_user.id)
        if not user:
            raise NotFoundError("User not found")
        if data.display_name is not None:
            trimmed = data.display_name.strip()
            user.display_name = trimmed if trimmed else None
        session.add(user)
        session.commit()
        session.refresh(user)
    return UserResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_active=user.is_active,
        is_admin=user.is_admin,
        created_at=user.created_at,
    )


@router.delete("/me", status_code=204)
async def delete_self(
    request: Request,
    current_user: User = Depends(require_non_oauth_auth),
) -> None:
    engine = request.app.state.engine
    admin_service = request.app.state.admin_service

    if current_user.is_admin:
        from sqlalchemy import func as sa_func

        with Session(engine) as s:
            count = s.exec(
                select(sa_func.count()).where(
                    User.is_admin.is_(True), User.is_active.is_(True)
                )
            ).one()
        if count <= 1:
            raise LastAdminError("Cannot delete the last active admin")

    admin_service.delete_user(current_user.id, current_user_id=-1)


@router.post("/change-password", status_code=204)
async def change_password(
    data: ChangePasswordRequest,
    request: Request,
    current_user: User = Depends(require_non_oauth_auth),
) -> None:
    engine = request.app.state.engine

    if not verify_password(data.old_password, current_user.password_hash):
        raise InvalidPasswordError("Old password is incorrect")

    with Session(engine) as session:
        user = session.get(User, current_user.id)
        if not user:
            raise NotFoundError("User not found")
        user.password_hash = hash_password(data.new_password)
        session.add(user)
        session.commit()


class TokenIntrospectionRequest(BaseModel):
    """Body for OAuth token introspection (RFC 7662 style, first-party caller only)."""

    token: str = Field(min_length=1, max_length=4096)
    expected_audience: str | None = Field(default=None, max_length=2000)


class TokenIntrospectionResponse(BaseModel):
    active: bool
    user_id: int | None = None
    username: str | None = None
    scopes: list[str] = Field(default_factory=list)


class TokenExchangeRequest(BaseModel):
    """First-party protected token exchange for multi-user remote MCP servers."""

    subject_token: str = Field(min_length=1, max_length=4096)
    expected_audience: str | None = Field(default=None, max_length=2000)
    scope: str | None = Field(default=None, max_length=500)


class TokenExchangeResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    user_id: int
    username: str
    scopes: list[str] = Field(default_factory=list)


def _credential_scopes_list(scopes: object) -> list[str]:
    if isinstance(scopes, str):
        return [s for s in scopes.split() if s]
    if scopes is None:
        return []
    return sorted(str(s) for s in scopes)


@router.post("/oauth/introspect", include_in_schema=False)
@limiter.limit(oauth_introspect_rate_limit)
async def introspect_oauth_token(
    data: TokenIntrospectionRequest,
    request: Request,
    _caller: User = Depends(require_non_oauth_auth),
) -> TokenIntrospectionResponse:
    """Validate a third-party OAuth access token **on behalf of** a trusted first-party caller."""
    from recteon.oauth.store import resolve_access_token

    credential = resolve_access_token(
        request,
        data.token,
        expected_aud=data.expected_audience,
    )
    if credential is None or credential.user is None:
        return TokenIntrospectionResponse(active=False)

    return TokenIntrospectionResponse(
        active=True,
        user_id=credential.user.id,
        username=credential.user.username,
        scopes=_credential_scopes_list(credential.scopes),
    )


@router.post("/oauth/exchange", include_in_schema=False)
@limiter.limit(oauth_introspect_rate_limit)
async def exchange_oauth_token(
    data: TokenExchangeRequest,
    request: Request,
    _caller: User = Depends(require_non_oauth_auth),
) -> TokenExchangeResponse:
    """Exchange a verified inbound MCP OAuth token for a short-lived downstream API token.

    Preserves the same user identity, grant lifecycle, and a subset of scopes
    while changing `aud` to `recteon-api` so the MCP server never passes through
    the client's inbound bearer token.
    """
    from types import SimpleNamespace

    from recteon.exceptions import AuthenticationError
    from recteon.models import OAuthGrant
    from recteon.oauth.csrf import get_oauth_store
    from recteon.oauth.store import (
        DEFAULT_ACCESS_AUDIENCE,
        derive_issuer,
        parse_scopes,
        resolve_access_token,
    )

    credential = resolve_access_token(
        request,
        data.subject_token,
        expected_aud=data.expected_audience,
    )
    if credential is None or credential.user is None or credential.grant_id is None:
        raise AuthenticationError("Invalid or expired subject token")

    granted_scopes = set(_credential_scopes_list(credential.scopes))
    if data.scope:
        requested = parse_scopes(data.scope)
        effective_scopes = sorted(granted_scopes & requested)
    else:
        effective_scopes = sorted(granted_scopes)
    if not effective_scopes:
        raise AuthenticationError("Subject token has no valid scopes for exchange")

    store = get_oauth_store(request)
    with Session(store.engine) as session:
        grant = session.get(OAuthGrant, credential.grant_id)
        if grant is None:
            raise AuthenticationError("Associated grant not found")
        client_id = grant.client_id

    scope_str = " ".join(effective_scopes)
    ttl = min(300, store.access_token_ttl)
    issuer = derive_issuer(getattr(request.app.state, "config", None), request)
    downstream_token = store.generate_access_token(
        client=client_id,
        user=credential.user,
        scope=scope_str,
        expires_in=ttl,
        issuer=issuer,
        audience=DEFAULT_ACCESS_AUDIENCE,
    )

    save_req = SimpleNamespace(
        user=credential.user,
        client=SimpleNamespace(get_client_id=lambda: client_id),
        grant_id=credential.grant_id,
        parent_token_id=None,
        resource=None,
        persist_refresh_token=False,
    )
    store.save_token(
        {
            "access_token": downstream_token,
            "token_type": "Bearer",
            "expires_in": ttl,
            "scope": scope_str,
        },
        save_req,
    )

    return TokenExchangeResponse(
        access_token=downstream_token,
        token_type="Bearer",
        expires_in=ttl,
        user_id=int(credential.user.id or 0),
        username=credential.user.username,
        scopes=effective_scopes,
    )
