"""Entry CRUD API routes."""

from __future__ import annotations

import asyncio
import io
import logging
import zipfile

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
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
from recteon.exceptions import AuthenticationError, NotFoundError, ParameterValidationError
from recteon.models import (
    CreateEntryRequest,
    Entry,
    EntryShareContext,
    EntryStatus,
    EntryUpdate,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import SHARE_COOKIE_PREFIX, Credential, CredentialKind
from recteon.security.grant_model import EntryShareAdapter, GrantLifecycle, GrantState
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.entry_service import EntryService
from recteon.services.star_service import find_live_star
from recteon.services.team_membership import team_membership_exists, team_owner_exists

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/entries", tags=["entries"])


def _share_cookie_allowed_for_user(request: Request, entry: Entry, current_user: User | None) -> bool:
    """Share-cookie gate: deny team entries to a logged-in non-privileged user.

    A logged-in user (including non-member admin per Q16/R11) who is not the
    owner or a team member/team owner never gets team-entry content through a
    share cookie — shares serve anonymous external visitors. Anonymous access
    and non-team private-entry shares are unaffected.
    """
    if current_user is None or entry.team_id is None:
        return True
    with Session(request.app.state.engine) as session:
        is_team_member = team_membership_exists(session, current_user.id, entry.team_id)
        is_team_owner = team_owner_exists(session, current_user.id, entry.team_id)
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
):
    from recteon.models import File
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
            is_team_member = (
                team_membership_exists(session, current_user.id, entry.team_id)
                if entry.team_id is not None
                else False
            )
            is_team_owner = (
                team_owner_exists(session, current_user.id, entry.team_id)
                if entry.team_id is not None
                else False
            )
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

        files = session.exec(select(File).where(File.entry_id == entry.id)).all()
        username = service._resolve_username(session, entry.owner_id)
        response = service._build_response(entry, list(files), username)
        # Share access never discloses team membership (shared contract).
        response.team_id = None
        response.team = None
        response.share_context = EntryShareContext(
            is_share_access=True,
            shared_by=service._resolve_username(session, share.created_by),
        )
        return response


