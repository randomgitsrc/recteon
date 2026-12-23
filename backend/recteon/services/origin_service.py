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


def _is_default_team_accessible(
    session: Session,
    team_id: int,
    user_id: int | None,
) -> bool:
    """Return True iff team_id exists and (when user_id is given) user_id is owner or member."""
    from sqlmodel import select

    from recteon.models import TeamMember

    team = session.get(Team, team_id)
    if team is None:
        return False
    if user_id is None:
        return True
    if team.owner_id == user_id:
        return True
    membership = session.exec(
        select(TeamMember).where(
            TeamMember.team_id == team.id,
            TeamMember.user_id == user_id,
        )
    ).first()
    return membership is not None


def resolve_effective_credential_defaults(
    default_visibility: str | None,
    default_team_id: int | None,
    *,
    session: Session | None = None,
    user_id: int | None = None,
) -> tuple[str | None, int | None]:
    """Resolve effective (default_visibility, default_team_id) fail-closed without expanding visibility.

    Authoritative truth table across publishing, get_profile, OAuth consent, and Settings:
    - (None, None)                      -> (None, None)        [preserve global caller default]
    - (None, T)     [T valid]           -> (None, T)           [publish to team T]
    - (None, T)     [T deleted/inacc.]  -> ("private", None)   [fail-closed, never public]
    - ("private", * )                   -> ("private", None)   [always private, stale team ignored]
    - ("public", None)                  -> ("public", None)    [publish public]
    - ("public", T) [T valid]           -> ("team", T)         [legacy conflict: keep stricter team]
    - ("public", T) [T deleted/inacc.]  -> ("private", None)   [fail-closed, never expand to public]
    - ("team", None)                    -> ("private", None)   [dangling team -> fail-closed private]
    - ("team", T)   [T valid]           -> ("team", T)         [publish to team T]
    - ("team", T)   [T deleted/inacc.]  -> ("private", None)   [fail-closed, never public/other team]
    """
    vis_norm = (default_visibility or "").strip().lower() or None
    if vis_norm == "private":
        return ("private", None)

    team_valid = default_team_id is not None
    if team_valid and session is not None:
        team_valid = _is_default_team_accessible(session, int(default_team_id), user_id)

    if vis_norm == "team":
        if team_valid:
            return ("team", default_team_id)
        return ("private", None)

    if vis_norm == "public":
        if default_team_id is not None:
            if team_valid:
                return ("team", default_team_id)
            return ("private", None)
        return ("public", None)

    # vis_norm is None (unset)
    if default_team_id is not None:
        if team_valid:
            return (None, default_team_id)
        return ("private", None)
    return (None, None)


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
                eff_vis, eff_team_id = resolve_effective_credential_defaults(
                    key.default_visibility,
                    key.default_team_id,
                    session=session,
                    user_id=key.user_id,
                )
                credential.default_team_id = eff_team_id
                credential.default_visibility = eff_vis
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
                eff_vis, eff_team_id = resolve_effective_credential_defaults(
                    grant.default_visibility,
                    grant.default_team_id,
                    session=session,
                    user_id=grant.user_id,
                )
                credential.default_team_id = eff_team_id
                credential.default_visibility = eff_vis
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


