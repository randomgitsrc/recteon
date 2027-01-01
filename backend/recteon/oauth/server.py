"""OAuth 2.1 authorization-server surface: consent, token, revocation and admin clients.

Route surface (see P2-design §7.4 / `## UI 设计` for the ownership split):

* ``GET  /api/v1/oauth/consent-context`` — validates the authorization request,
  persists an ``OAuthConsentPending`` row and returns its one-time ``csrf_token``.
* ``POST /api/v1/oauth/authorize/consent`` — CSRF-protected approve/deny that
  returns ``{"redirect_to": ...}`` (never HTML, never a grant on denial).
* ``POST /oauth/token`` / ``POST /oauth/revoke`` — protocol endpoints. The token
  path deliberately has **no** ``/api/v1`` prefix: the MCP client (b11) and the
  P3 tests both target ``/oauth/token``.
* ``GET/DELETE /api/v1/auth/oauth/grants[/{id}]`` — user-facing authorized apps.
* ``POST/GET/DELETE /api/v1/admin/oauth/clients[/{id}]`` — admin client management,
  all guarded by ``require_admin`` (which also blocks OAuth tokens, §7.4 C1).

The whole surface is only mounted when ``config.oauth.enabled`` is true; ``mount_oauth``
must be called before ``_setup_static_files`` so the SPA catch-all cannot swallow
``/.well-known/*`` (BDD-19).
"""

from __future__ import annotations

import json
import secrets
import time
from types import SimpleNamespace
from typing import Any

from authlib.common.urls import add_params_to_uri
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session, select

from recteon.api.rate_limit import (
    limiter,
    oauth_admin_rate_limit,
    oauth_consent_rate_limit,
    oauth_token_rate_limit,
)
from recteon.auth import require_admin
from recteon.exceptions import NotFoundError, ValidationError
from recteon.models import OAuthClient, User
from recteon.oauth.cimd import (
    is_cimd_client_id,
    is_valid_redirect_uri,
    resolve_or_sync_cimd_client,
)
from recteon.oauth.csrf import consume_consent_csrf, get_oauth_store, peek_consent_csrf
from recteon.oauth.grants import register_grants
from recteon.oauth.starlette_adapter import StarletteAuthorizationServer
from recteon.oauth.store import (
    OAuthClientWrapper,
    OAuthStore,
    derive_issuer,
    normalize_scopes_str,
    parse_scopes,
)
from recteon.oauth.wellknown import wellknown_router
from recteon.security.credential_limit import (
    GRANTABLE_SCOPES,
    require_trusted_management_auth,
)
from recteon.timefmt import utc_iso_z

router = APIRouter(tags=["oauth"])

AUTHORIZATION_CODE_LENGTH = 48
SUPPORTED_RESPONSE_TYPES = frozenset({"code"})
SUPPORTED_GRANT_TYPES = frozenset({"authorization_code", "refresh_token"})
SUPPORTED_CLIENT_AUTH_METHODS = frozenset(
    {"none", "client_secret_basic", "client_secret_post"}
)
DEFAULT_GRANT_TYPES = ["authorization_code", "refresh_token"]
DENIED_ERROR = "access_denied"
PROTOCOL_SCOPES = frozenset({"offline_access"})
MAX_DYNAMIC_REDIRECT_URIS = 10


class OAuthClientCreateRequest(BaseModel):
    """Admin payload for creating (or idempotently ensuring) an OAuth client."""

    model_config = ConfigDict(extra="ignore")

    client_id: str
    client_name: str
    redirect_uris: list[str]
    grant_types: list[str] | None = None
    response_types: list[str] | None = None
    token_endpoint_auth_method: str = "none"
    scope: str | None = None
    client_secret: str | None = None


class DynamicClientRegistrationRequest(BaseModel):
    """RFC 7591 dynamic client registration request payload."""

    model_config = ConfigDict(extra="ignore")

    client_name: str | None = None
    redirect_uris: list[str] = []
    grant_types: list[str] | None = None
    response_types: list[str] | None = None
    token_endpoint_auth_method: str = "none"
    scope: str | None = None


def _validation_error(code: str, message: str, details: Any = None) -> ValidationError:
    error = ValidationError(message, details)
    error.error_code = code
    return error


