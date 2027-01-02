"""File download and content API routes."""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import re
from typing import Any
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlmodel import Session, select

from recteon.api._shared import (
    _detect_channel,
    _is_global_api_key_auth,
    _record_read_async,
)
from recteon.auth import resolve_principal
from recteon.exceptions import NotFoundError, ParameterValidationError, ValidationError
from recteon.language import detect_language
from recteon.models import Entry, EntryRawResponse, EntryStatus, File, RawFileItem, TeamRef
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import SHARE_COOKIE_PREFIX, Credential, CredentialKind
from recteon.security.grant_model import EntryShareAdapter
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.html_render_service import (
    _BINARY_SIZE_LIMIT,
    _MAX_INJECT_FILE_BYTES,
    _MAX_INJECT_TOTAL_BYTES,
    SiblingFileData,
    build_skip_report_dict,
    build_skip_report_html,
    inject_resources,
    plan_referenced_sibling_ids,
    select_inject_ids,
)
from recteon.services.origin_service import build_entry_origin_payload
from recteon.services.revision_resolver import (
    ResolvedMember,
    ResolvedRevisionSnapshot,
    read_member_bytes,
    resolve_entry_version,
)
from recteon.services.star_service import find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
    visible_entry_team_refs,
)
from recteon.storage import StorageManager

logger = logging.getLogger(__name__)


RENDER_CSP = (
    "sandbox allow-scripts allow-forms; "
    "default-src 'unsafe-inline' 'unsafe-eval' blob: data: https:; "
    "script-src 'unsafe-inline' 'unsafe-eval' blob: data: https:; "
    "style-src 'unsafe-inline' blob: data: https:; "
    "img-src blob: data: https:; "
    "media-src blob: data: https:; "
    "font-src blob: data: https:; "
    "connect-src blob: data: https:; "
    "worker-src blob:; "
    "frame-src 'none'; "
    "frame-ancestors 'self'; "
    "form-action 'none'; "
    "base-uri 'none'; "
    "object-src 'none';"
)

_LANGUAGE_TO_MIME = {
    "css": "text/css",
    "javascript": "text/javascript",
    "json": "application/json",
    "html": "text/html",
    "xml": "text/xml",
    "yaml": "text/yaml",
    "text": "text/plain",
    "markdown": "text/markdown",
}

router = APIRouter(prefix="/api/v1/entries", tags=["files"])


def _sanitize_filename(filename: str) -> str:
    """Sanitize filename for Content-Disposition header to prevent injection.

    Removes quotes, semicolons, and newlines that could break the header.
    """
    sanitized = re.sub(r'[";\r\n]', "", filename)
    if len(sanitized) > 200:
        sanitized = sanitized[:200]
    return sanitized


def _build_content_disposition(filename: str) -> str:
    safe = _sanitize_filename(filename)
    if safe.isascii():
        return f'attachment; filename="{safe}"'
    fallback = "".join(c if ord(c) < 128 else "_" for c in safe)
    encoded = quote(safe, safe="")
    return f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}'


def _language_to_content_type(language: str | None) -> str:
    """Map language ID to Content-Type for inline display."""
    _TYPE_MAP = {  # noqa: N806
        "python": "text/x-python",
        "javascript": "text/javascript",
        "typescript": "text/typescript",
        "html": "text/html",
        "css": "text/css",
        "json": "application/json",
        "yaml": "text/yaml",
        "xml": "text/xml",
        "markdown": "text/markdown",
        "sql": "text/x-sql",
        "bash": "text/x-shellscript",
        "go": "text/x-go",
        "rust": "text/x-rust",
        "java": "text/x-java",
        "cpp": "text/x-c++src",
        "text": "text/plain",
    }
    if language and language in _TYPE_MAP:
        mime = _TYPE_MAP[language]
        if mime.startswith("text/") or mime == "application/json":
            return f"{mime}; charset=utf-8"
        return mime
    return "text/plain; charset=utf-8"