def _utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.isoformat() + "Z"
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_and_normalize_governance(
    session: Session,
    *,
    user_id: int,
    display_label: str | None = None,
    agent_key: str | None = None,
    client_type: str | None = None,
    notes: str | None = None,
    default_team_id: int | None = None,
    default_visibility: str | None = None,
    delete_policy: str | None = None,
    exclude_api_key_id: int | None = None,
    exclude_grant_id: int | None = None,
    existing_default_team_id: int | None = None,
    existing_default_visibility: str | None = None,
    fields_set: set[str] | None = None,
) -> dict[str, Any]:
    """Validate optional credential governance metadata and return normalized updates."""
    from recteon.database import is_agent_key_available
    from recteon.exceptions import ConflictError, ParameterValidationError
    from recteon.models import (
        AGENT_KEY_PATTERN,
        CREDENTIAL_DELETE_POLICY_VALUES,
        CREDENTIAL_VISIBILITY_VALUES,
        TeamMember,
    )

    updates: dict[str, Any] = {}
    check = (lambda name: name in fields_set) if fields_set is not None else (lambda _name: True)

    if check("display_label") and (fields_set is not None or display_label is not None):
        if display_label is None or not str(display_label).strip():
            updates["display_label"] = None
        else:
            updates["display_label"] = str(display_label).strip()[:120]

    if check("agent_key") and (fields_set is not None or agent_key is not None):
        if agent_key is None or not str(agent_key).strip():
            updates["agent_key"] = None
        else:
            import re

            cleaned = str(agent_key).strip()
            if not re.match(AGENT_KEY_PATTERN, cleaned):
                raise ParameterValidationError(
                    "agent_key must be lowercase slug format (2-64 chars, letters/digits/hyphens/underscores, starting with letter/digit)"
                )
            exclude_auth_type = "api_key" if exclude_api_key_id is not None else ("oauth" if exclude_grant_id is not None else None)
            exclude_id = exclude_api_key_id if exclude_api_key_id is not None else exclude_grant_id
            if not is_agent_key_available(
                session,
                user_id=user_id,
                agent_key=cleaned,
                exclude_auth_type=exclude_auth_type,
                exclude_id=exclude_id,
            ):
                raise ConflictError(
                    f"agent_key '{cleaned}' is already used by another active connection. "
                    "Choose a different key or revoke the existing active connection in Settings."
                )
            updates["agent_key"] = cleaned

    if check("client_type") and (fields_set is not None or client_type is not None):
        if client_type is None or not str(client_type).strip():
            updates["client_type"] = None
        else:
            updates["client_type"] = str(client_type).strip().lower()[:64]

    if check("notes") and (fields_set is not None or notes is not None):
        if notes is None or not str(notes).strip():
            updates["notes"] = None
        else:
            updates["notes"] = str(notes).strip()[:500]

    if check("default_team_id") and (fields_set is not None or default_team_id is not None):
        if default_team_id is None or (isinstance(default_team_id, str) and not default_team_id.strip()):
            updates["default_team_id"] = None
        else:
            raw_team = default_team_id
            team = None
            if isinstance(raw_team, int) or (isinstance(raw_team, str) and raw_team.strip().isdigit()):
                team = session.get(Team, int(str(raw_team).strip()))
            elif isinstance(raw_team, str):
                team = session.exec(
                    __import__("sqlmodel").select(Team).where(Team.slug == raw_team.strip())
                ).first()
            if team is None:
                raise ParameterValidationError(f"default_team_id not found: {default_team_id}")
            if team.owner_id != user_id:
                membership = session.exec(
                    __import__("sqlmodel").select(TeamMember).where(
                        TeamMember.team_id == team.id,
                        TeamMember.user_id == user_id,
                    )
                ).first()
                if membership is None:
                    raise ParameterValidationError("User is not a member of default_team_id")
            updates["default_team_id"] = int(team.id)

    if check("default_visibility") and (fields_set is not None or default_visibility is not None):
        if default_visibility is None or not str(default_visibility).strip():
            updates["default_visibility"] = None
        else:
            vis = str(default_visibility).strip().lower()
            if vis not in CREDENTIAL_VISIBILITY_VALUES:
                raise ParameterValidationError(
                    f"Invalid default_visibility '{default_visibility}'. Must be one of: {', '.join(sorted(CREDENTIAL_VISIBILITY_VALUES))}"
                )
            updates["default_visibility"] = vis

    if check("delete_policy") and (fields_set is not None or delete_policy is not None):
        if delete_policy is None or not str(delete_policy).strip():
            updates["delete_policy"] = "any"
        else:
            pol = str(delete_policy).strip().lower()
            if pol not in CREDENTIAL_DELETE_POLICY_VALUES:
                raise ParameterValidationError(
                    f"Invalid delete_policy '{delete_policy}'. Must be one of: {', '.join(sorted(CREDENTIAL_DELETE_POLICY_VALUES))}"
                )
            updates["delete_policy"] = pol

    # Enforce consistency between default_visibility and default_team_id across both
    # full updates and partial single-field updates so a stale or conflicting
    # default_team_id can never bypass validation or silently route entries to a team.
    eff_existing_vis, eff_existing_team_id = resolve_effective_credential_defaults(
        existing_default_visibility,
        existing_default_team_id,
        session=session,
        user_id=user_id,
    )
    if "default_visibility" in updates:
        vis_val = updates["default_visibility"]
        if vis_val in ("private", "public"):
            if "default_team_id" in updates and updates["default_team_id"] is not None:
                raise ParameterValidationError(
                    "default_team_id can only be set when default_visibility is 'team' or unset"
                )
            updates["default_team_id"] = None
        elif vis_val is None:
            if "default_team_id" not in updates:
                updates["default_team_id"] = None
        elif vis_val == "team":
            effective_team_id = (
                updates.get("default_team_id", eff_existing_team_id)
            )
            if effective_team_id is None:
                raise ParameterValidationError(
                    "default_team_id is required when default_visibility is 'team'"
                )
    elif "default_team_id" in updates:
        new_team_id = updates["default_team_id"]
        if new_team_id is not None and eff_existing_vis in ("private", "public"):
            raise ParameterValidationError(
                "default_team_id cannot be set while default_visibility is 'private' or 'public'; "
                "update default_visibility to 'team' or clear it first"
            )
        if new_team_id is None and eff_existing_vis == "team":
            raise ParameterValidationError(
                "default_team_id is required when default_visibility is 'team'"
            )

    return updates


