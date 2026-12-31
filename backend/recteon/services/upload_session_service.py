"""Stateful short-lived upload session service (G13-W1)."""

# contract: G13-W1

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, select

from recteon.exceptions import (
    ConflictError,
    GoneError,
    NotFoundError,
    ParameterValidationError,
    TooManyRequestsError,
)
from recteon.models import (
    Entry,
    EntryAuditEvent,
    File,
    UploadSession,
    UploadSessionAddedFile,
    UploadSessionCompleteResponse,
    UploadSessionCreatedResponse,
    UploadSessionIdempotency,
    UploadSessionListResponse,
    UploadSessionMetadataResponse,
    UploadSessionStatus,
    UploadSessionUploadReceipt,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.entry.append_core import (
    _ENTRY_APPEND_LOCK,
    append_files_in_session,
    begin_immediate_write,
    ensure_entry_appendable,
)
from recteon.services.entry.helpers import (
    _fallback_credential,
    rollback_written_files,
)
from recteon.services.origin_service import (
    hydrate_credential,
    record_audit_event,
    touch_credential_usage,
)

MAX_ACTIVE_SESSIONS_PER_ENTRY = 3
DEFAULT_TTL_SECONDS = 600
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 1800
DEFAULT_MAX_REQUESTS = 10
MIN_MAX_REQUESTS = 1
MAX_MAX_REQUESTS = 30
TOKEN_PREFIX_TAG = "ru_"


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _ensure_issuer_active(session: Session, us: UploadSession, now: datetime) -> None:
    if us.created_by is None:
        return
    issuer = session.get(User, us.created_by)
    if issuer is None or not issuer.is_active:
        us.status = UploadSessionStatus.REVOKED.value
        us.revoked_at = now
        session.add(us)
        session.commit()
        raise GoneError("Upload session issuer account is disabled")


def _is_expired(us: UploadSession, now: datetime) -> bool:
    return _as_utc(us.expires_at) <= now


class UploadSessionService:
    """Manages short-lived single-entry append-only upload sessions."""

    def __init__(self, engine, entry_service) -> None:
        self.engine = engine
        self.entry_service = entry_service

    def _resolve_authorized_entry(
        self,
        session: Session,
        slug: str,
        *,
        action: str,
        current_user_id: int | None,
        is_api_key_auth: bool,
        is_admin: bool,
        credential: Credential | None,
        mcp_tool_name: str | None = None,
        request_id: str | None = None,
    ) -> tuple[Entry, Credential | None]:
        entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
        if not entry:
            raise NotFoundError(f"Entry not found: {slug}")

        effective_user_id = credential.user_id if credential is not None else current_user_id
        resolved_cred = (
            credential
            if credential is not None
            else _fallback_credential(session, effective_user_id, is_admin=is_admin)
        )
        hydrate_credential(session, resolved_cred)

        if not is_api_key_auth:
            decision = decide(resolved_cred, action, Resource.for_entry(entry))
            if not decision.allow:
                record_audit_event(
                    session,
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action="permission_denied",
                    credential=resolved_cred,
                    mcp_tool_name=mcp_tool_name,
                    request_id=request_id,
                    diff_summary={
                        "attempted_action": f"upload_session_{action}",
                        "reason": decision.reason,
                    },
                )
                session.commit()
            raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

        return entry, resolved_cred

    def create_session(
        self,
        *,
        slug: str,
        public_base_url: str,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        max_requests: int = DEFAULT_MAX_REQUESTS,
        current_user_id: int | None = None,
        is_api_key_auth: bool = False,
        is_admin: bool = False,
        credential: Credential | None = None,
        mcp_tool_name: str | None = None,
        request_id: str | None = None,
    ) -> UploadSessionCreatedResponse:
        if not (MIN_TTL_SECONDS <= ttl_seconds <= MAX_TTL_SECONDS):
            raise ParameterValidationError(
                f"ttl_seconds must be between {MIN_TTL_SECONDS} and {MAX_TTL_SECONDS}"
            )
        if not (MIN_MAX_REQUESTS <= max_requests <= MAX_MAX_REQUESTS):
            raise ParameterValidationError(
                f"max_requests must be between {MIN_MAX_REQUESTS} and {MAX_MAX_REQUESTS}"
            )

        base = public_base_url.rstrip("/")

        with _ENTRY_APPEND_LOCK, Session(self.engine) as session:
            begin_immediate_write(session)
            entry, resolved_cred = self._resolve_authorized_entry(
                session,
                slug,
                action="write",
                current_user_id=current_user_id,
                is_api_key_auth=is_api_key_auth,
                is_admin=is_admin,
                credential=credential,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
            )
            ensure_entry_appendable(entry, slug)

            now = datetime.now(timezone.utc)
            existing_active = session.exec(
                select(UploadSession).where(
                    UploadSession.entry_id == entry.id,
                    UploadSession.status == UploadSessionStatus.ACTIVE.value,
                )
            ).all()

            live_count = 0
            for item in existing_active:
                if _is_expired(item, now):
                    item.status = UploadSessionStatus.EXPIRED.value
                    session.add(item)
                else:
                    live_count += 1

            if live_count >= MAX_ACTIVE_SESSIONS_PER_ENTRY:
                session.commit()
                raise ConflictError(
                    f"Maximum of {MAX_ACTIVE_SESSIONS_PER_ENTRY} active upload sessions per entry reached"
                )

            random_part = secrets.token_urlsafe(32)
            raw_token = f"{TOKEN_PREFIX_TAG}{random_part}"
            token_prefix = raw_token[: len(TOKEN_PREFIX_TAG) + 8]
            token_hash = _hash_token(raw_token)
            expires_at = now + timedelta(seconds=ttl_seconds)

            us = UploadSession(
                entry_id=entry.id,
                created_by=resolved_cred.user_id if resolved_cred is not None else current_user_id,
                credential_id=(
                    resolved_cred.effective_credential_id if resolved_cred is not None else None
                ),
                token_prefix=token_prefix,
                token_hash=token_hash,
                status=UploadSessionStatus.ACTIVE.value,
                max_requests=max_requests,
                request_count=0,
                created_at=now,
                expires_at=expires_at,
            )
            session.add(us)
            session.flush()
            session.refresh(us)

            touch_credential_usage(session, resolved_cred, mcp_tool_name=mcp_tool_name)
            record_audit_event(
                session,
                entry_id=entry.id,
                entry_slug=entry.slug,
                team_id=entry.team_id,
                owner_user_id=entry.owner_id,
                action="upload_session_create",
                credential=resolved_cred,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
                diff_summary={
                    "upload_session_id": us.id,
                    "upload_session_prefix": us.token_prefix,
                    "max_requests": us.max_requests,
                    "ttl_seconds": ttl_seconds,
                },
            )
            session.commit()

            current_entry_size_bytes = int(
                session.exec(
                    select(func.coalesce(func.sum(File.size), 0)).where(File.entry_id == entry.id)
                ).one()
                or 0
            )
            limits = self.entry_service.config.limits
            max_file_size_bytes = int(limits.max_file_size)
            max_entry_size_bytes = int(limits.max_entry_size)
            remaining_entry_size_bytes = max(0, max_entry_size_bytes - current_entry_size_bytes)

            return UploadSessionCreatedResponse(
                session_id=us.id,
                entry_slug=entry.slug,
                token_prefix=us.token_prefix,
                upload_token=raw_token,
                api_upload_url=f"{base}/api/v1/upload-sessions/files",
                complete_url=f"{base}/api/v1/upload-sessions/complete",
                status=us.status,
                max_requests=us.max_requests,
                request_count=us.request_count,
                created_at=us.created_at,
                expires_at=us.expires_at,
                max_file_size_bytes=max_file_size_bytes,
                max_entry_size_bytes=max_entry_size_bytes,
                current_entry_size_bytes=current_entry_size_bytes,
                remaining_entry_size_bytes=remaining_entry_size_bytes,
            )

    def list_sessions(
        self,
        *,
        slug: str,
        current_user_id: int | None = None,
        is_api_key_auth: bool = False,
        is_admin: bool = False,
        credential: Credential | None = None,
    ) -> UploadSessionListResponse:
        with Session(self.engine) as session:
            entry, _ = self._resolve_authorized_entry(
                session,
                slug,
                action="write",
                current_user_id=current_user_id,
                is_api_key_auth=is_api_key_auth,
                is_admin=is_admin,
                credential=credential,
            )
            now = datetime.now(timezone.utc)
            rows = session.exec(
                select(UploadSession)
                .where(UploadSession.entry_id == entry.id)
                .order_by(UploadSession.created_at.desc())
            ).all()
            dirty = False
            items: list[UploadSessionMetadataResponse] = []
            for us in rows:
                if us.status == UploadSessionStatus.ACTIVE.value and _is_expired(us, now):
                    us.status = UploadSessionStatus.EXPIRED.value
                    session.add(us)
                    dirty = True
                items.append(
                    UploadSessionMetadataResponse(
                        session_id=us.id,
                        token_prefix=us.token_prefix,
                        status=us.status,
                        max_requests=us.max_requests,
                        request_count=us.request_count,
                        created_at=us.created_at,
                        expires_at=us.expires_at,
                        completed_at=us.completed_at,
                        revoked_at=us.revoked_at,
                    )
                )
            if dirty:
                session.commit()
            return UploadSessionListResponse(items=items, total=len(items))

    def revoke_session(
        self,
        *,
        slug: str,
        session_id: int,
        current_user_id: int | None = None,
        is_api_key_auth: bool = False,
        is_admin: bool = False,
        credential: Credential | None = None,
        request_id: str | None = None,
    ) -> UploadSessionMetadataResponse:
        with _ENTRY_APPEND_LOCK, Session(self.engine) as session:
            begin_immediate_write(session)
            entry, resolved_cred = self._resolve_authorized_entry(
                session,
                slug,
                action="write",
                current_user_id=current_user_id,
                is_api_key_auth=is_api_key_auth,
                is_admin=is_admin,
                credential=credential,
                request_id=request_id,
            )
            us = session.exec(
                select(UploadSession).where(
                    UploadSession.id == session_id,
                    UploadSession.entry_id == entry.id,
                )
            ).first()
            if not us:
                raise NotFoundError(f"Upload session not found: {session_id}")

            now = datetime.now(timezone.utc)
            if us.status == UploadSessionStatus.ACTIVE.value:
                us.status = UploadSessionStatus.REVOKED.value
                us.revoked_at = now
                session.add(us)
                record_audit_event(
                    session,
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action="upload_session_revoke",
                    credential=resolved_cred,
                    request_id=request_id,
                    diff_summary={
                        "upload_session_id": us.id,
                        "upload_session_prefix": us.token_prefix,
                    },
                )
                session.commit()
                session.refresh(us)

            return UploadSessionMetadataResponse(
                session_id=us.id,
                token_prefix=us.token_prefix,
                status=us.status,
                max_requests=us.max_requests,
                request_count=us.request_count,
                created_at=us.created_at,
                expires_at=us.expires_at,
                completed_at=us.completed_at,
                revoked_at=us.revoked_at,
            )

    def precheck_token(
        self,
        raw_token: str,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[int, int]:
        """Validate Bearer upload token, session state, entry state, and remaining budget BEFORE body parsing."""
        token_hash = _hash_token(raw_token)
        clean_idem = (idempotency_key or "").strip() or None
        with Session(self.engine) as session:
            us = session.exec(
                select(UploadSession).where(UploadSession.token_hash == token_hash)
            ).first()
            if not us:
                raise NotFoundError("Invalid upload session token")

            now = datetime.now(timezone.utc)
            if us.status == UploadSessionStatus.ACTIVE.value and _is_expired(us, now):
                us.status = UploadSessionStatus.EXPIRED.value
                session.add(us)
                session.commit()
                raise GoneError("Upload session has expired")

            if us.status != UploadSessionStatus.ACTIVE.value:
                raise GoneError(f"Upload session is {us.status}")
            _ensure_issuer_active(session, us, now)

            entry = session.get(Entry, us.entry_id)
            if not entry:
                raise GoneError("Target entry no longer exists")
            ensure_entry_appendable(entry, entry.slug)

            if us.request_count >= us.max_requests:
                has_existing_idem = False
                if clean_idem is not None:
                    has_existing_idem = (
                        session.exec(
                            select(UploadSessionIdempotency.id).where(
                                UploadSessionIdempotency.session_id == us.id,
                                UploadSessionIdempotency.idempotency_key == clean_idem,
                            )
                        ).first()
                        is not None
                    )
                if not has_existing_idem:
                    raise TooManyRequestsError("Upload session max_requests exceeded")

            return us.id, entry.id

    def upload_files(
        self,
        *,
        raw_token: str,
        add_files: list[dict[str, Any]],
        finalize: bool,
        public_base_url: str,
        idempotency_key: str | None = None,
        payload_fingerprint: str | None = None,
        request_id: str | None = None,
    ) -> UploadSessionUploadReceipt:
        """Atomically append files and optionally finalize the session in a single DB transaction."""
        token_hash = _hash_token(raw_token)
        base = public_base_url.rstrip("/")

        with _ENTRY_APPEND_LOCK, Session(self.engine) as session:
            begin_immediate_write(session)
            us = session.exec(
                select(UploadSession).where(UploadSession.token_hash == token_hash)
            ).first()
            if not us:
                raise NotFoundError("Invalid upload session token")

            now = datetime.now(timezone.utc)
            if us.status == UploadSessionStatus.ACTIVE.value and _is_expired(us, now):
                us.status = UploadSessionStatus.EXPIRED.value
                session.add(us)
                session.commit()
                raise GoneError("Upload session has expired")

            if us.status != UploadSessionStatus.ACTIVE.value:
                raise GoneError(f"Upload session is {us.status}")
            _ensure_issuer_active(session, us, now)

            entry = session.get(Entry, us.entry_id)
            if not entry:
                raise GoneError("Target entry no longer exists")
            ensure_entry_appendable(entry, entry.slug)

            # Check per-session idempotency (only while session is active)
            clean_idem = (idempotency_key or "").strip() or None
            if clean_idem is not None:
                idem_row = session.exec(
                    select(UploadSessionIdempotency).where(
                        UploadSessionIdempotency.session_id == us.id,
                        UploadSessionIdempotency.idempotency_key == clean_idem,
                    )
                ).first()
                if idem_row is not None:
                    if idem_row.payload_fingerprint != (payload_fingerprint or ""):
                        raise ConflictError(
                            "Idempotency-Key was already used with a different upload payload"
                        )
                    return UploadSessionUploadReceipt.model_validate(
                        json.loads(idem_row.response_json)
                    )

            if us.request_count >= us.max_requests:
                raise TooManyRequestsError("Upload session max_requests exceeded")

            processed_add_files = [
                fi
                for fi in (self.entry_service._process_file_input(fd) for fd in add_files)
                if fi
            ]
            if not processed_add_files:
                raise ParameterValidationError("At least one valid file is required")

            written_disk_paths: list[Path] = []
            entry_dir = self.entry_service.storage.get_entry_data_dir(entry.id)

            try:
                us.request_count += 1
                try:
                    added_descriptors, written_disk_paths = append_files_in_session(
                        session=session,
                        entry=entry,
                        processed_add_files=processed_add_files,
                        storage=self.entry_service.storage,
                        limits=self.entry_service.config.limits,
                        validate_user_quota_fn=self.entry_service._validate_user_quota,
                        is_api_key_auth=(us.created_by is None),
                        allow_primary_override=False,
                        auto_primary_if_empty=True,
                        written_disk_paths=written_disk_paths,
                    )
                except ParameterValidationError as exc:
                    msg = str(exc.message)
                    if "Duplicate file path" in msg or "Conflicting file and directory path" in msg:
                        raise ConflictError(msg) from exc
                    raise

                entry.updated_at = now
                session.add(entry)

                if finalize:
                    us.status = UploadSessionStatus.COMPLETED.value
                    us.completed_at = now
                session.add(us)

                remaining = 0 if finalize else max(0, us.max_requests - us.request_count)
                receipt = UploadSessionUploadReceipt(
                    entry_slug=entry.slug,
                    entry_url=f"{base}/{entry.slug}",
                    session_status=us.status,
                    remaining_requests=remaining,
                    added_files=[
                        UploadSessionAddedFile(
                            path=d["path"],
                            filename=d["filename"],
                            size=d["size"],
                            sha256=d["sha256"],
                        )
                        for d in added_descriptors
                    ],
                )

                if clean_idem is not None:
                    session.add(
                        UploadSessionIdempotency(
                            session_id=us.id,
                            idempotency_key=clean_idem,
                            payload_fingerprint=payload_fingerprint or "",
                            response_json=receipt.model_dump_json(),
                            created_at=now,
                        )
                    )

                audit_event = EntryAuditEvent(
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action="update",
                    actor_user_id=us.created_by,
                    actor_auth_type="upload_session",
                    actor_credential_id=us.credential_id,
                    actor_snapshot={
                        "auth_method": "upload_session",
                        "issued_by": us.created_by,
                        "issued_credential_id": us.credential_id,
                        "upload_session_prefix": us.token_prefix,
                    },
                    mcp_tool_name=None,
                    request_id=request_id,
                    declared_session_ref=None,
                    diff_summary={
                        "auth_method": "upload_session",
                        "issued_by": us.created_by,
                        "issued_credential_id": us.credential_id,
                        "upload_session_prefix": us.token_prefix,
                        "files_added": len(added_descriptors),
                        "added_paths": [d["path"] for d in added_descriptors[:50]],
                        "finalized": bool(finalize),
                    },
                )
                session.add(audit_event)

                session.commit()
            except Exception:
                rollback_written_files(written_disk_paths, entry_dir)
                session.rollback()
                raise

            entry_id = entry.id

        self.entry_service._update_fts_content(entry_id)
        return receipt

    def complete_session(self, raw_token: str) -> UploadSessionCompleteResponse:
        token_hash = _hash_token(raw_token)
        with _ENTRY_APPEND_LOCK, Session(self.engine) as session:
            begin_immediate_write(session)
            us = session.exec(
                select(UploadSession).where(UploadSession.token_hash == token_hash)
            ).first()
            if not us:
                raise NotFoundError("Invalid upload session token")

            now = datetime.now(timezone.utc)
            if us.status == UploadSessionStatus.ACTIVE.value and _is_expired(us, now):
                us.status = UploadSessionStatus.EXPIRED.value
                session.add(us)
                session.commit()
                raise GoneError("Upload session has expired")

            if us.status != UploadSessionStatus.ACTIVE.value:
                raise GoneError(f"Upload session is {us.status}")
            _ensure_issuer_active(session, us, now)

            entry = session.get(Entry, us.entry_id)
            if not entry:
                raise GoneError("Target entry no longer exists")
            ensure_entry_appendable(entry, entry.slug)

            us.status = UploadSessionStatus.COMPLETED.value
            us.completed_at = now
            session.add(us)
            session.commit()
            session.refresh(us)

            return UploadSessionCompleteResponse(
                session_id=us.id,
                entry_slug=entry.slug,
                status=us.status,
                completed_at=us.completed_at,
            )
