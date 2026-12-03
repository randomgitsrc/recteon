"""Built-in OAuth 2.1 Authorization Server core for Recteon."""

from recteon.oauth.grants import (
    RecteonAuthorizationCodeGrant,
    RecteonRefreshTokenGrant,
    RecteonRevocationEndpoint,
    StrictS256CodeChallenge,
    register_grants,
)
from recteon.oauth.starlette_adapter import (
    StarletteAuthorizationServer,
    StarletteJsonRequest,
    StarletteOAuth2Request,
)
from recteon.oauth.store import (
    OAuthClientWrapper,
    OAuthGrantAdapter,
    OAuthStore,
    derive_issuer,
    register_oauth_token_resolver,
    resolve_access_token,
)

__all__ = [
    "OAuthClientWrapper",
    "OAuthGrantAdapter",
    "OAuthStore",
    "RecteonAuthorizationCodeGrant",
    "RecteonRefreshTokenGrant",
    "RecteonRevocationEndpoint",
    "StarletteAuthorizationServer",
    "StarletteJsonRequest",
    "StarletteOAuth2Request",
    "StrictS256CodeChallenge",
    "derive_issuer",
    "register_grants",
    "register_oauth_token_resolver",
    "resolve_access_token",
]
