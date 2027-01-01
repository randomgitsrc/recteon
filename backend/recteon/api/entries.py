"""Entry CRUD API routes."""

# contract: G12-C1

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import threading
import zipfile
from collections import OrderedDict
from pathlib import Path

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError as PydanticValidationError
from sqlmodel import Session, select

from recteon.api._shared import (
    _credential_for_user,
    _detect_channel,
    _is_global_api_key_auth,
    _record_read_async,
    _user_or_master_credential,
)
from recteon.api.files import _sanitize_filename
from recteon.api.rate_limit import entries_rate_limit, entries_rate_limit_key, limiter
from recteon.auth import get_current_user, require_auth
from recteon.exceptions import (
    AuthenticationError,
    ConflictError,
    ForbiddenPathError,
    NotFoundError,
    ParameterValidationError,
    RecteonError,
)
from recteon.language import is_binary_content
from recteon.models import (
    AppendFilesRequest,
    CreateEntryRequest,
    Entry,
    EntryAuditEvent,
    EntryShareContext,
    EntryStatus,
    EntryTeamShare,
    EntryUpdate,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import (
    SHARE_COOKIE_PREFIX,
    Credential,
    CredentialKind,
    sanitize_mcp_tool_name,
)
from recteon.security.grant_model import EntryShareAdapter, GrantLifecycle, GrantState
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.entry.append_core import _ENTRY_APPEND_LOCK, ensure_entry_appendable
from recteon.services.entry.helpers import _fallback_credential
from recteon.services.entry_service import EntryService
from recteon.services.origin_service import (
    build_entry_origin_payload,
    build_entry_origin_summary,
    hydrate_credential,
    sanitize_declared_context,
    serialize_audit_event,
)
from recteon.services.revision_resolver import (
    read_member_bytes,
    resolve_entry_version,
)
from recteon.services.star_service import find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
    entry_team_ids,
    user_accessible_team_ids,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/entries", tags=["entries"])


def _share_cookie_allowed_for_user(request: Request, entry: Entry, current_user: User | None) -> bool:
    """Share-cookie gate: deny team entries to a logged-in non-privileged user.

    A logged-in user (including non-member admin per Q16/R11) who is not the
    owner or a team member/team owner never gets team-entry content through a
    share cookie — shares serve anonymous external visitors. Anonymous access
    and non-team private-entry shares are unaffected.
    """
    if current_user is None:
        return True
    with Session(request.app.state.engine) as session:
        tids = entry_team_ids(session, entry.id, entry.team_id)
        if not tids:
            return True
        is_team_member = entry_has_team_member(session, current_user.id, entry.id, entry.team_id)
        is_team_owner = entry_has_team_owner(session, current_user.id, entry.id, entry.team_id)
    cred = _user_or_master_credential(request, current_user)
    resource = Resource.for_entry(
        entry,
        is_team_member=is_team_member,
        is_team_owner=is_team_owner,
    )
    return decide(cred, "read", resource).allow


def _check_share_cookie(
    request: Request,
    slug: str,
    service: EntryService,
    current_user: User | None = None,
    *,
    version: int | None = None,
):
    from recteon.services.share_service import ShareService

    share_service: ShareService = request.app.state.share_service

    with Session(request.app.state.engine) as session:
        entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
        if not entry:
            return None

        if entry.is_public:
            return None

        cookie_name = f"{SHARE_COOKIE_PREFIX}{slug}"
        cookie_value = request.cookies.get(cookie_name)
        if not cookie_value:
            return None

        if current_user is not None:
            user_cred = _user_or_master_credential(request, current_user)
            is_team_member = entry_has_team_member(session, current_user.id, entry.id, entry.team_id)
            is_team_owner = entry_has_team_owner(session, current_user.id, entry.id, entry.team_id)
            user_dec = decide(
                user_cred,
                "read",
                Resource.for_entry(
                    entry,
                    is_team_member=is_team_member,
                    is_team_owner=is_team_owner,
                ),
            )
            if not user_dec.allow and user_dec.failed_layer in ("L3", "L2"):
                raise_for_decision(user_dec, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

        share = share_service.verify_share_cookie(entry.id, cookie_value)
        if not share:
            return None

        adapter = EntryShareAdapter(share)
        if GrantLifecycle.check(adapter) is not GrantState.ACTIVE:
            return None

        # Anti-enumeration (BDD-2 / R11): see _share_cookie_allowed_for_user.
        if not _share_cookie_allowed_for_user(request, entry, current_user):
            return None

        share_cred = Credential(
            kind=CredentialKind.SHARE_COOKIE,
            material=cookie_value,
            share_slug=slug,
            scopes=adapter.scopes,
            resource_keys=frozenset({adapter.resource_key}),
        )
        grant_resource = Resource(
            kind=ResourceKind.ENTRY,
            key=entry.id,
            owner_id=entry.owner_id,
            team_id=entry.team_id,
            is_public=entry.is_public,
        )
        if not decide(share_cred, "read", grant_resource).allow:
            return None

        snapshot = resolve_entry_version(
            session,
            entry,
            requested_version=version,
            share=share,
            shared_by=service._resolve_username(session, share.created_by),
            visible_teams_override=[],
        )
        username = service._resolve_username(session, entry.owner_id)
        response = service._build_response(
            entry,
            snapshot.to_file_responses(),
            username,
            resolved_snapshot=snapshot,
        )
        # Share access never discloses team membership (shared contract).
        response.team_id = None
        response.team = None
        response.teams = []
        response.share_context = EntryShareContext(
            is_share_access=True,
            shared_by=snapshot.shared_by,
        )
        return response


def _parse_bool_form(raw: object, default: bool = True) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    val = str(raw).strip().lower()
    if val in {"0", "false", "no", "off"}:
        return False
    if val in {"1", "true", "yes", "on"}:
        return True
    return default


def _parse_tags_form(raw_values: list[object]) -> list[str]:
    tags: list[str] = []
    for item in raw_values:
        if not isinstance(item, str):
            continue
        stripped = item.strip()
        if not stripped:
            continue
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    tags.extend(str(t) for t in parsed if str(t).strip())
                    continue
            except json.JSONDecodeError:
                pass
        tags.append(stripped)
    return tags


async def _parse_create_entry_request(
    request: Request,
    query_primary_path: str | None,
) -> CreateEntryRequest:
    content_type = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in content_type:
        form = await request.form()
        raw_summary = form.get("summary")
        raw_slug = form.get("slug")
        raw_expires_in = form.get("expires_in")
        raw_team_id = form.get("team_id")
        raw_team_ids_list = _parse_tags_form(list(form.getlist("team_ids")))
        raw_idempotency_key = form.get("idempotency_key")
        raw_primary_path = form.get("primary_path")
        raw_is_primary = form.get("is_primary")

        uploads = [
            item
            for key, item in form.multi_items()
            if key in {"files", "file"} and hasattr(item, "read")
        ]
        file_paths = [
            str(item)
            for key, item in form.multi_items()
            if key in {"file_paths", "paths"} and isinstance(item, str)
        ]

        parsed_files: list[dict[str, object]] = []
        for idx, upload in enumerate(uploads):
            raw_bytes = await upload.read()
            upload_name = (getattr(upload, "filename", None) or "untitled").replace("\\", "/")
            explicit_path = file_paths[idx] if idx < len(file_paths) and file_paths[idx].strip() else None
            rel_path = (explicit_path or upload_name).lstrip("/")
            filename = Path(rel_path).name or "untitled"
            file_entry: dict[str, object] = {
                "path": rel_path,
                "filename": filename,
            }
            if is_binary_content(raw_bytes):
                file_entry["content_base64"] = base64.b64encode(raw_bytes).decode("ascii")
            else:
                file_entry["content"] = raw_bytes.decode("utf-8", errors="replace")
            if raw_is_primary is not None and len(uploads) == 1 and _parse_bool_form(raw_is_primary, False):
                file_entry["is_primary"] = True
            parsed_files.append(file_entry)

        raw_copy_files_from = form.get("copy_files_from")
        parsed_copy_files_from: object | None = None
        if isinstance(raw_copy_files_from, str) and raw_copy_files_from.strip():
            try:
                parsed_copy_files_from = json.loads(raw_copy_files_from)
            except json.JSONDecodeError as exc:
                raise RequestValidationError(
                    [
                        {
                            "loc": ["body", "copy_files_from"],
                            "msg": f"Invalid JSON in copy_files_from form field: {exc}",
                            "type": "json_invalid",
                        }
                    ]
                ) from None

        payload: dict[str, object] = {
            "summary": raw_summary if isinstance(raw_summary, str) else "",
            "slug": raw_slug if isinstance(raw_slug, str) and raw_slug.strip() else None,
            "tags": _parse_tags_form(list(form.getlist("tags"))),
            "is_public": _parse_bool_form(form.get("is_public"), True),
            "expires_in": raw_expires_in if isinstance(raw_expires_in, str) and raw_expires_in.strip() else None,
            "team_id": raw_team_id if isinstance(raw_team_id, str) and raw_team_id.strip() else None,
            "team_ids": raw_team_ids_list if "team_ids" in form else None,
            "idempotency_key": (
                raw_idempotency_key
                if isinstance(raw_idempotency_key, str) and raw_idempotency_key.strip()
                else None
            ),
            "primary_path": (
                raw_primary_path
                if isinstance(raw_primary_path, str) and raw_primary_path.strip()
                else query_primary_path
            ),
            "files": parsed_files,
            "copy_files_from": parsed_copy_files_from,
        }
        request.state._create_is_public_explicit = "is_public" in form
        request.state._create_declared_context = (
            {"client_ref": form.get("client_ref")}
            if isinstance(form.get("client_ref"), str) and form.get("client_ref").strip()
            else None
        )
        try:
            return CreateEntryRequest.model_validate(payload)
        except PydanticValidationError as exc:
            raise RequestValidationError(exc.errors()) from None

    try:
        raw_body = await request.json()
    except Exception as exc:
        raise RequestValidationError(
            [{"loc": ["body"], "msg": f"Invalid JSON body: {exc}", "type": "json_invalid"}]
        ) from None
    if not isinstance(raw_body, dict):
        raise RequestValidationError(
            [{"loc": ["body"], "msg": "Input should be a valid dictionary", "type": "dict_type"}]
        )
    if query_primary_path is not None and "primary_path" not in raw_body:
        raw_body = {**raw_body, "primary_path": query_primary_path}
    request.state._create_is_public_explicit = "is_public" in raw_body
    from recteon.services.origin_service import sanitize_declared_context

    request.state._create_declared_context = sanitize_declared_context(
        raw_body.get("declared_context"),
        client_ref=raw_body.get("client_ref") if isinstance(raw_body.get("client_ref"), str) else None,
    )
    try:
        return CreateEntryRequest.model_validate(raw_body)
    except PydanticValidationError as exc:
        raise RequestValidationError(exc.errors()) from None


@router.post("", status_code=201)
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def create_entry(
    request: Request,
    primary_path: str | None = Query(default=None),
    current_user: User | None = Depends(get_current_user),
):
    """Create a new entry (JSON or multipart/form-data). Returns 201 Created."""
    data = await _parse_create_entry_request(request, primary_path)
    cfg = request.app.state.config
    if current_user is None and (
        getattr(cfg, "mode", "self-hosted") == "cloud"
        or not cfg.auth.allow_anonymous_create
    ):
        raise AuthenticationError("Authentication required to create entries")
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)
    cred = _user_or_master_credential(request, current_user)
    mcp_tool_name = (
        sanitize_mcp_tool_name(request.headers.get("X-Recteon-MCP-Tool"))
        if cred is not None
        else None
    )
    if cred is not None and mcp_tool_name is not None:
        cred.mcp_tool_name = mcp_tool_name
    request_id = request.headers.get("X-Request-Id")

    # Convert files and dirs to dicts
    files_data = []
    for f in data.files:
        file_dict: dict[str, object] = {}
        if f.path is not None:
            file_dict["path"] = f.path
        if f.filename is not None:
            file_dict["filename"] = f.filename
        if f.content is not None:
            file_dict["content"] = f.content
        if f.content_base64 is not None:
            file_dict["content_base64"] = f.content_base64
        if f.local_path is not None:
            file_dict["local_path"] = f.local_path
        if f.is_primary:
            file_dict["is_primary"] = True
        files_data.append(file_dict)

    dirs_data = []
    for d in data.dirs:
        dirs_data.append({"path": d.path})

    # Anonymous users forced to is_public=True (API-layer enforcement)
    is_public = data.is_public
    if current_user is None:
        is_public = True

    current_user_id = current_user.id if current_user else None

    if data.request_upload_session and current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required to request an upload session")

    def _create_entry_and_optional_session():
        created_result, created_idempotent = service.create_entry(
            summary=data.summary,
            slug=data.slug,
            tags=data.tags,
            files_data=files_data if files_data else None,
            dirs_data=dirs_data if dirs_data else None,
            expires_in=data.expires_in,
            is_public=is_public,
            current_user_id=current_user_id,
            idempotency_key=data.idempotency_key,
            team_id=data.team_id,
            team_ids=data.team_ids,
            credential=cred,
            is_api_key_auth=global_key_auth,
            primary_path=data.primary_path,
            declared_context=getattr(request.state, "_create_declared_context", None),
            is_public_explicit=bool(getattr(request.state, "_create_is_public_explicit", True)),
            mcp_tool_name=mcp_tool_name,
            request_id=request_id,
            copy_files_from=(
                data.copy_files_from.model_dump()
                if data.copy_files_from is not None
                else None
            ),
            is_admin=current_user.is_admin if current_user else False,
        )
        if data.request_upload_session and not created_idempotent:
            upload_svc = request.app.state.upload_session_service
            public_url = (
                getattr(cfg.server, "public_url", None)
                or getattr(cfg.oauth, "issuer_url", None)
                or str(request.base_url)
            )
            try:
                created_result.upload_session = upload_svc.create_session(
                    slug=created_result.slug,
                    public_base_url=str(public_url),
                    ttl_seconds=data.upload_session_ttl_seconds or 600,
                    max_requests=data.upload_session_max_requests or 10,
                    current_user_id=current_user_id,
                    is_api_key_auth=global_key_auth,
                    is_admin=current_user.is_admin if current_user else False,
                    credential=cred,
                    mcp_tool_name=mcp_tool_name,
                    request_id=request_id,
                )
            except RecteonError as exc:
                logger.warning(
                    "Upload session issuance failed after entry creation for slug=%s: %s",
                    created_result.slug,
                    exc.message,
                )
                created_result.upload_session = None
                created_result.upload_session_error = exc.message
            except Exception as exc:
                logger.exception(
                    "Unexpected error issuing upload session after entry creation for slug=%s",
                    created_result.slug,
                )
                created_result.upload_session = None
                created_result.upload_session_error = f"Failed to issue upload session: {type(exc).__name__}"
        return created_result, created_idempotent

    result, is_idempotent = await anyio.to_thread.run_sync(_create_entry_and_optional_session)
    if is_idempotent:
        if data.request_upload_session and result.upload_session is None and not result.upload_session_error:
            result.upload_session_error = (
                "Idempotent replay of existing entry; call create_upload_session(slug) "
                "to issue a new upload session if needed."
            )
        return JSONResponse(status_code=200, content=result.model_dump(mode="json"))
    return result


@router.get("/origin-options")
async def list_origin_options(
    request: Request,
    status: str | None = Query(None),
    owner: str | None = Query(None),
    starred: bool = Query(False),
    team: str | None = Query(None),
    tags: str | None = Query(None),
    current_user: User | None = Depends(get_current_user),
):
    """Return dynamic platform-neutral origin filter options for entries the caller can inspect."""
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)
    cred = _user_or_master_credential(request, current_user)
    if current_user is None and not global_key_auth:
        return {"clients": [], "agents": [], "auth_types": [], "unknown_client_count": 0}
    valid_status_values = {"active", "archived", "published"}
    if status is not None and status not in valid_status_values:
        raise ParameterValidationError(
            f"Invalid status value: {status}. Must be one of: {', '.join(sorted(valid_status_values))}"
        )
    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None
    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False
    return await anyio.to_thread.run_sync(
        lambda: service.get_origin_filter_options(
            status=status,
            owner=owner,
            team=team,
            starred=starred,
            tags=tag_list,
            current_user_id=current_user_id,
            is_admin=is_admin,
            credential=cred,
            is_api_key_auth=global_key_auth,
        )
    )