def compute_credential_activity_stats(
    session: Session,
    *,
    auth_type: str,
    credential_id: int | None,
) -> dict[str, int]:
    """Compute 7d and 30d activity counts from EntryAuditEvent for a credential."""
    from datetime import timedelta

    from sqlmodel import select

    if credential_id is None:
        return {
            "created_7d": 0,
            "created_30d": 0,
            "updated_30d": 0,
            "deleted_30d": 0,
            "total_30d": 0,
        }
    now = _now_naive_utc()
    cutoff_7d = now - timedelta(days=7)
    cutoff_30d = now - timedelta(days=30)

    events = session.exec(
        select(EntryAuditEvent).where(
            EntryAuditEvent.actor_auth_type == auth_type,
            EntryAuditEvent.actor_credential_id == credential_id,
            EntryAuditEvent.created_at >= cutoff_30d,
        )
    ).all()

    created_7d = 0
    created_30d = 0
    updated_30d = 0
    deleted_30d = 0
    for ev in events:
        ev_ts = ev.created_at
        if ev_ts is not None and ev_ts.tzinfo is not None:
            ev_ts = ev_ts.astimezone(timezone.utc).replace(tzinfo=None)
        if ev.action == "create":
            created_30d += 1
            if ev_ts is not None and ev_ts >= cutoff_7d:
                created_7d += 1
        elif ev.action in ("update", "archive", "restore", "visibility_change"):
            updated_30d += 1
        elif ev.action == "delete":
            deleted_30d += 1

    return {
        "created_7d": created_7d,
        "created_30d": created_30d,
        "updated_30d": updated_30d,
        "deleted_30d": deleted_30d,
        "total_30d": len(events),
    }


def build_credential_introspection(
    session: Session,
    credential: Credential | None,
) -> dict[str, Any] | None:
    """Return safe credential self-introspection object for GET /api/v1/auth/me."""
    if credential is None:
        return None
    if credential.kind not in (CredentialKind.OAUTH_ACCESS_TOKEN, CredentialKind.API_KEY):
        return None
    hydrate_credential(session, credential)
    effective_vis, effective_team_id = resolve_effective_credential_defaults(
        credential.default_visibility,
        credential.default_team_id,
        session=session,
        user_id=credential.user_id,
    )
    default_team_slug = None
    if effective_team_id is not None:
        team_row = session.get(Team, effective_team_id)
        if team_row is not None:
            default_team_slug = team_row.slug
    return {
        "id": credential.effective_credential_id,
        "auth_type": credential.effective_auth_type,
        "agent_key": credential.agent_key,
        "display_label": credential.display_label,
        "client_type": credential.client_type,
        "default_team_id": effective_team_id,
        "default_team_slug": default_team_slug,
        "default_visibility": effective_vis,
        "delete_policy": credential.delete_policy or "any",
        "scopes": sorted(credential.scopes) if credential.scopes else [],
    }


