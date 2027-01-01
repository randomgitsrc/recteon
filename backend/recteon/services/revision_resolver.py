"""Unified version resolver for Recteon (G16 Phase B1).

Single read authority resolving `(principal, entry, optional version, share/session)`
into an immutable authorized manifest snapshot with consistent blob reading.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, select

from recteon.exceptions import NotFoundError
from recteon.models import (
    Entry,
    EntryBlob,
    EntryRevision,
    EntryShare,
    EntryStatus,
    File,
    FileResponse,
    RevisionMember,
    TeamRef,
)
from recteon.security.credential import Credential
from recteon.services.star_service import find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
    visible_entry_team_refs,
)
from recteon.storage import StorageManager

logger = logging.getLogger(__name__)


def ensure_g16_b1_columns(engine: Any) -> None:
    """Idempotently add optional G16 B1 columns on pre-existing SQLite DBs."""
    migrations = [
        ("entry_shares", "pinned_version", "INTEGER"),
        ("download_sessions", "locked_version", "INTEGER"),
    ]
    with engine.begin() as conn:
        for table, column, col_type in migrations:
            has_table = conn.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=:t"
                ),
                {"t": table},
            ).first()
            if not has_table:
                continue
            cols = {
                row[1]
                for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
            }
            if column not in cols:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}"))
                logger.info("Migration (G16-B1): added %s.%s", table, column)


def build_pinned_url(entry_uid: str | None, version: int | None) -> str | None:
    """Return canonical pinned route ``/r/{entry_uid}/{version}`` for a versioned entry."""
    if not entry_uid or version is None or version <= 0:
        return None
    return f"/r/{entry_uid}/{version}"


def _normalize_rel_path(raw: str) -> str:
    parts = [p for p in raw.strip().replace("\\", "/").lstrip("/").split("/") if p and p != "."]
    return "/".join(parts)


@dataclass(frozen=True)
class ResolvedMember:
    """Immutable snapshot of a single file member within a resolved revision."""

    id: int
    file_id: int | None
    blob_id: int | None
    storage_key: str | None
    is_missing_blob: bool
    entry_id: int
    path: str | None
    canonical_path: str
    filename: str
    mime_type: str | None
    language: str | None
    size: int
    sha256: str | None
    line_count: int | None
    is_binary: bool
    is_primary: bool

    def to_file_response(self) -> FileResponse:
        return FileResponse(
            id=self.id,
            path=self.path,
            filename=self.filename,
            language=self.language,
            is_binary=self.is_binary,
            is_primary=self.is_primary,
            size=self.size,
            line_count=self.line_count,
            sha256=self.sha256,
        )


@dataclass(frozen=True)
class ResolvedRevisionSnapshot:
    """Authorized immutable snapshot for a single resolved entry revision."""

    entry_id: int
    entry_uid: str
    slug: str
    summary: str
    status: str
    tags: list[str]
    is_public: bool
    owner_id: int | None
    team_id: int | None
    expires_at: datetime | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    head_version: int
    resolved_version: int
    is_historical: bool
    audience_generation: int
    team_history_start_version: int
    pinned_url: str | None
    primary_path: str | None
    manifest_sha256: str | None
    revision_created_at: datetime | None
    change_summary: str | None
    restored_from_version: int | None
    members: list[ResolvedMember] = field(default_factory=list)
    visible_teams: list[TeamRef] = field(default_factory=list)
    access_role: str = "public"
    share_pinned_version: int | None = None
    is_share_access: bool = False
    shared_by: str | None = None

    def to_file_responses(self) -> list[FileResponse]:
        return [m.to_file_response() for m in self.members]

    def find_member_by_file_id(self, file_id: int) -> ResolvedMember | None:
        """Strictly resolve file_id within this revision snapshot only."""
        for m in self.members:
            if m.id == file_id or (m.file_id is not None and m.file_id == file_id):
                return m
        return None

    def find_member_by_path(self, raw_path: str) -> ResolvedMember | None:
        target = _normalize_rel_path(raw_path)
        if not target:
            return None
        for m in self.members:
            if _normalize_rel_path(m.canonical_path) == target:
                return m
        if "/" not in target:
            matches = [
                m
                for m in self.members
                if _normalize_rel_path(m.filename) == target
                or _normalize_rel_path(m.canonical_path).rsplit("/", 1)[-1] == target
            ]
            if len(matches) == 1:
                return matches[0]
        return None


def determine_access_role(
    session: Session,
    entry: Entry,
    *,
    principal: Credential | None = None,
    is_global_api_key: bool = False,
    share: EntryShare | None = None,
    download_session_locked_version: int | None = None,
) -> tuple[str, bool, bool, bool]:
    """Determine caller's revision access role and team/star flags.

    Returns ``(access_role, is_team_member, is_team_owner, has_live_star)``.
    """
    if is_global_api_key:
        return ("global_api_key", False, False, False)

    user_id = principal.user_id if principal is not None and principal.user is not None else None
    is_admin = (
        bool(getattr(principal.user, "is_admin", False))
        if principal is not None and principal.user is not None
        else False
    )

    if download_session_locked_version is not None and share is None:
        return ("download_session", False, False, False)

    is_team_member = (
        entry_has_team_member(session, user_id, entry.id, entry.team_id)
        if user_id is not None and entry.id is not None
        else False
    )
    is_team_owner = (
        entry_has_team_owner(session, user_id, entry.id, entry.team_id)
        if user_id is not None and entry.id is not None
        else False
    )
    has_live_star = (
        find_live_star(session, entry.id, user_id) is not None
        if entry.status == EntryStatus.ARCHIVED and user_id is not None and entry.id is not None
        else False
    )

    if user_id is not None and entry.owner_id is not None and user_id == entry.owner_id:
        return ("owner", is_team_member, is_team_owner, has_live_star)
    if is_admin:
        return ("admin", is_team_member, is_team_owner, has_live_star)
    if share is not None:
        role = "share_pinned" if share.pinned_version is not None else "share_dynamic"
        return (role, False, False, False)
    if is_team_member or is_team_owner:
        return ("team_member", is_team_member, is_team_owner, has_live_star)
    return ("public", False, False, has_live_star)


def can_read_history(access_role: str) -> bool:
    """Whether caller role is allowed to list/inspect revision history."""
    return access_role in ("owner", "admin", "global_api_key", "team_member")


def history_min_version(entry: Entry, access_role: str) -> int | None:
    """Minimum version visible in revision history for this role, or None if denied."""
    if access_role in ("owner", "admin", "global_api_key"):
        return 1
    if access_role == "team_member":
        return max(1, int(entry.team_history_start_version or 1))
    return None


def is_version_authorized(
    entry: Entry,
    target_version: int,
    access_role: str,
    *,
    share_pinned_version: int | None = None,
    download_session_locked_version: int | None = None,
) -> bool:
    """Return True if ``access_role`` is authorized to read ``target_version``."""
    head = int(entry.head_version or 0)
    if access_role in ("owner", "admin", "global_api_key"):
        return True
    if access_role == "download_session":
        return download_session_locked_version is not None and target_version == download_session_locked_version
    if access_role == "share_pinned":
        return share_pinned_version is not None and target_version == share_pinned_version
    if access_role == "share_dynamic":
        return target_version == head
    if access_role == "team_member":
        min_v = max(1, int(entry.team_history_start_version or 1))
        return target_version == head or target_version >= min_v
    # public / anonymous / unrelated authenticated viewer on public entry
    return target_version == head


def load_revision_members(
    session: Session,
    entry: Entry,
    version: int,
) -> tuple[EntryRevision | None, list[ResolvedMember]]:
    """Load revision metadata and members for ``(entry, version)``.

    Falls back to the compat ``files`` table only when ``version == 0`` (empty shell
    or unmigrated legacy entry). Raises ``NotFoundError`` for missing revisions.
    """
    entry_id = int(entry.id or 0)
    if version <= 0:
        files = list(
            session.exec(
                select(File)
                .where(File.entry_id == entry_id)
                .order_by(func.coalesce(File.path, File.filename), File.id)
            ).all()
        )
        members = [
            ResolvedMember(
                id=int(f.id or 0),
                file_id=f.id,
                blob_id=None,
                storage_key=None,
                is_missing_blob=False,
                entry_id=entry_id,
                path=f.path,
                canonical_path=_normalize_rel_path(f.path or f.filename),
                filename=f.filename,
                mime_type=None,
                language=f.language,
                size=int(f.size or 0),
                sha256=f.sha256,
                line_count=f.line_count,
                is_binary=bool(f.is_binary),
                is_primary=bool(f.is_primary),
            )
            for f in files
        ]
        return None, members

    rev = session.exec(
        select(EntryRevision).where(
            EntryRevision.entry_id == entry_id,
            EntryRevision.version == version,
        )
    ).first()
    if rev is None or rev.id is None:
        raise NotFoundError(f"Revision v{version} not found for entry: {entry.slug}")

    rev_members = list(
        session.exec(
            select(RevisionMember)
            .where(RevisionMember.revision_id == rev.id)
            .order_by(RevisionMember.path, RevisionMember.id)
        ).all()
    )
    blob_ids = [rm.blob_id for rm in rev_members if rm.blob_id is not None]
    blobs_by_id: dict[int, EntryBlob] = {}
    if blob_ids:
        for b in session.exec(select(EntryBlob).where(EntryBlob.id.in_(blob_ids))).all():
            if b.id is not None:
                blobs_by_id[b.id] = b

    is_head = version == int(entry.head_version or 0)
    file_ids = [rm.file_id for rm in rev_members if rm.file_id is not None] if is_head else []
    file_paths_by_id: dict[int, str | None] = {}
    if file_ids:
        for fid, fpath in session.exec(select(File.id, File.path).where(File.id.in_(file_ids))).all():
            if fid is not None:
                file_paths_by_id[fid] = fpath

    resolved: list[ResolvedMember] = []
    for rm in rev_members:
        blob = blobs_by_id.get(rm.blob_id) if rm.blob_id is not None else None
        effective_id = int(rm.file_id) if rm.file_id is not None else int(rm.id or 0)
        if rm.file_id is not None and rm.file_id in file_paths_by_id:
            compat_path = file_paths_by_id[rm.file_id]
            if compat_path == rm.path or (compat_path is None and "/" not in rm.path):
                db_path = compat_path
            else:
                db_path = rm.path if "/" in rm.path else None
        else:
            db_path = rm.path if "/" in rm.path else None
        resolved.append(
            ResolvedMember(
                id=effective_id,
                file_id=rm.file_id,
                blob_id=rm.blob_id,
                storage_key=blob.storage_key if blob is not None else None,
                is_missing_blob=bool(blob.is_missing) if blob is not None else False,
                entry_id=entry_id,
                path=db_path,
                canonical_path=rm.path,
                filename=rm.filename,
                mime_type=rm.mime_type,
                language=rm.language,
                size=int(rm.size or 0),
                sha256=rm.sha256,
                line_count=rm.line_count,
                is_binary=bool(rm.is_binary),
                is_primary=bool(rm.is_primary),
            )
        )
    return rev, resolved


def read_member_bytes(storage: StorageManager, member: ResolvedMember) -> bytes:
    """Read immutable blob bytes for ``member``, falling back gracefully to legacy disk path."""
    if (
        member.storage_key
        and not member.is_missing_blob
        and not member.storage_key.startswith("missing:")
    ):
        try:
            return storage.read_blob(member.entry_id, member.storage_key)
        except FileNotFoundError:
            logger.warning(
                "Blob missing for entry=%s key=%s; falling back to legacy path",
                member.entry_id,
                member.storage_key,
            )

    try:
        return storage.read_file(member.entry_id, member.filename, member.path)
    except FileNotFoundError:
        if member.canonical_path and member.canonical_path != (member.path or member.filename):
            return storage.read_file(member.entry_id, member.canonical_path, member.canonical_path)
        raise NotFoundError(
            f"File content missing on disk: {member.canonical_path or member.filename}"
        ) from None


def resolve_entry_version(
    session: Session,
    entry: Entry,
    *,
    requested_version: int | None = None,
    principal: Credential | None = None,
    is_global_api_key: bool = False,
    share: EntryShare | None = None,
    download_session_locked_version: int | None = None,
    shared_by: str | None = None,
    visible_teams_override: list[TeamRef] | None = None,
) -> ResolvedRevisionSnapshot:
    """Resolve an entry's target revision and verify history visibility rules.

    Unauthorized historical version requests raise ``NotFoundError`` (uniform 404).
    """
    head_version = int(entry.head_version or 0)
    access_role, _is_tm, _is_to, _has_star = determine_access_role(
        session,
        entry,
        principal=principal,
        is_global_api_key=is_global_api_key,
        share=share,
        download_session_locked_version=download_session_locked_version,
    )

    share_pin = share.pinned_version if share is not None else None

    if download_session_locked_version is not None:
        target_version = download_session_locked_version
        if requested_version is not None and requested_version != target_version:
            raise NotFoundError(f"Entry not found: {entry.slug}")
    elif share is not None and share_pin is not None:
        target_version = share_pin
        if requested_version is not None and requested_version != share_pin:
            raise NotFoundError(f"Entry not found: {entry.slug}")
    elif requested_version is not None:
        target_version = requested_version
    else:
        target_version = head_version

    if not is_version_authorized(
        entry,
        target_version,
        access_role,
        share_pinned_version=share_pin,
        download_session_locked_version=download_session_locked_version,
    ):
        raise NotFoundError(f"Entry not found: {entry.slug}")

    rev, members = load_revision_members(session, entry, target_version)

    if visible_teams_override is not None:
        visible_teams = visible_teams_override
    elif share is not None:
        visible_teams = []
    else:
        user_id = principal.user_id if principal is not None and principal.user is not None else None
        visible_teams = visible_entry_team_refs(
            session, entry, user_id, is_global_api_key=is_global_api_key
        )

    is_historical = head_version > 0 and target_version != head_version
    primary_path = rev.primary_path if rev is not None else next(
        (m.canonical_path for m in members if m.is_primary), None
    )

    return ResolvedRevisionSnapshot(
        entry_id=int(entry.id or 0),
        entry_uid=entry.entry_uid,
        slug=entry.slug,
        summary=entry.summary,
        status=entry.status.value if hasattr(entry.status, "value") else str(entry.status),
        tags=list(entry.tags or []),
        is_public=bool(entry.is_public),
        owner_id=entry.owner_id,
        team_id=entry.team_id if share is None else None,
        expires_at=entry.expires_at,
        archived_at=entry.archived_at,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        head_version=head_version,
        resolved_version=target_version,
        is_historical=is_historical,
        audience_generation=int(entry.audience_generation or 1),
        team_history_start_version=int(entry.team_history_start_version or 1),
        pinned_url=build_pinned_url(entry.entry_uid, target_version),
        primary_path=primary_path,
        manifest_sha256=rev.manifest_sha256 if rev is not None else None,
        revision_created_at=rev.created_at if rev is not None else None,
        change_summary=rev.change_summary if rev is not None else None,
        restored_from_version=rev.restored_from_version if rev is not None else None,
        members=members,
        visible_teams=visible_teams,
        access_role=access_role,
        share_pinned_version=share_pin,
        is_share_access=(share is not None),
        shared_by=shared_by,
    )


def build_entry_response(
    entry: Entry,
    files: list[File] | list[FileResponse],
    username: str | None = None,
    *,
    read_stats: Any | None = None,
    star_count: int = 0,
    is_starred: bool = False,
    team: TeamRef | None = None,
    teams: list[TeamRef] | None = None,
    team_id: int | None = None,
    resolved_snapshot: Any | None = None,
) -> Any:
    """Build EntryResponse from Entry + File/FileResponse list and optional snapshot."""
    from recteon.models import EntryResponse
    from recteon.services.star_service import build_countdown

    file_responses = [
        f
        if isinstance(f, FileResponse)
        else FileResponse(
            id=f.id,
            path=f.path,
            filename=f.filename,
            language=f.language,
            is_binary=f.is_binary,
            is_primary=f.is_primary,
            size=f.size,
            line_count=f.line_count,
            sha256=f.sha256,
        )
        for f in files
    ]
    head_v = int(getattr(entry, "head_version", 0) or 0)
    entry_uid = getattr(entry, "entry_uid", None)
    aud_gen = int(getattr(entry, "audience_generation", 1) or 1)
    team_hist_start = int(getattr(entry, "team_history_start_version", 1) or 1)
    resolved_v = resolved_snapshot.resolved_version if resolved_snapshot is not None else head_v
    is_hist = bool(resolved_snapshot.is_historical) if resolved_snapshot is not None else False
    pinned_url = (
        resolved_snapshot.pinned_url
        if resolved_snapshot is not None
        else build_pinned_url(entry_uid, resolved_v)
    )
    return EntryResponse(
        id=entry.id,
        slug=entry.slug,
        summary=entry.summary,
        status=entry.status,
        tags=entry.tags,
        files=file_responses,
        is_public=entry.is_public,
        owner_id=entry.owner_id,
        username=username,
        team_id=team_id,
        team=team,
        teams=list(teams) if teams is not None else ([team] if team is not None else []),
        expires_at=entry.expires_at,
        archived_at=entry.archived_at,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        read_stats=read_stats,
        star_count=star_count,
        is_starred=is_starred,
        countdown=build_countdown(entry, is_starred=is_starred),
        entry_uid=entry_uid,
        head_version=head_v,
        resolved_version=resolved_v,
        is_historical=is_hist,
        audience_generation=aud_gen,
        team_history_start_version=team_hist_start,
        pinned_url=pinned_url,
    )

