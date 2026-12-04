"""Shared API-layer helper functions (deduplicated).

These helpers were previously duplicated across entries.py, files.py, and auth.py.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

from fastapi import Request

from recteon.models import User
from recteon.security.credential import (
    SESSION_FULL_SCOPES,
    SHARE_COOKIE_PREFIX,
    Credential,
    CredentialKind,
    classify,
)

logger = logging.getLogger(__name__)

_SEARCH_ENGINES = {"google.", "bing.", "duckduckgo.", "baidu.", "yahoo.", "yandex.", "sogou."}
_SOCIAL_PLATFORMS = {"twitter.", "x.com", "facebook.", "linkedin.", "reddit.", "weibo.", "github.com"}


def _detect_channel(request: Request, slug: str | None = None) -> str:
    source = request.headers.get("X-Recteon-Source", "").lower()
    if source == "mcp":
        return "mcp"
    if "share=" in str(request.url.query):
        return "share"
    if slug:
        cookie_name = f"{SHARE_COOKIE_PREFIX}{slug}"
        if request.cookies.get(cookie_name):
            return "share"
    return "api"


def _classify_source(referer: str | None, request_host: str | None) -> str:
    if not referer:
        return "direct"
    try:
        ref_host = urlparse(referer).hostname or ""
        ref_host_lower = ref_host.lower()
    except Exception:
        return "other"

    if request_host:
        req_host_lower = request_host.lower().split(":")[0]
        if ref_host_lower == req_host_lower:
            return "internal"
    if any(engine in ref_host_lower for engine in _SEARCH_ENGINES):
        return "search"
    if any(social in ref_host_lower for social in _SOCIAL_PLATFORMS):
        return "social"
    return "other"


async def _record_read_async(
    app_state: Any,
    entry_id: int | None,
    entry_owner_id: int | None,
    action: str,
    channel: str,
    reader_id: int | None,
    reader_ip: str | None,
    request: Request | None = None,
) -> None:
    """Record a read event asynchronously (fire-and-forget)."""
    source = "direct"
    if request:
        referer = request.headers.get("Referer")
        host = request.base_url.hostname
        source = _classify_source(referer, host)
    try:
        rts = app_state.read_tracking_service
        if hasattr(rts, "enqueue_read"):
            rts.enqueue_read(
                entry_id=entry_id,
                entry_owner_id=entry_owner_id,
                action=action,
                channel=channel,
                reader_id=reader_id,
                reader_ip=reader_ip,
                source=source,
            )
        else:
            rts.record_read(
                entry_id=entry_id,
                entry_owner_id=entry_owner_id,
                action=action,
                channel=channel,
                reader_id=reader_id,
                reader_ip=reader_ip,
                source=source,
            )
    except Exception as e:
        logger.warning("Failed to record read event: %s", e)


def _is_global_api_key_auth(request: Request, current_user: User | None) -> bool:
    """Check if request is authenticated via global master API key (no user binding)."""
    if hasattr(request.state, "credential"):
        credential = request.state.credential
    else:
        credential = classify(request)
    return credential is not None and credential.kind is CredentialKind.MASTER_KEY


def _credential_for_user(user: User | None) -> Credential | None:
    """Build a full-scope session credential snapshot for a resolved user."""
    if user is None:
        return None
    return Credential(
        kind=CredentialKind.SESSION_JWT,
        material="",
        user_id=user.id,
        user=user,
        scopes=SESSION_FULL_SCOPES,
    )


def _user_or_master_credential(
    request: Request, current_user: User | None
) -> Credential | None:
    """Return the request's real credential, falling back to a session snapshot.

    Share-derived credentials are not user authority, so they fall back to the
    resolved user's session credential instead of being propagated.
    """
    cred = getattr(request.state, "credential", None)
    if cred is not None and cred.kind not in (
        CredentialKind.SHARE_TOKEN,
        CredentialKind.SHARE_COOKIE,
    ):
        return cred
    return _credential_for_user(current_user)