def _determine_content_type(file_record: File) -> str:
    """Determine Content-Type for /content endpoint.

    Text files: use _language_to_content_type (existing behavior).
    Binary files or language-less files: three-level fallback.
    """
    if file_record.language and not file_record.is_binary:
        return _language_to_content_type(file_record.language)

    if file_record.language:
        mime = _LANGUAGE_TO_MIME.get(file_record.language)
        if mime:
            return mime

    actual_path = file_record.path or file_record.filename
    guessed, _ = mimetypes.guess_type(actual_path)
    if guessed:
        return guessed

    return "application/octet-stream"


_UNSET = object()


def _share_resource_for_grant(entry: Entry) -> Resource:
    """Build an Entry Resource view for verified active Grant (EntryShare) checks."""
    return Resource(
        kind=ResourceKind.ENTRY,
        key=entry.id,
        owner_id=entry.owner_id,
        team_id=entry.team_id,
        is_public=entry.is_public,
        status="active",
    )


def _resolve_entry_snapshot(
    request: Request,
    slug: str,
    principal: Credential | None,
    *,
    share: str | None = None,
    version: int | None = None,
) -> tuple[Entry, list[TeamRef], ResolvedRevisionSnapshot]:
    """Resolve an Entry, visible teams, and authorized immutable revision snapshot."""
    service = request.app.state.entry_service

    if _is_global_api_key_auth(request, principal.user if principal else None):
        with Session(request.app.state.engine) as session:
            entry_record = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry_record:
                raise NotFoundError(f"Entry not found: {slug}")
            visible_teams = visible_entry_team_refs(
                session, entry_record, None, is_global_api_key=True
            )
            snapshot = resolve_entry_version(
                session,
                entry_record,
                requested_version=version,
                is_global_api_key=True,
                visible_teams_override=visible_teams,
            )
        return entry_record, visible_teams, snapshot

    pre_decision = decide(principal, "read", None)
    raise_for_decision(pre_decision, ResourceKind.ENTRY)

    current_user_id = principal.user_id if principal and principal.user is not None else None
    with Session(request.app.state.engine) as session:
        entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
        if not entry:
            raise NotFoundError(f"Entry not found: {slug}")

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
        visible_teams = visible_entry_team_refs(session, entry, current_user_id)

        resource = Resource.for_entry(
            entry,
            is_team_member=is_team_member,
            is_team_owner=is_team_owner,
            has_live_star=has_live_star,
        )
        decision = decide(principal, "read", resource)
        share_service = request.app.state.share_service
        pinned_public_share = None
        if entry.is_public and share:
            cand_share = share_service.peek_share_token(entry.id, share)
            if (
                cand_share is not None
                and cand_share.pinned_version is not None
                and cand_share.pinned_version < int(entry.head_version or 0)
            ):
                pinned_public_share = cand_share
        elif entry.is_public and current_user_id is None and version is None:
            cookie_val = request.cookies.get(f"{SHARE_COOKIE_PREFIX}{slug}")
            if cookie_val:
                cand_share = share_service.verify_share_cookie(entry.id, cookie_val)
                if (
                    cand_share is not None
                    and cand_share.pinned_version is not None
                    and cand_share.pinned_version < int(entry.head_version or 0)
                ):
                    pinned_public_share = cand_share

        if decision.allow and pinned_public_share is None:
            try:
                snapshot = resolve_entry_version(
                    session,
                    entry,
                    requested_version=version,
                    principal=principal,
                    visible_teams_override=visible_teams,
                )
                return entry, visible_teams, snapshot
            except NotFoundError:
                if not (
                    entry.is_public
                    and version is not None
                    and version < int(entry.head_version or 0)
                ):
                    raise

        if decision.failed_layer in ("L3", "L2"):
            raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

        # Anti-enumeration (BDD-2 / R11): deny team entries to logged-in non-privileged
        # users through both ?share= and __Host-recteon_share_{slug} cookie channels.
        if entry.team_id is not None and current_user_id is not None:
            raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

        if share:
            result = service.get_entry_with_share(slug, share, share_service, version=version)
            if result is None:
                raise NotFoundError(f"Entry not found: {slug}")
            _entry_resp, entry_share = result
            adapter = EntryShareAdapter(entry_share)
            share_cred = Credential(
                kind=CredentialKind.SHARE_TOKEN,
                material=share,
                scopes=adapter.scopes,
                resource_keys=frozenset({adapter.resource_key}),
            )
            share_decision = decide(share_cred, "read", _share_resource_for_grant(entry))
            raise_for_decision(
                share_decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}"
            )
            snapshot = resolve_entry_version(
                session,
                entry,
                requested_version=version,
                share=entry_share,
                visible_teams_override=[],
            )
            return entry, [], snapshot

        cookie_value = request.cookies.get(f"{SHARE_COOKIE_PREFIX}{slug}")
        allow_cookie = (not entry.is_public) or (
            version is not None and version < int(entry.head_version or 0)
        )
        if cookie_value and allow_cookie:
            entry_share = share_service.verify_share_cookie(entry.id, cookie_value)
            if entry_share is not None and (
                not entry.is_public
                or (
                    entry_share.pinned_version is not None
                    and entry_share.pinned_version < int(entry.head_version or 0)
                    and (version is None or entry_share.pinned_version == version)
                )
            ):
                adapter = EntryShareAdapter(entry_share)
                share_cred = Credential(
                    kind=CredentialKind.SHARE_COOKIE,
                    material=cookie_value,
                    share_slug=slug,
                    scopes=adapter.scopes,
                    resource_keys=frozenset({adapter.resource_key}),
                )
                share_decision = decide(share_cred, "read", _share_resource_for_grant(entry))
                raise_for_decision(
                    share_decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}"
                )
                snapshot = resolve_entry_version(
                    session,
                    entry,
                    requested_version=version,
                    share=entry_share,
                    visible_teams_override=[],
                )
                return entry, [], snapshot

        raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")


