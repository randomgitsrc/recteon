"""Single-source credential classification and cookie policy for Recteon.

Classifies HTTP request credentials into unambiguous CredentialKind values
without silently downgrading malformed or invalid credentials, and enforces
the unified protocol/mode-aware cookie policy (G3-C1).
"""

from __future__ import annotations

import hmac
import importlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from fastapi import Request, Response

from recteon.models import API_KEY_PREFIX
from recteon.timefmt import utc_iso_z

OAUTH_TOKEN_PREFIX = "at_"
CREDENTIAL_PREFIXES: dict[str, str] = {
    "API_KEY": API_KEY_PREFIX,
    "OAUTH_ACCESS_TOKEN": OAUTH_TOKEN_PREFIX,
}

SESSION_TOKEN_TYPE = "session"
SESSION_AUDIENCE = "recteon-api"
SESSION_FULL_SCOPES: frozenset[str] = frozenset({"read", "write", "share", "delete"})

_SHARE_TOKEN_MAX_LEN = 64
HOST_COOKIE_PREFIX = "__Host-"
SHARE_COOKIE_BASE_PREFIX = "recteon_share_"
SESSION_COOKIE_BASE_NAME = "recteon_token"
OAUTH_STATE_COOKIE_BASE_NAME = "recteon_oauth_state"
OAUTH_CLI_COOKIE_BASE_NAME = "recteon_oauth_cli"

SHARE_COOKIE_PREFIX = f"{HOST_COOKIE_PREFIX}{SHARE_COOKIE_BASE_PREFIX}"
SESSION_COOKIE_NAME = f"{HOST_COOKIE_PREFIX}{SESSION_COOKIE_BASE_NAME}"
OAUTH_STATE_COOKIE_NAME = f"{HOST_COOKIE_PREFIX}{OAUTH_STATE_COOKIE_BASE_NAME}"
OAUTH_CLI_COOKIE_NAME = f"{HOST_COOKIE_PREFIX}{OAUTH_CLI_COOKIE_BASE_NAME}"

_SHARE_COOKIE_PREFIX = SHARE_COOKIE_PREFIX
_SESSION_COOKIE_NAME = SESSION_COOKIE_NAME
_JWT_SHAPE_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
_SHARE_PREFIX_RE = re.compile(r"^[A-Za-z0-9_-]{8}$")
_MCP_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def sanitize_mcp_tool_name(raw: str | None) -> str | None:
    """Validate and normalize an X-Recteon-MCP-Tool header value."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned or not _MCP_TOOL_NAME_RE.match(cleaned):
        return None
    return cleaned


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
    # G4 credential identity, provenance, and governance metadata
    credential_id: int | None = None
    auth_type: str | None = None
    agent_key: str | None = None
    display_label: str | None = None
    client_type: str | None = None
    client_name: str | None = None
    default_team_id: int | None = None
    default_visibility: str | None = None
    delete_policy: str = "any"
    mcp_tool_name: str | None = None

    @property
    def effective_auth_type(self) -> str | None:
        if self.auth_type:
            return self.auth_type
        if self.kind is CredentialKind.OAUTH_ACCESS_TOKEN:
            return "oauth"
        if self.kind is CredentialKind.API_KEY:
            return "api_key"
        if self.kind is CredentialKind.SESSION_JWT:
            return "session"
        if self.kind is CredentialKind.MASTER_KEY:
            return "master_key"
        return None

    @property
    def effective_credential_id(self) -> int | None:
        if self.credential_id is not None:
            return self.credential_id
        if self.kind is CredentialKind.OAUTH_ACCESS_TOKEN:
            return self.grant_id
        if self.kind is CredentialKind.API_KEY:
            return self.api_key_id
        return None

    def build_origin_snapshot(
        self,
        *,
        captured_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Build an immutable server-side origin snapshot for entry/audit persistence."""
        ts = captured_at or datetime.now(timezone.utc)
        return {
            "auth_type": self.effective_auth_type,
            "credential_id": self.effective_credential_id,
            "agent_key": self.agent_key,
            "display_label": self.display_label,
            "client_type": self.client_type,
            "client_name": self.client_name,
            "captured_at": utc_iso_z(ts),
        }


_TOKEN_RESOLVERS: dict[CredentialKind, Callable[[Request, Credential], Any]] = {}


def register_token_resolver(
    kind: CredentialKind,
    resolver: Callable[[Request, Credential], Any],
) -> None:
    """Register a resolver callback for a specific credential kind."""
    _TOKEN_RESOLVERS[kind] = resolver


def _is_jwt_shape(token: str) -> bool:
    return bool(token and _JWT_SHAPE_RE.match(token))


def _extract_config(request: Request | None) -> Any | None:
    if request is None:
        return None
    scope = getattr(request, "scope", None)
    app = scope.get("app") if isinstance(scope, dict) else None
    if app is None:
        return None
    state = getattr(app, "state", None)
    return getattr(state, "config", None) if state is not None else None


def _extract_master_key(request: Request) -> str:
    config = _extract_config(request)
    server_cfg = getattr(config, "server", None) if config is not None else None
    return (getattr(server_cfg, "api_key", "") or "") if server_cfg is not None else ""