async def _read_consent_payload(request: Request) -> dict[str, Any]:
    """Accept both JSON (frontend/unit tests) and form-encoded (E2E) submissions."""
    body = await request.body()
    if not body:
        return {}
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise _validation_error("invalid_request", "Malformed JSON body") from exc
        return parsed if isinstance(parsed, dict) else {}
    form = await request.form()
    return {str(key): value for key, value in form.multi_items()}


def get_authorization_server(request: Request) -> StarletteAuthorizationServer:
    """Return (and lazily build) the per-app authorization server."""
    app = request.app
    cached = getattr(app.state, "oauth_service", None)
    if isinstance(cached, StarletteAuthorizationServer):
        return cached

    store = get_oauth_store(request)
    server = StarletteAuthorizationServer(store=store, config=getattr(app.state, "config", None))
    register_grants(server, store=store)
    app.state.oauth_service = server
    return server


def _allowed_config_scopes(request: Request) -> frozenset[str]:
    config = getattr(request.app.state, "config", None)
    oauth_cfg = getattr(config, "oauth", None)
    configured = getattr(oauth_cfg, "allowed_scopes", None) or ["read", "write"]
    return frozenset(str(scope) for scope in configured) & GRANTABLE_SCOPES


def _allow_public_clients(request: Request) -> bool:
    config = getattr(request.app.state, "config", None)
    oauth_cfg = getattr(config, "oauth", None)
    return bool(getattr(oauth_cfg, "allow_public_clients", False))


def _resolve_client(store: OAuthStore, client_id: str) -> OAuthClient:
    client = store.get_client_model(client_id)
    if client is None or not client.is_active or client.revoked_at is not None:
        raise _validation_error("invalid_client", "Invalid client_id or redirect_uri")
    return client


def _oauth_config(request: Request):
    config = getattr(request.app.state, "config", None)
    return getattr(config, "oauth", None)


def _cimd_enabled(request: Request) -> bool:
    return bool(getattr(_oauth_config(request), "cimd_enabled", False))


def _cimd_allowed_hosts(request: Request) -> list[str]:
    return list(getattr(_oauth_config(request), "cimd_allowed_hosts", None) or [])


def _dynamic_registration_enabled(request: Request) -> bool:
    return getattr(_oauth_config(request), "client_registration", "disabled") == "dynamic"


async def _resolve_client_with_cimd(
    request: Request, store: OAuthStore, client_id: str
) -> OAuthClient:
    if _cimd_enabled(request) and is_cimd_client_id(client_id):
        if not _allow_public_clients(request):
            raise _validation_error(
                "public_clients_disabled",
                "Public clients are disabled (oauth.allow_public_clients=false)",
            )
        http_client = getattr(request.app.state, "cimd_http_client", None)
        skip_dns_check = bool(getattr(request.app.state, "cimd_skip_dns_check", False))
        allowed_scopes = " ".join(sorted(_allowed_config_scopes(request)))
        try:
            return await resolve_or_sync_cimd_client(
                store,
                client_id,
                allowed_scopes=allowed_scopes,
                allowed_hosts=_cimd_allowed_hosts(request),
                http_client=http_client,
                skip_dns_check=skip_dns_check,
            )
        except ValueError as exc:
            raise _validation_error("invalid_client", str(exc)) from exc
    return _resolve_client(store, client_id)


def _validate_requested_scopes(
    request: Request, client: OAuthClient, raw_scope: str | None
) -> str:
    client_scopes = parse_scopes(client.scope) - PROTOCOL_SCOPES
    raw_requested = parse_scopes(raw_scope) if raw_scope else frozenset(client_scopes)
    business_requested = raw_requested - PROTOCOL_SCOPES
    if not business_requested:
        if raw_requested & PROTOCOL_SCOPES:
            business_requested = frozenset(_allowed_config_scopes(request) & client_scopes)
        if not business_requested:
            raise _validation_error("scope_forbidden", "Requested scope is forbidden")
    forbidden = sorted(business_requested - (_allowed_config_scopes(request) & client_scopes))
    if forbidden:
        raise _validation_error(
            "scope_forbidden",
            "Requested scope is forbidden",
            {"forbidden_scopes": forbidden},
        )
    return normalize_scopes_str(" ".join(sorted(business_requested)))


def _generate_authorization_code() -> str:
    return secrets.token_urlsafe(AUTHORIZATION_CODE_LENGTH)


