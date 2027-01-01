"""Scoped short-lived read-only download session service (G15-T102)."""

# contract: G15-T102

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from recteon.exceptions import (
    GoneError,
    NotFoundError,
    ParameterValidationError,
    TooManyRequestsError,
)
from recteon.models import (
    ApiKey,
    DownloadSession,
    DownloadSessionCreatedResponse,
    DownloadSessionListResponse,
    DownloadSessionMetadataResponse,
    DownloadSessionStatus,
    Entry,
    EntryStatus,
    File,
    OAuthGrant,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.entry.append_core import _ENTRY_APPEND_LOCK, begin_immediate_write
from recteon.services.entry.helpers import _fallback_credential
from recteon.services.origin_service import (
    hydrate_credential,
    record_audit_event,
    touch_credential_usage,
)
from recteon.services.star_service import find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
)

DEFAULT_TTL_SECONDS = 900
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 3600
DEFAULT_MAX_REQUESTS = 20
MIN_MAX_REQUESTS = 1
MAX_MAX_REQUESTS = 200
TOKEN_PREFIX_TAG = "dl_"


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _is_expired(ds: DownloadSession, now: datetime) -> bool:
    return _as_utc(ds.expires_at) <= now


@dataclass(frozen=True)
class ConsumedFileSnapshot:
    """Detached, immutable snapshot of a file member safe to use after DB session closes."""

    id: int
    path: str | None
    filename: str
    language: str | None
    is_binary: bool
    size: int
    sha256: str | None
    storage_key: str | None = None
    is_missing_blob: bool = False
    canonical_path: str | None = None


@dataclass(frozen=True)
class ConsumedFileDownload:
    """Result of atomically consuming a download session for a single file."""

    session_id: int
    entry_id: int
    entry_slug: str
    file: ConsumedFileSnapshot
    remaining_requests: int
    status: str
    locked_version: int | None = None


@dataclass(frozen=True)
class ConsumedArchiveDownload:
    """Result of atomically consuming a download session for an entry archive."""

    session_id: int
    entry_id: int
    entry_slug: str
    files: list[ConsumedFileSnapshot]
    remaining_requests: int
    status: str
    locked_version: int | None = None


def _ensure_issuer_and_credential_active(
    session: Session,
    ds: DownloadSession,
    now: datetime,
) -> None:
    """Verify the session issuer account and backing credential remain active."""
    if ds.created_by is not None:
        issuer = session.get(User, ds.created_by)
        if issuer is None or not issuer.is_active:
            ds.status = DownloadSessionStatus.REVOKED.value
            ds.revoked_at = now
            session.add(ds)
            session.commit()
            raise GoneError("Download session issuer account is disabled")

    if ds.credential_id is not None:
        auth_type = (ds.credential_auth_type or "").strip().lower()
        cred_inactive = False
        if auth_type == "api_key":
            key = session.get(ApiKey, ds.credential_id)
            if key is None or (key.expires_at is not None and _as_utc(key.expires_at) <= now):
                cred_inactive = True
        elif auth_type == "oauth":
            grant = session.get(OAuthGrant, ds.credential_id)
            if (
                grant is None
                or grant.revoked_at is not None
                or (grant.expires_at is not None and _as_utc(grant.expires_at) <= now)
            ):
                cred_inactive = True
        else:
            # Unknown auth type with a non-null credential_id: fail closed if neither matches an active row
            key = session.get(ApiKey, ds.credential_id)
            grant = session.get(OAuthGrant, ds.credential_id)
            key_ok = key is not None and (
                key.expires_at is None or _as_utc(key.expires_at) > now
            )
            grant_ok = (
                grant is not None
                and grant.revoked_at is None
                and (grant.expires_at is None or _as_utc(grant.expires_at) > now)
            )
            if not key_ok and not grant_ok:
                cred_inactive = True

        if cred_inactive:
            ds.status = DownloadSessionStatus.REVOKED.value
            ds.revoked_at = now
            session.add(ds)
            session.commit()
            raise GoneError("Download session backing credential is no longer active")