def _resolve_entry_access(
    request: Request,
    slug: str,
    principal: Credential | None,
    *,
    share: str | None = None,
    version: int | None = None,
) -> tuple[Entry, list[TeamRef]]:
    """Resolve an Entry and caller-scoped TeamRef list using unified L3->L2->L4 decide()."""
    entry, visible_teams, _snapshot = _resolve_entry_snapshot(
        request, slug, principal, share=share, version=version
    )
    return entry, visible_teams


def _resolve_entry(
    request: Request,
    slug: str,
    principal: Credential | None,
    *,
    share: str | None = None,
    version: int | None = None,
) -> int:
    """Resolve entry ID with unified access decision, share-token, and share-cookie fallback."""
    entry, _team_ref = _resolve_entry_access(
        request, slug, principal, share=share, version=version
    )
    return entry.id


@router.get("/{slug}/files/{file_id}")
async def download_file(
    slug: str,
    file_id: int,
    request: Request,
    share: str | None = Query(default=None, max_length=64),
    v: int | None = Query(default=None, ge=1),
    principal: Credential | None = Depends(resolve_principal),
):
    """Download a single file (with Content-Disposition: attachment)."""
    service = request.app.state.entry_service

    def _load_download():
        entry_record, _teams, snapshot = _resolve_entry_snapshot(
            request, slug, principal, share=share, version=v
        )
        member = snapshot.find_member_by_file_id(file_id)
        if member is None:
            raise NotFoundError(f"File not found: {file_id}")
        content = read_member_bytes(service.storage, member)
        return entry_record.id, member, content, entry_record, snapshot

    entry_id, member, content, entry_record, snapshot = await anyio.to_thread.run_sync(
        _load_download
    )
    channel = _detect_channel(request, slug=slug)
    current_user_id_dl = principal.user_id if principal and principal.user is not None else None
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=entry_id,
            entry_owner_id=entry_record.owner_id if entry_record else None,
            action="download",
            channel=channel,
            reader_id=current_user_id_dl,
            reader_ip=request.client.host if request.client else None,
            request=request,
        )
    )

    headers = {"Content-Disposition": _build_content_disposition(member.filename)}
    if snapshot.resolved_version > 0:
        headers["X-Recteon-Version"] = str(snapshot.resolved_version)
    if share:
        headers["Referrer-Policy"] = "no-referrer"
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers=headers,
    )