@router.get("/api/v1/oauth/consent-context", include_in_schema=False)
@limiter.limit(oauth_consent_rate_limit)
async def get_consent_context(
    request: Request,
    client_id: str = Query(...),
    redirect_uri: str = Query(...),
    response_type: str = Query("code"),
    scope: str | None = Query(None),
    state: str | None = Query(None),
    code_challenge: str | None = Query(None),
    code_challenge_method: str | None = Query(None),
    resource: str | None = Query(None),
    user: User = Depends(require_trusted_management_auth),
) -> dict[str, Any]:
    store = get_oauth_store(request)
    client = await _resolve_client_with_cimd(request, store, client_id)

    if redirect_uri not in (client.redirect_uris or []):
        raise _validation_error("invalid_client", "Invalid client_id or redirect_uri")
    if response_type not in SUPPORTED_RESPONSE_TYPES:
        raise _validation_error("unsupported_response_type", "response_type must be 'code'")
    if not code_challenge or code_challenge_method != "S256":
        raise _validation_error("invalid_request", "PKCE S256 code_challenge is required")

    normalized_resource = resource.strip() if isinstance(resource, str) and resource.strip() else None
    if normalized_resource is not None and not is_valid_redirect_uri(normalized_resource):
        raise _validation_error("invalid_target", "resource must be a valid https:// or loopback http:// URI without fragments")
    normalized_scope = _validate_requested_scopes(request, client, scope)
    user_id = int(user.id or 0)

    pending, raw_csrf = store.create_pending_consent(
        user_id=user_id,
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope=normalized_scope,
        state=state,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        resource=normalized_resource,
    )

    existing_grant = store.get_active_grant(user_id, client_id)
    existing_governance: dict[str, Any] | None = None
    if existing_grant is not None:
        from sqlmodel import Session

        from recteon.models import Team
        from recteon.services.origin_service import resolve_effective_credential_defaults

        existing_team_slug: str | None = None
        with Session(store.engine) as session:
            effective_vis, effective_team_id = resolve_effective_credential_defaults(
                existing_grant.default_visibility,
                existing_grant.default_team_id,
                session=session,
                user_id=user_id,
            )
            if effective_team_id is not None:
                team_row = session.get(Team, effective_team_id)
                if team_row is not None:
                    existing_team_slug = team_row.slug
        existing_governance = {
            "display_label": existing_grant.display_label,
            "agent_key": existing_grant.agent_key,
            "default_visibility": effective_vis,
            "default_team_id": effective_team_id,
            "default_team_slug": existing_team_slug,
            "delete_policy": existing_grant.delete_policy or "any",
        }

    return {
        "client_id": client.client_id,
        "client_name": client.client_name,
        "scopes": sorted(parse_scopes(normalized_scope)),
        "scope": normalized_scope,
        "state": state,
        "redirect_uri": redirect_uri,
        "resource": normalized_resource,
        "csrf_token": raw_csrf,
        "request_id": pending.id,
        "expires_at": utc_iso_z(pending.expires_at),
        "already_granted": existing_grant is not None,
        "existing_governance": existing_governance,
    }


