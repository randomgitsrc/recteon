"""Helpers for G4 credential hydration, origin stamping, default policies, and audit events."""

from __future__ import annotations

import contextlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from recteon.models import ApiKey, EntryAuditEvent, OAuthClient, OAuthGrant, Team
from recteon.security.credential import Credential, CredentialKind, sanitize_mcp_tool_name

logger = logging.getLogger(__name__)


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hydrate_credential(
    session: Session,
    credential: Credential | None,
) -> Credential | None:
    """Populate credential governance and origin metadata from DB without failing legacy flows."""
    if credential is None:
        return None

    if credential.kind is CredentialKind.API_KEY and credential.api_key_id is not None:
        with contextlib.suppress(Exception):
            key = session.get(ApiKey, credential.api_key_id)
            if key is not None:
                credential.credential_id = key.id
                credential.auth_type = "api_key"
                credential.agent_key = key.agent_key
                credential.display_label = key.display_label
                credential.client_type = key.client_type
                credential.default_team_id = key.default_team_id
                credential.default_visibility = key.default_visibility
                credential.delete_policy = key.delete_policy or "any"
    elif credential.kind is CredentialKind.OAUTH_ACCESS_TOKEN and credential.grant_id is not None:
        with contextlib.suppress(Exception):
            grant = session.get(OAuthGrant, credential.grant_id)
            if grant is not None:
                credential.credential_id = grant.id
                credential.auth_type = "oauth"
                credential.agent_key = grant.agent_key
                credential.display_label = grant.display_label
                credential.client_type = grant.client_type
                credential.default_team_id = grant.default_team_id
                credential.default_visibility = grant.default_visibility
                credential.delete_policy = grant.delete_policy or "any"
                client = session.exec(
                    __import__("sqlmodel").select(OAuthClient).where(
                        OAuthClient.client_id == grant.client_id
                    )
                ).first()
                if client is not None:
                    credential.client_name = client.client_name
    elif credential.kind is CredentialKind.SESSION_JWT:
        credential.auth_type = credential.auth_type or "session"
        credential.credential_id = None
    elif credential.kind is CredentialKind.MASTER_KEY:
        credential.auth_type = credential.auth_type or "master_key"
        credential.credential_id = None

    return credential


def touch_credential_usage(
    session: Session,
    credential: Credential | None,
    *,
    mcp_tool_name: str | None = None,
) -> None:
    """Update last_used_at (and optional sanitized last_tool_name) on the backing credential."""
    if credential is None:
        return
    clean_tool = sanitize_mcp_tool_name(mcp_tool_name or credential.mcp_tool_name)
    now = _now_naive_utc()

    if credential.kind is CredentialKind.API_KEY and credential.api_key_id is not None:
        with contextlib.suppress(Exception):
            key = session.get(ApiKey, credential.api_key_id)
            if key is not None:
                key.last_used_at = now
                if clean_tool is not None:
                    key.last_tool_name = clean_tool
                session.add(key)
    elif credential.kind is CredentialKind.OAUTH_ACCESS_TOKEN and credential.grant_id is not None:
        with contextlib.suppress(Exception):
            grant = session.get(OAuthGrant, credential.grant_id)
            if grant is not None:
                grant.last_used_at = now
                if clean_tool is not None:
                    grant.last_tool_name = clean_tool
                session.add(grant)


def sanitize_declared_context(
    raw: Any,
    *,
    client_ref: str | None = None,
) -> dict[str, Any] | None:
    """Normalize untrusted declared_context into a JSON-safe dict marked unverified.

    Always isolated from server-derived origin snapshots.
    """
    ctx: dict[str, Any] = {}
    if isinstance(raw, dict):
        # Ensure JSON serializability and bound size
        try:
            serialized = json.dumps(raw, ensure_ascii=False)
            if len(serialized) <= 8192:
                ctx = json.loads(serialized)
        except (TypeError, ValueError):
            ctx = {}
    if isinstance(client_ref, str) and client_ref.strip():
        ctx["client_ref"] = client_ref.strip()[:256]
    if not ctx:
        return None
    ctx["verified"] = False
    return ctx


def resolve_default_team_slug(
    session: Session,
    credential: Credential | None,
) -> str | None:
    """Resolve credential.default_team_id to a team slug if present."""
    if credential is None or credential.default_team_id is None:
        return None
    team = session.get(Team, credential.default_team_id)
    return team.slug if team is not None else None


def resolve_effective_is_public(
    credential: Credential | None,
    *,
    is_public: bool,
    is_public_explicit: bool,
    is_anonymous: bool,
    has_team: bool,
) -> bool:
    """Apply visibility precedence: anonymous > team > explicit > credential default > caller default."""
    if is_anonymous:
        return True
    if has_team:
        return False
    if is_public_explicit:
        return bool(is_public)
    default_vis = (credential.default_visibility or "").strip().lower() if credential else ""
    if default_vis == "public":
        return True
    if default_vis in ("private", "team"):
        return False
    return bool(is_public)


def record_audit_event(
    session: Session,
    *,
    entry_id: int | None,
    entry_slug: str | None,
    team_id: int | None,
    owner_user_id: int | None,
    action: str,
    credential: Credential | None,
    actor_user_id: int | None = None,
    mcp_tool_name: str | None = None,
    request_id: str | None = None,
    declared_session_ref: str | None = None,
    diff_summary: dict[str, Any] | None = None,
) -> EntryAuditEvent:
    """Persist an EntryAuditEvent in the active DB session."""
    clean_tool = sanitize_mcp_tool_name(
        mcp_tool_name or (credential.mcp_tool_name if credential is not None else None)
    )
    resolved_actor_id = (
        actor_user_id
        if actor_user_id is not None
        else (credential.user_id if credential is not None else None)
    )
    snapshot = credential.build_origin_snapshot() if credential is not None else None
    event = EntryAuditEvent(
        entry_id=entry_id,
        entry_slug=entry_slug,
        team_id=team_id,
        owner_user_id=owner_user_id,
        action=action,
        actor_user_id=resolved_actor_id,
        actor_auth_type=credential.effective_auth_type if credential is not None else None,
        actor_credential_id=(
            credential.effective_credential_id if credential is not None else None
        ),
        actor_snapshot=snapshot,
        mcp_tool_name=clean_tool,
        request_id=(request_id[:128] if isinstance(request_id, str) and request_id else None),
        declared_session_ref=(
            declared_session_ref[:256]
            if isinstance(declared_session_ref, str) and declared_session_ref
            else None
        ),
        diff_summary=diff_summary,
    )
    session.add(event)
    return event
