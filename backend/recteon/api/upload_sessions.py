"""Stateful short-lived upload session API routes (G13-W1)."""

# contract: G13-W1

from __future__ import annotations

import base64
import hashlib

import anyio
from fastapi import APIRouter, Depends, Request
from slowapi.util import get_remote_address

from recteon.api._shared import (
    _is_global_api_key_auth,
    _user_or_master_credential,
)
from recteon.api.entries import _parse_bool_form, _validate_upload_rel_path
from recteon.api.rate_limit import entries_rate_limit, entries_rate_limit_key, limiter
from recteon.auth import get_current_user
from recteon.exceptions import (
    AuthenticationError,
    ForbiddenError,
    ParameterValidationError,
    PayloadTooLargeError,
)
from recteon.language import is_binary_content
from recteon.models import (
    CreateUploadSessionRequest,
    UploadSessionCompleteResponse,
    UploadSessionCreatedResponse,
    UploadSessionListResponse,
    UploadSessionMetadataResponse,
    UploadSessionUploadReceipt,
    User,
)
from recteon.security.credential import sanitize_mcp_tool_name

router = APIRouter(prefix="/api/v1", tags=["upload-sessions"])

_FORBIDDEN_UPLOAD_FIELDS = frozenset(
    {
        "is_primary",
        "primary_path",
        "summary",
        "is_public",
        "tags",
        "status",
        "team_id",
        "team_ids",
        "remove_file_ids",
        "expires_in",
    }
)

_MULTIPART_OVERHEAD_BYTES = 2 * 1024 * 1024  # 2 MiB framing allowance above max_entry_size


def _resolve_public_base_url(request: Request) -> str:
    cfg = request.app.state.config
    public_url = getattr(cfg.server, "public_url", None) or getattr(cfg.oauth, "issuer_url", None)
    if public_url:
        return str(public_url).rstrip("/")
    return str(request.base_url).rstrip("/")


def _extract_bearer_token(request: Request) -> str:
    auth_header = (request.headers.get("authorization") or "").strip()
    if not auth_header.lower().startswith("bearer "):
        raise AuthenticationError("Authorization: Bearer <upload_token> header is required")
    token = auth_header[7:].strip()
    if not token:
        raise AuthenticationError("Empty upload token")
    return token


def _enforce_https_in_cloud(request: Request) -> None:
    cfg = request.app.state.config
    if getattr(cfg, "mode", "self-hosted") != "cloud":
        return
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    scheme = forwarded_proto or request.url.scheme.lower()
    host = (request.url.hostname or "").lower()
    if scheme != "https" and host not in {"localhost", "127.0.0.1", "::1", "testserver", "test"}:
        raise ForbiddenError("HTTPS is required for upload-session requests in cloud mode")


async def _enforce_streaming_body_limit(request: Request, max_body_bytes: int) -> None:
    """Reject oversized requests via Content-Length or streaming byte count before full multipart parsing."""
    raw_cl = request.headers.get("content-length")
    if raw_cl is not None:
        try:
            cl = int(raw_cl)
        except ValueError as exc:
            raise ParameterValidationError("Invalid Content-Length header") from exc
        if cl > max_body_bytes:
            raise PayloadTooLargeError(
                f"Upload body exceeds maximum allowed size ({cl} > {max_body_bytes})",
                limit_type="upload_body",
                max_bytes=max_body_bytes,
                actual_bytes=cl,
            )

    # Wrap request._receive so chunked/unbounded streams are rejected incrementally.
    original_receive = request._receive
    seen_bytes = 0

    async def _bounded_receive():
        nonlocal seen_bytes
        message = await original_receive()
        if message.get("type") == "http.request":
            body = message.get("body", b"")
            seen_bytes += len(body)
            if seen_bytes > max_body_bytes:
                raise PayloadTooLargeError(
                    f"Upload body exceeds maximum allowed size ({seen_bytes} > {max_body_bytes})",
                    limit_type="upload_body",
                    max_bytes=max_body_bytes,
                    actual_bytes=seen_bytes,
                )
        return message

    request._receive = _bounded_receive


@router.post("/entries/{slug}/upload-sessions", status_code=201, response_model=UploadSessionCreatedResponse)
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def create_upload_session(
    slug: str,
    request: Request,
    body: CreateUploadSessionRequest | None = None,
    current_user: User | None = Depends(get_current_user),
):
    """Issue a short-lived single-entry append-only upload session (owner + write scope)."""
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required to create upload sessions")

    req_body = body or CreateUploadSessionRequest()
    cred = _user_or_master_credential(request, current_user)
    mcp_tool_name = (
        sanitize_mcp_tool_name(request.headers.get("X-Recteon-MCP-Tool"))
        if cred is not None
        else None
    )
    service = request.app.state.upload_session_service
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
            current_user_id=current_user_id,
            is_api_key_auth=global_key_auth,
            is_admin=is_admin,
            credential=cred,
            mcp_tool_name=mcp_tool_name,
            request_id=request_id,
        )
    )