@router.post("", status_code=201)
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def create_entry(
    data: CreateEntryRequest,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Create a new entry. Returns 201 Created."""
    cfg = request.app.state.config
    if current_user is None and (
        getattr(cfg, "mode", "self-hosted") == "cloud"
        or not cfg.auth.allow_anonymous_create
    ):
        raise AuthenticationError("Authentication required to create entries")
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)
    cred = _user_or_master_credential(request, current_user)

    # Convert files and dirs to dicts
    files_data = []
    for f in data.files:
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
        files_data.append(file_dict)

    dirs_data = []
    for d in data.dirs:
        dirs_data.append({"path": d.path})

    # Anonymous users forced to is_public=True (API-layer enforcement)
    is_public = data.is_public
    if current_user is None:
        is_public = True

    current_user_id = current_user.id if current_user else None

    result, is_idempotent = service.create_entry(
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
        credential=cred,
        is_api_key_auth=global_key_auth,
    )
    if is_idempotent:
        return JSONResponse(status_code=200, content=result.model_dump(mode="json"))
    return result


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
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    current_user: User | None = Depends(get_current_user),
):
    """List entries with search, filter, and pagination."""
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)
    cred = _user_or_master_credential(request, current_user)
    valid_status_values = {"active", "archived", "published"}
    if status is not None and status not in valid_status_values:
        raise ParameterValidationError(
            f"Invalid status value: {status}. Must be one of: {', '.join(sorted(valid_status_values))}"
        )
    if starred and current_user is None:
        raise AuthenticationError("Authentication required to list starred entries")
    tag_list = tags.split(",") if tags else None
    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False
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
    )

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

    return result


@router.get("/{slug}")
async def get_entry(
    slug: str,
    share: str | None = Query(default=None, max_length=64),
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

        with Session(request.app.state.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            # Normal access takes priority via unified decide() (L3 -> L2 -> L4).
            is_team_member = (
                team_membership_exists(session, current_user_id, entry.team_id)
                if entry.team_id is not None and current_user_id is not None
                else False
            )
            is_team_owner = (
                team_owner_exists(session, current_user_id, entry.team_id)
                if entry.team_id is not None and current_user_id is not None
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
                )
                asyncio.create_task(
                    _record_read_async(
                        request.app.state,
                        entry_id=entry.id,
                        entry_owner_id=entry.owner_id,
                        action="read",
                        channel="share",
                        reader_id=current_user_id,
                        reader_ip=request.client.host if request.client else None,
                        request=request,
                    )
                )
                return resp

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

        result = service.get_entry_with_share(slug, share, share_service)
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

        is_secure = request.url.scheme == "https"
        cookie_params = share_service.build_share_cookie_params(
            slug=slug,
            token_prefix=entry_share.token_prefix,
            expires_at=entry_share.expires_at,
            is_secure=is_secure,
        )

        asyncio.create_task(
            _record_read_async(
                request.app.state,
                entry_id=entry_response.id,
                entry_owner_id=entry_response.owner_id,
                action="read",
                channel="share",
                reader_id=current_user_id,
                reader_ip=request.client.host if request.client else None,
                request=request,
            )
        )

        content = entry_response.model_dump(mode="json")
        response = JSONResponse(content=content)
        response.set_cookie(**cookie_params)
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    cookie_result = _check_share_cookie(request, slug, service, current_user)
    if cookie_result is not None:
        with Session(request.app.state.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if entry:
                asyncio.create_task(
                    _record_read_async(
                        request.app.state,
                        entry_id=entry.id,
                        entry_owner_id=entry.owner_id,
                        action="read",
                        channel="share",
                        reader_id=current_user_id,
                        reader_ip=request.client.host if request.client else None,
                        request=request,
                    )
                )
        return cookie_result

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
    )

    channel = _detect_channel(request, slug=slug)
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=entry.id,
            entry_owner_id=entry.owner_id,
            action="read",
            channel=channel,
            reader_id=current_user_id,
            reader_ip=request.client.host if request.client else None,
            request=request,
        )
    )

    return resp


@router.get("/{slug}/reads")
async def get_entry_reads(
    slug: str,
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_auth),
):
    with Session(request.app.state.engine) as session:
        entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
        if not entry:
            raise NotFoundError(f"Entry not found: {slug}")

    cred = _user_or_master_credential(request, current_user) or _credential_for_user(current_user)
    decision = decide(cred, "read", Resource.for_read_stats(entry))
    raise_for_decision(
        decision, ResourceKind.ENTRY_READ_STATS, message=f"Entry not found: {slug}"
    )

    return request.app.state.read_tracking_service.get_read_events(
        entry_id=entry.id,
        page=page,
        per_page=per_page,
    )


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
            add_files.append(file_dict)

    # Convert add_dirs to dicts
    add_dirs = None
    if data.add_dirs:
        add_dirs = [{"path": d.path} for d in data.add_dirs]

    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False

    team_id = data.team_id
    team_id_set = "team_id" in (data.model_fields_set or set())
    cred = _user_or_master_credential(request, current_user)

    return service.update_entry(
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
        credential=cred,
    )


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

        service.delete_entry(
            slug,
            current_user_id=current_user_id,
            allow_local=allow_local,
            is_admin=is_admin,
            credential=cred,
        )
    return {"ok": True}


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
    entry = service.get_entry(
        slug,
        current_user_id=current_user.id,
        is_admin=current_user.is_admin,
        credential=cred,
        action="write",
        tier="read",
    )
    return star_service.star(entry.id, current_user.id)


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


@router.get("/{slug}/download")
async def download_entry_files(
    slug: str,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Download all entry files as a zip archive."""
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(request, current_user)

    if global_key_auth:
        entry = service.get_entry_by_api_key(slug)
    else:
        current_user_id = current_user.id if current_user else None
        is_admin = current_user.is_admin if current_user else False
        cred = _user_or_master_credential(request, current_user)

        try:
            entry = service.get_entry(
                slug,
                current_user_id=current_user_id,
                is_admin=is_admin,
                credential=cred,
                action="download",
            )
        except NotFoundError:
            cookie_result = _check_share_cookie(request, slug, service, current_user)
            if cookie_result is None:
                raise
            entry = cookie_result

    # Create zip in a worker thread via asyncio.to_thread() to avoid blocking the event loop.
    def _build_entry_zip() -> io.BytesIO:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for file_record in entry.files:
                disk_path = service.storage.get_disk_path(
                    entry.id, file_record.path or file_record.filename
                )
                if disk_path.exists():
                    arcname = file_record.path or file_record.filename
                    zf.write(disk_path, arcname=arcname)
        buf.seek(0)
        return buf

    zip_buffer = await asyncio.to_thread(_build_entry_zip)

    filename = _sanitize_filename(f"{entry.slug}.zip")

    channel = _detect_channel(request, slug=slug)
    current_user_id_dl = current_user.id if current_user else None
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=entry.id,
            entry_owner_id=entry.owner_id,
            action="download",
            channel=channel,
            reader_id=current_user_id_dl,
            reader_ip=request.client.host if request.client else None,
            request=request,
        )
    )

    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