@router.post("/api/v1/oauth/authorize/consent", include_in_schema=False)
@limiter.limit(oauth_consent_rate_limit)
async def submit_consent(
    request: Request,
    user: User = Depends(require_trusted_management_auth),
) -> dict[str, Any]:
    store = get_oauth_store(request)
    payload = await _read_consent_payload(request)

    decision = str(payload.get("decision") or "")
    client_id = str(payload.get("client_id") or "")
    raw_state = payload.get("state")
    state = str(raw_state) if raw_state is not None else None

    if decision not in ("approve", "deny"):
        raise _validation_error("invalid_request", "decision must be 'approve' or 'deny'")
    if not client_id:
        raise _validation_error("invalid_request", "Missing 'client_id'")

    pending = peek_consent_csrf(request, user=user, client_id=client_id, state=state)
    client = _resolve_client(store, pending.client_id)

    issuer = derive_issuer(getattr(request.app.state, "config", None), request)

    if decision == "deny":
        consume_consent_csrf(request, pending)
        params = [("error", DENIED_ERROR)]
        if pending.state:
            params.append(("state", pending.state))
        if issuer:
            params.append(("iss", issuer))
        return {
            "decision": "deny",
            "redirect_to": add_params_to_uri(pending.redirect_uri, params),
        }

    user_id = int(user.id or 0)
    gov_keys = (
        "display_label",
        "agent_key",
        "client_type",
        "notes",
        "default_team_id",
        "default_visibility",
        "delete_policy",
    )
    gov_present = {k for k in gov_keys if k in payload}
    gov_updates: dict[str, Any] = {}

    if gov_present:
        from sqlmodel import Session

        from recteon.services.origin_service import validate_and_normalize_governance

        existing_grant = store.get_active_grant(user_id, pending.client_id)
        exclude_grant_id = existing_grant.id if existing_grant is not None else None
        with Session(store.engine) as session:
            gov_updates = validate_and_normalize_governance(
                session,
                user_id=user_id,
                display_label=payload.get("display_label"),
                agent_key=payload.get("agent_key"),
                client_type=payload.get("client_type"),
                notes=payload.get("notes"),
                default_team_id=payload.get("default_team_id"),
                default_visibility=payload.get("default_visibility"),
                delete_policy=payload.get("delete_policy"),
                exclude_grant_id=exclude_grant_id,
                existing_default_team_id=(
                    existing_grant.default_team_id if existing_grant is not None else None
                ),
                existing_default_visibility=(
                    existing_grant.default_visibility if existing_grant is not None else None
                ),
                fields_set=gov_present,
            )

    # All validation passed — now atomically consume CSRF and persist the grant.
    consume_consent_csrf(request, pending)

    grant = store.create_or_reuse_grant(user_id, pending.client_id, pending.scope or "")
    if grant.id is None:
        raise _validation_error("server_error", "Failed to persist authorization grant")

    if gov_updates:
        from sqlmodel import Session

        from recteon.models import OAuthGrant

        with Session(store.engine) as session:
            db_grant = session.get(OAuthGrant, grant.id)
            if db_grant is not None:
                for attr, val in gov_updates.items():
                    setattr(db_grant, attr, val)
                session.add(db_grant)
                session.commit()

    code = _generate_authorization_code()
    store.save_authorization_code(
        code,
        SimpleNamespace(
            payload=SimpleNamespace(
                data={
                    "code_challenge": pending.code_challenge,
                    "code_challenge_method": pending.code_challenge_method,
                    "state": pending.state,
                    "resource": pending.resource,
                },
                redirect_uri=pending.redirect_uri,
            ),
            client=OAuthClientWrapper(
                client, allow_public_clients=_allow_public_clients(request)
            ),
            user=user,
            scope=pending.scope,
            grant_id=grant.id,
            consent_pending_id=pending.id,
        ),
    )

    params = [("code", code)]
    if pending.state:
        params.append(("state", pending.state))
    if issuer:
        params.append(("iss", issuer))
    return {
        "decision": "approve",
        "grant_id": grant.id,
        "redirect_to": add_params_to_uri(pending.redirect_uri, params),
    }


@router.post("/oauth/token", include_in_schema=False)
@limiter.limit(oauth_token_rate_limit)
async def oauth_token_endpoint(request: Request) -> Any:
    server = get_authorization_server(request)
    return await server.handle_token_request(request)


@router.post("/oauth/revoke", include_in_schema=False)
@limiter.limit(oauth_token_rate_limit)
async def oauth_revoke_endpoint(request: Request) -> Any:
    server = get_authorization_server(request)
    return await server.handle_revocation_request(request)


