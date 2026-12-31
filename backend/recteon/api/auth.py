"""Authentication API endpoints."""

from __future__ import annotations

import logging
from typing import Any

import anyio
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
    UserQuotaResponse,
    UserRegister,
    UserResponse,
)
from recteon.security.credential import (
    OAUTH_CLI_COOKIE_BASE_NAME,
    OAUTH_STATE_COOKIE_BASE_NAME,
    SESSION_COOKIE_BASE_NAME,
    delete_policy_cookie,
    get_cookie_value,
    set_policy_cookie,
)
from recteon.security.credential import (
    OAUTH_CLI_COOKIE_NAME as OAUTH_CLI_COOKIE_NAME,
)
from recteon.security.credential import (
    OAUTH_STATE_COOKIE_NAME as OAUTH_STATE_COOKIE_NAME,
)
from recteon.security.credential_limit import (
    require_non_oauth_auth,
    require_trusted_management_auth,
)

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
    def _check_registration_allowed() -> bool:
        with Session(engine) as session:
            user_count = session.exec(select(User)).first()
            is_first = user_count is None
            if not is_first and not config.auth.allow_registration:
                from recteon.exceptions import RecteonError

                class RegistrationDisabledError(RecteonError):
                    status_code = 403
                    error_code = "REGISTRATION_DISABLED"

                raise RegistrationDisabledError("Registration is disabled")
            return is_first

    is_first_user = await anyio.to_thread.run_sync(_check_registration_allowed)

    # Captcha verification (skipped for first user if exempt_first_user=True)
    await enforce_captcha(
        token=data.captcha_token,
        auth_config=config.auth,
        is_first_user=is_first_user,
    )

    # Validate reserved usernames
    if data.username.lower() in RESERVED_USERNAMES:
        raise RegistrationError("Registration failed. Please try a different username.")

    # Hash password & create user (first user is automatically admin) with strictly monotonic ID
    from recteon.database import allocate_monotonic_id

    def _create_user() -> User:
        password_hash = hash_password(data.password)
        try:
            with Session(engine) as session:
                user = User(
                    id=allocate_monotonic_id(session, "users"),
                    username=data.username,
                    password_hash=password_hash,
                    display_name=data.display_name,
                    is_admin=is_first_user,
                )
                session.add(user)
                session.commit()
                session.refresh(user)
                return user
        except IntegrityError:
            # Username already taken - return generic error to prevent enumeration
            raise RegistrationError("Registration failed. Please try a different username.") from None

    user = await anyio.to_thread.run_sync(_create_user)

    # Generate JWT
    from recteon.auth import _load_or_generate_secret_key

    secret_key = _load_or_generate_secret_key(config.auth.secret_key)
    token = create_access_token(user.id, secret_key, config.auth.token_expire_days)

    cli_redirect = _build_cli_redirect(request, token, user.username, config)
    if cli_redirect is not None:
        return cli_redirect

    set_policy_cookie(
        response,
        request,
        SESSION_COOKIE_BASE_NAME,
        token,
        max_age=config.auth.token_expire_days * 86400,
        config=config,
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

    from recteon.auth import verify_password

    def _authenticate_user() -> User:
        with Session(engine) as session:
            user = session.exec(select(User).where(User.username == data.username)).first()
        # Generic error: don't reveal whether username exists or password is wrong
        if user is None or not user.is_active:
            raise InvalidCredentialsError("Invalid username or password")
        if not verify_password(data.password, user.password_hash):
            raise InvalidCredentialsError("Invalid username or password")
        return user

    user = await anyio.to_thread.run_sync(_authenticate_user)

    # Generate JWT
    from recteon.auth import _load_or_generate_secret_key

    secret_key = _load_or_generate_secret_key(config.auth.secret_key)
    token = create_access_token(user.id, secret_key, config.auth.token_expire_days)

    set_policy_cookie(
        response,
        request,
        SESSION_COOKIE_BASE_NAME,
        token,
        max_age=config.auth.token_expire_days * 86400,
        config=config,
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
async def logout(request: Request, response: Response):
    config = getattr(request.app.state, "config", None)
    delete_policy_cookie(response, request, SESSION_COOKIE_BASE_NAME, config=config)


@router.get("/me")
async def get_me(request: Request, user: User = Depends(require_auth)) -> dict[str, Any]:
    """Get current authenticated user info (plus credential introspection for OAuth/API key)."""
    from recteon.services.origin_service import build_credential_introspection

    payload = UserResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_active=user.is_active,
        is_admin=user.is_admin,
        created_at=user.created_at,
    ).model_dump(mode="json")

    cred = getattr(request.state, "credential", None)
    if cred is not None:
        def _introspect():
            with Session(request.app.state.engine) as session:
                return build_credential_introspection(session, cred)

        introspection = await anyio.to_thread.run_sync(_introspect)
        if introspection is not None:
            payload["credential"] = introspection
    return payload


@router.patch("/me")
async def update_profile(
    data: UpdateProfileRequest,
    request: Request,
    current_user: User = Depends(require_trusted_management_auth),
) -> UserResponse:
    engine = request.app.state.engine

    def _update() -> User:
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
            return user

    user = await anyio.to_thread.run_sync(_update)
    return UserResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_active=user.is_active,
        is_admin=user.is_admin,
        created_at=user.created_at,
    )