def build_entry_origin_payload(entry: Any) -> dict[str, Any]:
    """Build full origin object for authorized entry detail responses."""
    return {
        "created_by": entry.created_by_snapshot
        if entry.created_by_snapshot is not None
        else (
            {
                "auth_type": entry.created_by_auth_type,
                "credential_id": entry.created_by_credential_id,
            }
            if entry.created_by_auth_type is not None or entry.created_by_credential_id is not None
            else None
        ),
        "updated_by": entry.updated_by_snapshot
        if entry.updated_by_snapshot is not None
        else (
            {
                "auth_type": entry.updated_by_auth_type,
                "credential_id": entry.updated_by_credential_id,
            }
            if entry.updated_by_auth_type is not None or entry.updated_by_credential_id is not None
            else None
        ),
        "declared_context": entry.declared_context,
    }


def build_entry_origin_summary(entry: Any) -> dict[str, Any] | None:
    """Build compact origin summary for authorized entry list responses."""
    snap = entry.created_by_snapshot if isinstance(entry.created_by_snapshot, dict) else {}
    updated_snap = entry.updated_by_snapshot if isinstance(entry.updated_by_snapshot, dict) else {}
    if not snap and entry.created_by_auth_type is None and entry.created_by_credential_id is None:
        return None
    summary: dict[str, Any] = {
        "auth_type": entry.created_by_auth_type or snap.get("auth_type"),
        "credential_id": entry.created_by_credential_id or snap.get("credential_id"),
        "agent_key": snap.get("agent_key"),
        "display_label": snap.get("display_label"),
        "client_type": snap.get("client_type"),
    }
    if updated_snap and (
        entry.updated_by_credential_id != entry.created_by_credential_id
        or entry.updated_by_auth_type != entry.created_by_auth_type
    ):
        summary["updated_by_agent_key"] = updated_snap.get("agent_key")
        summary["updated_by_display_label"] = updated_snap.get("display_label")
    return summary


def serialize_audit_event(event: EntryAuditEvent) -> dict[str, Any]:
    """Serialize an EntryAuditEvent row without exposing secrets."""
    return {
        "id": event.id,
        "entry_id": event.entry_id,
        "entry_slug": event.entry_slug,
        "team_id": event.team_id,
        "owner_user_id": event.owner_user_id,
        "action": event.action,
        "actor_user_id": event.actor_user_id,
        "actor_auth_type": event.actor_auth_type,
        "actor_credential_id": event.actor_credential_id,
        "actor_snapshot": event.actor_snapshot,
        "mcp_tool_name": event.mcp_tool_name,
        "request_id": event.request_id,
        "declared_session_ref": event.declared_session_ref,
        "diff_summary": event.diff_summary,
        "created_at": _utc_iso(event.created_at),
    }


def entry_matches_origin_filters(
    entry: Any,
    *,
    created_by_agent: str | None = None,
    client_type: str | None = None,
    auth_type: str | None = None,
    created_by_credential_id: int | None = None,
) -> bool:
    """Return True if an Entry row matches all requested origin filters."""
    snap = entry.created_by_snapshot if isinstance(entry.created_by_snapshot, dict) else {}
    if created_by_agent and (snap.get("agent_key") or "").lower() != created_by_agent.strip().lower():
        return False
    if client_type and (snap.get("client_type") or "").lower() != client_type.strip().lower():
        return False
    if auth_type:
        effective_auth = entry.created_by_auth_type or snap.get("auth_type") or ""
        if effective_auth.lower() != auth_type.strip().lower():
            return False
    return created_by_credential_id is None or entry.created_by_credential_id == created_by_credential_id

