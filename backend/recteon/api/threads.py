"""Anchored review threads and events REST API (G16 Phase C1)."""

from __future__ import annotations

from typing import Any

import anyio
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session, select

from recteon.api._shared import (
    _is_global_api_key_auth,
    _user_or_master_credential,
)
from recteon.api.rate_limit import entries_rate_limit, entries_rate_limit_key, limiter
from recteon.auth import get_current_user
from recteon.exceptions import ConflictError, NotFoundError, RecteonError
from recteon.models import Entry, EntryStatus, User
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.revision_resolver import can_read_history, determine_access_role
from recteon.services.star_service import find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
)
from recteon.services.thread_service import ThreadService

router = APIRouter(prefix="/api/v1", tags=["threads"])


class ThreadCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    target_version: int | None = None
    anchor_type: str = "entry"
    file_path: str | None = None
    anchor: dict[str, Any] | None = None
    body: str
    referenced_version: int | None = None
    attachment_ref: str | None = None
    idempotency_key: str | None = None


class ThreadEventCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_type: str
    body: str = ""
    referenced_version: int | None = None
    attachment_ref: str | None = None
    idempotency_key: str | None = None


def _authorize_thread_access(
    request: Request,
    session: Session,
    slug: str,
    current_user: User | None,
    *,
    action: str,
) -> tuple[Entry, Credential | None, str]:
    """Authorize read or comment access to an entry's threads.

    - Public / anonymous / share-link-only callers get uniform 404 (no history/threads).
    - Pure ``read`` API keys / OAuth tokens get 403 on ``action='comment'``.
    - ``read+comment`` API keys / OAuth tokens pass ``read`` and ``comment``, denied ``write``.
    - Owner, admin, team member, team owner, and global master key pass both.
    """
    global_key_auth = _is_global_api_key_auth(request, current_user)
    entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
    if entry is None:
        raise NotFoundError(f"Entry not found: {slug}")

    cred = _user_or_master_credential(request, current_user)
    if global_key_auth:
        return entry, cred, "global_api_key"

    pre_decision = decide(cred, action, None)
    raise_for_decision(pre_decision, ResourceKind.ENTRY)

    user_id = current_user.id if current_user is not None else None
    is_tm = (
        entry_has_team_member(session, user_id, entry.id, entry.team_id)
        if user_id is not None
        else False
    )
    is_to = (
        entry_has_team_owner(session, user_id, entry.id, entry.team_id)
        if user_id is not None
        else False
    )
    has_live_star = (
        find_live_star(session, entry.id, user_id) is not None
        if entry.status == EntryStatus.ARCHIVED and user_id is not None
        else False
    )
    resource = Resource.for_entry(
        entry,
        is_team_member=is_tm,
        is_team_owner=is_to,
        has_live_star=has_live_star,
    )
    decision = decide(cred, action, resource)
    if not decision.allow:
        raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

    access_role, _tm, _to, _star = determine_access_role(
        session,
        entry,
        principal=cred,
        is_global_api_key=False,
    )
    if not can_read_history(access_role):
        raise NotFoundError(f"Entry not found: {slug}")

    return entry, cred, access_role


def _thread_service(request: Request) -> ThreadService:
    storage = request.app.state.entry_service.storage
    return ThreadService(engine=request.app.state.engine, storage=storage)


@router.get("/entries/{slug}/threads")
async def list_entry_threads(
    slug: str,
    request: Request,
    status: str = Query(default="open"),
    cursor: str | None = Query(default=None),
    version: int | None = Query(default=None, ge=1),
    include_events: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User | None = Depends(get_current_user),
):
    """List anchored threads for an entry with cursor-based incremental sync."""

    def _run():
        with Session(request.app.state.engine) as session:
            entry, _cred, _role = _authorize_thread_access(
                request, session, slug, current_user, action="read"
            )
            svc = _thread_service(request)
            return svc.list_threads(
                session,
                entry,
                status=status,
                cursor=cursor,
                version=version,
                include_events=include_events,
                limit=limit,
            )

    try:
        return await anyio.to_thread.run_sync(_run)
    except ConflictError as exc:
        body: dict[str, Any] = {"error": exc.error_code, "message": exc.message}
        if exc.details:
            body["details"] = exc.details
        return JSONResponse(status_code=exc.status_code, content=body)
    except RecteonError:
        raise


