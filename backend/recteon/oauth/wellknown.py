"""OAuth discovery metadata: authorization server (RFC 8414), OIDC alias, and PRM (RFC 9728).

All discovery endpoints must answer ``200 application/json`` for any ``Accept``
value — ``*/*``, ``application/json`` and ``text/html`` alike (BDD-16/17).
``text/html`` matters because the SPA catch-all would otherwise serve
``index.html`` for these paths; the router has to be mounted before
``_setup_static_files`` (BDD-19).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from recteon.oauth.store import derive_issuer

AUTHORIZATION_SERVER_PATH = "/.well-known/oauth-authorization-server"
OPENID_CONFIGURATION_PATH = "/.well-known/openid-configuration"
PROTECTED_RESOURCE_PATH = "/.well-known/oauth-protected-resource"

DEFAULT_AUTHORIZATION_SERVER_PATH = "/oauth/authorize"
DEFAULT_TOKEN_PATH = "/oauth/token"
DEFAULT_REVOCATION_PATH = "/oauth/revoke"
DEFAULT_REGISTRATION_PATH = "/oauth/register"

RESPONSE_TYPES_SUPPORTED = ["code"]
CODE_CHALLENGE_METHODS_SUPPORTED = ["S256"]
GRANT_TYPES_SUPPORTED = ["authorization_code", "refresh_token"]
TOKEN_ENDPOINT_AUTH_METHODS_SUPPORTED = ["none", "client_secret_basic", "client_secret_post"]
BEARER_METHODS_SUPPORTED = ["header"]

DEFAULT_SCOPES_SUPPORTED = ["read", "write"]

wellknown_router = APIRouter(tags=["oauth"])


def _oauth_config(request: Request):
    config = getattr(request.app.state, "config", None)
    return getattr(config, "oauth", None)


def _base_url(request: Request) -> str:
    config = getattr(request.app.state, "config", None)
    return derive_issuer(config, request).rstrip("/")


def _scopes_supported(request: Request) -> list[str]:
    oauth_cfg = _oauth_config(request)
    scopes = getattr(oauth_cfg, "allowed_scopes", None)
    if not scopes:
        return list(DEFAULT_SCOPES_SUPPORTED)
    return [str(scope) for scope in scopes]


def _json(payload: dict) -> JSONResponse:
    return JSONResponse(content=payload, media_type="application/json")


def build_authorization_server_metadata(request: Request) -> dict:
    base = _base_url(request)
    oauth_cfg = _oauth_config(request)
    metadata: dict = {
        "issuer": base,
        "authorization_endpoint": f"{base}{DEFAULT_AUTHORIZATION_SERVER_PATH}",
        "token_endpoint": f"{base}{DEFAULT_TOKEN_PATH}",
        "revocation_endpoint": f"{base}{DEFAULT_REVOCATION_PATH}",
        "response_types_supported": list(RESPONSE_TYPES_SUPPORTED),
        "response_modes_supported": ["query"],
        "grant_types_supported": list(GRANT_TYPES_SUPPORTED),
        "code_challenge_methods_supported": list(CODE_CHALLENGE_METHODS_SUPPORTED),
        "token_endpoint_auth_methods_supported": list(TOKEN_ENDPOINT_AUTH_METHODS_SUPPORTED),
        "scopes_supported": _scopes_supported(request),
        "authorization_response_iss_parameter_supported": True,
    }
    if getattr(oauth_cfg, "client_registration", "disabled") == "dynamic":
        metadata["registration_endpoint"] = f"{base}{DEFAULT_REGISTRATION_PATH}"
    if getattr(oauth_cfg, "cimd_enabled", False):
        metadata["client_id_metadata_document_supported"] = True
    return metadata


def build_protected_resource_metadata(request: Request) -> dict:
    base = _base_url(request)
    return {
        "resource": base,
        "authorization_servers": [base],
        "bearer_methods_supported": list(BEARER_METHODS_SUPPORTED),
        "scopes_supported": _scopes_supported(request),
    }


@wellknown_router.get(AUTHORIZATION_SERVER_PATH, include_in_schema=False)
async def oauth_authorization_server_metadata(request: Request) -> JSONResponse:
    return _json(build_authorization_server_metadata(request))


@wellknown_router.get(OPENID_CONFIGURATION_PATH, include_in_schema=False)
async def openid_configuration_metadata(request: Request) -> JSONResponse:
    return _json(build_authorization_server_metadata(request))


@wellknown_router.get(PROTECTED_RESOURCE_PATH, include_in_schema=False)
async def oauth_protected_resource_metadata(request: Request) -> JSONResponse:
    return _json(build_protected_resource_metadata(request))