@router.get("/{slug}/files/{file_id}/content")
async def get_file_content(
    slug: str,
    file_id: int,
    request: Request,
    share: str | None = Query(default=None, max_length=64),
    v: int | None = Query(default=None, ge=1),
    principal: Credential | None = Depends(resolve_principal),
):
    """Get file content inline (raw text, no Content-Disposition).

    Returns the file content with an appropriate Content-Type based on
    language. No Content-Disposition header — suitable for inline display.
    """
    service = request.app.state.entry_service

    def _load_content():
        entry_record, _teams, snapshot = _resolve_entry_snapshot(
            request, slug, principal, share=share, version=v
        )
        member = snapshot.find_member_by_file_id(file_id)
        if member is None:
            raise NotFoundError(f"File not found: {file_id}")
        content = read_member_bytes(service.storage, member)
        return entry_record.id, member, content, entry_record, snapshot

    entry_id, member, content, entry_record, snapshot = await anyio.to_thread.run_sync(
        _load_content
    )
    channel = _detect_channel(request, slug=slug)
    current_user_id_fc = principal.user_id if principal and principal.user is not None else None
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=entry_id,
            entry_owner_id=entry_record.owner_id if entry_record else None,
            action="read",
            channel=channel,
            reader_id=current_user_id_fc,
            reader_ip=request.client.host if request.client else None,
            request=request,
        )
    )

    content_type = _determine_content_type(member)
    headers: dict[str, str] = {}
    if snapshot.resolved_version > 0:
        headers["X-Recteon-Version"] = str(snapshot.resolved_version)
    if share:
        headers["Referrer-Policy"] = "no-referrer"
    return Response(
        content=content,
        media_type=content_type,
        headers=headers or None,
    )


def _build_sibling_data(
    file_record: File | ResolvedMember,
    storage: StorageManager,
) -> SiblingFileData | None:
    """Read a sibling file and build SiblingFileData; None if skipped (oversized binary)."""
    if file_record.is_binary and file_record.size > _BINARY_SIZE_LIMIT:
        return None
    actual_path = file_record.path or file_record.filename
    if isinstance(file_record, ResolvedMember):
        raw = read_member_bytes(storage, file_record)
    else:
        raw = storage.read_file(file_record.entry_id, actual_path, file_record.path)
    if file_record.is_binary:
        import base64
        import mimetypes

        mime = file_record.language and _LANGUAGE_TO_MIME.get(file_record.language)
        if not mime:
            mime, _ = mimetypes.guess_type(actual_path)
        if not mime:
            mime = "application/octet-stream"
        return SiblingFileData(
            filename=actual_path,
            path=file_record.path,
            content=base64.b64encode(raw).decode("ascii"),
            language=file_record.language,
            is_binary=True,
            mime_type=mime,
        )
    return SiblingFileData(
        filename=actual_path,
        path=file_record.path,
        content=raw.decode("utf-8", errors="replace"),
        language=file_record.language,
        is_binary=False,
        mime_type=None,
    )


