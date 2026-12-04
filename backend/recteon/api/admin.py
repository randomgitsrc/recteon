"""Admin routes — system statistics and cleanup operations."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from recteon.auth import require_admin
from recteon.exceptions import ValidationError
from recteon.models import (
    AdminCleanupResponse,
    AdminStatsResponse,
    AdminTakedownRequest,
    AdminTakedownResponse,
    DisableUserRequest,
    ResetPasswordRequest,
    User,
    UserListResponse,
    UserResponse,
)

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.get("/stats", response_model=AdminStatsResponse)
async def get_admin_stats(
    request: Request,
    admin: User = Depends(require_admin),
) -> AdminStatsResponse:
    return request.app.state.admin_service.get_stats()


@router.post("/cleanup", response_model=AdminCleanupResponse)
async def cleanup_expired_entries(
    request: Request,
    admin: User = Depends(require_admin),
) -> AdminCleanupResponse:
    return request.app.state.admin_service.cleanup_expired()


@router.get("/users", response_model=UserListResponse)
async def list_users(
    request: Request,
    username: str | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    admin: User = Depends(require_admin),
) -> UserListResponse:
    return request.app.state.admin_service.list_users(
        username=username, page=page, per_page=per_page
    )


@router.delete("/users/{user_id}", status_code=204)
async def delete_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
) -> None:
    try:
        request.app.state.admin_service.delete_user(user_id=user_id, current_user_id=admin.id)
    except ValueError as e:
        raise ValidationError(str(e)) from None


@router.post("/users/{user_id}/disable", response_model=UserResponse)
async def disable_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    body: DisableUserRequest | None = None,
) -> UserResponse:
    reason = body.reason if body else None
    return request.app.state.admin_service.disable_user(
        user_id=user_id, current_user_id=admin.id, reason=reason
    )


@router.post("/users/{user_id}/enable", response_model=UserResponse)
async def enable_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
) -> UserResponse:
    return request.app.state.admin_service.enable_user(user_id=user_id)


@router.post("/users/{user_id}/promote", response_model=UserResponse)
async def promote_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
) -> UserResponse:
    return request.app.state.admin_service.promote_user(user_id=user_id)


@router.post("/users/{user_id}/demote", response_model=UserResponse)
async def demote_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
) -> UserResponse:
    return request.app.state.admin_service.demote_user(
        user_id=user_id, current_user_id=admin.id
    )


@router.post("/users/{user_id}/reset-password")
async def reset_user_password(
    user_id: int,
    data: ResetPasswordRequest,
    request: Request,
    admin: User = Depends(require_admin),
) -> dict:
    new_password = request.app.state.admin_service.reset_password(
        user_id=user_id, new_password=data.new_password
    )
    return {"new_password": new_password}


@router.post("/entries/{slug}/takedown", response_model=AdminTakedownResponse)
async def takedown_entry(
    slug: str,
    request: Request,
    body: AdminTakedownRequest | None = None,
    admin: User = Depends(require_admin),
) -> AdminTakedownResponse:
    reason = body.reason if body and body.reason else "admin_takedown"
    disable_owner = body.disable_owner if body else False
    return request.app.state.admin_service.takedown_entry(
        slug=slug,
        admin_user=admin,
        reason=reason,
        disable_owner=disable_owner,
    )