@router.get("")
async def list_entries(
    request: Request,
    q: str | None = Query(None),
    tags: str | None = Query(None),
    status: str | None = Query(None),
    owner: str | None = Query(None, description="Filter: 'me' for own entries"),
    starred: bool = Query(False, description="List the current user's starred entries"),
    team: str | None = Query(
        None,
        description="Filter: 'me' for my team entries, or a team slug. Unknown/non-member teams return an empty list.",
    ),
    created_by_agent: str | None = Query(None, description="Filter by origin agent_key (authenticated only)"),
    client_type: str | None = Query(None, description="Filter by origin client_type (authenticated only)"),
    auth_type: str | None = Query(None, description="Filter by origin auth_type (authenticated only)"),
    created_by_auth_type: str | None = Query(None, description="Alias for auth_type filter"),
    created_by_credential_id: int | None = Query(None, description="Filter by origin credential id (authenticated only)"),
    sort: str | None = Query(None, description="Sort order: relevance (default when q is set), newest, or oldest"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    current_user: User | None = Depends(get_current_user),
):
    """List entries with search, filter, sort, and pagination."""
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)
    cred = _user_or_master_credential(request, current_user)
    valid_status_values = {"active", "archived", "published"}
    if status is not None and status not in valid_status_values:
        raise ParameterValidationError(
            f"Invalid status value: {status}. Must be one of: {', '.join(sorted(valid_status_values))}"
        )
    valid_sort_values = {"relevance", "newest", "oldest"}
    if sort is not None and sort not in valid_sort_values:
        raise ParameterValidationError(
            f"Invalid sort value: {sort}. Must be one of: {', '.join(sorted(valid_sort_values))}"
        )
    if starred and current_user is None:
        raise AuthenticationError("Authentication required to list starred entries")
    tag_list = tags.split(",") if tags else None
    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False
    effective_auth_filter = auth_type or created_by_auth_type
    has_origin_filter = any(
        [
            created_by_agent,
            client_type,
            effective_auth_filter,
            created_by_credential_id is not None,
        ]
    )
    can_view_origin = current_user is not None or global_key_auth

    # Never allow anonymous callers to probe origin metadata via filters.
    if has_origin_filter and not can_view_origin:
        return {"items": [], "total": 0, "page": page, "per_page": per_page}

    def _query_entries():
        result = service.list_entries(
            q=q,
            tags=tag_list,
            status=status,
            page=page,
            per_page=per_page,
            current_user_id=current_user_id,
            is_admin=is_admin,
            owner=owner,
            starred=starred,
            team=team,
            credential=cred,
            is_api_key_auth=global_key_auth,
            created_by_agent=created_by_agent,
            client_type=client_type,
            auth_type=effective_auth_filter,
            created_by_credential_id=created_by_credential_id,
            sort=sort,
        )
        out = result.model_dump(mode="json") if hasattr(result, "model_dump") else dict(result)
        if can_view_origin and out.get("items"):
            item_ids = [item["id"] for item in out["items"] if item.get("id") is not None]
            entries_by_id: dict[int, Entry] = {}
            member_entry_ids: set[int] = set()
            if item_ids:
                with Session(request.app.state.engine) as session:
                    rows = session.exec(select(Entry).where(Entry.id.in_(item_ids))).all()
                    entries_by_id = {row.id: row for row in rows if row.id is not None}
                    if current_user_id is not None:
                        accessible_tids = user_accessible_team_ids(session, current_user_id)
                        if accessible_tids:
                            for row in rows:
                                if row.id is not None and any(
                                    tid in accessible_tids
                                    for tid in entry_team_ids(session, row.id, row.team_id)
                                ):
                                    member_entry_ids.add(row.id)

            for item in out["items"]:
                row = entries_by_id.get(item.get("id"))
                authorized_origin = row is not None and (
                    global_key_auth
                    or is_admin
                    or (current_user_id is not None and row.owner_id == current_user_id)
                    or (row.id is not None and row.id in member_entry_ids)
                )
                if authorized_origin:
                    item["origin"] = build_entry_origin_summary(row)
        return out

    payload = await anyio.to_thread.run_sync(_query_entries)

    channel = _detect_channel(request)
    reader_ip = request.client.host if request.client else None
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=None,
            entry_owner_id=None,
            action="discover",
            channel=channel,
            reader_id=current_user_id,
            reader_ip=reader_ip,
            request=request,
        )
    )

    return payload


