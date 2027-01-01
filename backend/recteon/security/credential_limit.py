"""L2 Credential scope normalization, limit checks, and first-party guards."""

from __future__ import annotations

import re

from fastapi import Depends, Request

from recteon.auth import _get_request, require_auth
from recteon.exceptions import ForbiddenError
from recteon.models import User
from recteon.security.credential import Credential, CredentialKind, classify

ALL_SCOPES: frozenset[str] = frozenset({"read", "write", "share", "delete"})
COMMENT_SCOPE: str = "comment"
GRANTABLE_SCOPES: frozenset[str] = ALL_SCOPES | frozenset({COMMENT_SCOPE})
COMMENT_IMPLYING_SCOPES: frozenset[str] = frozenset({COMMENT_SCOPE, "write"})

ACTION_TO_SCOPE: dict[str, str | None] = {
    "read": "read",
    "download": "read",
    "write": "write",
    "share": "share",
    "delete": "delete",
    "account": None,
}

ANONYMOUS_BASE_ACTIONS: frozenset[str] = frozenset({"read", "download"})

_READ_ONLY_SCOPES: frozenset[str] = frozenset({"read"})


def required_scope(scope_action: str) -> str | None:
    """Return the coarse scope required for an action, or None for account actions."""
    return ACTION_TO_SCOPE.get(scope_action)


def _parse_scope_string(raw: str) -> frozenset[str]:
    stripped = raw.strip()
    if not stripped:
        return frozenset()
    parts = re.split(r"[,\s]+", stripped)
    return frozenset(part for part in parts if part)


def normalize_scopes(credential: Credential | None) -> frozenset[str] | None:
    """Normalize credential scopes by kind, separating NULL legacy keys from empty sets.

    - SESSION_JWT / MASTER_KEY -> ALL_SCOPES
    - SHARE_TOKEN / SHARE_COOKIE -> frozenset({"read"})
    - API_KEY: None (DB NULL) -> ALL_SCOPES (legacy compatibility); "" -> frozenset()
    - OAUTH_ACCESS_TOKEN: None -> None (I2 default deny); empty/set -> parsed frozenset
    """
    if credential is None:
        return None

    kind = credential.kind
    if kind in (CredentialKind.SESSION_JWT, CredentialKind.MASTER_KEY):
        return ALL_SCOPES

    if kind in (CredentialKind.SHARE_TOKEN, CredentialKind.SHARE_COOKIE):
        return _READ_ONLY_SCOPES

    raw_scopes = credential.scopes
    if kind is CredentialKind.API_KEY:
        if raw_scopes is None:
            return ALL_SCOPES
        if isinstance(raw_scopes, str):
            return _parse_scope_string(raw_scopes)
        return frozenset(str(s).strip() for s in raw_scopes if str(s).strip())

    if kind is CredentialKind.OAUTH_ACCESS_TOKEN:
        if raw_scopes is None:
            return None
        if isinstance(raw_scopes, str):
            return _parse_scope_string(raw_scopes)
        return frozenset(str(s).strip() for s in raw_scopes if str(s).strip())

    return None


def credential_limit(
    credential: Credential | None,
    scope_action: str,
    *,
    allow_anonymous_create: bool = True,
) -> bool:
    """Evaluate L2 credential scope allowance for the requested scope_action."""
    if scope_action == "forbidden":
        if credential is None:
            return False
        if credential.kind is CredentialKind.OAUTH_ACCESS_TOKEN:
            return False
        if credential.kind in (CredentialKind.SESSION_JWT, CredentialKind.MASTER_KEY):
            return True
        if credential.kind is CredentialKind.API_KEY:
            return normalize_scopes(credential) == ALL_SCOPES
        return False

    if credential is None or credential.kind is CredentialKind.ANONYMOUS:
        if scope_action in ANONYMOUS_BASE_ACTIONS:
            return True
        if scope_action == "write":
            return allow_anonymous_create
        return False

    if scope_action == "comment":
        if credential is None or credential.kind in (
            CredentialKind.ANONYMOUS,
            CredentialKind.SHARE_TOKEN,
            CredentialKind.SHARE_COOKIE,
        ):
            return False
        if credential.kind in (CredentialKind.SESSION_JWT, CredentialKind.MASTER_KEY):
            return True
        scopes = normalize_scopes(credential)
        if scopes is None:
            return False
        return bool(scopes & COMMENT_IMPLYING_SCOPES)

    if scope_action not in ACTION_TO_SCOPE:
        return False

    req_scope = ACTION_TO_SCOPE[scope_action]
    if req_scope is None:
        return True

    scopes = normalize_scopes(credential)
    if scopes is None:
        return False

    return req_scope in scopes


def ensure_first_party_credential(target: Request | Credential | None) -> Credential | None:
    """Reject third-party OAuth tokens (and restricted keys) on forbidden endpoints."""
    if isinstance(target, Request):
        credential = getattr(target.state, "credential", None)
        if credential is None:
            credential = classify(target)
    else:
        credential = target

    if credential is not None and not credential_limit(credential, "forbidden"):
        if credential.kind is CredentialKind.OAUTH_ACCESS_TOKEN:
            raise ForbiddenError(
                "Third-party access tokens are not permitted for this operation"
            )
        raise ForbiddenError(
            "Credential scope does not permit this operation"
        )
    return credential


def require_non_oauth_auth(
    user: User = Depends(require_auth),
    request: Request | None = Depends(_get_request),
) -> User:
    """FastAPI dependency requiring first-party auth (blocks OAuth tokens with 403)."""
    if isinstance(request, Request):
        ensure_first_party_credential(request)
    return user


def require_trusted_management_auth(
    user: User = Depends(require_auth),
    request: Request | None = Depends(_get_request),
) -> User:
    """Require an interactive first-party session (or non-restricted management auth).

    Blocks both OAuth access tokens and user API keys with HTTP 403 so execution
    credentials cannot self-elevate or relax their own governance policies.
    """
    if isinstance(request, Request):
        credential = ensure_first_party_credential(request)
        if credential is not None and credential.kind is CredentialKind.API_KEY:
            raise ForbiddenError(
                "API keys are not permitted for account or credential management operations; use an interactive session"
            )
    return user
