"""Single-source credential classification for Recteon.

Classifies HTTP request credentials into unambiguous CredentialKind values
without silently downgrading malformed or invalid credentials.
"""

from __future__ import annotations

import hmac
import importlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from fastapi import Request

from recteon.models import API_KEY_PREFIX

OAUTH_TOKEN_PREFIX = "at_"
CREDENTIAL_PREFIXES: dict[str, str] = {
    "API_KEY": API_KEY_PREFIX,
    "OAUTH_ACCESS_TOKEN": OAUTH_TOKEN_PREFIX,
}

SESSION_TOKEN_TYPE = "session"
SESSION_AUDIENCE = "recteon-api"
SESSION_FULL_SCOPES: frozenset[str] = frozenset({"read", "write", "share", "delete"})

_SHARE_TOKEN_MAX_LEN = 64
SHARE_COOKIE_PREFIX = "__Host-recteon_share_"
SESSION_COOKIE_NAME = "__Host-recteon_token"
_SHARE_COOKIE_PREFIX = SHARE_COOKIE_PREFIX
_SESSION_COOKIE_NAME = SESSION_COOKIE_NAME
_JWT_SHAPE_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
_SHARE_PREFIX_RE = re.compile(r"^[A-Za-z0-9_-]{8}$")


class CredentialKind(str, Enum):
    """Supported request credential categories."""

    SESSION_JWT = "SESSION_JWT"
    API_KEY = "API_KEY"
    MASTER_KEY = "MASTER_KEY"
    OAUTH_ACCESS_TOKEN = "OAUTH_ACCESS_TOKEN"
    SHARE_TOKEN = "SHARE_TOKEN"
    SHARE_COOKIE = "SHARE_COOKIE"
    ANONYMOUS = "ANONYMOUS"


@dataclass
class Credential:
    """Structured representation of a classified request credential."""

    kind: CredentialKind
    material: str = ""
    user_id: int | None = None
    user: Any | None = None
    api_key_id: int | None = None
    grant_id: int | None = None
    scopes: frozenset[str] | str | None = None
    resource_keys: frozenset[Any] = field(default_factory=frozenset)
    share_slug: str | None = None


_TOKEN_RESOLVERS: dict[CredentialKind, Callable[[Request, Credential], Any]] = {}


def register_token_resolver(
    kind: CredentialKind,
    resolver: Callable[[Request, Credential], Any],
) -> None:
    """Register a resolver callback for a specific credential kind."""
    _TOKEN_RESOLVERS[kind] = resolver


def _is_jwt_shape(token: str) -> bool:
    return bool(token and _JWT_SHAPE_RE.match(token))


def _extract_master_key(request: Request) -> str:
    app = request.scope.get("app")
    if app is None:
        return ""
    state = getattr(app, "state", None)
    config = getattr(state, "config", None) if state is not None else None
    server_cfg = getattr(config, "server", None) if config is not None else None
    return (getattr(server_cfg, "api_key", "") or "") if server_cfg is not None else ""


def classify_authorization_header(
    value: str | None,
    *,
    master_key: str = "",
) -> Credential | None:
    """Classify an Authorization header value into a Credential or None."""
    if not value:
        return None

    if value.startswith("Bearer "):
        token = value[7:]
        if not token:
            return None
        if token.startswith(API_KEY_PREFIX):
            return Credential(kind=CredentialKind.API_KEY, material=token)
        if token.startswith(OAUTH_TOKEN_PREFIX):
            return Credential(kind=CredentialKind.OAUTH_ACCESS_TOKEN, material=token)
        if _is_jwt_shape(token):
            return Credential(kind=CredentialKind.SESSION_JWT, material=token)
        if master_key and hmac.compare_digest(token, master_key):
            return Credential(
                kind=CredentialKind.MASTER_KEY,
                material=token,
                scopes=SESSION_FULL_SCOPES,
            )
        return None

    if master_key and hmac.compare_digest(value, master_key):
        return Credential(
            kind=CredentialKind.MASTER_KEY,
            material=value,
            scopes=SESSION_FULL_SCOPES,
        )
    return None


def classify_cookie(request: Request) -> Credential | None:
    """Classify session JWT or share cookie from request cookies."""
    session_cookie = request.cookies.get(_SESSION_COOKIE_NAME)
    if session_cookie and _is_jwt_shape(session_cookie):
        return Credential(kind=CredentialKind.SESSION_JWT, material=session_cookie)

    for name, value in request.cookies.items():
        if name.startswith(_SHARE_COOKIE_PREFIX) and len(name) > len(_SHARE_COOKIE_PREFIX):
            slug = name[len(_SHARE_COOKIE_PREFIX) :]
            if value and _SHARE_PREFIX_RE.match(value):
                return Credential(
                    kind=CredentialKind.SHARE_COOKIE,
                    material=value,
                    share_slug=slug,
                    scopes=frozenset({"read"}),
                )
    return None