@router.post("/entries/{slug}/threads")
@limiter.shared_limit(
    entries_rate_limit,
    scope="entries_write",
    key_func=entries_rate_limit_key,
    override_defaults=False,
)
async def create_entry_thread(
    slug: str,
    payload: ThreadCreateRequest,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Create a new anchored review thread and its initial comment event."""
    header_idem = request.headers.get("Idempotency-Key")
    idem_key = header_idem or payload.idempotency_key
    current_user_id = current_user.id if current_user is not None else None

    def _run():
        with Session(request.app.state.engine) as session:
            entry, cred, access_role = _authorize_thread_access(
                request, session, slug, current_user, action="comment"
            )
            svc = _thread_service(request)
            return svc.create_thread(
                session,
                entry,
                credential=cred,
                current_user_id=current_user_id,
                access_role=access_role,
                target_version=payload.target_version,
                anchor_type=payload.anchor_type,
                file_path=payload.file_path,
                anchor_payload=payload.anchor,
                body=payload.body,
                referenced_version=payload.referenced_version,
                attachment_ref=payload.attachment_ref,
                idempotency_key=idem_key,
            )

    try:
        thread, event, is_replayed = await anyio.to_thread.run_sync(_run)
    except ConflictError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.error_code, "message": exc.message},
        )
    except RecteonError:
        raise

    headers = {"X-Idempotent-Replay": "true"} if is_replayed else {}
    return JSONResponse(
        status_code=200 if is_replayed else 201,
        content={"thread": thread, "event": event, "is_replayed": is_replayed},
        headers=headers,
    )


@router.get("/entries/{slug}/threads/{thread_id}")
async def get_entry_thread(
    slug: str,
    thread_id: int,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Get a single anchored review thread and its ordered events."""

    def _run():
        with Session(request.app.state.engine) as session:
            entry, _cred, _role = _authorize_thread_access(
                request, session, slug, current_user, action="read"
            )
            svc = _thread_service(request)
            return svc.get_thread(session, entry, thread_id)

    return await anyio.to_thread.run_sync(_run)


@router.post("/entries/{slug}/threads/{thread_id}/events")
@limiter.shared_limit(
    entries_rate_limit,
    scope="entries_write",
    key_func=entries_rate_limit_key,
    override_defaults=False,
)
async def create_thread_event(
    slug: str,
    thread_id: int,
    payload: ThreadEventCreateRequest,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Append a reply, resolve, or reopen event to an existing thread."""
    header_idem = request.headers.get("Idempotency-Key")
    idem_key = header_idem or payload.idempotency_key
    current_user_id = current_user.id if current_user is not None else None

    def _run():
        with Session(request.app.state.engine) as session:
            entry, cred, access_role = _authorize_thread_access(
                request, session, slug, current_user, action="comment"
            )
            svc = _thread_service(request)
            return svc.append_event(
                session,
                entry,
                thread_id,
                credential=cred,
                current_user_id=current_user_id,
                access_role=access_role,
                event_type=payload.event_type,
                body=payload.body,
                referenced_version=payload.referenced_version,
                attachment_ref=payload.attachment_ref,
                idempotency_key=idem_key,
            )

    try:
        thread, event, is_replayed = await anyio.to_thread.run_sync(_run)
    except ConflictError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.error_code, "message": exc.message},
        )
    except RecteonError:
        raise

    headers = {"X-Idempotent-Replay": "true"} if is_replayed else {}
    return JSONResponse(
        status_code=200 if is_replayed else 201,
        content={"thread": thread, "event": event, "is_replayed": is_replayed},
        headers=headers,
    )