@router.post("/oauth/register", status_code=201, include_in_schema=False)
@limiter.limit(oauth_token_rate_limit)
async def oauth_register_client(
    body: DynamicClientRegistrationRequest,
    request: Request,
) -> dict[str, Any]:
    if not _dynamic_registration_enabled(request):
        from recteon.exceptions import ForbiddenError

        raise ForbiddenError("Dynamic client registration is disabled")

    redirect_uris = list(dict.fromkeys(body.redirect_uris or []))
    if not redirect_uris or len(redirect_uris) > MAX_DYNAMIC_REDIRECT_URIS:
        raise _validation_error(
            "invalid_redirect_uri",
            "redirect_uris must contain between 1 and 10 valid URIs",
        )
    if not all(is_valid_redirect_uri(uri) for uri in redirect_uris):
        raise _validation_error(
            "invalid_redirect_uri",
            "Each redirect_uri must use https:// or loopback http:// without fragments",
        )

    auth_method = body.token_endpoint_auth_method or "none"
    if auth_method not in SUPPORTED_CLIENT_AUTH_METHODS:
        raise _validation_error(
            "invalid_client_metadata", "Unsupported token_endpoint_auth_method"
        )
    if auth_method == "none" and not _allow_public_clients(request):
        raise _validation_error(
            "public_clients_disabled",
            "Public clients are disabled (oauth.allow_public_clients=false)",
        )

    grant_types = list(body.grant_types or DEFAULT_GRANT_TYPES)
    if not grant_types or not set(grant_types) <= SUPPORTED_GRANT_TYPES:
        raise _validation_error("invalid_client_metadata", "Unsupported grant_types")
    response_types = list(body.response_types or ["code"])
    if not response_types or not set(response_types) <= SUPPORTED_RESPONSE_TYPES:
        raise _validation_error("invalid_client_metadata", "Unsupported response_types")

    allowed_scopes = _allowed_config_scopes(request)
    if body.scope:
        requested_business = parse_scopes(body.scope) - PROTOCOL_SCOPES
        if not requested_business:
            requested_business = allowed_scopes
        forbidden = sorted(requested_business - allowed_scopes)
        if forbidden:
            raise _validation_error(
                "invalid_client_metadata",
                "Requested scope is forbidden",
                {"forbidden_scopes": forbidden},
            )
        scope = normalize_scopes_str(" ".join(sorted(requested_business)))
    else:
        scope = " ".join(sorted(allowed_scopes))

    client_name = (body.client_name or "").strip()[:128] or "Dynamic OAuth Client"
    client_id = f"dcr_{secrets.token_urlsafe(18)}"
    plaintext_secret: str | None = None
    if auth_method != "none":
        plaintext_secret = secrets.token_urlsafe(32)

    store = get_oauth_store(request)
    client, _ = store.create_or_update_client(
        client_id=client_id,
        client_name=client_name,
        redirect_uris=redirect_uris,
        grant_types=grant_types,
        response_types=response_types,
        token_endpoint_auth_method=auth_method,
        scope=scope,
        client_secret=plaintext_secret,
        user_id=None,
    )

    payload: dict[str, Any] = {
        "client_id": client.client_id,
        "client_id_issued_at": int(time.time()),
        "client_name": client.client_name,
        "redirect_uris": list(client.redirect_uris or []),
        "grant_types": list(client.grant_types or []),
        "response_types": list(client.response_types or []),
        "token_endpoint_auth_method": client.token_endpoint_auth_method,
        "scope": client.scope,
    }
    if plaintext_secret is not None:
        payload["client_secret"] = plaintext_secret
        payload["client_secret_expires_at"] = 0
    return payload


@router.get("/api/v1/auth/oauth/grants")
async def list_oauth_grants(
    request: Request,
    user: User = Depends(require_trusted_management_auth),
) -> dict[str, Any]:
    from sqlmodel import Session

    from recteon.services.origin_service import compute_credential_activity_stats

    store = get_oauth_store(request)
    grants = store.list_user_grants(int(user.id or 0))
    client_names = {client.client_id: client.client_name for client in store.list_clients()}
    items: list[dict[str, Any]] = []
    from recteon.models import Team
    from recteon.services.origin_service import resolve_effective_credential_defaults

    with Session(store.engine) as session:
        resolved_grants = [
            (grant, *resolve_effective_credential_defaults(grant.default_visibility, grant.default_team_id, session=session, user_id=grant.user_id))
            for grant in grants
        ]
        team_ids = {eff_tid for _, _, eff_tid in resolved_grants if eff_tid is not None}
        team_slugs = {t.id: t.slug for t in [session.get(Team, tid) for tid in team_ids] if t is not None}
        for grant, eff_vis, eff_tid in resolved_grants:
            items.append(
                {
                    "grant_id": grant.id,
                    "client_id": grant.client_id,
                    "client_name": client_names.get(grant.client_id, grant.client_id),
                    "scopes": sorted(parse_scopes(grant.scopes)),
                    "created_at": utc_iso_z(grant.created_at),
                    "display_label": grant.display_label,
                    "agent_key": grant.agent_key,
                    "client_type": grant.client_type,
                    "notes": grant.notes,
                    "default_team_id": eff_tid,
                    "default_team_slug": (team_slugs.get(eff_tid) if eff_tid is not None else None),
                    "default_visibility": eff_vis,
                    "delete_policy": grant.delete_policy or "any",
                    "last_used_at": utc_iso_z(grant.last_used_at) if grant.last_used_at else None,
                    "last_tool_name": grant.last_tool_name,
                    "stats": compute_credential_activity_stats(
                        session, auth_type="oauth", credential_id=grant.id
                    ),
                }
            )
    return {"items": items}