def _build_render_result(
    entry_id: int,
    file_record: File | ResolvedMember,
    inject: str | None,
    service: Any,
    storage: StorageManager,
    *,
    snapshot: ResolvedRevisionSnapshot | None = None,
) -> tuple[str, dict[str, Any]]:
    """Render an HTML file with reference-driven or explicit sibling injection."""
    if isinstance(file_record, ResolvedMember):
        html_bytes = read_member_bytes(storage, file_record)
    else:
        html_bytes = storage.read_file(entry_id, file_record.filename, file_record.path)
    html = html_bytes.decode("utf-8", errors="replace")
    entry_path = file_record.path or file_record.filename

    def _read_sibling_bytes(f: File | ResolvedMember) -> bytes:
        if isinstance(f, ResolvedMember):
            return read_member_bytes(storage, f)
        return storage.read_file(entry_id, f.path or f.filename, f.path)

    if inject and inject.strip().lower() == "auto":
        entry_files = snapshot.members if snapshot is not None else service.get_entry_files(entry_id)
        planned_ids = plan_referenced_sibling_ids(
            html,
            entry_path,
            entry_files,
            file_record.id,
            storage,
            entry_id,
            read_bytes_fn=_read_sibling_bytes,
        )
        planned_param = ",".join(str(fid) for fid in planned_ids) if planned_ids else None
        inject_ids = select_inject_ids(planned_param, file_record.id)
    else:
        inject_ids = select_inject_ids(inject, file_record.id)

    def _lookup_by_ids(ids: list[int]) -> dict[int, File | ResolvedMember]:
        if snapshot is not None:
            found: dict[int, File | ResolvedMember] = {}
            for fid in ids:
                m = snapshot.find_member_by_file_id(fid)
                if m is not None:
                    found[fid] = m
            return found
        return {f.id: f for f in service.get_files_by_ids(entry_id, ids)}

    skipped: list[dict] = []
    overflow_records = _lookup_by_ids(inject_ids.overflow) if inject_ids.overflow else {}
    for overflow_id in inject_ids.overflow:
        record = overflow_records.get(overflow_id)
        if record is None:
            skipped.append(
                {
                    "file_id": overflow_id,
                    "reason": "not_found",
                    "filename": None,
                    "path": None,
                    "size": None,
                }
            )
            continue
        skipped.append(
            {
                "file_id": overflow_id,
                "reason": "count_limit",
                "filename": record.filename,
                "path": record.path,
                "size": record.size,
            }
        )

    siblings: list[SiblingFileData] = []
    sibling_file_ids: dict[int, int] = {}
    if inject_ids.selected:
        sibling_records = _lookup_by_ids(inject_ids.selected)
        total_bytes = 0
        for requested_id in inject_ids.selected:
            record = sibling_records.get(requested_id)
            if record is None:
                skipped.append(
                    {
                        "file_id": requested_id,
                        "reason": "not_found",
                        "filename": None,
                        "path": None,
                        "size": None,
                    }
                )
                continue
            if not record.is_binary and (record.size or 0) > _MAX_INJECT_FILE_BYTES:
                skipped.append(
                    {
                        "file_id": record.id,
                        "reason": "file_too_large",
                        "filename": record.filename,
                        "path": record.path,
                        "size": record.size,
                    }
                )
                continue
            data = _build_sibling_data(record, storage)
            if data is None:
                skipped.append(
                    {
                        "file_id": record.id,
                        "reason": "binary_too_large",
                        "filename": record.filename,
                        "path": record.path,
                        "size": record.size,
                    }
                )
                continue
            cost = len(data.content.encode("utf-8"))
            if total_bytes + cost > _MAX_INJECT_TOTAL_BYTES:
                skipped.append(
                    {
                        "file_id": record.id,
                        "reason": "total_budget",
                        "filename": record.filename,
                        "path": record.path,
                        "size": record.size,
                    }
                )
                continue
            total_bytes += cost
            siblings.append(data)
            sibling_file_ids[id(data)] = record.id

    requested = len(inject_ids.selected) + len(inject_ids.overflow)
    inlined = len(siblings)
    if siblings:
        before = len(skipped)
        html = inject_resources(
            html,
            siblings,
            skipped_out=skipped,
            file_ids=sibling_file_ids,
            entry_path=entry_path,
        )
        inlined -= len(skipped) - before

    report = build_skip_report_dict(
        requested=requested,
        inlined=inlined,
        skipped=skipped,
    )
    return html, report


def _resolve_html_file_for_render(
    request: Request,
    slug: str,
    file_id: int,
    principal: Credential | None,
    share: str | None = None,
    version: int | None = None,
) -> tuple[int, ResolvedMember, ResolvedRevisionSnapshot]:
    """Resolve entry access and verify that `file_id` is an HTML file."""
    entry, _team_ref, snapshot = _resolve_entry_snapshot(
        request, slug, principal, share=share, version=version
    )
    member = snapshot.find_member_by_file_id(file_id)
    if member is None:
        raise NotFoundError(f"File not found: {file_id}")

    detected = member.language or detect_language(member.path or member.filename)
    if detected != "html":
        raise NotFoundError("Render endpoint only available for HTML files")
    return entry.id, member, snapshot


