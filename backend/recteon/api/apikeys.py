"""API Key management routes."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlmodel import Field, Session, SQLModel, select

from recteon.exceptions import ConflictError
from recteon.models import ApiKey, ApiKeyCreate, User
from recteon.security.credential_limit import require_trusted_management_auth
from recteon.services.apikey_service import ApiKeyService, get_apikey_service

router = APIRouter(prefix="/api/v1/apikeys", tags=["apikeys"])


class ApiKeyCreateRequest(ApiKeyCreate):
    """Request schema extending ApiKeyCreate with optional scope and governance fields."""

    scopes: list[str] | str | None = Field(
        default=None,
        description="Optional list of scopes (None = full access for compatibility)",
    )
    display_label: str | None = None
    agent_key: str | None = None
    client_type: str | None = None
    notes: str | None = None
    default_team_id: int | str | None = None
    default_visibility: str | None = None
    delete_policy: str | None = None


class ApiKeyUpdateRequest(SQLModel):
    """Patch schema for API key governance metadata and policies."""

    display_label: str | None = None
    agent_key: str | None = None
    client_type: str | None = None
    notes: str | None = None
    default_team_id: int | str | None = None
    default_visibility: str | None = None
    delete_policy: str | None = None


def _get_service(request: Request) -> ApiKeyService:
    return get_apikey_service(request.app)


def _normalize_input_scopes(raw_scopes: list[str] | str | None) -> list[str] | None:
    if raw_scopes is None:
        return None
    if isinstance(raw_scopes, str):
        stripped = raw_scopes.strip()
        if not stripped:
            return []
        return [part for part in re.split(r"[,\s]+", stripped) if part]
    return raw_scopes


@router.post("", status_code=201)
async def create_api_key(
    data: ApiKeyCreateRequest,
    request: Request,
    service: ApiKeyService = Depends(_get_service),
    current_user: User = Depends(require_trusted_management_auth),
) -> dict[str, Any]:
    """Create a new API key. Returns 201 with the plaintext key (shown only once)."""
    # Check name uniqueness for this user
    engine = request.app.state.engine
    with Session(engine) as session:
        existing = session.exec(
            select(ApiKey).where(
                ApiKey.user_id == current_user.id,
                ApiKey.name == data.name,
            )
        ).first()
        if existing:
            raise ConflictError(f"API key with name '{data.name}' already exists")

    return service.create_api_key(
        user_id=current_user.id,
        name=data.name,
        expires_in=data.expires_in,
        scopes=_normalize_input_scopes(data.scopes),
        display_label=data.display_label,
        agent_key=data.agent_key,
        client_type=data.client_type,
        notes=data.notes,
        default_team_id=data.default_team_id,
        default_visibility=data.default_visibility,
        delete_policy=data.delete_policy,
    ).model_dump(mode="json")


@router.get("")
async def list_api_keys(
    service: ApiKeyService = Depends(_get_service),
    current_user: User = Depends(require_trusted_management_auth),
) -> dict:
    """List current user's API keys (no secrets or hashes)."""
    keys = service.list_api_keys(current_user.id)
    return {"items": keys}


@router.patch("/{key_id}")
async def update_api_key(
    key_id: int,
    data: ApiKeyUpdateRequest,
    service: ApiKeyService = Depends(_get_service),
    current_user: User = Depends(require_trusted_management_auth),
) -> dict[str, Any]:
    """Update governance metadata/policies for an API key owned by the current user."""
    return service.update_api_key(
        key_id=key_id,
        user_id=current_user.id,
        is_admin=current_user.is_admin,
        fields_set=set(data.model_fields_set or set()),
        display_label=data.display_label,
        agent_key=data.agent_key,
        client_type=data.client_type,
        notes=data.notes,
        default_team_id=data.default_team_id,
        default_visibility=data.default_visibility,
        delete_policy=data.delete_policy,
    )


@router.delete("/expired")
async def cleanup_expired_keys(
    service: ApiKeyService = Depends(_get_service),
    current_user: User = Depends(require_trusted_management_auth),
) -> dict:
    """Delete all expired API keys for the current user."""
    count = service.cleanup_expired_keys(current_user.id)
    return {"deleted": count}


@router.delete("/{key_id}")
async def revoke_api_key(
    key_id: int,
    request: Request,
    service: ApiKeyService = Depends(_get_service),
    current_user: User = Depends(require_trusted_management_auth),
) -> dict:
    """Revoke (delete) an API key. Only owner or admin can revoke."""
    credential = getattr(request.state, "credential", None)
    service.revoke_api_key(
        key_id=key_id,
        user_id=current_user.id,
        is_admin=current_user.is_admin,
        credential=credential,
    )
    return {"ok": True}
