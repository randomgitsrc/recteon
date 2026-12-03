"""Starlette/FastAPI adapter for authlib.oauth2.rfc6749.AuthorizationServer."""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from functools import cached_property
from typing import Any
from urllib.parse import parse_qsl

from authlib.oauth2.rfc6749 import (
    AuthorizationServer,
    InsecureTransportError,
    JsonPayload,
    JsonRequest,
    OAuth2Payload,
    OAuth2Request,
)
from fastapi import Request
from fastapi.responses import Response
from sqlalchemy import Engine

from recteon.oauth.store import DEFAULT_ACCESS_AUDIENCE, OAuthStore, derive_issuer

logger = logging.getLogger(__name__)

_current_issuer_var: ContextVar[str] = ContextVar("recteon_oauth_issuer", default="")
_current_audience_var: ContextVar[str | None] = ContextVar("recteon_oauth_audience", default=None)


def _parse_cached_form(request: Request) -> dict[str, list[str]]:
    cached_form = getattr(request, "_form", None)
    if cached_form is not None:
        grouped: dict[str, list[str]] = defaultdict(list)
        items = (
            cached_form.multi_items()
            if hasattr(cached_form, "multi_items")
            else cached_form.items()
        )
        for key, value in items:
            grouped[str(key)].append(str(value))
        return grouped

    cached_body = getattr(request, "_body", None)
    if cached_body:
        content_type = (request.headers.get("content-type") or "").lower()
        if "application/x-www-form-urlencoded" in content_type:
            grouped = defaultdict(list)
            for key, value in parse_qsl(cached_body.decode("utf-8"), keep_blank_values=True):
                grouped[key].append(value)
            return grouped
    return {}