@router.get("/{slug}/files/{file_id}/render")
async def render_html_file(
    slug: str,
    file_id: int,
    request: Request,
    inject: str | None = Query(None, max_length=4096),
    share: str | None = Query(None, max_length=64),
    v: int | None = Query(None, ge=1),
    principal: Credential | None = Depends(resolve_principal),
):
    """Render an HTML file with optional sibling resource injection.

    Supports `inject=auto` (server-side reference-graph resolution) or explicit
    comma-separated sibling file IDs. Returns the HTML with strict opaque-origin
    sandbox CSP (`sandbox allow-scripts allow-forms`, no `allow-same-origin`).
    """
    service = request.app.state.entry_service
    storage = service.storage

    def _load_render():
        entry_id, member, snapshot = _resolve_html_file_for_render(
            request, slug, file_id, principal, share=share, version=v
        )
        html, report = _build_render_result(
            entry_id, member, inject, service, storage, snapshot=snapshot
        )
        return html, report, snapshot

    html, report, snapshot = await anyio.to_thread.run_sync(_load_render)
    html = _append_inject_report(
        html,
        build_skip_report_html(
            requested=report["requested"],
            inlined=report["inlined"],
            skipped=report["skipped"],
        ),
    )

    headers = {
        "Content-Security-Policy": RENDER_CSP,
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow",
    }
    if snapshot.resolved_version > 0:
        headers["X-Recteon-Version"] = str(snapshot.resolved_version)
    return Response(
        content=html.encode("utf-8"),
        media_type="text/html; charset=utf-8",
        headers=headers,
    )


@router.get("/{slug}/files/{file_id}/render-report")
async def get_html_render_report(
    slug: str,
    file_id: int,
    request: Request,
    inject: str | None = Query("auto", max_length=4096),
    share: str | None = Query(None, max_length=64),
    v: int | None = Query(None, ge=1),
    principal: Credential | None = Depends(resolve_principal),
):
    """Return the server-authoritative sibling injection report for an HTML file."""
    service = request.app.state.entry_service
    storage = service.storage

    def _load_report():
        entry_id, member, snapshot = _resolve_html_file_for_render(
            request, slug, file_id, principal, share=share, version=v
        )
        html, report = _build_render_result(
            entry_id, member, inject, service, storage, snapshot=snapshot
        )
        return html, report, snapshot

    _html, report, snapshot = await anyio.to_thread.run_sync(_load_report)
    headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow",
    }
    if snapshot.resolved_version > 0:
        headers["X-Recteon-Version"] = str(snapshot.resolved_version)
    return JSONResponse(
        content=report,
        headers=headers,
    )


def _append_inject_report(html: str, block: str) -> str:
    """Append the inject report block at the end of `<body>` (or of the document).

    The match is case-insensitive but runs on the *original* string: `str.lower()`
    is not length-preserving (U+0130 lowercases to two code points), so deriving
    the index from a lowercased copy shifts it and splits the tag in half (R-1).
    The last match is used to keep the pre-existing "end of body" semantics.
    """
    matches = list(re.finditer(r"</body\s*>", html, re.IGNORECASE))
    if not matches:
        return html + block
    idx = matches[-1].start()
    return html[:idx] + block + html[idx:]


def _normalize_rel_path(value: str) -> str:
    """Normalize a relative file path for matching in /raw?file=..."""
    parts = [p for p in value.strip().replace("\\", "/").lstrip("/").split("/") if p and p != "."]
    return "/".join(parts)


def _select_raw_file(db_files: list[File], requested: str) -> File:
    """Match a single file by normalized relative path, falling back to unique basename."""
    target = _normalize_rel_path(requested)
    if not target:
        raise ParameterValidationError("Query parameter 'file' cannot be empty")

    exact = [
        f for f in db_files if _normalize_rel_path(f.path or f.filename) == target
    ]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValidationError(
            f"Ambiguous file path '{requested}': matched {len(exact)} files"
        )

    if "/" not in target:
        by_name = [
            f for f in db_files if _normalize_rel_path(f.filename) == target
            or _normalize_rel_path(f.path or f.filename).rsplit("/", 1)[-1] == target
        ]
        if len(by_name) == 1:
            return by_name[0]
        if len(by_name) > 1:
            raise ValidationError(
                f"Ambiguous file name '{requested}': matched {len(by_name)} files; specify full relative path"
            )

    raise NotFoundError(f"File not found: {requested}")


def _can_view_entry_origin(
    request: Request,
    entry_record: Entry,
    resolved_principal: Credential | None,
) -> bool:
    """Check whether the caller is authorized to inspect entry origin metadata."""
    current_user = resolved_principal.user if resolved_principal else None
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if global_key_auth or (current_user is not None and current_user.is_admin):
        return True
    current_user_id = current_user.id if current_user is not None else None
    if current_user_id is None:
        return False
    if entry_record.owner_id == current_user_id:
        return True
    with Session(request.app.state.engine) as session:
        return entry_has_team_member(
            session, current_user_id, entry_record.id, entry_record.team_id
        ) or entry_has_team_owner(
            session, current_user_id, entry_record.id, entry_record.team_id
        )