@router.patch("/api/v1/auth/oauth/grants/{grant_id}")
async def update_oauth_grant(
    grant_id: int,
    request: Request,
    user: User = Depends(require_trusted_management_auth),
) -> dict[str, Any]:
    from sqlmodel import Session

    from recteon.models import OAuthGrant, Team
    from recteon.services.origin_service import (
        compute_credential_activity_stats,
        resolve_effective_credential_defaults,
        validate_and_normalize_governance,
    )

    try:
        payload = await request.json()
    except Exception as exc:
        raise _validation_error("invalid_request", "Request body must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise _validation_error("invalid_request", "Request body must be a JSON object")

    store = get_oauth_store(request)
    user_id = int(user.id or 0)
    gov_keys = (
        "display_label",
        "agent_key",
        "client_type",
        "notes",
        "default_team_id",
        "default_visibility",
        "delete_policy",
    )
    fields_set = {k for k in gov_keys if k in payload}
    client_names = {client.client_id: client.client_name for client in store.list_clients()}

    with Session(store.engine) as session:
        grant = session.get(OAuthGrant, grant_id)
        if grant is None or grant.user_id != user_id:
            raise NotFoundError("Grant not found")

        updates = validate_and_normalize_governance(
            session,
            user_id=user_id,
            display_label=payload.get("display_label"),
            agent_key=payload.get("agent_key"),
            client_type=payload.get("client_type"),
            notes=payload.get("notes"),
            default_team_id=payload.get("default_team_id"),
            default_visibility=payload.get("default_visibility"),
            delete_policy=payload.get("delete_policy"),
            exclude_grant_id=grant.id,
            existing_default_team_id=grant.default_team_id,
            existing_default_visibility=grant.default_visibility,
            fields_set=fields_set,
        )
        for attr, val in updates.items():
            setattr(grant, attr, val)
        session.add(grant)
        session.commit()
        session.refresh(grant)
        eff_vis, eff_tid = resolve_effective_credential_defaults(
            grant.default_visibility,
            grant.default_team_id,
            session=session,
            user_id=grant.user_id,
        )
        eff_team = session.get(Team, eff_tid) if eff_tid is not None else None
        return {
            "grant_id": grant.id,
            "client_id": grant.client_id,
            "client_name": client_names.get(grant.client_id, grant.client_id),
            "scopes": sorted(parse_scopes(grant.scopes)),
            "created_at": utc_iso_z(grant.created_at),
            "display_label": grant.display_label,
            "agent_key": grant.agent_key,
            "client_type": grant.client_type,
            "notes": grant.notes,
            "default_team_id": eff_tid,
            "default_team_slug": eff_team.slug if eff_team is not None else None,
            "default_visibility": eff_vis,
            "delete_policy": grant.delete_policy or "any",
            "last_used_at": utc_iso_z(grant.last_used_at) if grant.last_used_at else None,
            "last_tool_name": grant.last_tool_name,
            "stats": compute_credential_activity_stats(
                session, auth_type="oauth", credential_id=grant.id
            ),
        }


@router.delete("/api/v1/auth/oauth/grants/{grant_id}")
async def revoke_oauth_grant(
    grant_id: int,
    request: Request,
    user: User = Depends(require_trusted_management_auth),
) -> dict[str, Any]:
    store = get_oauth_store(request)
    if not store.revoke_grant(grant_id, user_id=int(user.id or 0)):
        raise NotFoundError("Grant not found")
    return {"grant_id": grant_id, "revoked": True}


def _client_payload(client: OAuthClient) -> dict[str, Any]:
    return {
        "client_id": client.client_id,
        "client_name": client.client_name,
        "redirect_uris": list(client.redirect_uris or []),
        "grant_types": list(client.grant_types or []),
        "response_types": list(client.response_types or []),
        "token_endpoint_auth_method": client.token_endpoint_auth_method,
        "scope": client.scope,
        "is_active": client.is_active,
        "created_at": utc_iso_z(client.created_at),
        "client_secret": None,
    }


@router.post("/api/v1/admin/oauth/clients", status_code=201)
@limiter.limit(oauth_admin_rate_limit)
async def create_oauth_client(
    body: OAuthClientCreateRequest,
    request: Request,
    response: Response,
    admin: User = Depends(require_admin),
) -> dict[str, Any]:
    if not body.redirect_uris:
        raise _validation_error("invalid_client_metadata", "redirect_uris must not be empty")
    if body.token_endpoint_auth_method not in SUPPORTED_CLIENT_AUTH_METHODS:
        raise _validation_error(
            "invalid_client_metadata", "Unsupported token_endpoint_auth_method"
        )
    if body.token_endpoint_auth_method == "none" and not _allow_public_clients(request):
        raise _validation_error(
            "public_clients_disabled",
            "Public clients are disabled (oauth.allow_public_clients=false)",
        )

    grant_types = list(body.grant_types or DEFAULT_GRANT_TYPES)
    if not set(grant_types) <= SUPPORTED_GRANT_TYPES:
        raise _validation_error("invalid_client_metadata", "Unsupported grant_types")
    response_types = list(body.response_types or ["code"])
    if not set(response_types) <= SUPPORTED_RESPONSE_TYPES:
        raise _validation_error("invalid_client_metadata", "Unsupported response_types")

    scope = body.scope or " ".join(sorted(_allowed_config_scopes(request)))
    store = get_oauth_store(request)
    plaintext_secret: str | None = None
    if body.token_endpoint_auth_method != "none":
        plaintext_secret = body.client_secret or secrets.token_urlsafe(32)

    client, created = store.create_or_update_client(
        client_id=body.client_id,
        client_name=body.client_name,
        redirect_uris=list(body.redirect_uris),
        grant_types=grant_types,
        response_types=response_types,
        token_endpoint_auth_method=body.token_endpoint_auth_method,
        scope=scope,
        client_secret=plaintext_secret,
        user_id=admin.id,
    )

    response.status_code = 201 if created else 200
    payload = _client_payload(client)
    payload["client_secret"] = plaintext_secret if created else None
    return payload


@router.get("/api/v1/admin/oauth/clients")
async def list_oauth_clients(
    request: Request,
    admin: User = Depends(require_admin),
) -> dict[str, Any]:
    store = get_oauth_store(request)
    with Session(store.engine) as session:
        clients = list(session.exec(select(OAuthClient).order_by(OAuthClient.client_id)).all())
        for client in clients:
            session.expunge(client)
    return {"items": [_client_payload(client) for client in clients]}


@router.delete("/api/v1/admin/oauth/clients/{client_id:path}")
async def delete_oauth_client(
    client_id: str,
    request: Request,
    admin: User = Depends(require_admin),
) -> dict[str, Any]:
    store = get_oauth_store(request)
    if not store.revoke_client(client_id):
        raise NotFoundError("OAuth client not found")
    return {"client_id": client_id, "revoked": True}


def _register_wellknown_flat(app: Any) -> None:
    """Register the discovery routes directly on the app.

    ``app.include_router`` wraps routes in a nested node on recent FastAPI
    releases, which would hide the ``/.well-known/*`` paths from the flat
    ``app.routes`` table that BDD-19 inspects. Registering them via
    ``add_api_route`` keeps them as first-class ``APIRoute`` entries.
    """
    for route in wellknown_router.routes:
        if not isinstance(route, APIRoute):
            continue
        app.add_api_route(
            route.path,
            route.endpoint,
            methods=sorted(route.methods),
            name=route.name,
            include_in_schema=route.include_in_schema,
        )


def mount_oauth(app: Any) -> None:
    """Mount the OAuth surface on ``app`` (call before ``_setup_static_files``)."""
    _register_wellknown_flat(app)
    app.include_router(router)
    app.state.oauth_store = OAuthStore(engine=app.state.engine, config=app.state.config)
    app.state.oauth_service = StarletteAuthorizationServer(
        store=app.state.oauth_store, config=app.state.config
    )
    register_grants(app.state.oauth_service, store=app.state.oauth_store)


__all__ = [
    "create_oauth_client",
    "delete_oauth_client",
    "get_authorization_server",
    "get_consent_context",
    "list_oauth_clients",
    "list_oauth_grants",
    "mount_oauth",
    "oauth_revoke_endpoint",
    "oauth_token_endpoint",
    "revoke_oauth_grant",
    "router",
    "submit_consent",
    "wellknown_router",
]