class StarletteOAuth2Payload(OAuth2Payload):
    """OAuth2Payload wrapping Starlette query parameters and parsed form data."""

    def __init__(
        self,
        request: Request,
        form_data: Mapping[str, Any] | None = None,
    ) -> None:
        self._request = request
        self._form_data = form_data

    def _iter_form_items(self) -> list[tuple[str, Any]]:
        if self._form_data is not None:
            if hasattr(self._form_data, "multi_items"):
                return [(str(k), v) for k, v in self._form_data.multi_items()]
            return [(str(k), v) for k, v in self._form_data.items()]
        grouped = _parse_cached_form(self._request)
        items: list[tuple[str, Any]] = []
        for key, vals in grouped.items():
            for val in vals:
                items.append((key, val))
        return items

    @cached_property
    def data(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for key, val in self._request.query_params.multi_items():
            if key not in merged:
                merged[key] = val
        for key, val in self._iter_form_items():
            merged[key] = val
        return merged

    @cached_property
    def datalist(self) -> defaultdict[str, list[Any]]:
        values: defaultdict[str, list[Any]] = defaultdict(list)
        for key, val in self._request.query_params.multi_items():
            values[key].append(val)
        for key, val in self._iter_form_items():
            values[key].append(val)
        return values


class StarletteOAuth2Request(OAuth2Request):
    """OAuth2Request backed by a Starlette/FastAPI Request."""

    def __init__(
        self,
        request: Request,
        form_data: Mapping[str, Any] | None = None,
    ) -> None:
        uri = str(request.url)
        try:
            super().__init__(method=request.method, uri=uri, headers=request.headers)
        except InsecureTransportError:
            self.method = request.method
            self.uri = uri
            self.headers = request.headers or {}
            self._body = None
            self.payload = None
            self.client = None
            self.auth_method = None
            self.user = None
            self.authorization_code = None
            self.refresh_token = None
            self.credential = None
            self._scope = None

        self._request = request
        self._form_data = form_data
        self.payload = StarletteOAuth2Payload(request, form_data=form_data)
        self.grant_id: int | None = None
        self.parent_token_id: int | None = None
        self.consent_pending_id: int | None = None

    @property
    def args(self):
        return self._request.query_params

    @cached_property
    def form(self) -> dict[str, Any]:
        if self._form_data is not None:
            if hasattr(self._form_data, "multi_items"):
                return {str(k): v for k, v in self._form_data.multi_items()}
            return dict(self._form_data)
        grouped = _parse_cached_form(self._request)
        return {key: vals[-1] for key, vals in grouped.items() if vals}


class StarletteJsonPayload(JsonPayload):
    """JsonPayload wrapping parsed Starlette JSON request body."""

    def __init__(self, data: Any) -> None:
        self._data = data

    @property
    def data(self) -> Any:
        return self._data


class StarletteJsonRequest(JsonRequest):
    """JsonRequest backed by a Starlette/FastAPI Request."""

    def __init__(self, request: Request, json_data: Any = None) -> None:
        super().__init__(request.method, str(request.url), request.headers)
        self._request = request
        if json_data is None:
            cached_body = getattr(request, "_body", None)
            if cached_body:
                try:
                    json_data = json.loads(cached_body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    json_data = {}
            else:
                json_data = {}
        self.payload = StarletteJsonPayload(json_data)


class StarletteAuthorizationServer(AuthorizationServer):
    """Starlette/FastAPI AuthorizationServer built on authlib.oauth2.rfc6749."""

    def __init__(
        self,
        store: OAuthStore | None = None,
        *,
        config: Any | None = None,
        engine: Engine | None = None,
        query_client: Callable[[str], Any] | None = None,
        save_token: Callable[[dict[str, Any], OAuth2Request], Any] | None = None,
        scopes_supported: list[str] | None = None,
    ) -> None:
        if store is None and engine is not None:
            store = OAuthStore(engine=engine, config=config)
        self.store = store
        self._config = config if config is not None else (store.config if store is not None else None)
        self._query_client = query_client
        self._save_token = save_token
        self._error_uris: list[tuple[str, str]] | None = None

        if scopes_supported is not None:
            resolved_scopes = list(scopes_supported)
        elif self._config is not None and getattr(self._config, "oauth", None) is not None:
            resolved_scopes = list(getattr(self._config.oauth, "allowed_scopes", ["read", "write"]))
        else:
            resolved_scopes = ["read", "write"]

        super().__init__(scopes_supported=resolved_scopes)
        self.register_token_generator("default", self._default_token_generator)

    def _default_token_generator(
        self,
        grant_type: str,
        client: Any,
        user: Any = None,
        scope: str | None = None,
        expires_in: int | None = None,
        include_refresh_token: bool = True,
    ) -> dict[str, Any]:
        if self.store is None:
            raise RuntimeError("OAuthStore is required to generate tokens")
        issuer = _current_issuer_var.get() or derive_issuer(self._config)
        audience = _current_audience_var.get() or DEFAULT_ACCESS_AUDIENCE
        ttl = expires_in if expires_in is not None else self.store.access_token_ttl
        access_token = self.store.generate_access_token(
            client=client,
            user=user,
            scope=scope,
            expires_in=ttl,
            issuer=issuer,
            audience=audience,
        )
        token: dict[str, Any] = {
            "token_type": "Bearer",
            "access_token": access_token,
            "expires_in": ttl,
        }
        if include_refresh_token:
            token["refresh_token"] = self.store.generate_refresh_token()
        if scope:
            token["scope"] = scope
        return token

    def query_client(self, client_id: str) -> Any:
        if self._query_client is not None:
            return self._query_client(client_id)
        if self.store is not None:
            return self.store.query_client(client_id)
        raise RuntimeError("No query_client or store configured")

    def save_token(self, token: dict[str, Any], request: OAuth2Request) -> Any:
        if self._save_token is not None:
            return self._save_token(token, request)
        if self.store is not None:
            return self.store.save_token(token, request)
        raise RuntimeError("No save_token or store configured")

    def get_error_uri(self, request: Any, error: Any) -> str | None:
        if self._error_uris:
            return dict(self._error_uris).get(error.error)
        return None

    def create_oauth2_request(self, request: Any) -> OAuth2Request:
        if isinstance(request, OAuth2Request):
            return request
        return StarletteOAuth2Request(request)

    async def create_oauth2_request_async(self, request: Request) -> StarletteOAuth2Request:
        form_data = None
        if request.method in ("POST", "PUT", "PATCH"):
            content_type = (request.headers.get("content-type") or "").lower()
            if (
                "application/x-www-form-urlencoded" in content_type
                or "multipart/form-data" in content_type
            ):
                form_data = await request.form()
        return StarletteOAuth2Request(request, form_data=form_data)

    def create_json_request(self, request: Any) -> JsonRequest:
        if isinstance(request, JsonRequest):
            return request
        return StarletteJsonRequest(request)

    async def create_json_request_async(self, request: Request) -> StarletteJsonRequest:
        try:
            json_data = await request.json()
        except Exception:
            json_data = {}
        return StarletteJsonRequest(request, json_data=json_data)

    def handle_response(self, status_code: int, payload: Any, headers: Any) -> Response:
        if isinstance(payload, dict):
            content: str | bytes = json.dumps(payload)
        elif payload is None:
            content = ""
        else:
            content = payload

        response = Response(content=content, status_code=status_code)
        header_items = headers.items() if isinstance(headers, dict) else (headers or [])
        seen_headers: set[str] = set()
        for key, value in header_items:
            lower = key.lower()
            if lower == "content-length":
                continue
            if lower not in seen_headers:
                response.headers[key] = value
                seen_headers.add(lower)
            else:
                response.headers.append(key, value)
        return response

    def send_signal(self, name: str, *args: Any, **kwargs: Any) -> None:
        logger.debug("OAuth signal %s", name)

    def create_token_response(self, request: Any = None) -> Response:
        issuer = ""
        if isinstance(request, StarletteOAuth2Request):
            issuer = derive_issuer(self._config, request._request)
        elif request is not None and hasattr(request, "base_url"):
            issuer = derive_issuer(self._config, request)
        else:
            issuer = derive_issuer(self._config)

        token = _current_issuer_var.set(issuer)
        try:
            return super().create_token_response(request)
        finally:
            _current_issuer_var.reset(token)

    async def handle_token_request(self, request: Request) -> Response:
        oauth_req = await self.create_oauth2_request_async(request)
        return self.create_token_response(oauth_req)

    async def handle_revocation_request(self, request: Request) -> Response:
        oauth_req = await self.create_oauth2_request_async(request)
        return self.create_endpoint_response("revocation", oauth_req)

    async def get_consent_grant_async(self, request: Request, end_user: Any = None) -> Any:
        oauth_req = await self.create_oauth2_request_async(request)
        return self.get_consent_grant(oauth_req, end_user=end_user)

    async def handle_authorization_response(
        self,
        request: Request,
        grant_user: Any = None,
        grant: Any = None,
    ) -> Response:
        oauth_req = await self.create_oauth2_request_async(request)
        return self.create_authorization_response(
            oauth_req,
            grant_user=grant_user,
            grant=grant,
        )