@router.get("/audit-events")
async def list_audit_events(
    request: Request,
    entry_slug: str | None = Query(None),
    agent_key: str | None = Query(None),
    action: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(require_auth),
):
    """List audit events scoped to the authenticated user's entries/actions."""
    cred = _user_or_master_credential(request, current_user) or _credential_for_user(current_user)
    decision = decide(cred, "read", Resource(kind=ResourceKind.ENTRY, owner_id=current_user.id))
    raise_for_decision(decision, ResourceKind.ENTRY)

    def _query_audit():
        with Session(request.app.state.engine) as session:
            stmt = select(EntryAuditEvent).order_by(EntryAuditEvent.id.desc())
            if not current_user.is_admin:
                stmt = stmt.where(
                    (EntryAuditEvent.owner_user_id == current_user.id)
                    | (
                        (EntryAuditEvent.actor_user_id == current_user.id)
                        & (EntryAuditEvent.action != "permission_denied")
                    )
                )
            if entry_slug:
                stmt = stmt.where(EntryAuditEvent.entry_slug == entry_slug)
            if action:
                stmt = stmt.where(EntryAuditEvent.action == action)
            rows = session.exec(stmt).all()

        if agent_key:
            target = agent_key.strip().lower()
            rows = [
                ev
                for ev in rows
                if isinstance(ev.actor_snapshot, dict)
                and (ev.actor_snapshot.get("agent_key") or "").lower() == target
            ]

        total = len(rows)
        page_rows = rows[offset : offset + limit]
        return {
            "items": [serialize_audit_event(ev) for ev in page_rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    return await anyio.to_thread.run_sync(_query_audit)


@router.get("/{slug}")
async def get_entry(
    slug: str,
    share: str | None = Query(default=None, max_length=64),
    v: int | None = Query(default=None, ge=1),
    include_audit: bool = Query(default=False),
    request: Request = None,  # injected by FastAPI
    current_user: User | None = Depends(get_current_user),
):
    """Get entry details by slug.

    Supports ?share={token} query param for share link access.
    If share token is valid, sets a share cookie and returns entry
    with share_context. Cookie enables subsequent sub-resource access.
    """
    service = request.app.state.entry_service
    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False
    global_key_auth = _is_global_api_key_auth(request, current_user)
    user_cred = _user_or_master_credential(request, current_user)

    if share:
        from recteon.services.share_service import ShareService

        share_service: ShareService = request.app.state.share_service

        def _load_shared_entry():
            with Session(request.app.state.engine) as session:
                entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
                if not entry:
                    raise NotFoundError(f"Entry not found: {slug}")

                # Normal access takes priority via unified decide() (L3 -> L2 -> L4).
                is_team_member = (
                    entry_has_team_member(session, current_user_id, entry.id, entry.team_id)
                    if current_user_id is not None
                    else False
                )
                is_team_owner = (
                    entry_has_team_owner(session, current_user_id, entry.id, entry.team_id)
                    if current_user_id is not None
                    else False
                )
                has_live_star = (
                    find_live_star(session, entry.id, current_user_id) is not None
                    if entry.status == EntryStatus.ARCHIVED and current_user_id is not None
                    else False
                )
                resource = Resource.for_entry(
                    entry,
                    is_team_member=is_team_member,
                    is_team_owner=is_team_owner,
                    has_live_star=has_live_star,
                )
                normal_decision = decide(user_cred, "read", resource)
                if not normal_decision.allow and normal_decision.failed_layer in ("L3", "L2"):
                    raise_for_decision(
                        normal_decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}"
                    )

                if normal_decision.allow or global_key_auth:
                    include_stats = (
                        True
                        if global_key_auth
                        else (
                            decide(user_cred, "read", Resource.for_read_stats(entry)).allow
                            if user_cred is not None
                            else False
                        )
                    )
                    resp = service.get_entry(
                        slug,
                        current_user_id=current_user_id,
                        is_admin=is_admin,
                        include_read_stats=include_stats,
                        credential=user_cred,
                        is_api_key_auth=global_key_auth,
                        version=v,
                    )
                    return ("normal", resp, entry.id, entry.owner_id, None)

                # Anti-enumeration (BDD-2 / R11): a logged-in user without normal
                # read access (including non-member admin) never gets team-entry
                # content through a share token — shares are for external visitors.
                if entry.team_id is not None and current_user_id is not None:
                    raise NotFoundError(f"Entry not found: {slug}")

                grant_resource = Resource(
                    kind=ResourceKind.ENTRY,
                    key=entry.id,
                    owner_id=entry.owner_id,
                    team_id=entry.team_id,
                    is_public=entry.is_public,
                )

            result = service.get_entry_with_share(slug, share, share_service, version=v)
            if result is None:
                raise NotFoundError(f"Entry not found: {slug}")

            entry_response, entry_share = result
            # Lifecycle (revoked / expired / exhausted) is already enforced inside
            # share_service.verify_share_token *before* it consumes one view, so the
            # returned row is post-consumption and must not be re-checked here —
            # re-checking would treat a just-consumed last view as exhausted.
            adapter = EntryShareAdapter(entry_share)
            share_cred = Credential(
                kind=CredentialKind.SHARE_TOKEN,
                material=share,
                scopes=adapter.scopes,
                resource_keys=frozenset({adapter.resource_key}),
            )
            share_decision = decide(share_cred, "read", grant_resource)
            raise_for_decision(share_decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            cookie_params = share_service.build_share_cookie_params(
                slug=slug,
                token_prefix=entry_share.token_prefix,
                expires_at=entry_share.expires_at,
                request=request,
            )
            return ("share", entry_response, entry_response.id, entry_response.owner_id, cookie_params)

        mode, payload_or_resp, rec_entry_id, rec_owner_id, cookie_params = (
            await anyio.to_thread.run_sync(_load_shared_entry)
        )
        asyncio.create_task(
            _record_read_async(
                request.app.state,
                entry_id=rec_entry_id,
                entry_owner_id=rec_owner_id,
                action="read",
                channel="share",
                reader_id=current_user_id,
                reader_ip=request.client.host if request.client else None,
                request=request,
            )
        )
        if mode == "normal":
            return payload_or_resp
        content = payload_or_resp.model_dump(mode="json")
        response = JSONResponse(content=content)
        response.set_cookie(**cookie_params)
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def _load_cookie_or_regular():
        cookie_result = _check_share_cookie(request, slug, service, current_user, version=v)
        if cookie_result is not None:
            with Session(request.app.state.engine) as session:
                cookie_entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            return ("cookie", cookie_result, cookie_entry.id if cookie_entry else None, cookie_entry.owner_id if cookie_entry else None)

        with Session(request.app.state.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

        include_stats = (
            True
            if global_key_auth
            else (
                decide(user_cred, "read", Resource.for_read_stats(entry)).allow
                if user_cred is not None
                else False
            )
        )
        resp = service.get_entry(
            slug,
            current_user_id=current_user_id,
            is_admin=is_admin,
            include_read_stats=include_stats,
            credential=user_cred,
            is_api_key_auth=global_key_auth,
            version=v,
        )

        can_view_origin = False
        if global_key_auth or is_admin:
            can_view_origin = True
        elif current_user_id is not None:
            if entry.owner_id == current_user_id:
                can_view_origin = True
            else:
                with Session(request.app.state.engine) as session:
                    can_view_origin = entry_has_team_member(
                        session, current_user_id, entry.id, entry.team_id
                    ) or entry_has_team_owner(
                        session, current_user_id, entry.id, entry.team_id
                    )

        if can_view_origin:
            payload = resp.model_dump(mode="json") if hasattr(resp, "model_dump") else dict(resp)
            payload["origin"] = build_entry_origin_payload(entry)
            if include_audit:
                with Session(request.app.state.engine) as session:
                    audit_stmt = select(EntryAuditEvent).where(
                        EntryAuditEvent.entry_id == entry.id
                    )
                    if entry.owner_id is not None:
                        audit_stmt = audit_stmt.where(
                            EntryAuditEvent.owner_user_id == entry.owner_id
                        )
                    audit_rows = session.exec(
                        audit_stmt.order_by(EntryAuditEvent.id.desc())
                    ).all()
                payload["audit_events"] = [serialize_audit_event(ev) for ev in audit_rows]
            return ("regular", payload, entry.id, entry.owner_id)

        return ("regular", resp, entry.id, entry.owner_id)

    mode, result_obj, rec_entry_id, rec_owner_id = await anyio.to_thread.run_sync(
        _load_cookie_or_regular
    )
    if mode == "cookie":
        if rec_entry_id is not None:
            asyncio.create_task(
                _record_read_async(
                    request.app.state,
                    entry_id=rec_entry_id,
                    entry_owner_id=rec_owner_id,
                    action="read",
                    channel="share",
                    reader_id=current_user_id,
                    reader_ip=request.client.host if request.client else None,
                    request=request,
                )
            )
        return result_obj

    channel = _detect_channel(request, slug=slug)
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=rec_entry_id,
            entry_owner_id=rec_owner_id,
            action="read",
            channel=channel,
            reader_id=current_user_id,
            reader_ip=request.client.host if request.client else None,
            request=request,
        )
    )
    return result_obj


@router.get("/{slug}/reads")
async def get_entry_reads(
    slug: str,
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_auth),
):
    cred = _user_or_master_credential(request, current_user) or _credential_for_user(current_user)

    def _load_reads():
        with Session(request.app.state.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

        decision = decide(cred, "read", Resource.for_read_stats(entry))
        raise_for_decision(
            decision, ResourceKind.ENTRY_READ_STATS, message=f"Entry not found: {slug}"
        )

        return request.app.state.read_tracking_service.get_read_events(
            entry_id=entry.id,
            page=page,
            per_page=per_page,
        )

    return await anyio.to_thread.run_sync(_load_reads)


@router.patch("/{slug}")
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def update_entry(
    slug: str,
    data: EntryUpdate,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Update an entry."""
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)

    # Convert add_files to dicts
    add_files = None
    if data.add_files:
        add_files = []
        for f in data.add_files:
            file_dict = {}
            if f.path is not None:
                file_dict["path"] = f.path
            if f.filename is not None:
                file_dict["filename"] = f.filename
            if f.content is not None:
                file_dict["content"] = f.content
            if f.content_base64 is not None:
                file_dict["content_base64"] = f.content_base64
            if f.local_path is not None:
                file_dict["local_path"] = f.local_path
            if f.is_primary:
                file_dict["is_primary"] = True
            add_files.append(file_dict)

    # Convert add_dirs to dicts
    add_dirs = None
    if data.add_dirs:
        add_dirs = [{"path": d.path} for d in data.add_dirs]

    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False

    team_id = data.team_id
    team_id_set = "team_id" in (data.model_fields_set or set())
    team_ids = data.team_ids
    team_ids_set = "team_ids" in (data.model_fields_set or set())
    cred = _user_or_master_credential(request, current_user)
    mcp_tool_name = (
        sanitize_mcp_tool_name(request.headers.get("X-Recteon-MCP-Tool"))
        if cred is not None
        else None
    )
    request_id = request.headers.get("X-Request-Id")
    declared_context = None
    try:
        raw_body = await request.body()
        if raw_body:
            parsed = json.loads(raw_body)
            if isinstance(parsed, dict):
                declared_context = sanitize_declared_context(
                    parsed.get("declared_context"),
                    client_ref=parsed.get("client_ref")
                    if isinstance(parsed.get("client_ref"), str)
                    else None,
                )
    except (ValueError, TypeError):
        declared_context = None

    def _run_update():
        prev_team_ids: set[int] | None = None
        prev_is_public: bool | None = None
        if team_id_set or team_ids_set or data.is_public is not None:
            with Session(request.app.state.engine) as session:
                prev_entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
                if prev_entry is not None and prev_entry.id is not None:
                    prev_is_public = bool(prev_entry.is_public)
                    link_ids = {
                        row.team_id
                        for row in session.exec(
                            select(EntryTeamShare).where(EntryTeamShare.entry_id == prev_entry.id)
                        ).all()
                    }
                    if prev_entry.team_id is not None:
                        link_ids.add(prev_entry.team_id)
                    prev_team_ids = link_ids

        result = service.update_entry(
            slug=slug,
            summary=data.summary,
            status=data.status,
            tags=data.tags,
            is_public=data.is_public,
            expires_in=data.expires_in,
            add_files=add_files,
            remove_file_ids=data.remove_file_ids,
            add_dirs=add_dirs,
            current_user_id=current_user_id,
            is_api_key_auth=global_key_auth,
            is_admin=is_admin,
            team_id=team_id,
            team_id_set=team_id_set,
            team_ids=team_ids,
            team_ids_set=team_ids_set,
            credential=cred,
            declared_context=declared_context,
            mcp_tool_name=mcp_tool_name,
            request_id=request_id,
        )

        if prev_is_public is not None and prev_team_ids is not None:
            with Session(request.app.state.engine) as session:
                updated_entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
                if updated_entry is not None and updated_entry.id is not None:
                    new_is_public = bool(updated_entry.is_public)
                    new_team_ids = {
                        row.team_id
                        for row in session.exec(
                            select(EntryTeamShare).where(EntryTeamShare.entry_id == updated_entry.id)
                        ).all()
                    }
                    if updated_entry.team_id is not None:
                        new_team_ids.add(updated_entry.team_id)
                    team_changed = new_team_ids != prev_team_ids
                    vis_changed = new_is_public != prev_is_public
                    if team_changed or vis_changed:
                        updated_entry.audience_generation = int(
                            updated_entry.audience_generation or 1
                        ) + 1
                        if team_changed and int(updated_entry.head_version or 0) > 0:
                            updated_entry.team_history_start_version = int(
                                updated_entry.head_version
                            )
                        session.add(updated_entry)
                        session.commit()
                        session.refresh(updated_entry)
                        if hasattr(result, "audience_generation"):
                            result.audience_generation = updated_entry.audience_generation
                        if hasattr(result, "team_history_start_version"):
                            result.team_history_start_version = (
                                updated_entry.team_history_start_version
                            )
        return result

    return await anyio.to_thread.run_sync(_run_update)


_APPEND_IDEMPOTENCY_LOCK = threading.Lock()
_APPEND_IDEMPOTENCY_MAX = 1024
_APPEND_IDEMPOTENCY_CACHE: OrderedDict[tuple[int, str, str], tuple[str, dict]] = OrderedDict()


def _validate_upload_rel_path(raw: str, *, field_name: str) -> str:
    """Validate relative upload path, rejecting NUL bytes, absolute paths, and traversal."""
    if "\x00" in raw:
        raise ParameterValidationError(f"Invalid NUL byte in {field_name}: {raw!r}")
    normalized = raw.strip().replace("\\", "/")
    if not normalized:
        raise ParameterValidationError(f"Invalid empty {field_name}")
    if normalized.startswith("/"):
        raise ForbiddenPathError(f"Absolute path not allowed: {raw}")
    parts = normalized.split("/")
    for seg in parts:
        if seg == "..":
            raise ForbiddenPathError(f"Path traversal (..) not allowed: {raw}")
    cleaned = [seg for seg in parts if seg and seg != "."]
    if not cleaned:
        raise ParameterValidationError(f"Invalid empty {field_name}: {raw!r}")
    return "/".join(cleaned)


@router.post("/{slug}/files")
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def append_entry_files(
    slug: str,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Append files to an existing entry via multipart/form-data or application/json (G12-C1, G15-T103)."""
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required to append files")

    raw_idem_key = (request.headers.get("Idempotency-Key") or "").strip()
    content_type = (request.headers.get("content-type") or "").lower()

    add_files: list[dict[str, object]] = []
    copy_files_from_dict: dict[str, object] | None = None
    clean_prefix: str | None = None
    declared_context: dict | None = None

    if "multipart/form-data" in content_type:
        form = await request.form()
        uploads = [
            item
            for key, item in form.multi_items()
            if key in {"files", "file"} and hasattr(item, "read")
        ]
        raw_copy_files_from = form.get("copy_files_from")
        if isinstance(raw_copy_files_from, str) and raw_copy_files_from.strip():
            try:
                parsed_copy = json.loads(raw_copy_files_from)
            except json.JSONDecodeError as exc:
                raise RequestValidationError(
                    [
                        {
                            "loc": ["body", "copy_files_from"],
                            "msg": f"Invalid JSON in copy_files_from form field: {exc}",
                            "type": "json_invalid",
                        }
                    ]
                ) from None
            try:
                copy_spec = AppendFilesRequest.model_validate(
                    {"copy_files_from": parsed_copy}
                ).copy_files_from
            except PydanticValidationError as exc:
                raise RequestValidationError(exc.errors()) from None
            if copy_spec is not None:
                copy_files_from_dict = copy_spec.model_dump()

        if not uploads and copy_files_from_dict is None:
            raise ParameterValidationError("At least one file or copy_files_from is required")

        raw_prefix = form.get("path_prefix")
        clean_prefix = (
            _validate_upload_rel_path(raw_prefix, field_name="path_prefix")
            if isinstance(raw_prefix, str) and raw_prefix.strip()
            else None
        )
        explicit_paths = [
            str(item)
            for key, item in form.multi_items()
            if key in {"file_paths", "paths"} and isinstance(item, str)
        ]
        raw_is_primary = form.get("is_primary")
        declared_context = sanitize_declared_context(
            None,
            client_ref=form.get("client_ref")
            if isinstance(form.get("client_ref"), str) and form.get("client_ref").strip()
            else None,
        )

        for idx, upload in enumerate(uploads):
            raw_bytes = await upload.read()
            upload_name = getattr(upload, "filename", None) or "untitled"
            raw_explicit = (
                explicit_paths[idx]
                if idx < len(explicit_paths) and explicit_paths[idx].strip()
                else None
            )
            candidate = raw_explicit if raw_explicit is not None else upload_name
            rel_path = _validate_upload_rel_path(candidate, field_name="path")
            if clean_prefix:
                rel_path = f"{clean_prefix}/{rel_path}"
            filename = rel_path.rsplit("/", 1)[-1] or "untitled"
            file_entry: dict[str, object] = {
                "path": rel_path,
                "filename": filename,
            }
            if is_binary_content(raw_bytes):
                file_entry["content_base64"] = base64.b64encode(raw_bytes).decode("ascii")
            else:
                file_entry["content"] = raw_bytes.decode("utf-8", errors="replace")
            if (
                raw_is_primary is not None
                and len(uploads) == 1
                and _parse_bool_form(raw_is_primary, False)
            ):
                file_entry["is_primary"] = True
            add_files.append(file_entry)
    elif "application/json" in content_type:
        try:
            raw_body = await request.json()
        except Exception as exc:
            raise RequestValidationError(
                [{"loc": ["body"], "msg": f"Invalid JSON body: {exc}", "type": "json_invalid"}]
            ) from None
        if not isinstance(raw_body, dict):
            raise RequestValidationError(
                [{"loc": ["body"], "msg": "Input should be a valid dictionary", "type": "dict_type"}]
            )
        try:
            append_req = AppendFilesRequest.model_validate(raw_body)
        except PydanticValidationError as exc:
            raise RequestValidationError(exc.errors()) from None
        for f in append_req.files or []:
            file_dict: dict[str, object] = {}
            if f.path is not None:
                file_dict["path"] = _validate_upload_rel_path(f.path, field_name="path")
            if f.filename is not None:
                file_dict["filename"] = _validate_upload_rel_path(f.filename, field_name="filename")
            if f.content is not None:
                file_dict["content"] = f.content
            if f.content_base64 is not None:
                file_dict["content_base64"] = f.content_base64
            if f.local_path is not None:
                file_dict["local_path"] = f.local_path
            if f.is_primary:
                file_dict["is_primary"] = True
            add_files.append(file_dict)
        if append_req.copy_files_from is not None:
            copy_files_from_dict = append_req.copy_files_from.model_dump()
        if not add_files and copy_files_from_dict is None:
            raise ParameterValidationError("At least one file or copy_files_from is required")
        declared_context = sanitize_declared_context(
            raw_body.get("declared_context"),
            client_ref=raw_body.get("client_ref")
            if isinstance(raw_body.get("client_ref"), str)
            else None,
        )
    else:
        raise ParameterValidationError(
            "Content-Type must be multipart/form-data or application/json"
        )

    service = request.app.state.entry_service
    cred = _user_or_master_credential(request, current_user)
    mcp_tool_name = (
        sanitize_mcp_tool_name(request.headers.get("X-Recteon-MCP-Tool"))
        if cred is not None
        else None
    )
    request_id = request.headers.get("X-Request-Id")

    payload_fingerprint: str | None = None
    if raw_idem_key:
        hasher = hashlib.sha256()
        hasher.update((clean_prefix or "").encode("utf-8"))
        for fitem in sorted(add_files, key=lambda d: str(d.get("path") or d.get("filename") or "")):
            hasher.update(b"\x00")
            hasher.update(str(fitem.get("path") or fitem.get("filename") or "").encode("utf-8"))
            hasher.update(b"\x00")
            hasher.update(b"1" if fitem.get("is_primary") else b"0")
            hasher.update(b"\x00")
            if "content_base64" in fitem:
                hasher.update(b"b64:")
                hasher.update(str(fitem["content_base64"]).encode("ascii"))
            else:
                hasher.update(b"txt:")
                hasher.update(str(fitem.get("content", "")).encode("utf-8"))
        if copy_files_from_dict is not None:
            hasher.update(b"\x00copy:")
            hasher.update(
                json.dumps(copy_files_from_dict, sort_keys=True, separators=(",", ":")).encode(
                    "utf-8"
                )
            )
        payload_fingerprint = hasher.hexdigest()

    # G13-W0: Serialize same-key concurrent appends and enforce write auth, ownership,
    # active non-expired status, and immutable entry_id binding BEFORE idempotency replay.
    def _execute_append():
        idem_cache_key: tuple[int, str, str] | None = None
        if raw_idem_key:
            with Session(service.engine) as sess:
                entry = sess.exec(select(Entry).where(Entry.slug == slug)).first()
                if not entry:
                    raise NotFoundError(f"Entry not found: {slug}")
                resolved_cred = (
                    cred
                    if cred is not None
                    else _fallback_credential(
                        sess,
                        current_user.id if current_user else None,
                        is_admin=current_user.is_admin if current_user else False,
                    )
                )
                hydrate_credential(sess, resolved_cred)
                if not global_key_auth:
                    decision = decide(resolved_cred, "write", Resource.for_entry(entry))
                    raise_for_decision(
                        decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}"
                    )
                ensure_entry_appendable(entry, slug)
                cred_scope = (
                    "global_key"
                    if global_key_auth
                    else (
                        f"user:{current_user.id}:cred:{resolved_cred.effective_auth_type}:{resolved_cred.effective_credential_id}"
                        if resolved_cred is not None
                        else f"user:{current_user.id}"
                    )
                )
                idem_cache_key = (entry.id, cred_scope, raw_idem_key)

            with _APPEND_IDEMPOTENCY_LOCK:
                cached_pair = _APPEND_IDEMPOTENCY_CACHE.get(idem_cache_key)
                if cached_pair is not None:
                    cached_fp, cached_payload = cached_pair
                    if cached_fp != payload_fingerprint:
                        raise ConflictError(
                            "Idempotency-Key was already used with a different upload payload"
                        )
                    _APPEND_IDEMPOTENCY_CACHE.move_to_end(idem_cache_key)
                    return JSONResponse(status_code=200, content=cached_payload)

        if copy_files_from_dict is None and "multipart/form-data" in content_type:
            result = service.update_entry(
                slug=slug,
                add_files=add_files,
                current_user_id=current_user.id if current_user else None,
                is_api_key_auth=global_key_auth,
                is_admin=current_user.is_admin if current_user else False,
                credential=cred,
                declared_context=declared_context,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
            )
        else:
            result = service.append_entry_files(
                slug=slug,
                add_files=add_files if add_files else None,
                copy_files_from=copy_files_from_dict,
                current_user_id=current_user.id if current_user else None,
                is_api_key_auth=global_key_auth,
                is_admin=current_user.is_admin if current_user else False,
                credential=cred,
                declared_context=declared_context,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
            )

        if idem_cache_key is not None:
            payload = (
                result.model_dump(mode="json") if hasattr(result, "model_dump") else dict(result)
            )
            with _APPEND_IDEMPOTENCY_LOCK:
                _APPEND_IDEMPOTENCY_CACHE[idem_cache_key] = (payload_fingerprint or "", payload)
                _APPEND_IDEMPOTENCY_CACHE.move_to_end(idem_cache_key)
                while len(_APPEND_IDEMPOTENCY_CACHE) > _APPEND_IDEMPOTENCY_MAX:
                    _APPEND_IDEMPOTENCY_CACHE.popitem(last=False)
            return JSONResponse(status_code=200, content=payload)

        return result

    def _run_append():
        if raw_idem_key:
            with _ENTRY_APPEND_LOCK:
                return _execute_append()
        return _execute_append()

    return await anyio.to_thread.run_sync(_run_append)


@router.delete("/{slug}")
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def delete_entry(
    slug: str,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Delete entry by slug."""
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)

    def _delete() -> None:
        if global_key_auth:
            # Global master key: bypass ownership checks
            service.delete_entry_by_api_key(slug)
        else:
            # JWT or user-level API key: normal ownership checks
            no_server_auth = not request.app.state.config.server.api_key
            allow_local = no_server_auth and current_user is None
            current_user_id = current_user.id if current_user else None
            is_admin = current_user.is_admin if current_user else False
            cred = _user_or_master_credential(request, current_user)
            mcp_tool_name = (
                sanitize_mcp_tool_name(request.headers.get("X-Recteon-MCP-Tool"))
                if cred is not None
                else None
            )
            request_id = request.headers.get("X-Request-Id")

            service.delete_entry(
                slug,
                current_user_id=current_user_id,
                allow_local=allow_local,
                is_admin=is_admin,
                credential=cred,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
            )

    await anyio.to_thread.run_sync(_delete)
    return {"ok": True}


@router.delete("/{slug}/teams/{team_slug}")
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def remove_entry_from_team(
    slug: str,
    team_slug: str,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Unbind an entry from a specific team without deleting the entry (G8-C1).

    Allowed for the Team Owner of `team_slug`, the Entry Owner, or global API key.
    """
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required")
    cred = _user_or_master_credential(request, current_user)
    mcp_tool_name = (
        sanitize_mcp_tool_name(request.headers.get("X-Recteon-MCP-Tool"))
        if cred is not None
        else None
    )
    request_id = request.headers.get("X-Request-Id")
    current_user_id = current_user.id if current_user else None
    return await anyio.to_thread.run_sync(
        lambda: service.remove_entry_from_team(
            slug=slug,
            team_slug=team_slug,
            current_user_id=current_user_id,
            is_api_key_auth=global_key_auth,
            credential=cred,
            mcp_tool_name=mcp_tool_name,
            request_id=request_id,
        )
    )


@router.post("/{slug}/star")
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def star_entry(
    slug: str,
    request: Request,
    current_user: User = Depends(require_auth),
):
    """Star an entry. Requires readability (BLOCKER-2): unreadable entries
    (private non-owner, archived non-star, unknown slug) return 404 and the
    star is refused — preventing self-authorization and slug probing.
    """
    service = request.app.state.entry_service
    star_service = request.app.state.star_service
    cred = _user_or_master_credential(request, current_user) or _credential_for_user(current_user)

    def _star():
        entry = service.get_entry(
            slug,
            current_user_id=current_user.id,
            is_admin=current_user.is_admin,
            credential=cred,
            action="write",
            tier="read",
        )
        return star_service.star(entry.id, current_user.id)

    return await anyio.to_thread.run_sync(_star)


@router.delete("/{slug}/star")
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def unstar_entry(
    slug: str,
    request: Request,
    current_user: User = Depends(require_auth),
):
    """Unstar an entry.

    F2：已有星标（活或墓碑绑定）→ 直接 unstar（N9：转私有/archived 后取消星标
    仍 200，无读权限门槛）；无星标 → 回退 get_entry 可读性校验，不可读 → 404，
    消除 DELETE /star 的 slug 存在性 oracle（未知/不可读 slug 不再 200）。
    """
    service = request.app.state.entry_service
    star_service = request.app.state.star_service
    cred = _user_or_master_credential(request, current_user) or _credential_for_user(current_user)

    def _unstar():
        entry = service.get_entry_by_slug(slug)
        if not entry:
            raise NotFoundError(f"Entry not found: {slug}")
        if star_service.has_star(entry.id, current_user.id):
            decision = decide(
                cred,
                "write",
                Resource.for_entry(entry, has_live_star=True),
                tier="read",
            )
            if not decision.allow and decision.failed_layer in ("L3", "L2"):
                raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")
        else:
            service.get_entry(
                slug,
                current_user_id=current_user.id,
                is_admin=current_user.is_admin,
                credential=cred,
                action="write",
                tier="read",
            )
        return star_service.unstar(entry.id, current_user.id)

    return await anyio.to_thread.run_sync(_unstar)


@router.get("/{slug}/download")
async def download_entry_files(
    slug: str,
    request: Request,
    share: str | None = Query(default=None, max_length=64),
    v: int | None = Query(default=None, ge=1),
    current_user: User | None = Depends(get_current_user),
):
    """Download all entry files as a zip archive."""
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)

    def _resolve_download_snapshot():
        current_user_id = current_user.id if current_user else None
        is_admin = current_user.is_admin if current_user else False
        cred = _user_or_master_credential(request, current_user)

        if global_key_auth:
            with Session(request.app.state.engine) as session:
                entry_record = session.exec(select(Entry).where(Entry.slug == slug)).first()
                if not entry_record:
                    raise NotFoundError(f"Entry not found: {slug}")
                return resolve_entry_version(
                    session,
                    entry_record,
                    requested_version=v,
                    is_global_api_key=True,
                )

        try:
            service.get_entry(
                slug,
                current_user_id=current_user_id,
                is_admin=is_admin,
                credential=cred,
                action="download",
                version=v,
            )
            with Session(request.app.state.engine) as session:
                entry_record = session.exec(select(Entry).where(Entry.slug == slug)).first()
                if not entry_record:
                    raise NotFoundError(f"Entry not found: {slug}")
                return resolve_entry_version(
                    session,
                    entry_record,
                    requested_version=v,
                    principal=cred,
                )
        except NotFoundError:
            if share:
                entry_record = service.get_entry_by_slug(slug)
                if entry_record is None:
                    raise
                # Anti-enumeration (BDD-2 / R11): deny team entries to logged-in
                # non-privileged users via share tokens.
                if entry_record.team_id is not None and current_user_id is not None:
                    raise
                share_service = request.app.state.share_service
                share_result = service.get_entry_with_share(slug, share, share_service, version=v)
                if share_result is None:
                    raise
                _entry_response, entry_share = share_result
                adapter = EntryShareAdapter(entry_share)
                share_cred = Credential(
                    kind=CredentialKind.SHARE_TOKEN,
                    material=share,
                    scopes=adapter.scopes,
                    resource_keys=frozenset({adapter.resource_key}),
                )
                grant_resource = Resource(
                    kind=ResourceKind.ENTRY,
                    key=entry_record.id,
                    owner_id=entry_record.owner_id,
                    team_id=entry_record.team_id,
                    is_public=entry_record.is_public,
                )
                share_decision = decide(share_cred, "read", grant_resource)
                raise_for_decision(
                    share_decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}"
                )
                with Session(request.app.state.engine) as session:
                    fresh_entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
                    if not fresh_entry:
                        raise NotFoundError(f"Entry not found: {slug}") from None
                    return resolve_entry_version(
                        session,
                        fresh_entry,
                        requested_version=v,
                        share=entry_share,
                        visible_teams_override=[],
                    )
            cookie_result = _check_share_cookie(request, slug, service, current_user, version=v)
            if cookie_result is None:
                raise
            with Session(request.app.state.engine) as session:
                entry_record = session.exec(select(Entry).where(Entry.slug == slug)).first()
                if not entry_record:
                    raise NotFoundError(f"Entry not found: {slug}") from None
                share_service = request.app.state.share_service
                cookie_value = request.cookies.get(f"{SHARE_COOKIE_PREFIX}{slug}")
                entry_share = (
                    share_service.verify_share_cookie(entry_record.id, cookie_value)
                    if cookie_value
                    else None
                )
                if entry_share is None:
                    raise NotFoundError(f"Entry not found: {slug}") from None
                return resolve_entry_version(
                    session,
                    entry_record,
                    requested_version=v,
                    share=entry_share,
                    visible_teams_override=[],
                )

    snapshot = await anyio.to_thread.run_sync(_resolve_download_snapshot)

    # Create zip in a worker thread via asyncio.to_thread() to avoid blocking the event loop.
    def _build_entry_zip() -> io.BytesIO:
        buf = io.BytesIO()
        missing: list[str] = []
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for member in snapshot.members:
                arcname = member.canonical_path or member.path or member.filename
                try:
                    data = read_member_bytes(service.storage, member)
                except NotFoundError:
                    missing.append(arcname)
                    continue
                zf.writestr(arcname, data)
        if missing:
            raise HTTPException(
                status_code=500,
                detail=f"Archive incomplete: missing stored file(s): {', '.join(missing)}",
            )
        buf.seek(0)
        return buf

    zip_buffer = await asyncio.to_thread(_build_entry_zip)

    filename = _sanitize_filename(f"{snapshot.slug}.zip")

    channel = _detect_channel(request, slug=slug)
    current_user_id_dl = current_user.id if current_user else None
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=snapshot.entry_id,
            entry_owner_id=snapshot.owner_id,
            action="download",
            channel=channel,
            reader_id=current_user_id_dl,
            reader_ip=request.client.host if request.client else None,
            request=request,
        )
    )

    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if snapshot.resolved_version > 0:
        headers["X-Recteon-Version"] = str(snapshot.resolved_version)
    if share:
        headers["Referrer-Policy"] = "no-referrer"
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers=headers,
    )