@router.get("/entries/{slug}/upload-sessions", response_model=UploadSessionListResponse)
async def list_upload_sessions(
    slug: str,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """List upload session metadata for an entry (never returns plaintext tokens)."""
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required to list upload sessions")

    cred = _user_or_master_credential(request, current_user)
    service = request.app.state.upload_session_service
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


@router.delete("/entries/{slug}/upload-sessions/{session_id}", response_model=UploadSessionMetadataResponse)
@limiter.shared_limit(entries_rate_limit, scope="entries_write", key_func=entries_rate_limit_key, override_defaults=False)
async def revoke_upload_session(
    slug: str,
    session_id: int,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Revoke an active upload session."""
    global_key_auth = _is_global_api_key_auth(request, current_user)
    if current_user is None and not global_key_auth:
        raise AuthenticationError("Authentication required to revoke upload sessions")

    cred = _user_or_master_credential(request, current_user)
    service = request.app.state.upload_session_service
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


@router.post("/upload-sessions/files", response_model=UploadSessionUploadReceipt)
@limiter.limit("30/minute", key_func=get_remote_address)
async def upload_session_files(request: Request):
    """Upload one or more files using Authorization: Bearer <upload_token>."""
    _enforce_https_in_cloud(request)
    raw_token = _extract_bearer_token(request)

    service = request.app.state.upload_session_service
    raw_idem_key = (request.headers.get("Idempotency-Key") or "").strip() or None
    # Pre-parse validation: verify token, session state, entry state, and request budget BEFORE reading body.
    await anyio.to_thread.run_sync(
        lambda: service.precheck_token(raw_token, idempotency_key=raw_idem_key)
    )

    content_type = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" not in content_type:
        raise ParameterValidationError("Content-Type must be multipart/form-data")

    limits = request.app.state.config.limits
    max_body_bytes = int(limits.max_entry_size) + _MULTIPART_OVERHEAD_BYTES
    await _enforce_streaming_body_limit(request, max_body_bytes)

    form = await request.form()

    # Reject forbidden generic entry-mutation fields on upload-session endpoint.
    for key in form:
        if key in _FORBIDDEN_UPLOAD_FIELDS:
            raise ParameterValidationError(
                f"Field '{key}' is not permitted on upload-session file uploads"
            )

    uploads = [
        item
        for key, item in form.multi_items()
        if key in {"files", "file"} and hasattr(item, "read")
    ]
    if not uploads:
        raise ParameterValidationError("At least one file is required")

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
    finalize = _parse_bool_form(form.get("finalize"), False)

    add_files: list[dict[str, object]] = []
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
        add_files.append(file_entry)

    payload_fingerprint: str | None = None
    if raw_idem_key is not None:
        hasher = hashlib.sha256()
        hasher.update((clean_prefix or "").encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(b"1" if finalize else b"0")
        for fitem in sorted(add_files, key=lambda d: str(d["path"])):
            hasher.update(b"\x00")
            hasher.update(str(fitem["path"]).encode("utf-8"))
            hasher.update(b"\x00")
            if "content_base64" in fitem:
                hasher.update(b"b64:")
                hasher.update(str(fitem["content_base64"]).encode("ascii"))
            else:
                hasher.update(b"txt:")
                hasher.update(str(fitem.get("content", "")).encode("utf-8"))
        payload_fingerprint = hasher.hexdigest()

    public_base_url = _resolve_public_base_url(request)
    request_id = request.headers.get("X-Request-Id")
    return await anyio.to_thread.run_sync(
        lambda: service.upload_files(
            raw_token=raw_token,
            add_files=add_files,
            finalize=finalize,
            public_base_url=public_base_url,
            idempotency_key=raw_idem_key,
            payload_fingerprint=payload_fingerprint,
            request_id=request_id,
        )
    )


@router.post("/upload-sessions/complete", response_model=UploadSessionCompleteResponse)
@limiter.limit("30/minute", key_func=get_remote_address)
async def complete_upload_session(request: Request):
    """Explicitly finalize an active upload session via Authorization: Bearer <upload_token>."""
    _enforce_https_in_cloud(request)
    raw_token = _extract_bearer_token(request)
    service = request.app.state.upload_session_service
    return await anyio.to_thread.run_sync(service.complete_session, raw_token)