def is_secure_cookie(request: Request | None = None, config: Any | None = None) -> bool:
    """Return True when cookies must use the ``__Host-`` prefix and ``Secure=True``.

    Policy (G3-C1):
    - Cloud mode (``config.mode == "cloud"``): ALWAYS ``True`` (zero downgrade).
    - Configured HTTPS base URL (``config.server.base_url`` starts with ``https://``): ``True``.
    - HTTPS request (``request.url.scheme == "https"`` or ``X-Forwarded-Proto: https``): ``True``.
    - Self-hosted plain HTTP (e.g. localhost, 127.0.0.1, LAN IP): ``False``.
    - Fail-closed (``True``) if neither request nor config is supplied.
    """
    cfg = config if config is not None else _extract_config(request)
    if cfg is None and request is None:
        return True

    if cfg is not None:
        if getattr(cfg, "mode", None) == "cloud":
            return True
        server_cfg = getattr(cfg, "server", None)
        base_url = (getattr(server_cfg, "base_url", "") or "").strip().lower()
        if base_url.startswith("https://"):
            return True

    if request is not None:
        url = getattr(request, "url", None)
        scheme = (getattr(url, "scheme", "") or "").lower()
        if not scheme:
            scope = getattr(request, "scope", None)
            if isinstance(scope, dict):
                scheme = str(scope.get("scheme", "") or "").lower()
        if scheme == "https":
            return True
        headers = getattr(request, "headers", None)
        if headers is not None:
            forwarded_proto = headers.get("x-forwarded-proto", "")
            if forwarded_proto:
                first_proto = forwarded_proto.split(",")[0].strip().lower()
                if first_proto == "https":
                    return True

    return False


def use_host_cookie_prefix(request: Request | None = None, config: Any | None = None) -> bool:
    """Alias for :func:`is_secure_cookie` indicating whether ``__Host-`` prefix applies."""
    return is_secure_cookie(request, config)


def cookie_name_for(base_name: str, *, secure: bool) -> str:
    """Return the wire cookie name for ``base_name`` under the given security flag."""
    if secure:
        return base_name if base_name.startswith(HOST_COOKIE_PREFIX) else f"{HOST_COOKIE_PREFIX}{base_name}"
    if base_name.startswith(HOST_COOKIE_PREFIX):
        return base_name[len(HOST_COOKIE_PREFIX) :]
    return base_name


def get_cookie_value(
    request: Request,
    base_name: str,
    config: Any | None = None,
) -> str:
    """Read a cookie value, preferring ``__Host-`` and allowing unprefixed only on self-hosted HTTP."""
    bare_name = (
        base_name[len(HOST_COOKIE_PREFIX) :]
        if base_name.startswith(HOST_COOKIE_PREFIX)
        else base_name
    )
    host_name = f"{HOST_COOKIE_PREFIX}{bare_name}"
    host_val = request.cookies.get(host_name, "")
    if host_val:
        return host_val
    if not is_secure_cookie(request, config):
        return request.cookies.get(bare_name, "")
    return ""


def set_policy_cookie(
    response: Response,
    request: Request | None,
    base_name: str,
    value: str,
    *,
    max_age: int,
    config: Any | None = None,
) -> None:
    """Set a cookie on ``response`` using the unified protocol/mode-aware cookie policy."""
    secure = is_secure_cookie(request, config)
    response.set_cookie(
        key=cookie_name_for(base_name, secure=secure),
        value=value,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=max_age,
        path="/",
    )


def delete_policy_cookie(
    response: Response,
    request: Request | None,
    base_name: str,
    *,
    config: Any | None = None,
) -> None:
    """Clear a policy cookie cleanly without leaving stale prefixed or unprefixed cookies behind."""
    bare_name = (
        base_name[len(HOST_COOKIE_PREFIX) :]
        if base_name.startswith(HOST_COOKIE_PREFIX)
        else base_name
    )
    host_name = f"{HOST_COOKIE_PREFIX}{bare_name}"
    secure = is_secure_cookie(request, config)
    if not secure:
        response.delete_cookie(
            key=bare_name,
            path="/",
            secure=False,
            httponly=True,
            samesite="lax",
        )
    response.delete_cookie(
        key=host_name,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def _normalize_http_share_cookies(request: Request, config: Any | None = None) -> None:
    """Expose unprefixed HTTP share cookies under the canonical prefix for downstream route readers.

    Only runs in self-hosted plain HTTP mode (``not is_secure_cookie(request, config)``).
    Never runs in Cloud mode or over HTTPS, so unprefixed share cookies are never accepted there.
    """
    if is_secure_cookie(request, config):
        return
    cookies = getattr(request, "cookies", None)
    if not isinstance(cookies, dict):
        return
    for name, value in list(cookies.items()):
        if (
            name.startswith(SHARE_COOKIE_BASE_PREFIX)
            and len(name) > len(SHARE_COOKIE_BASE_PREFIX)
            and value
        ):
            host_key = f"{HOST_COOKIE_PREFIX}{name}"
            if host_key not in cookies:
                cookies[host_key] = value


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
    session_cookie = get_cookie_value(request, SESSION_COOKIE_BASE_NAME)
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

    if not is_secure_cookie(request):
        _normalize_http_share_cookies(request)
        for name, value in list(request.cookies.items()):
            if name.startswith(SHARE_COOKIE_BASE_PREFIX) and len(name) > len(
                SHARE_COOKIE_BASE_PREFIX
            ):
                slug = name[len(SHARE_COOKIE_BASE_PREFIX) :]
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
    3. Cookie: __Host-recteon_token (or recteon_token on self-hosted plain HTTP)
    4. Query: ?share=
    5. Cookie: __Host-recteon_share_<slug> (or recteon_share_<slug> on self-hosted plain HTTP)
    """
    _normalize_http_share_cookies(request)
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

    session_cookie = get_cookie_value(request, SESSION_COOKIE_BASE_NAME)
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
        or get_cookie_value(request, SESSION_COOKIE_BASE_NAME).strip()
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
