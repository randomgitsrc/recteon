"""Rate limiting module using slowapi."""

import logging

from slowapi import Limiter
from slowapi.util import get_remote_address

logger = logging.getLogger(__name__)

limiter = Limiter(key_func=get_remote_address, swallow_errors=True)


def _login_limit_provider() -> str:
    return "10/minute"


def _captcha_limit_provider() -> str:
    return "60/minute"


def _entries_limit_provider() -> str:
    return "60/minute"


def _entries_auth_limit_provider() -> str:
    return "120/minute"


def entries_rate_limit_key(request) -> str:
    """Tiered rate-limit key for write endpoints: user:<id> for authenticated principals, ip:<addr> for anonymous."""
    try:
        from recteon.auth import resolve_principal

        cred = resolve_principal(request)
        if cred is not None and cred.user_id is not None:
            return f"user:{cred.user_id}"
    except Exception:
        pass
    return f"ip:{get_remote_address(request)}"


def login_rate_limit() -> str:
    """Dynamic rate limit for login/register endpoints."""
    return _login_limit_provider()


def captcha_rate_limit() -> str:
    """Dynamic rate limit for captcha endpoints."""
    return _captcha_limit_provider()


def entries_rate_limit(key: str | None = None) -> str:
    """Dynamic tiered rate limit for entries write endpoints."""
    if key and str(key).startswith("user:"):
        return _entries_auth_limit_provider()
    return _entries_limit_provider()


def entries_authenticated_rate_limit() -> str:
    """Return current authenticated write rate limit."""
    return _entries_auth_limit_provider()


def set_login_rate_limit(limit: str) -> None:
    """Update the login/register rate limit at runtime."""
    global _login_limit_provider

    def _login_limit_provider():
        return limit

    logger.info(f"Login rate limit set to {limit}")


def set_captcha_rate_limit(limit: str) -> None:
    """Update the captcha endpoint rate limit at runtime."""
    global _captcha_limit_provider

    def _captcha_limit_provider():
        return limit

    logger.info(f"Captcha rate limit set to {limit}")


def set_entries_rate_limit(limit: str) -> None:
    """Update the entries write endpoints rate limit at runtime."""
    global _entries_limit_provider

    def _entries_limit_provider():
        return limit

    logger.info(f"Entries rate limit set to {limit}")


def set_entries_authenticated_rate_limit(limit: str) -> None:
    """Update the authenticated entries write rate limit at runtime."""
    global _entries_auth_limit_provider

    def _entries_auth_limit_provider():
        return limit

    logger.info(f"Authenticated entries rate limit set to {limit}")


def _oauth_token_limit_provider() -> str:
    return "30/minute"


def _oauth_consent_limit_provider() -> str:
    return "30/minute"


def _oauth_admin_limit_provider() -> str:
    return "30/minute"


def oauth_token_rate_limit() -> str:
    """Dynamic rate limit for the AS token/revoke endpoints."""
    return _oauth_token_limit_provider()


def oauth_consent_rate_limit() -> str:
    """Dynamic rate limit for the consent-context / consent submission endpoints."""
    return _oauth_consent_limit_provider()


def oauth_admin_rate_limit() -> str:
    """Dynamic rate limit for admin OAuth client management endpoints."""
    return _oauth_admin_limit_provider()


def set_oauth_token_rate_limit(limit: str) -> None:
    """Update the AS token endpoint rate limit at runtime."""
    global _oauth_token_limit_provider

    def _oauth_token_limit_provider():
        return limit

    logger.info(f"OAuth token rate limit set to {limit}")


def set_oauth_consent_rate_limit(limit: str) -> None:
    """Update the consent endpoint rate limit at runtime."""
    global _oauth_consent_limit_provider

    def _oauth_consent_limit_provider():
        return limit

    logger.info(f"OAuth consent rate limit set to {limit}")


def set_oauth_admin_rate_limit(limit: str) -> None:
    """Update the admin OAuth client endpoint rate limit at runtime."""
    global _oauth_admin_limit_provider

    def _oauth_admin_limit_provider():
        return limit

    logger.info(f"OAuth admin rate limit set to {limit}")


def _oauth_introspect_limit_provider() -> str:
    return "120/minute"


def oauth_introspect_rate_limit() -> str:
    """Dynamic rate limit for the first-party token introspection endpoint."""
    return _oauth_introspect_limit_provider()