@router.get("/quota", response_model=UserQuotaResponse)
async def get_my_quota(
    request: Request,
    current_user: User = Depends(require_auth),
) -> UserQuotaResponse:
    """Return current user tenant quota usage and configured limits."""
    return await anyio.to_thread.run_sync(
        request.app.state.entry_service.get_user_quota, current_user.id
    )


@router.delete("/me", status_code=204)
async def delete_self(
    request: Request,
    current_user: User = Depends(require_trusted_management_auth),
) -> None:
    engine = request.app.state.engine
    admin_service = request.app.state.admin_service

    def _delete() -> None:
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

    await anyio.to_thread.run_sync(_delete)


@router.post("/change-password", status_code=204)
async def change_password(
    data: ChangePasswordRequest,
    request: Request,
    current_user: User = Depends(require_trusted_management_auth),
) -> None:
    engine = request.app.state.engine

    def _change() -> None:
        if not verify_password(data.old_password, current_user.password_hash):
            raise InvalidPasswordError("Old password is incorrect")

        with Session(engine) as session:
            user = session.get(User, current_user.id)
            if not user:
                raise NotFoundError("User not found")
            user.password_hash = hash_password(data.new_password)
            session.add(user)
            session.commit()

    await anyio.to_thread.run_sync(_change)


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

    def _introspect():
        return resolve_access_token(
            request,
            data.token,
            expected_aud=data.expected_audience,
        )

    credential = await anyio.to_thread.run_sync(_introspect)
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
        OAuthGrantAdapter,
        derive_issuer,
        parse_scopes,
        resolve_access_token,
    )
    from recteon.security.grant_model import GrantLifecycle, GrantState

    def _exchange() -> TokenExchangeResponse:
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
            if GrantLifecycle.check(OAuthGrantAdapter(grant)) is not GrantState.ACTIVE:
                raise AuthenticationError("Associated grant is inactive or revoked")
            client_id = grant.client_id
            grant_id = grant.id
            grant_client_type = grant.client_type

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
            credential_id=grant_id,
            client_type=grant_client_type,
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

    return await anyio.to_thread.run_sync(_exchange)


_SUPPORTED_SOCIAL_PROVIDERS = ("github", "google")


def _get_social_client_credentials(auth_cfg: object, provider: str) -> tuple[str, str]:
    if provider == "github":
        cid = getattr(auth_cfg, "github_client_id", "") or ""
        csec = getattr(auth_cfg, "github_client_secret", "") or ""
        return cid.strip(), csec.strip()
    if provider == "google":
        cid = getattr(auth_cfg, "google_client_id", "") or ""
        csec = getattr(auth_cfg, "google_client_secret", "") or ""
        return cid.strip(), csec.strip()
    return "", ""


def _build_social_redirect_uri(request: Request, provider: str) -> str:
    config = getattr(request.app.state, "config", None)
    base_url = getattr(getattr(config, "server", None), "base_url", "") or ""
    base = base_url.strip().rstrip("/") if base_url.strip() else str(request.base_url).rstrip("/")
    return f"{base}/api/v1/auth/oauth/{provider}/callback"


