"""Scoped short-lived read-only download session API routes (G15-T102)."""

# contract: G15-T102

from __future__ import annotations

import io
import zipfile

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from slowapi.util import get_remote_address

from recteon.api._shared import _is_global_api_key_auth, _user_or_master_credential
from recteon.api.files import _build_content_disposition, _determine_content_type
from recteon.api.rate_limit import entries_rate_limit, entries_rate_limit_key, limiter
from recteon.auth import get_current_user
from recteon.exceptions import AuthenticationError, ForbiddenError, NotFoundError
from recteon.models import (
    CreateDownloadSessionRequest,
    DownloadSessionCreatedResponse,
    DownloadSessionListResponse,
    DownloadSessionMetadataResponse,
    User,
)
from recteon.security.credential import sanitize_mcp_tool_name

router = APIRouter(prefix="/api/v1", tags=["download-sessions"])

_STREAM_CHUNK_SIZE = 64 * 1024


def _resolve_public_base_url(request: Request) -> str:
    cfg = request.app.state.config
    public_url = getattr(cfg.server, "public_url", None) or getattr(cfg.oauth, "issuer_url", None)
    if public_url:
        return str(public_url).rstrip("/")
    return str(request.base_url).rstrip("/")


def _extract_bearer_token(request: Request) -> str:
    auth_header = (request.headers.get("authorization") or "").strip()
    if not auth_header.lower().startswith("bearer "):
        raise AuthenticationError("Authorization: Bearer <download_token> header is required")
    token = auth_header[7:].strip()
    if not token:
        raise AuthenticationError("Empty download token")
    return token


def _enforce_https_in_cloud(request: Request) -> None:
    cfg = request.app.state.config
    if getattr(cfg, "mode", "self-hosted") != "cloud":
        return
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    scheme = forwarded_proto or request.url.scheme.lower()
    host = (request.url.hostname or "").lower()
    if scheme != "https" and host not in {"localhost", "127.0.0.1", "::1", "testserver", "test"}:
        raise ForbiddenError("HTTPS is required for download-session requests in cloud mode")


def _iter_file_chunks(path, chunk_size: int = _STREAM_CHUNK_SIZE):
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            yield chunk


@router.post(
    "/entries/{slug}/download-sessions",
    status_code=201,
    response_model=DownloadSessionCreatedResponse,
)
@limiter.shared_limit(
    entries_rate_limit,
    scope="entries_write",
    key_func=entries_rate_limit_key,
    override_defaults=False,
)
async def create_download_session(
    slug: str,
    request: Request,
    body: CreateDownloadSessionRequest | None = None,
    current_user: User | None = Depends(get_current_user),
):
    """Issue a short-lived single-entry read-only download session."""
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required to create download sessions")

    req_body = body or CreateDownloadSessionRequest()
    cred = _user_or_master_credential(request, current_user)
    mcp_tool_name = (
        sanitize_mcp_tool_name(request.headers.get("X-Recteon-MCP-Tool"))
        if cred is not None
        else None
    )
    service = request.app.state.download_session_service
    public_base_url = _resolve_public_base_url(request)
    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False
    request_id = request.headers.get("X-Request-Id")
    return await anyio.to_thread.run_sync(
        lambda: service.create_session(
            slug=slug,
            public_base_url=public_base_url,
            ttl_seconds=req_body.ttl_seconds,
            max_requests=req_body.max_requests,
            version=req_body.version,
            current_user_id=current_user_id,
            is_api_key_auth=global_key_auth,
            is_admin=is_admin,
            credential=cred,
            mcp_tool_name=mcp_tool_name,
            request_id=request_id,
        )
    )