async def resolve_entry_raw(
    request: Request,
    slug: str,
    share: str | None = None,
    purify: bool = False,
    file: str | None = None,
    metadata_only: bool = False,
    principal: Any = _UNSET,
    version: int | None = None,
) -> Response:
    import json as _json

    service = request.app.state.entry_service
    storage = service.storage
    base = str(request.base_url).rstrip("/")

    def _build_raw_payload():
        resolved_principal: Credential | None = (
            resolve_principal(request) if principal is _UNSET else principal
        )

        entry_record, entry_team_refs, snapshot = _resolve_entry_snapshot(
            request, slug, resolved_principal, share=share, version=version
        )
        entry_id = entry_record.id
        entry_slug = entry_record.slug
        entry_summary = entry_record.summary
        entry_tags = entry_record.tags or []
        entry_created_at = entry_record.created_at
        entry_owner_id = entry_record.owner_id
        entry_is_public = entry_record.is_public

        raw_url = f"{base}/api/v1/entries/{entry_slug}/raw"
        if snapshot.is_historical:
            raw_url = f"{raw_url}?v={snapshot.resolved_version}"
        members = snapshot.members

        file_count = len(members)
        total_size_bytes = sum(int(m.size or 0) for m in members)
        primary_record = next((m for m in members if m.is_primary), None)
        primary_file = (
            (primary_record.path or primary_record.filename)
            if primary_record is not None
            else None
        )
        origin = (
            build_entry_origin_payload(entry_record)
            if _can_view_entry_origin(request, entry_record, resolved_principal)
            else None
        )

        selected_files = members
        if not metadata_only and file is not None:
            selected_files = [_select_raw_file(members, file)]

        version_qs = f"?v={snapshot.resolved_version}" if snapshot.is_historical else ""
        raw_files: list[RawFileItem] = []
        for m in selected_files:
            content_url = f"{base}/api/v1/entries/{entry_slug}/files/{m.id}/content{version_qs}"
            if metadata_only or m.is_binary:
                raw_files.append(
                    RawFileItem(
                        id=m.id,
                        filename=m.filename,
                        path=m.path,
                        language=m.language,
                        is_binary=m.is_binary,
                        is_primary=bool(m.is_primary),
                        size=m.size,
                        line_count=m.line_count,
                        content=None,
                        content_encoding=None,
                        file_url=content_url,
                        sha256=m.sha256,
                    )
                )
            else:
                raw_bytes = read_member_bytes(storage, m)
                content_str = raw_bytes.decode("utf-8", errors="replace")
                raw_files.append(
                    RawFileItem(
                        id=m.id,
                        filename=m.filename,
                        path=m.path,
                        language=m.language,
                        is_binary=False,
                        is_primary=bool(m.is_primary),
                        size=m.size,
                        line_count=m.line_count,
                        content=content_str,
                        content_encoding="utf-8",
                        file_url=None,
                        sha256=m.sha256,
                    )
                )

        if purify and not metadata_only:
            from recteon.services.purify import purify_content

            for item in raw_files:
                if not item.is_binary and item.content is not None:
                    item.content = purify_content(item.content)

        result = EntryRawResponse(
            slug=entry_slug,
            summary=entry_summary,
            tags=entry_tags,
            created_at=entry_created_at,
            is_public=entry_is_public,
            primary_file=primary_file,
            origin=origin,
            file_count=file_count,
            total_size_bytes=total_size_bytes,
            files=raw_files,
            raw_url=raw_url,
            team=entry_team_refs[0] if entry_team_refs else None,
            teams=entry_team_refs,
            entry_uid=snapshot.entry_uid,
            head_version=snapshot.head_version,
            resolved_version=snapshot.resolved_version,
            is_historical=snapshot.is_historical,
            audience_generation=snapshot.audience_generation,
            pinned_url=snapshot.pinned_url,
        )

        serialized = _json.dumps(
            result.model_dump(mode="json"),
            ensure_ascii=False,
            default=str,
        ).replace("</", "<\\/")

        current_user_id_raw = (
            resolved_principal.user_id
            if resolved_principal and resolved_principal.user is not None
            else None
        )
        return (
            serialized,
            entry_id,
            entry_owner_id,
            entry_slug,
            current_user_id_raw,
            snapshot.resolved_version,
        )

    serialized, entry_id, entry_owner_id, entry_slug, current_user_id_raw, resolved_version = (
        await anyio.to_thread.run_sync(_build_raw_payload)
    )

    channel = _detect_channel(request, slug=entry_slug)
    reader_ip = request.client.host if request.client else None
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=entry_id,
            entry_owner_id=entry_owner_id,
            action="raw",
            channel=channel,
            reader_id=current_user_id_raw,
            reader_ip=reader_ip,
            request=request,
        )
    )

    headers = {"X-Recteon-Version": str(resolved_version)} if resolved_version > 0 else None
    return Response(
        content=serialized,
        media_type="application/json; charset=utf-8",
        headers=headers,
    )