async def _exchange_social_oauth_code(
    provider: str,
    code: str,
    redirect_uri: str,
    auth_cfg: object,
) -> dict[str, str]:
    """Exchange provider authorization code for normalized identity dict."""
    import httpx

    client_id, client_secret = _get_social_client_credentials(auth_cfg, provider)
    async with httpx.AsyncClient(timeout=15.0) as client:
        if provider == "github":
            token_resp = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )
            token_data = token_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise InvalidCredentialsError("Failed to exchange GitHub OAuth code")
            user_resp = await client.get(
                "https://api.github.com/user",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github+json",
                },
            )
            if user_resp.status_code != 200:
                raise InvalidCredentialsError("Failed to fetch GitHub user profile")
            profile = user_resp.json()
            return {
                "provider": "github",
                "provider_user_id": str(profile.get("id") or ""),
                "username": str(profile.get("login") or ""),
                "display_name": str(profile.get("name") or profile.get("login") or ""),
            }

        if provider == "google":
            token_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                },
            )
            token_data = token_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise InvalidCredentialsError("Failed to exchange Google OAuth code")
            user_resp = await client.get(
                "https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if user_resp.status_code != 200:
                raise InvalidCredentialsError("Failed to fetch Google userinfo")
            profile = user_resp.json()
            email = str(profile.get("email") or "")
            email_prefix = email.split("@")[0] if "@" in email else ""
            return {
                "provider": "google",
                "provider_user_id": str(profile.get("sub") or ""),
                "username": email_prefix or f"google_{profile.get('sub', '')}",
                "display_name": str(profile.get("name") or email_prefix or "Google User"),
            }

    raise NotFoundError(f"Unsupported OAuth provider: {provider}")


def _sanitize_social_username(raw_username: str, provider: str, provider_user_id: str) -> str:
    import re

    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_username.strip().lower())
    cleaned = cleaned[:24].strip("_-")
    if len(cleaned) < 3 or cleaned in RESERVED_USERNAMES:
        cleaned = f"{provider[:2]}_{provider_user_id}"[:24]
    if len(cleaned) < 3:
        cleaned = f"{cleaned}_user"
    return cleaned


def _provision_or_get_social_user(
    engine: object,
    *,
    provider: str,
    provider_user_id: str,
    raw_username: str,
    display_name: str | None,
) -> User:
    import hashlib
    import secrets


    if not provider_user_id:
        raise InvalidCredentialsError("Missing provider user ID")

    # Deterministic synthetic password hash anchor so repeat logins map to the same User row
    # without needing schema migration on existing SQLite tables.
    identity_tag = hashlib.sha256(f"oauth:{provider}:{provider_user_id}".encode()).hexdigest()[:48]
    synthetic_marker = f"!oauth:{provider}:{identity_tag}"

    with Session(engine) as session:
        existing = session.exec(
            select(User).where(User.password_hash == synthetic_marker)
        ).first()
        if existing is not None:
            if not existing.is_active:
                raise InvalidCredentialsError("User account is disabled")
            return existing

        is_first_user = session.exec(select(User)).first() is None
        base_username = _sanitize_social_username(raw_username, provider, provider_user_id)
        candidate = base_username
        for attempt in range(10):
            collision = session.exec(select(User).where(User.username == candidate)).first()
            if collision is None and candidate.lower() not in RESERVED_USERNAMES:
                break
            suffix = secrets.token_hex(2) if attempt > 0 else provider_user_id[-4:]
            candidate = f"{base_username[:24]}_{suffix}"[:32]

        from recteon.database import allocate_monotonic_id

        user = User(
            id=allocate_monotonic_id(session, "users"),
            username=candidate,
            password_hash=synthetic_marker,
            display_name=(display_name or candidate)[:64],
            is_admin=is_first_user,
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        return user




def _validate_cli_callback_url(cli_callback: str) -> str:
    """Validate that cli_callback is a strict localhost loopback HTTP callback URL (prevents open redirect)."""
    from urllib.parse import urlparse

    from recteon.exceptions import ValidationError

    parsed = urlparse(cli_callback.strip())
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or not parsed.port
        or parsed.path != "/callback"
        or parsed.query
        or parsed.fragment
    ):
        raise ValidationError("Invalid cli_callback: only http://127.0.0.1:<port>/callback or http://localhost:<port>/callback is allowed")
    return f"http://{parsed.hostname}:{parsed.port}/callback"


def _build_cli_redirect(request: Request, token: str, username: str, config) -> Response | None:
    """Return a 302 to the validated loopback CLI callback when the CLI handoff cookie is present."""
    cli_cookie = get_cookie_value(request, OAUTH_CLI_COOKIE_BASE_NAME, config=config)
    if not cli_cookie or "|" not in cli_cookie:
        return None

    from urllib.parse import urlencode

    from fastapi.responses import RedirectResponse

    cb_raw, cli_st = cli_cookie.split("|", 1)
    validated_cb = _validate_cli_callback_url(cb_raw)
    redirect_target = f"{validated_cb}?{urlencode({'token': token, 'state': cli_st, 'username': username})}"
    redir = RedirectResponse(url=redirect_target, status_code=302)
    delete_policy_cookie(redir, request, OAUTH_STATE_COOKIE_BASE_NAME, config=config)
    delete_policy_cookie(redir, request, OAUTH_CLI_COOKIE_BASE_NAME, config=config)
    set_policy_cookie(
        redir,
        request,
        SESSION_COOKIE_BASE_NAME,
        token,
        max_age=config.auth.token_expire_days * 86400,
        config=config,
    )
    return redir