@router.get("/entries/{slug}/download-sessions", response_model=DownloadSessionListResponse)
async def list_download_sessions(
    slug: str,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """List download session metadata for an entry (never returns plaintext tokens)."""
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required to list download sessions")

    cred = _user_or_master_credential(request, current_user)
    service = request.app.state.download_session_service
    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False
    return await anyio.to_thread.run_sync(
        lambda: service.list_sessions(
            slug=slug,
            current_user_id=current_user_id,
            is_api_key_auth=global_key_auth,
            is_admin=is_admin,
            credential=cred,
        )
    )


@router.delete(
    "/entries/{slug}/download-sessions/{session_id}",
    response_model=DownloadSessionMetadataResponse,
)
@limiter.shared_limit(
    entries_rate_limit,
    scope="entries_write",
    key_func=entries_rate_limit_key,
    override_defaults=False,
)
async def revoke_download_session(
    slug: str,
    session_id: int,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Revoke an active download session (owner, admin, or creator)."""
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required to revoke download sessions")

    cred = _user_or_master_credential(request, current_user)
    service = request.app.state.download_session_service
    current_user_id = current_user.id if current_user else None
    is_admin = current_user.is_admin if current_user else False
    request_id = request.headers.get("X-Request-Id")
    return await anyio.to_thread.run_sync(
        lambda: service.revoke_session(
            slug=slug,
            session_id=session_id,
            current_user_id=current_user_id,
            is_api_key_auth=global_key_auth,
            is_admin=is_admin,
            credential=cred,
            request_id=request_id,
        )
    )


@router.get("/download-sessions/files/{file_id}/content")
@limiter.limit("60/minute", key_func=get_remote_address)
async def download_session_file_content(file_id: int, request: Request):
    """Stream a single file's content using Authorization: Bearer <download_token>."""
    _enforce_https_in_cloud(request)
    raw_token = _extract_bearer_token(request)
    service = request.app.state.download_session_service
    storage = request.app.state.entry_service.storage

    consumed = await anyio.to_thread.run_sync(service.consume_for_file, raw_token, file_id)
    file_record = consumed.file
    target_path = None
    if (
        file_record.storage_key
        and not file_record.is_missing_blob
        and not file_record.storage_key.startswith("missing:")
    ):
        try:
            blob_path = storage.get_blob_path(consumed.entry_id, file_record.storage_key)
            if await anyio.to_thread.run_sync(blob_path.exists):
                target_path = blob_path
        except Exception:
            target_path = None

    if target_path is None:
        arcname = file_record.canonical_path or file_record.path or file_record.filename
        disk_path = storage.get_disk_path(consumed.entry_id, arcname)
        if await anyio.to_thread.run_sync(disk_path.exists):
            target_path = disk_path

    if target_path is None:
        raise NotFoundError(f"File content missing on disk: {file_id}")

    headers = {
        "Content-Disposition": _build_content_disposition(file_record.filename),
        "X-Download-Session-Remaining": str(consumed.remaining_requests),
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }
    if consumed.locked_version is not None:
        headers["X-Recteon-Version"] = str(consumed.locked_version)
    if file_record.sha256:
        headers["X-Content-SHA256"] = file_record.sha256

    content_type = _determine_content_type(file_record)
    return StreamingResponse(
        _iter_file_chunks(target_path),
        media_type=content_type,
        headers=headers,
    )


@router.get("/download-sessions/archive.zip")
@limiter.limit("30/minute", key_func=get_remote_address)
async def download_session_archive(request: Request):
    """Stream the session-bound entry's files as a ZIP archive."""
    _enforce_https_in_cloud(request)
    raw_token = _extract_bearer_token(request)
    service = request.app.state.download_session_service
    storage = request.app.state.entry_service.storage

    consumed = await anyio.to_thread.run_sync(service.consume_for_archive, raw_token)

    def _build_zip() -> io.BytesIO:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for file_record in consumed.files:
                arcname = file_record.canonical_path or file_record.path or file_record.filename
                target_path = None
                if (
                    file_record.storage_key
                    and not file_record.is_missing_blob
                    and not file_record.storage_key.startswith("missing:")
                ):
                    try:
                        bp = storage.get_blob_path(consumed.entry_id, file_record.storage_key)
                        if bp.exists():
                            target_path = bp
                    except Exception:
                        target_path = None
                if target_path is None:
                    dp = storage.get_disk_path(consumed.entry_id, arcname)
                    if dp.exists():
                        target_path = dp
                if target_path is not None:
                    zf.write(target_path, arcname=arcname)
        buf.seek(0)
        return buf

    buf = await anyio.to_thread.run_sync(_build_zip)
    headers = {
        "Content-Disposition": _build_content_disposition(f"{consumed.entry_slug}.zip"),
        "X-Download-Session-Remaining": str(consumed.remaining_requests),
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }
    if consumed.locked_version is not None:
        headers["X-Recteon-Version"] = str(consumed.locked_version)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers=headers,
    )