def classify_query(request: Request) -> Credential | None:
    """Classify ?share= query token from request query parameters."""
    share_token = request.query_params.get("share", "")
    if share_token and len(share_token) <= _SHARE_TOKEN_MAX_LEN:
        return Credential(
            kind=CredentialKind.SHARE_TOKEN,
            material=share_token,
            scopes=frozenset({"read"}),
        )
    return None


def classify(request: Request) -> Credential | None:
    """Classify a request's primary credential according to canonical priority.

    Priority:
    1. Authorization header (rc_live_, at_, 3-segment base64url JWT, or master key)
    2. X-API-Key header (rc_live_ or master key)
    3. Cookie: __Host-recteon_token (JWT shape)
    4. Query: ?share=
    5. Cookie: __Host-recteon_share_<slug>
    """
    master_key = _extract_master_key(request)

    auth_header = request.headers.get("Authorization", "")
    if auth_header:
        return classify_authorization_header(auth_header, master_key=master_key)

    x_api_key = request.headers.get("X-API-Key", "")
    if x_api_key:
        if x_api_key.startswith(API_KEY_PREFIX):
            return Credential(kind=CredentialKind.API_KEY, material=x_api_key)
        if master_key and hmac.compare_digest(x_api_key, master_key):
            return Credential(
                kind=CredentialKind.MASTER_KEY,
                material=x_api_key,
                scopes=SESSION_FULL_SCOPES,
            )
        return None

    session_cookie = request.cookies.get(_SESSION_COOKIE_NAME)
    if session_cookie and _is_jwt_shape(session_cookie):
        return Credential(kind=CredentialKind.SESSION_JWT, material=session_cookie)

    query_cred = classify_query(request)
    if query_cred is not None:
        return query_cred

    return classify_cookie(request)


def has_presented_auth_material(request: Request) -> bool:
    """Return True if request carries user-auth headers or session cookie."""
    return bool(
        request.headers.get("Authorization", "").strip()
        or request.headers.get("X-API-Key", "").strip()
        or request.cookies.get(_SESSION_COOKIE_NAME, "").strip()
    )


def is_external_token_kind(kind: CredentialKind) -> bool:
    """Return True for OAuth bearer tokens requiring strict stateful resolution."""
    return kind is CredentialKind.OAUTH_ACCESS_TOKEN


def _unauthorized(message: str = "Invalid or missing token") -> Exception:
    from recteon.exceptions import AuthenticationError

    err = AuthenticationError(message)
    err.error_code = "UNAUTHORIZED"
    return err


def resolve_external_token(request: Request, credential: Credential) -> Credential:
    """Resolve an at_ OAuth access token via registered hook or recteon.oauth.store.

    Unlike other credential kinds, an explicit at_ prefix MUST NEVER downgrade
    to anonymous on validation failure (BDD-9); any failure raises 401 UNAUTHORIZED.
    """
    resolver = _TOKEN_RESOLVERS.get(credential.kind)
    if resolver is None:
        try:
            store_mod = importlib.import_module("recteon.oauth.store")
            resolver = getattr(store_mod, "resolve_access_token", None)
        except ImportError:
            resolver = None

    if resolver is None:
        raise _unauthorized("Access token validation unavailable")

    try:
        result = resolver(request, credential.material)
    except Exception as exc:
        from recteon.exceptions import RecteonError

        if isinstance(exc, RecteonError):
            if exc.status_code == 401:
                exc.error_code = "UNAUTHORIZED"
            raise
        raise _unauthorized("Invalid access token") from exc

    if result is None:
        raise _unauthorized("Invalid or revoked access token")

    if isinstance(result, Credential):
        if result.user is None or not getattr(result.user, "is_active", False):
            raise _unauthorized("Invalid or inactive token subject")
        return result

    if getattr(result, "is_active", False):
        credential.user = result
        credential.user_id = getattr(result, "id", None)
        return credential

    raise _unauthorized("Invalid or inactive token subject")


def ensure_first_party_request(request: Request) -> None:
    """Reject third-party OAuth access tokens on admin/first-party-only endpoints."""
    try:
        cred_limit = importlib.import_module("recteon.security.credential_limit")
        fn = getattr(cred_limit, "ensure_first_party_credential", None)
        if fn is not None:
            fn(request)
            return
    except ImportError:
        pass

    cred = getattr(request.state, "credential", None)
    if cred is not None and cred.kind is CredentialKind.OAUTH_ACCESS_TOKEN:
        from recteon.exceptions import ForbiddenError

        raise ForbiddenError("Third-party access tokens are not permitted for this operation")