class DownloadSessionService:
    """Manages short-lived single-entry read-only download sessions."""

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
            is_team_member = (
                entry_has_team_member(session, effective_user_id, entry.id, entry.team_id)
                if effective_user_id is not None
                else False
            )
            is_team_owner = (
                entry_has_team_owner(session, effective_user_id, entry.id, entry.team_id)
                if effective_user_id is not None
                else False
            )
            decision = decide(
                resolved_cred,
                action,
                Resource.for_entry(
                    entry,
                    is_team_member=is_team_member,
                    is_team_owner=is_team_owner,
                ),
            )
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
                        "attempted_action": f"download_session_{action}",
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
        version: int | None = None,
        current_user_id: int | None = None,
        is_api_key_auth: bool = False,
        is_admin: bool = False,
        credential: Credential | None = None,
        mcp_tool_name: str | None = None,
        request_id: str | None = None,
    ) -> DownloadSessionCreatedResponse:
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
                action="read",
                current_user_id=current_user_id,
                is_api_key_auth=is_api_key_auth,
                is_admin=is_admin,
                credential=credential,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
            )

            from recteon.services.revision_resolver import resolve_entry_version

            snap = resolve_entry_version(
                session,
                entry,
                requested_version=version,
                principal=resolved_cred,
                is_global_api_key=is_api_key_auth,
            )
            locked_version = snap.resolved_version if snap.resolved_version > 0 else None

            now = datetime.now(timezone.utc)
            random_part = secrets.token_urlsafe(32)
            raw_token = f"{TOKEN_PREFIX_TAG}{random_part}"
            token_prefix = raw_token[: len(TOKEN_PREFIX_TAG) + 8]
            token_hash = _hash_token(raw_token)
            expires_at = now + timedelta(seconds=ttl_seconds)

            ds = DownloadSession(
                entry_id=entry.id,
                created_by=resolved_cred.user_id if resolved_cred is not None else current_user_id,
                credential_id=(
                    resolved_cred.effective_credential_id if resolved_cred is not None else None
                ),
                credential_auth_type=(
                    resolved_cred.auth_type if resolved_cred is not None else None
                ),
                token_prefix=token_prefix,
                token_hash=token_hash,
                status=DownloadSessionStatus.ACTIVE.value,
                max_requests=max_requests,
                request_count=0,
                created_at=now,
                expires_at=expires_at,
                locked_version=locked_version,
            )
            session.add(ds)
            session.flush()
            session.refresh(ds)

            touch_credential_usage(session, resolved_cred, mcp_tool_name=mcp_tool_name)
            record_audit_event(
                session,
                entry_id=entry.id,
                entry_slug=entry.slug,
                team_id=entry.team_id,
                owner_user_id=entry.owner_id,
                action="download_session_create",
                credential=resolved_cred,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
                diff_summary={
                    "download_session_id": ds.id,
                    "download_session_prefix": ds.token_prefix,
                    "max_requests": ds.max_requests,
                    "ttl_seconds": ttl_seconds,
                    "locked_version": locked_version,
                },
            )
            session.commit()

            return DownloadSessionCreatedResponse(
                session_id=ds.id,
                entry_slug=entry.slug,
                token_prefix=ds.token_prefix,
                download_token=raw_token,
                file_download_url_template=f"{base}/api/v1/download-sessions/files/{{file_id}}/content",
                archive_download_url=f"{base}/api/v1/download-sessions/archive.zip",
                status=ds.status,
                max_requests=ds.max_requests,
                request_count=ds.request_count,
                created_at=ds.created_at,
                expires_at=ds.expires_at,
                locked_version=ds.locked_version,
            )

    def list_sessions(
        self,
        *,
        slug: str,
        current_user_id: int | None = None,
        is_api_key_auth: bool = False,
        is_admin: bool = False,
        credential: Credential | None = None,
    ) -> DownloadSessionListResponse:
        with Session(self.engine) as session:
            entry, resolved_cred = self._resolve_authorized_entry(
                session,
                slug,
                action="read",
                current_user_id=current_user_id,
                is_api_key_auth=is_api_key_auth,
                is_admin=is_admin,
                credential=credential,
            )
            effective_user_id = (
                resolved_cred.user_id if resolved_cred is not None else current_user_id
            )
            is_owner = entry.owner_id is not None and effective_user_id == entry.owner_id
            stmt = select(DownloadSession).where(DownloadSession.entry_id == entry.id)
            if not (is_api_key_auth or is_admin or is_owner):
                if effective_user_id is None:
                    return DownloadSessionListResponse(items=[], total=0)
                stmt = stmt.where(DownloadSession.created_by == effective_user_id)
            now = datetime.now(timezone.utc)
            rows = session.exec(stmt.order_by(DownloadSession.created_at.desc())).all()
            dirty = False
            items: list[DownloadSessionMetadataResponse] = []
            for ds in rows:
                if ds.status == DownloadSessionStatus.ACTIVE.value and _is_expired(ds, now):
                    ds.status = DownloadSessionStatus.EXPIRED.value
                    session.add(ds)
                    dirty = True
                items.append(
                    DownloadSessionMetadataResponse(
                        session_id=ds.id,
                        token_prefix=ds.token_prefix,
                        status=ds.status,
                        max_requests=ds.max_requests,
                        request_count=ds.request_count,
                        created_at=ds.created_at,
                        expires_at=ds.expires_at,
                        last_used_at=ds.last_used_at,
                        revoked_at=ds.revoked_at,
                        locked_version=ds.locked_version,
                    )
                )
            if dirty:
                session.commit()
            return DownloadSessionListResponse(items=items, total=len(items))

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
    ) -> DownloadSessionMetadataResponse:
        with _ENTRY_APPEND_LOCK, Session(self.engine) as session:
            begin_immediate_write(session)
            entry, resolved_cred = self._resolve_authorized_entry(
                session,
                slug,
                action="read",
                current_user_id=current_user_id,
                is_api_key_auth=is_api_key_auth,
                is_admin=is_admin,
                credential=credential,
                request_id=request_id,
            )
            ds = session.exec(
                select(DownloadSession).where(
                    DownloadSession.id == session_id,
                    DownloadSession.entry_id == entry.id,
                )
            ).first()
            if not ds:
                raise NotFoundError(f"Download session not found: {session_id}")

            effective_user_id = resolved_cred.user_id if resolved_cred is not None else current_user_id
            is_owner = entry.owner_id is not None and effective_user_id == entry.owner_id
            is_creator = ds.created_by is not None and effective_user_id == ds.created_by
            if not (is_api_key_auth or is_admin or is_owner or is_creator):
                record_audit_event(
                    session,
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action="permission_denied",
                    credential=resolved_cred,
                    request_id=request_id,
                    diff_summary={
                        "attempted_action": "download_session_revoke",
                        "download_session_id": ds.id,
                        "reason": "not_owner_admin_or_creator",
                    },
                )
                session.commit()
                raise NotFoundError(f"Download session not found: {session_id}")

            now = datetime.now(timezone.utc)
            if ds.status == DownloadSessionStatus.ACTIVE.value:
                ds.status = DownloadSessionStatus.REVOKED.value
                ds.revoked_at = now
                session.add(ds)
                record_audit_event(
                    session,
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action="download_session_revoke",
                    credential=resolved_cred,
                    request_id=request_id,
                    diff_summary={
                        "download_session_id": ds.id,
                        "download_session_prefix": ds.token_prefix,
                    },
                )
                session.commit()
                session.refresh(ds)

            return DownloadSessionMetadataResponse(
                session_id=ds.id,
                token_prefix=ds.token_prefix,
                status=ds.status,
                max_requests=ds.max_requests,
                request_count=ds.request_count,
                created_at=ds.created_at,
                expires_at=ds.expires_at,
                last_used_at=ds.last_used_at,
                revoked_at=ds.revoked_at,
                locked_version=ds.locked_version,
            )

    def _validate_active_session_locked(
        self,
        session: Session,
        raw_token: str,
        now: datetime,
    ) -> tuple[DownloadSession, Entry]:
        token_hash = _hash_token(raw_token)
        ds = session.exec(
            select(DownloadSession).where(DownloadSession.token_hash == token_hash)
        ).first()
        if not ds:
            raise NotFoundError("Invalid download session token")

        if ds.status == DownloadSessionStatus.ACTIVE.value and _is_expired(ds, now):
            ds.status = DownloadSessionStatus.EXPIRED.value
            session.add(ds)
            session.commit()
            raise GoneError("Download session has expired")

        if ds.status == DownloadSessionStatus.EXHAUSTED.value:
            raise TooManyRequestsError("Download session max_requests exceeded")
        if ds.status != DownloadSessionStatus.ACTIVE.value:
            raise GoneError(f"Download session is {ds.status}")

        _ensure_issuer_and_credential_active(session, ds, now)

        entry = session.get(Entry, ds.entry_id)
        if not entry:
            raise GoneError("Target entry no longer exists")

        if entry.expires_at is not None and _as_utc(entry.expires_at) <= now:
            ds.status = DownloadSessionStatus.REVOKED.value
            ds.revoked_at = now
            session.add(ds)
            session.commit()
            raise GoneError("Target entry has expired")

        issuer_has_live_star = (
            find_live_star(session, entry.id, ds.created_by) is not None
            if entry.status == EntryStatus.ARCHIVED and ds.created_by is not None
            else False
        )
        if entry.status == EntryStatus.ARCHIVED and not issuer_has_live_star:
            ds.status = DownloadSessionStatus.REVOKED.value
            ds.revoked_at = now
            session.add(ds)
            session.commit()
            raise GoneError("Target entry is archived")

        if (ds.credential_auth_type or "").strip().lower() != "global_api_key" and not (
            entry.owner_id is not None and ds.created_by == entry.owner_id
        ):
            issuer_user = session.get(User, ds.created_by) if ds.created_by is not None else None
            issuer_cred = _fallback_credential(
                session,
                ds.created_by,
                is_admin=bool(issuer_user and issuer_user.is_admin),
            )
            hydrate_credential(session, issuer_cred)
            is_team_member = (
                entry_has_team_member(session, ds.created_by, entry.id, entry.team_id)
                if ds.created_by is not None
                else False
            )
            is_team_owner = (
                entry_has_team_owner(session, ds.created_by, entry.id, entry.team_id)
                if ds.created_by is not None
                else False
            )
            decision = decide(
                issuer_cred,
                "read",
                Resource.for_entry(
                    entry,
                    is_team_member=is_team_member,
                    is_team_owner=is_team_owner,
                    has_live_star=issuer_has_live_star,
                ),
            )
            if not decision.allow:
                ds.status = DownloadSessionStatus.REVOKED.value
                ds.revoked_at = now
                session.add(ds)
                session.commit()
                raise GoneError("Download session issuer no longer has access to target entry")

            # R02: Current entry readability does not imply historical version readability.
            locked_v = ds.locked_version if ds.locked_version is not None and ds.locked_version > 0 else None
            if locked_v is not None:
                from recteon.services.revision_resolver import is_version_authorized

                if issuer_user and issuer_user.is_admin:
                    issuer_role = "admin"
                elif is_team_member or is_team_owner:
                    issuer_role = "team_member"
                else:
                    issuer_role = "public"
                if not is_version_authorized(entry, locked_v, issuer_role):
                    ds.status = DownloadSessionStatus.REVOKED.value
                    ds.revoked_at = now
                    session.add(ds)
                    session.commit()
                    raise GoneError(
                        f"Download session issuer no longer has access to locked version v{locked_v}"
                    )

        if ds.request_count >= ds.max_requests:
            ds.status = DownloadSessionStatus.EXHAUSTED.value
            session.add(ds)
            session.commit()
            raise TooManyRequestsError("Download session max_requests exceeded")

        return ds, entry

    def consume_for_file(self, raw_token: str, file_id: int) -> ConsumedFileDownload:
        """Atomically validate token & file ownership and consume one download request."""
        from recteon.services.revision_resolver import load_revision_members

        with _ENTRY_APPEND_LOCK, Session(self.engine) as session:
            begin_immediate_write(session)
            now = datetime.now(timezone.utc)
            ds, entry = self._validate_active_session_locked(session, raw_token, now)

            target_version = (
                ds.locked_version
                if ds.locked_version is not None and ds.locked_version > 0
                else int(entry.head_version or 0)
            )
            if target_version > 0:
                _rev, members = load_revision_members(session, entry, target_version)
                member = next(
                    (m for m in members if m.id == file_id or (m.file_id is not None and m.file_id == file_id)),
                    None,
                )
                if member is None:
                    raise NotFoundError(f"File not found: {file_id}")
                file_snapshot = ConsumedFileSnapshot(
                    id=member.id,
                    path=member.path,
                    filename=member.filename,
                    language=member.language,
                    is_binary=bool(member.is_binary),
                    size=member.size,
                    sha256=member.sha256,
                    storage_key=member.storage_key,
                    is_missing_blob=member.is_missing_blob,
                    canonical_path=member.canonical_path,
                )
            else:
                file_record = session.get(File, file_id)
                if file_record is None or file_record.entry_id != ds.entry_id:
                    raise NotFoundError(f"File not found: {file_id}")
                file_snapshot = ConsumedFileSnapshot(
                    id=file_record.id,
                    path=file_record.path,
                    filename=file_record.filename,
                    language=file_record.language,
                    is_binary=bool(file_record.is_binary),
                    size=file_record.size,
                    sha256=file_record.sha256,
                    canonical_path=file_record.path or file_record.filename,
                )

            session_id = ds.id
            entry_id = entry.id
            entry_slug = entry.slug
            locked_version = target_version if target_version > 0 else None

            ds.request_count += 1
            ds.last_used_at = now
            if ds.request_count >= ds.max_requests:
                ds.status = DownloadSessionStatus.EXHAUSTED.value
            remaining = max(0, ds.max_requests - ds.request_count)
            status = ds.status
            session.add(ds)
            session.commit()

            return ConsumedFileDownload(
                session_id=session_id,
                entry_id=entry_id,
                entry_slug=entry_slug,
                file=file_snapshot,
                remaining_requests=remaining,
                status=status,
                locked_version=locked_version,
            )

    def consume_for_archive(self, raw_token: str) -> ConsumedArchiveDownload:
        """Atomically validate token and consume one download request for entry archive.zip."""
        from recteon.services.revision_resolver import load_revision_members

        with _ENTRY_APPEND_LOCK, Session(self.engine) as session:
            begin_immediate_write(session)
            now = datetime.now(timezone.utc)
            ds, entry = self._validate_active_session_locked(session, raw_token, now)

            target_version = (
                ds.locked_version
                if ds.locked_version is not None and ds.locked_version > 0
                else int(entry.head_version or 0)
            )
            if target_version > 0:
                _rev, members = load_revision_members(session, entry, target_version)
                file_snapshots = [
                    ConsumedFileSnapshot(
                        id=m.id,
                        path=m.path,
                        filename=m.filename,
                        language=m.language,
                        is_binary=bool(m.is_binary),
                        size=m.size,
                        sha256=m.sha256,
                        storage_key=m.storage_key,
                        is_missing_blob=m.is_missing_blob,
                        canonical_path=m.canonical_path,
                    )
                    for m in members
                ]
            else:
                files = list(
                    session.exec(
                        select(File).where(File.entry_id == entry.id).order_by(File.id)
                    ).all()
                )
                file_snapshots = [
                    ConsumedFileSnapshot(
                        id=f.id,
                        path=f.path,
                        filename=f.filename,
                        language=f.language,
                        is_binary=bool(f.is_binary),
                        size=f.size,
                        sha256=f.sha256,
                        canonical_path=f.path or f.filename,
                    )
                    for f in files
                ]
            session_id = ds.id
            entry_id = entry.id
            entry_slug = entry.slug
            locked_version = target_version if target_version > 0 else None

            ds.request_count += 1
            ds.last_used_at = now
            if ds.request_count >= ds.max_requests:
                ds.status = DownloadSessionStatus.EXHAUSTED.value
            remaining = max(0, ds.max_requests - ds.request_count)
            status = ds.status
            session.add(ds)
            session.commit()

            return ConsumedArchiveDownload(
                session_id=session_id,
                entry_id=entry_id,
                entry_slug=entry_slug,
                files=file_snapshots,
                remaining_requests=remaining,
                status=status,
                locked_version=locked_version,
            )
