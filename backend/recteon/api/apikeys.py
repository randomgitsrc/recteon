"""API Key management routes."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request
from sqlmodel import Field, Session, select

from recteon.exceptions import ConflictError
from recteon.models import ApiKey, ApiKeyCreate, ApiKeyCreateResponse, User
from recteon.security.credential_limit import require_non_oauth_auth
from recteon.services.apikey_service import ApiKeyService, get_apikey_service

router = APIRouter(prefix="/api/v1/apikeys", tags=["apikeys"])


class ApiKeyCreateRequest(ApiKeyCreate):
    """Request schema extending ApiKeyCreate with optional scope restrictions."""

    scopes: list[str] | str | None = Field(
        default=None,
        description="Optional list of scopes (None = full access for compatibility)",
    )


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
    current_user: User = Depends(require_non_oauth_auth),
) -> ApiKeyCreateResponse:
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
    )


@router.get("")
async def list_api_keys(
    service: ApiKeyService = Depends(_get_service),
    current_user: User = Depends(require_non_oauth_auth),
) -> dict:
    """List current user's API keys (no secrets or hashes)."""
    keys = service.list_api_keys(current_user.id)
    return {"items": keys}


@router.delete("/expired")
async def cleanup_expired_keys(
    service: ApiKeyService = Depends(_get_service),
    current_user: User = Depends(require_non_oauth_auth),
) -> dict:
    """Delete all expired API keys for the current user."""
    count = service.cleanup_expired_keys(current_user.id)
    return {"deleted": count}


@router.delete("/{key_id}")
async def revoke_api_key(
    key_id: int,
    request: Request,
    service: ApiKeyService = Depends(_get_service),
    current_user: User = Depends(require_non_oauth_auth),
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