@router.get("/{slug}/raw", response_class=Response)
async def get_entry_raw(
    slug: str,
    request: Request,
    share: str | None = Query(None, max_length=64),
    v: int | None = Query(None, ge=1),
    purify: bool | None = Query(None),
    file: str | None = Query(None),
    metadata_only: bool = Query(False),
    principal: Credential | None = Depends(resolve_principal),
):
    return await resolve_entry_raw(
        request,
        slug,
        share=share,
        purify=bool(purify),
        file=file,
        metadata_only=metadata_only,
        principal=principal,
        version=v,
    )


_MD_DIRECT_HEADERS = {
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}


def select_markdown_file(db_files: list[File] | list[ResolvedMember]) -> File | ResolvedMember | None:
    """Pick the markdown file exposed by `GET /{slug}.md`.

    Preference order: root `README.md`, then root `index.md`, then the first
    markdown file in the contract order (BDD-13: coalesce(path, filename), id).
    Entries with no markdown file yield None so the route can 404 rather than
    silently serving some other file type.
    """
    markdown_files = [f for f in db_files if not f.is_binary and f.language == "markdown"]
    if not markdown_files:
        return None
    for wanted in ("readme.md", "index.md"):
        for f in markdown_files:
            if f.path is None and f.filename.lower() == wanted:
                return f
    return markdown_files[0]


async def resolve_entry_markdown(
    request: Request,
    slug: str,
    share: str | None = None,
    principal: Any = _UNSET,
    version: int | None = None,
) -> Response:
    """Serve the entry's markdown file as `text/markdown` for `/{slug}.md`."""
    service = request.app.state.entry_service

    def _load_markdown():
        resolved_principal: Credential | None = (
            resolve_principal(request) if principal is _UNSET else principal
        )
        entry_record, _team_ref, snapshot = _resolve_entry_snapshot(
            request, slug, resolved_principal, share=share, version=version
        )
        entry_id = entry_record.id

        md_member = select_markdown_file(snapshot.members)
        if md_member is None:
            raise NotFoundError(f"Entry has no markdown file: {slug}")

        if isinstance(md_member, ResolvedMember):
            raw_bytes = read_member_bytes(service.storage, md_member)
        else:
            raw_bytes = service.storage.read_file(entry_id, md_member.filename, md_member.path)
        current_user_id_md = (
            resolved_principal.user_id
            if resolved_principal and resolved_principal.user is not None
            else None
        )
        return raw_bytes, entry_id, entry_record.owner_id, current_user_id_md

    raw_bytes, entry_id, entry_owner_id, current_user_id_md = await anyio.to_thread.run_sync(
        _load_markdown
    )
    asyncio.create_task(
        _record_read_async(
            request.app.state,
            entry_id=entry_id,
            entry_owner_id=entry_owner_id,
            action="md",
            channel=_detect_channel(request, slug=slug),
            reader_id=current_user_id_md,
            reader_ip=request.client.host if request.client else None,
            request=request,
        )
    )

    return Response(
        content=raw_bytes,
        media_type="text/markdown; charset=utf-8",
        headers=_MD_DIRECT_HEADERS,
    )