@router.get("/oauth/{provider}/login", include_in_schema=False)
@limiter.limit(login_rate_limit)
async def social_oauth_login(
    provider: str,
    request: Request,
    cli_callback: str = "",
    cli_state: str = "",
) -> Response:
    """Initiate GitHub or Google OAuth login redirect with __Host- state cookie."""
    import secrets
    from urllib.parse import urlencode

    from fastapi.responses import RedirectResponse

    from recteon.exceptions import ValidationError

    provider_norm = provider.strip().lower()
    if provider_norm not in _SUPPORTED_SOCIAL_PROVIDERS:
        raise NotFoundError(f"Unsupported OAuth provider: {provider}")

    config = request.app.state.config
    client_id, client_secret = _get_social_client_credentials(config.auth, provider_norm)
    if not client_id or not client_secret:
        raise ValidationError(f"OAuth provider '{provider_norm}' is not configured")

    state = f"{provider_norm}:{secrets.token_urlsafe(32)}"
    redirect_uri = _build_social_redirect_uri(request, provider_norm)

    if provider_norm == "github":
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": "read:user user:email",
            "state": state,
        }
        authorize_url = f"https://github.com/login/oauth/authorize?{urlencode(params)}"
    else:
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
        }
        authorize_url = f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"

    validated_cli_cb = _validate_cli_callback_url(cli_callback) if cli_callback.strip() else ""

    resp = RedirectResponse(url=authorize_url, status_code=302)
    set_policy_cookie(
        resp,
        request,
        OAUTH_STATE_COOKIE_BASE_NAME,
        state,
        max_age=600,
        config=config,
    )
    if validated_cli_cb:
        set_policy_cookie(
            resp,
            request,
            OAUTH_CLI_COOKIE_BASE_NAME,
            f"{validated_cli_cb}|{cli_state.strip()}",
            max_age=600,
            config=config,
        )
    return resp


@router.get("/oauth/{provider}/callback", include_in_schema=False)
@limiter.limit(login_rate_limit)
async def social_oauth_callback(
    provider: str,
    request: Request,
    response: Response,
    code: str = "",
    state: str = "",
) -> AuthResponse:
    """Handle GitHub or Google OAuth callback, verify __Host- state cookie, and issue session JWT."""
    import hmac

    from recteon.auth import _load_or_generate_secret_key
    from recteon.exceptions import ValidationError

    provider_norm = provider.strip().lower()
    if provider_norm not in _SUPPORTED_SOCIAL_PROVIDERS:
        raise NotFoundError(f"Unsupported OAuth provider: {provider}")

    config = request.app.state.config
    client_id, client_secret = _get_social_client_credentials(config.auth, provider_norm)
    if not client_id or not client_secret:
        raise ValidationError(f"OAuth provider '{provider_norm}' is not configured")

    cookie_state = get_cookie_value(request, OAUTH_STATE_COOKIE_BASE_NAME, config=config)
    if (
        not code.strip()
        or not state.strip()
        or not cookie_state
        or not hmac.compare_digest(cookie_state, state.strip())
        or not cookie_state.startswith(f"{provider_norm}:")
    ):
        raise ValidationError("Invalid or expired OAuth state")

    redirect_uri = _build_social_redirect_uri(request, provider_norm)
    identity = await _exchange_social_oauth_code(
        provider_norm,
        code.strip(),
        redirect_uri,
        config.auth,
    )

    user = await anyio.to_thread.run_sync(
        lambda: _provision_or_get_social_user(
            request.app.state.engine,
            provider=provider_norm,
            provider_user_id=identity.get("provider_user_id", ""),
            raw_username=identity.get("username", ""),
            display_name=identity.get("display_name"),
        )
    )

    secret_key = _load_or_generate_secret_key(config.auth.secret_key)
    token = create_access_token(user.id, secret_key, config.auth.token_expire_days)

    cli_redirect = _build_cli_redirect(request, token, user.username, config)
    if cli_redirect is not None:
        return cli_redirect

    delete_policy_cookie(response, request, OAUTH_STATE_COOKIE_BASE_NAME, config=config)
    set_policy_cookie(
        response,
        request,
        SESSION_COOKIE_BASE_NAME,
        token,
        max_age=config.auth.token_expire_days * 86400,
        config=config,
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
