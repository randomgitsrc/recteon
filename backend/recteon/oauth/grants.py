"""OAuth 2.1 grant implementations and registration for Recteon AS.

Enforces PKCE S256 on authorization_code, single-use authorization codes,
and refresh token rotation with full grant-chain revocation on replay.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from authlib.oauth2.rfc6749 import (
    InvalidGrantError,
    InvalidRequestError,
    grants,
)
from authlib.oauth2.rfc7009 import RevocationEndpoint
from authlib.oauth2.rfc7636 import CodeChallenge
from authlib.oauth2.rfc7636.challenge import (
    CODE_CHALLENGE_PATTERN,
    CODE_VERIFIER_PATTERN,
    compare_s256_code_challenge,
)
from sqlmodel import Session, select

from recteon.models import OAuthGrant, OAuthToken
from recteon.oauth.cimd import is_valid_redirect_uri
from recteon.oauth.starlette_adapter import _current_audience_var
from recteon.oauth.store import (
    DEFAULT_ACCESS_AUDIENCE,
    AuthorizationCodeRecord,
    OAuthGrantAdapter,
    OAuthStore,
    RefreshTokenRecord,
)
from recteon.security.grant_model import GrantLifecycle, GrantState

if TYPE_CHECKING:
    from recteon.oauth.starlette_adapter import StarletteAuthorizationServer


class StrictS256CodeChallenge(CodeChallenge):
    """PKCE extension enforcing S256 for every authorization code exchange."""

    DEFAULT_CODE_CHALLENGE_METHOD = "S256"
    SUPPORTED_CODE_CHALLENGE_METHOD = ["S256"]
    CODE_CHALLENGE_METHODS = {"S256": compare_s256_code_challenge}

    def validate_code_challenge(self, grant: Any, redirect_uri: str) -> None:
        request = grant.request
        challenge = request.payload.data.get("code_challenge")
        method = request.payload.data.get("code_challenge_method")

        if not challenge:
            raise InvalidRequestError("Missing 'code_challenge'")

        if len(request.payload.datalist.get("code_challenge", [])) > 1:
            raise InvalidRequestError("Multiple 'code_challenge' in request.")

        if not CODE_CHALLENGE_PATTERN.match(challenge):
            raise InvalidRequestError("Invalid 'code_challenge'")

        if not method:
            raise InvalidRequestError("Missing 'code_challenge_method'")

        if len(request.payload.datalist.get("code_challenge_method", [])) > 1:
            raise InvalidRequestError("Multiple 'code_challenge_method' in request.")

        if method != "S256":
            raise InvalidRequestError("Unsupported 'code_challenge_method'")

    def validate_code_verifier(self, grant: Any, result: Any) -> None:
        request = grant.request
        verifier = request.form.get("code_verifier")
        authorization_code = request.authorization_code

        if not verifier:
            raise InvalidRequestError("Missing 'code_verifier'")

        if not CODE_VERIFIER_PATTERN.match(verifier):
            raise InvalidRequestError("Invalid 'code_verifier'")

        challenge = self.get_authorization_code_challenge(authorization_code)
        method = self.get_authorization_code_challenge_method(authorization_code)
        if not challenge or method != "S256":
            raise InvalidGrantError("PKCE S256 is required.")

        if not compare_s256_code_challenge(verifier, challenge):
            raise InvalidGrantError(description="Code challenge failed.")


class RecteonAuthorizationCodeGrant(grants.AuthorizationCodeGrant):
    """Authorization Code grant with mandatory PKCE S256 and single-use consumption."""

    TOKEN_ENDPOINT_AUTH_METHODS = ["none", "client_secret_basic", "client_secret_post"]

    def _get_store(self) -> OAuthStore:
        return self.server.store

    def save_authorization_code(self, code: str, request: Any) -> Any:
        return self._get_store().save_authorization_code(code, request)

    def query_authorization_code(self, code: str, client: Any) -> AuthorizationCodeRecord | None:
        return self._get_store().query_authorization_code(code, client)

    def delete_authorization_code(self, authorization_code: AuthorizationCodeRecord) -> None:
        self._get_store().consume_authorization_code(authorization_code)

    def authenticate_user(self, authorization_code: AuthorizationCodeRecord) -> Any:
        return self._get_store().authenticate_user(authorization_code.user_id)

    def create_token_response(self):
        client = self.request.client
        authorization_code = self.request.authorization_code
        store = self._get_store()

        user = self.authenticate_user(authorization_code)
        if not user:
            raise InvalidGrantError("There is no 'user' for this code.")

        if authorization_code.grant_id is not None:
            with Session(store.engine) as session:
                grant_row = session.exec(
                    select(OAuthGrant).where(OAuthGrant.id == authorization_code.grant_id)
                ).first()
                if (
                    grant_row is None
                    or GrantLifecycle.check(OAuthGrantAdapter(grant_row)) is not GrantState.ACTIVE
                ):
                    raise InvalidGrantError("Associated grant is inactive or revoked.")

        if not store.consume_authorization_code(authorization_code):
            raise InvalidGrantError("Invalid 'code' in request.")

        raw_req_resource = self.request.form.get("resource") if hasattr(self.request, "form") else None
        req_resource = raw_req_resource.strip() if isinstance(raw_req_resource, str) and raw_req_resource.strip() else None
        if req_resource is not None and not is_valid_redirect_uri(req_resource):
            raise InvalidRequestError("Invalid 'resource' parameter.")
        bound_resource = authorization_code.resource
        if bound_resource and req_resource and req_resource != bound_resource:
            raise InvalidGrantError("Token request 'resource' does not match authorization request.")
        effective_resource = bound_resource or req_resource
        effective_aud = effective_resource or DEFAULT_ACCESS_AUDIENCE

        self.request.user = user
        self.request.grant_id = authorization_code.grant_id
        self.request.resource = effective_resource

        scope = authorization_code.get_scope()
        aud_token = _current_audience_var.set(effective_aud)
        try:
            token = self.generate_token(
                user=user,
                scope=scope,
                include_refresh_token=client.check_grant_type("refresh_token"),
            )
        finally:
            _current_audience_var.reset(aud_token)
        self.save_token(token)
        return 200, token, self.TOKEN_RESPONSE_HEADER


class RecteonRefreshTokenGrant(grants.RefreshTokenGrant):
    """Refresh Token grant enforcing rotation and full grant-chain revocation on replay."""

    INCLUDE_NEW_REFRESH_TOKEN = True
    TOKEN_ENDPOINT_AUTH_METHODS = ["none", "client_secret_basic", "client_secret_post"]

    def _get_store(self) -> OAuthStore:
        return self.server.store

    def authenticate_refresh_token(self, refresh_token: str) -> RefreshTokenRecord | None:
        return self._get_store().authenticate_refresh_token(refresh_token)

    def authenticate_user(self, refresh_token: RefreshTokenRecord) -> Any:
        return self._get_store().authenticate_user(refresh_token.user_id)

    def revoke_old_credential(self, refresh_token: RefreshTokenRecord) -> None:
        self._get_store().revoke_refresh_token(refresh_token)

    def create_token_response(self):
        refresh_token = self.request.refresh_token
        store = self._get_store()

        user = self.authenticate_user(refresh_token)
        if not user:
            raise InvalidGrantError("There is no 'user' for this token.")

        raw_req_resource = self.request.form.get("resource") if hasattr(self.request, "form") else None
        req_resource = raw_req_resource.strip() if isinstance(raw_req_resource, str) and raw_req_resource.strip() else None
        if req_resource is not None and not is_valid_redirect_uri(req_resource):
            raise InvalidRequestError("Invalid 'resource' parameter.")
        bound_resource = refresh_token.resource
        if bound_resource and req_resource and req_resource != bound_resource:
            raise InvalidGrantError("Refresh request 'resource' does not match granted resource.")
        effective_resource = bound_resource or req_resource
        effective_aud = effective_resource or DEFAULT_ACCESS_AUDIENCE

        persistent_mode = store.refresh_token_rotation == "persistent"
        if persistent_mode:
            if not store.extend_refresh_token(refresh_token):
                raise InvalidGrantError("Refresh token is inactive or revoked.")
            self.request.persist_refresh_token = False
        else:
            if not store.revoke_refresh_token(refresh_token):
                raise InvalidGrantError("Refresh token replay detected.")
            self.request.persist_refresh_token = True

        self.request.user = user
        self.request.grant_id = refresh_token.grant_id
        self.request.parent_token_id = refresh_token.token_id
        self.request.resource = effective_resource

        aud_token = _current_audience_var.set(effective_aud)
        try:
            if persistent_mode:
                scope = self.request.payload.scope or refresh_token.get_scope()
                token = self.generate_token(
                    user=user,
                    scope=scope,
                    include_refresh_token=False,
                )
                presented_rt = self.request.form.get("refresh_token") if hasattr(self.request, "form") else None
                if presented_rt:
                    token["refresh_token"] = presented_rt
            else:
                token = self.issue_token(user, refresh_token)
        finally:
            _current_audience_var.reset(aud_token)
        self.save_token(token)
        return 200, token, self.TOKEN_RESPONSE_HEADER


class _RevocableTokenAdapter:
    """Adapter exposing check_client() for authlib RevocationEndpoint."""

    def __init__(self, token_row: OAuthToken, client_id: str | None) -> None:
        self.token_row = token_row
        self.client_id = client_id

    def check_client(self, client: Any) -> bool:
        if not self.client_id:
            return False
        return self.client_id == client.get_client_id()


class RecteonRevocationEndpoint(RevocationEndpoint):
    """RFC 7009 token revocation endpoint backed by OAuthStore."""

    CLIENT_AUTH_METHODS = ["none", "client_secret_basic", "client_secret_post"]

    def query_token(self, token_string: str, token_type_hint: str | None) -> _RevocableTokenAdapter | None:
        store: OAuthStore = self.server.store
        token_row = store.query_token_for_revocation(token_string, token_type_hint)
        if token_row is None:
            return None
        client_id = token_row.client_id
        if not client_id and token_row.grant_id is not None:
            with Session(store.engine) as session:
                grant_row = session.exec(
                    select(OAuthGrant).where(OAuthGrant.id == token_row.grant_id)
                ).first()
                if grant_row is not None:
                    client_id = grant_row.client_id
        return _RevocableTokenAdapter(token_row, client_id)

    def revoke_token(self, token: _RevocableTokenAdapter, request: Any) -> None:
        self.server.store.revoke_single_token(token.token_row)


def register_grants(
    server: StarletteAuthorizationServer,
    *,
    store: OAuthStore | None = None,
    require_pkce: bool = True,
) -> None:
    """Register OAuth 2.1 grants (PKCE S256 auth code, rotating refresh) and revocation."""
    if store is not None and getattr(server, "store", None) is None:
        server.store = store
    server.register_grant(
        RecteonAuthorizationCodeGrant,
        [StrictS256CodeChallenge(required=require_pkce)],
    )
    server.register_grant(RecteonRefreshTokenGrant)
    server.register_endpoint(RecteonRevocationEndpoint)
