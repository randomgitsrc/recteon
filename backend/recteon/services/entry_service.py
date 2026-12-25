"""Entry business logic — create, get, list, update, delete."""

from __future__ import annotations

import contextlib
import logging
import re
import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import exists, func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from recteon.config import RecteonConfig
from recteon.database import FTS_CONTENT_MAX_PER_ENTRY, FTS_CONTENT_TRUNCATE, allocate_monotonic_id
from recteon.exceptions import (
    ConflictError,
    ForbiddenPathError,
    InvalidSlugError,
    NotFoundError,
    ParameterValidationError,
    PayloadTooLargeError,
    ValidationError,
)
from recteon.language import detect_language, is_binary_content
from recteon.models import (
    CreateEntryResponse,
    Entry,
    EntryListItem,
    EntryListResponse,
    EntryResponse,
    EntryStar,
    EntryStatus,
    EntryTeamShare,
    EntryTombstone,
    File,
    FileResponse,
    Team,
    TeamMember,
    TeamRef,
    User,
    UserQuotaResponse,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import SESSION_FULL_SCOPES, Credential, CredentialKind
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.file_service import (
    decode_base64_content,
    parse_expires_in,
    scan_directory,
    validate_local_path,
)
from recteon.services.origin_service import (
    hydrate_credential,
    record_audit_event,
    resolve_effective_credential_defaults,
    resolve_effective_is_public,
    sanitize_declared_context,
    touch_credential_usage,
)
from recteon.services.star_service import build_countdown, count_live_stars, find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
    entry_team_ids,
    sync_entry_primary_team_id,
    team_membership_exists,
    visible_entry_team_refs,
    visible_entry_team_refs_batch,
)
from recteon.storage import StorageManager

logger = logging.getLogger(__name__)

# Slug format: lowercase alphanumeric, hyphens, underscores
SLUG_PATTERN = re.compile(r"^[a-z0-9_-]+$")

# Sentinel distinguishing "team_id not provided" from explicit None in update.
_UNSET = object()


def team_visible_expr(user_id: int):
    """SQLAlchemy condition: entry is shared with any team the user belongs to or owns.

    Checks normalized entry_team_shares join table plus defensive fallback on
    legacy Entry.team_id for raw fixtures.
    """
    return or_(
        exists(
            select(1)
            .select_from(EntryTeamShare)
            .join(TeamMember, TeamMember.team_id == EntryTeamShare.team_id)
            .where(
                EntryTeamShare.entry_id == Entry.id,
                TeamMember.user_id == user_id,
            )
        ),
        exists(
            select(1)
            .select_from(EntryTeamShare)
            .join(Team, Team.id == EntryTeamShare.team_id)
            .where(
                EntryTeamShare.entry_id == Entry.id,
                Team.owner_id == user_id,
            )
        ),
        exists(
            select(1)
            .select_from(TeamMember)
            .where(
                TeamMember.user_id == user_id,
                TeamMember.team_id == Entry.team_id,
            )
        ),
        exists(
            select(1)
            .select_from(Team)
            .where(
                Team.id == Entry.team_id,
                Team.owner_id == user_id,
            )
        ),
    )


def _fallback_credential(
    session: Session | None,
    user_id: int | None,
    *,
    is_admin: bool = False,
) -> Credential | None:
    if user_id is None:
        return None
    user = session.get(User, user_id) if session is not None else None
    if user is None:
        user = User(
            id=user_id,
            username=f"user-{user_id}",
            password_hash="",
            is_active=True,
            is_admin=is_admin,
        )
    elif is_admin and not user.is_admin:
        user = User(
            id=user.id,
            username=user.username,
            password_hash=user.password_hash,
            is_active=user.is_active,
            is_admin=True,
        )
    return Credential(
        kind=CredentialKind.SESSION_JWT,
        material="",
        user_id=user.id,
        user=user,
        scopes=SESSION_FULL_SCOPES,
    )


def can_read_entry(entry, user_id, is_admin, is_team_member, is_team_owner=False) -> bool:
    """Read decision for a non-archived entry via unified L3/L2/L4 decide().

    is_team_member / is_team_owner must be resolved by the caller (only
    queried when entry.team_id is non-null). Anonymous readers (user_id None)
    never match owner_id — even when the entry is ownerless — so an ownerless
    private entry stays 404 for anonymous (N8 anti-enumeration guard).
    """
    cred = _fallback_credential(None, user_id, is_admin=is_admin)
    resource = Resource.for_entry(
        entry,
        is_team_member=is_team_member,
        is_team_owner=is_team_owner,
    )
    return decide(cred, "read", resource).allow


def _clean_relative_segments(raw: str, *, field_name: str) -> list[str]:
    """Split a relative path/filename into clean POSIX segments, rejecting traversal and NUL."""
    if "\x00" in raw:
        raise ParameterValidationError(f"Invalid NUL byte in {field_name}: {raw!r}")
    normalized = raw.strip().replace("\\", "/")
    segments: list[str] = []
    for seg in normalized.split("/"):
        if seg == "" or seg == ".":
            continue
        if seg == "..":
            raise ForbiddenPathError(f"Path traversal (..) not allowed: {raw}")
        segments.append(seg)
    return segments


def normalize_entry_file_identity(
    raw_filename: str | None,
    raw_path: str | None,
) -> tuple[str, str | None]:
    """Canonicalize (filename, path) into (basename, full_relative_path | None).

    Contract:
    - Storage, ZIP download, HTML render, and Web UI all use ``path or filename``
      as the unique full relative file path within an entry.
    - When callers supply a subdirectory in ``path`` alongside ``filename``
      (e.g. ``path="probe", filename="alpha.txt"``), join them into
      ``("alpha.txt", "probe/alpha.txt")`` so distinct files in the same
      subdirectory never collide on disk.
    - When ``path`` already ends with ``/{filename}`` or equals ``filename``
      (e.g. ``path="probe/alpha.txt", filename="alpha.txt"``), preserve it
      without duplicating the filename.
    - When only ``path`` is supplied, derive ``filename`` from its last segment.
    - When only ``filename`` is supplied: single segment stays root (``path=None``);
      multi-segment ``filename`` (e.g. ``"probe/alpha.txt"``) splits into
      ``("alpha.txt", "probe/alpha.txt")``.
    """
    has_filename = raw_filename is not None and raw_filename.strip() != ""
    has_path = raw_path is not None and raw_path.strip() != ""

    if not has_filename and not has_path:
        return "untitled", None

    f_segs = (
        _clean_relative_segments(raw_filename, field_name="filename")
        if has_filename and raw_filename is not None
        else []
    )
    p_segs = (
        _clean_relative_segments(raw_path, field_name="path")
        if has_path and raw_path is not None
        else []
    )

    if has_filename and not f_segs:
        raise ParameterValidationError(f"Invalid empty filename: {raw_filename!r}")

    if not f_segs:
        # Path-only input (e.g. {"path": "src/main.py"} or {"path": "main.py"})
        if not p_segs:
            return "untitled", None
        return p_segs[-1], "/".join(p_segs)

    if not p_segs:
        # Filename-only (or path was "." / "/")
        if len(f_segs) == 1:
            return f_segs[0], None
        return f_segs[-1], "/".join(f_segs)

    # Both filename and path are non-empty.
    # If p_segs already ends with f_segs (e.g. path="probe/alpha.txt", filename="alpha.txt"
    # or path="README.md", filename="README.md"), keep p_segs as canonical full path.
    if len(p_segs) >= len(f_segs) and p_segs[-len(f_segs) :] == f_segs:
        return f_segs[-1], "/".join(p_segs)

    # Otherwise path is a subdirectory prefix (e.g. path="probe", filename="alpha.txt").
    full_segs = p_segs + f_segs
    return f_segs[-1], "/".join(full_segs)


def validate_unique_entry_file_paths(
    files_info: list[dict[str, Any]],
    *,
    existing_paths: list[str] | None = None,
) -> None:
    """Reject duplicate full relative paths and file-vs-directory prefix conflicts."""
    seen: set[str] = set()
    for ep in existing_paths or []:
        segs = _clean_relative_segments(ep, field_name="path")
        if segs:
            seen.add("/".join(segs))

    for fi in files_info:
        eff = fi.get("path") or fi["filename"]
        if eff in seen:
            raise ParameterValidationError(f"Duplicate file path in entry: '{eff}'")
        for other in seen:
            if eff.startswith(other + "/") or other.startswith(eff + "/"):
                raise ParameterValidationError(
                    f"Conflicting file and directory path in entry: '{other}' conflicts with '{eff}'"
                )
        seen.add(eff)


def _normalize_primary_path(raw: str | None) -> str | None:
    """Normalize a relative primary file path by stripping whitespace and leading ./ or /."""
    if raw is None:
        return None
    cleaned = raw.strip().replace("\\", "/")
    while True:
        if cleaned.startswith("./"):
            cleaned = cleaned[2:]
        elif cleaned.startswith("/"):
            cleaned = cleaned[1:]
        else:
            break
    return cleaned or None


def _resolve_primary_file_flags(
    files_info: list[dict[str, Any]],
    primary_path: str | None,
) -> None:
    """Resolve and validate at-most-one primary file across files_info in place."""
    explicit_indices = [i for i, fi in enumerate(files_info) if fi.get("is_primary")]
    if len(explicit_indices) > 1:
        raise ParameterValidationError("At most one file can be marked as primary")

    norm_primary = _normalize_primary_path(primary_path)
    matched_idx: int | None = None

    if norm_primary is not None:
        if not files_info:
            raise ParameterValidationError(
                f"Primary file not found in entry files: {primary_path}"
            )
        # First pass: exact normalized effective path match (path or filename)
        for i, fi in enumerate(files_info):
            effective = _normalize_primary_path(fi.get("path") or fi.get("filename"))
            if effective == norm_primary:
                matched_idx = i
                break
        # Second pass: unambiguous filename match
        if matched_idx is None:
            filename_matches = [
                i
                for i, fi in enumerate(files_info)
                if _normalize_primary_path(fi.get("filename")) == norm_primary
            ]
            if len(filename_matches) == 1:
                matched_idx = filename_matches[0]
            elif len(filename_matches) > 1:
                raise ParameterValidationError(
                    f"Ambiguous primary_path {primary_path!r}: matches multiple files"
                )
        if matched_idx is None:
            raise ParameterValidationError(
                f"Primary file not found in entry files: {primary_path}"
            )
        if explicit_indices and explicit_indices[0] != matched_idx:
            raise ParameterValidationError(
                "Conflicting primary file specifications: primary_path and is_primary refer to different files"
            )
        target_idx: int | None = matched_idx
    else:
        target_idx = explicit_indices[0] if explicit_indices else None

    for i, fi in enumerate(files_info):
        fi["is_primary"] = i == target_idx


def _files_of_entry_query(entry_id: int):
    """Single source of the file-order contract (BDD-13).

    Order key = `coalesce(path, filename)` (a nested file sorts by its full
    path, not its basename), with `id` as tie-breaker so two identical paths
    still come back deterministically.
    """
    return (
        select(File)
        .where(File.entry_id == entry_id)
        .order_by(func.coalesce(File.path, File.filename), File.id)
    )


class EntryService:
    """Business logic for entry operations."""

    def __init__(
        self,
        engine,
        storage: StorageManager,
        config: RecteonConfig,
        read_tracking_service=None,
        share_service=None,
    ):
        self.engine = engine
        self.storage = storage
        self.config = config
        self._read_tracking_service = read_tracking_service
        self._share_service = share_service

    def _update_fts_content(self, entry_id: int) -> None:
        """Aggregate text file content for an entry and update FTS content column.

        Called after create_entry and update_entry to keep FTS content in sync.
        """
        from recteon.text_utils import tokenize_for_fts

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.id == entry_id)).first()
            if not entry:
                return

            files = session.exec(
                select(File).where(File.entry_id == entry_id, ~File.is_binary)
            ).all()

            content_parts: list[str] = []
            total_len = 0

            for f in files:
                try:
                    disk_path = self.storage.get_disk_path(entry_id, f.filename, f.path)
                    if disk_path and disk_path.exists():
                        raw = disk_path.read_bytes()
                        text_content = raw.decode("utf-8", errors="replace")[:FTS_CONTENT_TRUNCATE]
                        if total_len + len(text_content) > FTS_CONTENT_MAX_PER_ENTRY:
                            remaining = FTS_CONTENT_MAX_PER_ENTRY - total_len
                            if remaining > 0:
                                content_parts.append(text_content[:remaining])
                            break
                        content_parts.append(text_content)
                        total_len += len(text_content)
                except Exception:
                    continue

            aggregated = " ".join(content_parts)

            session.exec(text("DELETE FROM entries_fts WHERE rowid = :id").bindparams(id=entry_id))

            session.exec(
                text(
                    "INSERT INTO entries_fts(rowid, summary, tags, content) "
                    "VALUES (:id, :summary, :tags, :content)"
                ).bindparams(
                    id=entry_id,
                    summary=tokenize_for_fts(entry.summary),
                    tags=tokenize_for_fts(" ".join(entry.tags or [])),
                    content=tokenize_for_fts(aggregated),
                )
            )

            session.commit()

    def create_entry(
        self,
        summary: str,
        slug: str | None = None,
        tags: list[str] | None = None,
        files_data: list[dict[str, Any]] | None = None,
        dirs_data: list[dict[str, str]] | None = None,
        expires_in: str | None = None,
        is_public: bool = True,
        current_user_id: int | None = None,
        idempotency_key: str | None = None,
        team_id: str | None = None,
        team_ids: list[str] | None = None,
        credential: Credential | None = None,
        is_api_key_auth: bool = False,
        primary_path: str | None = None,
        declared_context: dict[str, Any] | None = None,
        is_public_explicit: bool = True,
        mcp_tool_name: str | None = None,
        request_id: str | None = None,
    ) -> tuple[CreateEntryResponse, bool]:
        """Create a new entry with files.

        All DB + file operations are wrapped in a transaction. If any file write
        fails, the DB entry is rolled back.

        Args:
            summary: Entry description.
            slug: Custom URL slug (auto-generated if None).
            tags: List of tags.
            files_data: List of file dicts with keys: path, content, content_base64, local_path.
            dirs_data: List of dir dicts with key: path.
            expires_in: Duration string like "7d".
            idempotency_key: Optional key for idempotent creation.
            team_id: Team slug to publish to (team-visible). Forces is_public=false.
            credential: Classified request credential for L3/L2/L4 decision.
            is_api_key_auth: True for instance-level global master key bypass.

        Returns:
            Tuple of (CreateEntryResponse, is_idempotent).
        """
        effective_user_id = credential.user_id if credential is not None else current_user_id

        # Normalize target team slugs from team_ids + legacy team_id (preserving order, deduplicated).
        requested_team_slugs: list[str] = []
        seen_slugs: set[str] = set()
        used_team_ids_param = team_ids is not None
        if team_ids is not None:
            for raw_slug in team_ids:
                cleaned = raw_slug.strip() if isinstance(raw_slug, str) else ""
                if cleaned and cleaned not in seen_slugs:
                    seen_slugs.add(cleaned)
                    requested_team_slugs.append(cleaned)
        if team_id is not None and team_id.strip():
            cleaned = team_id.strip()
            if cleaned not in seen_slugs:
                seen_slugs.add(cleaned)
                requested_team_slugs.append(cleaned)

        # G8-C2: team_ids (non-empty) is mutually exclusive with explicit is_public=True -> 422.
        if used_team_ids_param and requested_team_slugs and is_public_explicit and is_public:
            raise ParameterValidationError("Cannot set is_public=true when sharing with teams")

        has_team_arg = bool(requested_team_slugs)
        resolved_team_ids: list[int] = []
        resolved_team_refs: list[TeamRef] = []
        entry_team_id: int | None = None
        container_team_id: int | str | None = None
        is_team_member = False
        is_team_owner = False
        resolved_cred: Credential | None = credential

        with Session(self.engine) as session:
            if resolved_cred is not None:
                hydrate_credential(session, resolved_cred)
            else:
                resolved_cred = _fallback_credential(session, effective_user_id)
                hydrate_credential(session, resolved_cred)

            if not is_api_key_auth and resolved_cred is not None:
                eff_vis, eff_team_id = resolve_effective_credential_defaults(
                    resolved_cred.default_visibility,
                    resolved_cred.default_team_id,
                    session=session,
                    user_id=effective_user_id,
                )
                resolved_cred.default_visibility = eff_vis
                resolved_cred.default_team_id = eff_team_id
                if (
                    not has_team_arg
                    and not used_team_ids_param
                    and not is_public_explicit
                    and eff_team_id is not None
                ):
                    default_team_row = session.get(Team, eff_team_id)
                    if default_team_row is not None:
                        requested_team_slugs = [default_team_row.slug]
                        has_team_arg = True

            # Atomic all-or-nothing validation across ALL requested teams (G8-C2).
            all_teams_accessible = True
            if has_team_arg:
                for t_slug in requested_team_slugs:
                    team_row = session.exec(select(Team).where(Team.slug == t_slug)).first()
                    if team_row is None or team_row.id is None:
                        all_teams_accessible = False
                        container_team_id = t_slug
                        break
                    t_is_member = (
                        team_membership_exists(session, effective_user_id, team_row.id)
                        if effective_user_id is not None
                        else False
                    )
                    t_is_owner = (
                        team_row.owner_id == effective_user_id
                        if effective_user_id is not None
                        else False
                    )
                    if not (t_is_member or t_is_owner):
                        all_teams_accessible = False
                        container_team_id = team_row.id
                        break
                    resolved_team_ids.append(team_row.id)
                    resolved_team_refs.append(TeamRef(slug=team_row.slug, name=team_row.name))
                if all_teams_accessible and resolved_team_ids:
                    entry_team_id = resolved_team_ids[0]
                    container_team_id = resolved_team_ids[0]
                    is_team_member = True
                    is_team_owner = True
                else:
                    resolved_team_ids = []
                    resolved_team_refs = []
                    entry_team_id = None
                    is_team_member = False
                    is_team_owner = False

            if not is_api_key_auth:
                cred = resolved_cred
                effective_is_public = resolve_effective_is_public(
                    cred,
                    is_public=is_public,
                    is_public_explicit=is_public_explicit,
                    is_anonymous=effective_user_id is None,
                    has_team=container_team_id is not None,
                )
                is_public = effective_is_public
                container_is_public = effective_is_public
                container = Resource.for_container(
                    owner_id=effective_user_id,
                    team_id=container_team_id,
                    is_public=container_is_public,
                    is_team_member=is_team_member,
                    is_team_owner=is_team_owner,
                )
                decision = decide(
                    cred,
                    "write",
                    container,
                    allow_anonymous_create=self.config.auth.allow_anonymous_create,
                )
                if not decision.allow:
                    safe_team_id = None if decision.failed_layer == "L4" else entry_team_id
                    safe_reason = (
                        "Team not found or not accessible"
                        if decision.failed_layer == "L4"
                        else decision.reason
                    )
                    record_audit_event(
                        session,
                        entry_id=None,
                        entry_slug=slug,
                        team_id=safe_team_id,
                        owner_user_id=effective_user_id,
                        action="permission_denied",
                        credential=cred,
                        mcp_tool_name=mcp_tool_name,
                        request_id=request_id,
                        diff_summary={"attempted_action": "create", "reason": safe_reason},
                    )
                    session.commit()
                    msg = (
                        "Team not found or not accessible"
                        if decision.failed_layer == "L4"
                        else None
                    )
                    raise_for_decision(decision, ResourceKind.CONTAINER, message=msg)
            elif has_team_arg:
                raise ParameterValidationError("Team not found or not accessible")

        if idempotency_key:
            existing = self._find_by_idempotency_key(idempotency_key)
            if existing:
                if existing.owner_id != effective_user_id:
                    raise ConflictError("idempotency_key already used by another user")
                return existing, True
        # Validate summary
        if not summary or not summary.strip():
            raise ValidationError("Summary is required")
        if len(summary) > self.config.limits.max_summary_length:
            raise ValidationError(
                f"Summary exceeds max length ({self.config.limits.max_summary_length})"
            )

        # Validate/generate slug
        if slug:
            if not SLUG_PATTERN.match(slug):
                raise InvalidSlugError(f"Slug must match [a-z0-9_-], got: {slug!r}")
            if len(slug) > self.config.limits.max_slug_length:
                raise InvalidSlugError(
                    f"Slug exceeds max length ({self.config.limits.max_slug_length})"
                )
            import recteon.main as main_mod

            reserved_slugs = frozenset(main_mod.FRONTEND_ROUTES) | {"api", "users", "health"}
            if slug.lstrip("/") in reserved_slugs:
                raise InvalidSlugError(f"Slug is reserved: {slug!r}")
        else:
            # Generate random 6-character slug
            slug = secrets.token_urlsafe(8)[:6].lower().replace("_", "").replace("-", "")
            while len(slug) < 6:
                slug += secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789")

        # Parse expiry
        expires_at = None
        if expires_in and expires_in.strip():
            delta = parse_expires_in(expires_in)
            if delta is not None:
                expires_at = datetime.now(timezone.utc) + delta
        else:
            default_expires = self.config.limits.default_expires_in
            delta = parse_expires_in(default_expires)
            if delta is not None:
                expires_at = datetime.now(timezone.utc) + delta

        # Collect all files
        files_info = self._collect_files(files_data or [], dirs_data or [])

        # Reject duplicate full paths and file-vs-directory prefix collisions
        validate_unique_entry_file_paths(files_info)

        # Resolve and enforce at-most-one primary file (G3-C4)
        _resolve_primary_file_flags(files_info, primary_path)

        # Validate limits
        self._validate_limits(files_info)
        if effective_user_id is not None and not is_api_key_auth:
            self._validate_user_quota(
                user_id=effective_user_id,
                added_entries=1,
                added_files=len(files_info),
                added_bytes=sum(f.get("size", 0) for f in files_info),
            )

        # Visibility: anonymous users cannot create private entries (service-layer enforcement)
        if effective_user_id is None:
            is_public = True

        # Team visibility contract (D2): team entry forces is_public=false.
        if entry_team_id is not None:
            is_public = False

        # Stamp immutable server-side origin provenance & isolated unverified declared_context
        origin_snapshot = (
            resolved_cred.build_origin_snapshot() if resolved_cred is not None else None
        )
        safe_declared = sanitize_declared_context(declared_context)
        declared_session_ref = (
            safe_declared.get("client_ref")
            if isinstance(safe_declared, dict) and isinstance(safe_declared.get("client_ref"), str)
            else None
        )

        # Create entry in DB + write files (transaction with rollback)
        entry = Entry(
            slug=slug,
            summary=summary.strip(),
            tags=tags or [],
            is_public=is_public,
            owner_id=effective_user_id,
            team_id=entry_team_id,
            expires_at=expires_at,
            idempotency_key=idempotency_key,
            created_by_auth_type=(
                resolved_cred.effective_auth_type if resolved_cred is not None else None
            ),
            created_by_credential_id=(
                resolved_cred.effective_credential_id if resolved_cred is not None else None
            ),
            created_by_snapshot=origin_snapshot,
            updated_by_auth_type=(
                resolved_cred.effective_auth_type if resolved_cred is not None else None
            ),
            updated_by_credential_id=(
                resolved_cred.effective_credential_id if resolved_cred is not None else None
            ),
            updated_by_snapshot=origin_snapshot,
            declared_context=safe_declared,
        )

        try:
            with Session(self.engine) as session:
                entry.id = allocate_monotonic_id(session, "entries")
                session.add(entry)
                session.flush()
                session.refresh(entry)
                entry_id = entry.id
                for share_tid in resolved_team_ids:
                    session.add(
                        EntryTeamShare(
                            entry_id=entry_id,
                            team_id=share_tid,
                            shared_by=effective_user_id,
                        )
                    )
                entry_slug = entry.slug
                entry_is_public = entry.is_public
                entry_owner_id = entry.owner_id
                entry_created_at = entry.created_at

                # Write files to disk + create File records
                file_records = []
                written_paths: list[Any] = []
                try:
                    for fi in files_info:
                        content = fi.get("content_bytes", b"")
                        file_path = fi.get("path")
                        filename = fi["filename"]
                        is_binary = fi.get("is_binary", False)
                        lang = fi.get("language")

                        disk_path = self.storage.write_file(
                            entry_id=entry_id,
                            filename=filename,
                            content=content,
                            file_path=file_path,
                        )
                        written_paths.append(disk_path)

                        # Compute line count for text files
                        line_count = None
                        if content and not is_binary:
                            try:
                                line_count = content.decode("utf-8").count("\n") + 1
                            except (UnicodeDecodeError, AttributeError):
                                line_count = None

                        file_record = File(
                            entry_id=entry_id,
                            path=file_path,
                            filename=filename,
                            language=lang,
                            is_binary=is_binary,
                            is_primary=bool(fi.get("is_primary", False)),
                            size=len(content),
                            sha256=self.storage.compute_sha256(content) if content else None,
                            line_count=line_count,
                        )
                        session.add(file_record)
                        file_records.append(file_record)

                    touch_credential_usage(
                        session,
                        resolved_cred,
                        mcp_tool_name=mcp_tool_name,
                    )
                    record_audit_event(
                        session,
                        entry_id=entry_id,
                        entry_slug=entry_slug,
                        team_id=entry_team_id,
                        owner_user_id=entry_owner_id,
                        action="create",
                        credential=resolved_cred,
                        mcp_tool_name=mcp_tool_name,
                        request_id=request_id,
                        declared_session_ref=declared_session_ref,
                        diff_summary={
                            "is_public": entry_is_public,
                            "team_id": entry_team_id,
                            "file_count": len(file_records),
                        },
                    )
                    session.commit()

                    # Refresh to get file IDs
                    for fr in file_records:
                        session.refresh(fr)

                    # Build file responses
                    file_responses = [
                        FileResponse(
                            id=f.id,
                            path=f.path,
                            filename=f.filename,
                            language=f.language,
                            is_binary=f.is_binary,
                            is_primary=f.is_primary,
                            size=f.size,
                            line_count=f.line_count,
                        )
                        for f in file_records
                    ]
                except Exception:
                    # Rollback: delete any written files
                    for wp in written_paths:
                        with contextlib.suppress(OSError):
                            wp.unlink()
                    session.rollback()
                    raise

        except IntegrityError:
            if idempotency_key:
                existing = self._find_by_idempotency_key(idempotency_key)
                if existing:
                    if existing.owner_id != effective_user_id:
                        raise ConflictError(
                            "idempotency_key already used by another user"
                        ) from None
                    return existing, True
            return self._retry_with_slug_suffix(
                summary,
                slug,
                tags,
                files_data,
                dirs_data,
                expires_in,
                is_public,
                effective_user_id,
                idempotency_key,
                team_id,
                team_ids=team_ids,
                credential=credential,
                is_api_key_auth=is_api_key_auth,
                primary_path=primary_path,
            )

        self._update_fts_content(entry_id)

        return CreateEntryResponse(
            id=entry_id,
            slug=entry_slug,
            url=self.config.build_view_url(entry_slug),
            is_public=entry_is_public,
            owner_id=entry_owner_id,
            expires_at=expires_at,
            created_at=entry_created_at,
            files=file_responses,
            team_id=entry_team_id,
            team=resolved_team_refs[0] if resolved_team_refs else None,
            teams=resolved_team_refs,
        ), False

    def get_entry(
        self,
        slug: str,
        current_user_id: int | None = None,
        is_admin: bool = False,
        include_read_stats: bool = False,
        credential: Credential | None = None,
        is_api_key_auth: bool = False,
        action: str = "read",
        tier: str | None = None,
    ) -> EntryResponse:
        """Get entry details by slug.

        Private entries are only visible to authorized principals via decide().
        Returns 404 for L4 denials (anti-enumeration), 401/403 for L3/L2 denials.
        """
        effective_user_id = credential.user_id if credential is not None else current_user_id

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            if not is_api_key_auth:
                cred = (
                    credential
                    if credential is not None
                    else _fallback_credential(session, effective_user_id, is_admin=is_admin)
                )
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
                has_live_star = (
                    find_live_star(session, entry.id, effective_user_id) is not None
                    if entry.status == EntryStatus.ARCHIVED and effective_user_id is not None
                    else False
                )
                resource = Resource.for_entry(
                    entry,
                    is_team_member=is_team_member,
                    is_team_owner=is_team_owner,
                    has_live_star=has_live_star,
                )
                decision = decide(cred, action, resource, tier=tier)
                raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            files = session.exec(_files_of_entry_query(entry.id)).all()

            # Resolve username for owner & caller-scoped teams (anti-enumeration)
            username = self._resolve_username(session, entry.owner_id)
            visible_teams = visible_entry_team_refs(
                session, entry, effective_user_id, is_global_api_key=is_api_key_auth
            )
            primary_team_ref = visible_teams[0] if visible_teams else None
            visible_team_id = entry.team_id if visible_teams else None
            if visible_teams and entry.team_id is not None:
                # Ensure legacy team_id matches a team the caller is allowed to see
                visible_slugs = {t.slug for t in visible_teams}
                primary_row = session.get(Team, entry.team_id)
                if primary_row is None or primary_row.slug not in visible_slugs:
                    first_visible = session.exec(
                        select(Team).where(Team.slug == visible_teams[0].slug)
                    ).first()
                    visible_team_id = first_visible.id if first_visible else None

            is_starred = (
                find_live_star(session, entry.id, effective_user_id) is not None
                if effective_user_id is not None
                else False
            )
            return self._build_response(
                entry,
                list(files),
                username,
                include_read_stats=include_read_stats,
                star_count=count_live_stars(session, entry.id),
                is_starred=is_starred,
                team=primary_team_ref,
                teams=visible_teams,
                team_id_override=visible_team_id,
            )

    def list_entries(
        self,
        q: str | None = None,
        tags: list[str] | None = None,
        status: str | None = None,
        page: int = 1,
        per_page: int = 20,
        current_user_id: int | None = None,
        is_admin: bool = False,
        owner: str | None = None,
        starred: bool = False,
        team: str | None = None,
        credential: Credential | None = None,
        is_api_key_auth: bool = False,
    ) -> EntryListResponse:
        """List entries with search, filter, pagination, and visibility.

        Anonymous users see only public entries.
        Logged-in users see public entries + their own private entries + team
        entries of teams they belong to.
        Admin users see all non-team entries + own/member team entries (and all
        archived entries when status="archived").
        owner="me" filters to only entries owned by current_user_id.
        owner=<username> filters to entries owned by that user (case-insensitive).
        team="me" aggregates the current user's team-visible entries only.
        team=<slug> filters to that team (zero-signal for unknown/non-member).
        starred=True lists the current user's starred entries (active + archived,
        visibility is_public OR own OR archived OR team member — consistent with
        the read path).
        """
        effective_user_id = credential.user_id if credential is not None else current_user_id
        effective_is_admin = (
            bool(getattr(credential.user, "is_admin", False))
            if credential is not None and credential.user is not None
            else is_admin
        )

        per_page = min(per_page, self.config.limits.max_per_page)
        page = max(page, 1)
        offset = (page - 1) * per_page

        with Session(self.engine) as session:
            if not is_api_key_auth:
                cred = (
                    credential
                    if credential is not None
                    else _fallback_credential(
                        session, effective_user_id, is_admin=effective_is_admin
                    )
                )
                decision = decide(cred, "read", None)
                raise_for_decision(decision)

            # Build query
            query = select(Entry)
            count_query = select(func.count()).select_from(Entry)

            # Status filter (default: show active, hide archived; owner sees own archived)
            # INFO-4: starred=True 与 status 互斥——starred 时忽略 status（与 owner 同处理）
            if status and not starred:
                query = query.where(Entry.status == status)
                count_query = count_query.where(Entry.status == status)
                if status == EntryStatus.ARCHIVED.value:
                    if effective_is_admin:
                        pass
                    elif effective_user_id:
                        query = query.where(Entry.owner_id == effective_user_id)
                        count_query = count_query.where(Entry.owner_id == effective_user_id)
                    else:
                        return EntryListResponse(
                            items=[],
                            total=0,
                            page=page,
                            per_page=per_page,
                        )
            elif not starred:
                query = query.where(Entry.status != EntryStatus.ARCHIVED)
                count_query = count_query.where(Entry.status != EntryStatus.ARCHIVED)

            # === Phase 1: Resolve owner to user_id ===
            # owner_found tri-state: None (N/A or "me") | True (user exists) | False (user not found)
            owner_found = None
            owner_user_id = None

            # Starred filter is mutually exclusive with owner/status (frontend
            # Starred tab semantics) — skip owner resolution entirely.
            if owner is not None and not starred:
                if owner == "me":
                    if effective_user_id is None:
                        return EntryListResponse(
                            items=[],
                            total=0,
                            page=page,
                            per_page=per_page,
                            owner_found=None,
                        )
                    owner_user_id = effective_user_id
                    # owner_found stays None for "me" (not applicable)
                else:
                    # Real username: case-insensitive lookup
                    user = session.exec(
                        select(User).where(func.lower(User.username) == owner.lower())
                    ).first()
                    if user:
                        owner_user_id = user.id
                        owner_found = True
                    else:
                        return EntryListResponse(
                            items=[],
                            total=0,
                            page=page,
                            per_page=per_page,
                            owner_found=False,
                        )

            # === Phase 2: Apply owner filter to query ===
            if owner_user_id is not None:
                query = query.where(Entry.owner_id == owner_user_id)
                count_query = count_query.where(Entry.owner_id == owner_user_id)

            # === Phase 2.5: Team filter ===
            # team="me" = entries of teams the current user belongs to (aggregate,
            # no is_public/own terms — strictly team scope). team={slug} = explicit
            # filter; unknown/non-member/anon → 200 + empty items (zero signal).
            team_user_id = effective_user_id
            if team is not None:
                if effective_user_id is None:
                    return EntryListResponse(
                        items=[],
                        total=0,
                        page=page,
                        per_page=per_page,
                        owner_found=owner_found,
                    )
                if team == "me":
                    team_cond = team_visible_expr(effective_user_id)
                    query = query.where(team_cond)
                    count_query = count_query.where(team_cond)
                else:
                    team_row = session.exec(
                        select(Team).where(Team.slug == team)
                    ).first()
                    if team_row is None or not (
                        team_row.owner_id == effective_user_id
                        or team_membership_exists(session, effective_user_id, team_row.id)
                    ):
                        return EntryListResponse(
                            items=[],
                            total=0,
                            page=page,
                            per_page=per_page,
                            owner_found=owner_found,
                        )
                    team_match_expr = or_(
                        exists(
                            select(1)
                            .select_from(EntryTeamShare)
                            .where(
                                EntryTeamShare.entry_id == Entry.id,
                                EntryTeamShare.team_id == team_row.id,
                            )
                        ),
                        Entry.team_id == team_row.id,
                    )
                    query = query.where(team_match_expr)
                    count_query = count_query.where(team_match_expr)

            # === Phase 3: Apply visibility filter ===
            if starred:
                # Starred list requires login; visibility = public OR own OR
                # archived OR team-member (decision A read criterion extended by
                # team visibility, BDD-14), scoped to the user's live stars.
                if effective_user_id is None:
                    return EntryListResponse(
                        items=[],
                        total=0,
                        page=page,
                        per_page=per_page,
                        owner_found=owner_found,
                    )
                starred_cond = (
                    Entry.is_public.is_(True)
                    | (Entry.owner_id == effective_user_id)
                    | (Entry.status == EntryStatus.ARCHIVED)
                    | team_visible_expr(effective_user_id)
                )
                query = query.where(starred_cond)
                count_query = count_query.where(starred_cond)
                live_star = exists(
                    select(1)
                    .select_from(EntryStar)
                    .where(
                        EntryStar.entry_id == Entry.id,
                        EntryStar.user_id == effective_user_id,
                        EntryStar.tombstone_id.is_(None),
                    )
                )
                query = query.where(live_star)
                count_query = count_query.where(live_star)
            elif effective_is_admin:
                if status != EntryStatus.ARCHIVED.value:
                    admin_cond = (
                        Entry.team_id.is_(None) | team_visible_expr(effective_user_id)
                        if effective_user_id is not None
                        else Entry.team_id.is_(None)
                    )
                    query = query.where(admin_cond)
                    count_query = count_query.where(admin_cond)
            elif team_user_id is not None and team is not None:
                # team filter already applied above; visibility in team scope
                # is inherently restricted to member-visible entries (the filter
                # itself enforces it) — no extra is_public term needed.
                pass
            elif effective_user_id is None:
                query = query.where(Entry.is_public.is_(True))
                count_query = count_query.where(Entry.is_public.is_(True))
            else:
                team_or_own = Entry.is_public.is_(True) | (
                    Entry.owner_id == effective_user_id
                ) | team_visible_expr(effective_user_id)
                query = query.where(team_or_own)
                count_query = count_query.where(team_or_own)

            # Tags filter — use json_each for exact match (fixes non-ASCII tag filtering)
            if tags:
                for tag in tags:
                    tag_filter = text(
                        "EXISTS (SELECT 1 FROM json_each(entries.tags) WHERE json_each.value = :tag)"
                    ).bindparams(tag=tag)
                    query = query.where(tag_filter)
                    count_query = count_query.where(tag_filter)

            # FTS5 search
            if q and q.strip():
                from recteon.text_utils import tokenize_query

                tokenized = tokenize_query(q)
                if tokenized:
                    safe_q = tokenized.replace('"', '""').replace("'", "''")
                    try:
                        fts_result = session.exec(
                            text("SELECT rowid FROM entries_fts WHERE entries_fts MATCH :q"),
                            params={"q": safe_q},
                        )
                        fts_ids = [row[0] for row in fts_result]
                        if fts_ids:
                            query = query.where(Entry.id.in_(fts_ids))
                            count_query = count_query.where(Entry.id.in_(fts_ids))
                        else:
                            return EntryListResponse(
                                items=[],
                                total=0,
                                page=page,
                                per_page=per_page,
                                owner_found=owner_found,
                            )
                    except Exception:
                        pass

            # Order by created_at desc
            query = query.order_by(Entry.created_at.desc())

            total = session.exec(count_query).one()
            entries = session.exec(query.offset(offset).limit(per_page)).all()

            # Batch resolve usernames (solve N+1 problem)
            owner_ids = [e.owner_id for e in entries if e.owner_id is not None]
            username_map = {}
            if owner_ids:
                users = session.exec(select(User).where(User.id.in_(set(owner_ids)))).all()
                username_map = {u.id: u.username for u in users}

            # INFO-2/F8: batch star_count + is_starred for the current page
            # (replaces per-row count_live_stars/find_live_star → 3 queries/row)
            entry_ids = [e.id for e in entries]
            star_count_map: dict[int, int] = {}
            starred_ids: set[int] = set()
            if entry_ids:
                star_rows = session.exec(
                    select(EntryStar.entry_id, func.count())
                    .where(
                        EntryStar.entry_id.in_(entry_ids),
                        EntryStar.tombstone_id.is_(None),
                    )
                    .group_by(EntryStar.entry_id)
                ).all()
                star_count_map = dict(star_rows)
                if effective_user_id is not None:
                    starred_rows = session.exec(
                        select(EntryStar.entry_id).where(
                            EntryStar.entry_id.in_(entry_ids),
                            EntryStar.user_id == effective_user_id,
                            EntryStar.tombstone_id.is_(None),
                        )
                    ).all()
                    starred_ids = set(starred_rows)

            # Batch resolve caller-scoped team refs for the current page (anti-enumeration)
            visible_teams_map = visible_entry_team_refs_batch(
                session, list(entries), effective_user_id, is_global_api_key=is_api_key_auth
            )

            items = []
            for e in entries:
                # Get file count
                file_count = session.exec(
                    select(func.count()).select_from(File).where(File.entry_id == e.id)
                ).one()
                username = username_map.get(e.owner_id) if e.owner_id else None
                is_starred = e.id in starred_ids if effective_user_id is not None else False
                vis_tid, vis_teams = visible_teams_map.get(e.id, (None, []))
                items.append(
                    EntryListItem(
                        id=e.id,
                        slug=e.slug,
                        summary=e.summary,
                        tags=e.tags,
                        status=e.status,
                        file_count=file_count,
                        is_public=e.is_public,
                        owner_id=e.owner_id,
                        username=username,
                        team_id=vis_tid,
                        team=vis_teams[0] if vis_teams else None,
                        teams=vis_teams,
                        expires_at=e.expires_at,
                        archived_at=e.archived_at,
                        created_at=e.created_at,
                        updated_at=e.updated_at,
                        star_count=star_count_map.get(e.id, 0),
                        is_starred=is_starred,
                        countdown=build_countdown(e, is_starred=is_starred),
                    )
                )

        return EntryListResponse(
            items=items,
            total=total,
            page=page,
            per_page=per_page,
            owner_found=owner_found,
        )

    def update_entry(
        self,
        slug: str,
        summary: str | None = None,
        status: str | None = None,
        tags: list[str] | None = None,
        is_public: bool | None = None,
        add_files: list[dict[str, Any]] | None = None,
        remove_file_ids: list[int] | None = None,
        add_dirs: list[dict[str, str]] | None = None,
        expires_in: str | None = None,
        current_user_id: int | None = None,
        is_admin: bool = False,
        is_api_key_auth: bool = False,
        team_id: str | None = None,
        team_id_set: bool = False,
        team_ids: list[str] | None = None,
        team_ids_set: bool = False,
        credential: Credential | None = None,
        declared_context: dict[str, Any] | None = None,
        mcp_tool_name: str | None = None,
        request_id: str | None = None,
    ) -> EntryResponse:
        """Update an entry.

        Only the owner or admin (for non-team entries, or archived) can update an entry.
        Non-owners get 404 (not 403).
        When files are removed via remove_file_ids, their disk files are also deleted.
        Global API key auth bypasses ownership checks.

        team_id: target team slug when provided (validated: user must be owner or
        member). team_id_set=True with team_id=None clears team ownership.
        """
        effective_user_id = credential.user_id if credential is not None else current_user_id

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            resolved_cred = (
                credential
                if credential is not None
                else _fallback_credential(session, effective_user_id, is_admin=is_admin)
            )
            hydrate_credential(session, resolved_cred)

            # Global API key bypasses ownership checks
            if not is_api_key_auth:
                decision = decide(resolved_cred, "write", Resource.for_entry(entry))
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
                        diff_summary={"attempted_action": "update", "reason": decision.reason},
                    )
                    session.commit()
                raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            entry_id = entry.id

            prev_team_ids = entry_team_ids(session, entry.id, entry.team_id)
            was_private = not entry.is_public
            was_team = bool(prev_team_ids) or entry.team_id is not None
            prev_status = entry.status
            prev_is_public = entry.is_public
            prev_team_id = entry.team_id

            # Team visibility semantics (D2/D3/D4 + G8 multi-team)
            if team_ids_set or team_id_set:
                desired_slugs: list[str] = []
                seen_upd: set[str] = set()
                if team_ids_set:
                    for raw_s in team_ids or []:
                        cleaned = raw_s.strip() if isinstance(raw_s, str) else ""
                        if cleaned and cleaned not in seen_upd:
                            seen_upd.add(cleaned)
                            desired_slugs.append(cleaned)
                elif team_id_set and team_id is not None and team_id.strip():
                    desired_slugs.append(team_id.strip())

                # G8-C2: non-empty team_ids + is_public=True is mutually exclusive -> 422
                if team_ids_set and desired_slugs and is_public is True:
                    raise ParameterValidationError(
                        "Cannot set is_public=true when sharing with teams"
                    )

                new_team_ids = self._resolve_teams_for_user(
                    session, desired_slugs, effective_user_id
                )
                # Replace entry_team_shares atomically
                existing_shares = session.exec(
                    select(EntryTeamShare).where(EntryTeamShare.entry_id == entry_id)
                ).all()
                existing_tids = {s.team_id for s in existing_shares}
                target_tid_set = set(new_team_ids)
                for s in existing_shares:
                    if s.team_id not in target_tid_set:
                        session.delete(s)
                for tid in new_team_ids:
                    if tid not in existing_tids:
                        session.add(
                            EntryTeamShare(
                                entry_id=entry_id,
                                team_id=tid,
                                shared_by=effective_user_id,
                            )
                        )
                entry.team_id = new_team_ids[0] if new_team_ids else None
                if new_team_ids:
                    entry.is_public = False
                entry.updated_at = datetime.now(timezone.utc)
                session.add(entry)

            # Handle expires_in (reactivate archived or update active expiry)
            if expires_in is not None:
                delta = parse_expires_in(expires_in)
                if entry.status == EntryStatus.ARCHIVED:
                    entry.status = EntryStatus.ACTIVE
                    entry.archived_at = None
                    entry.archive_delete_at = None  # N2: reactivation clears countdown
                    if delta is not None:
                        entry.expires_at = datetime.now(timezone.utc) + delta
                    else:
                        entry.expires_at = None
                else:
                    if delta is not None:
                        entry.expires_at = datetime.now(timezone.utc) + delta
                    else:
                        entry.expires_at = None

            # Update fields
            if summary is not None:
                entry.summary = summary.strip()
            if status is not None:
                entry.status = status
                if entry.status == EntryStatus.ACTIVE:
                    entry.archive_delete_at = None  # N2: status-param reactivation
            if tags is not None:
                entry.tags = tags
            if is_public is not None:
                if is_public:
                    # D3 invariant: a team entry cannot become public while the
                    # team is still attached. Only an explicit team clear
                    # (team_id=None, handled above) permits public conversion.
                    if entry.team_id is None:
                        entry.is_public = True
                    else:
                        entry.is_public = False
                else:
                    entry.is_public = False
            entry.updated_at = datetime.now(timezone.utc)
            session.add(entry)

            # Team→public or private→public: auto-revoke all active shares (D4).
            # was_team/was_private captured before any mutation above.
            revoked_shares = None
            if entry.is_public and (was_private or was_team):
                share_service = self._get_share_service()
                revoked_shares = share_service.revoke_all_for_entry(entry_id, session=session)

            # Pre-collect files to add and validate tenant quota before mutating disk/DB
            pending_add_infos = self._collect_files(add_files or [], add_dirs or [])
            if pending_add_infos:
                for fi in pending_add_infos:
                    if fi.get("size", 0) > self.config.limits.max_file_size:
                        raise PayloadTooLargeError(
                            f"File too large: {fi['filename']} ({fi['size']} > {self.config.limits.max_file_size})"
                        )
                removed_count = 0
                removed_bytes = 0
                if remove_file_ids:
                    for fid in remove_file_ids:
                        fr = session.exec(
                            select(File).where(File.id == fid, File.entry_id == entry_id)
                        ).first()
                        if fr:
                            removed_count += 1
                            removed_bytes += fr.size or 0
                if entry.owner_id is not None and not is_api_key_auth:
                    self._validate_user_quota(
                        user_id=entry.owner_id,
                        added_entries=0,
                        added_files=len(pending_add_infos) - removed_count,
                        added_bytes=sum(f.get("size", 0) for f in pending_add_infos) - removed_bytes,
                        session=session,
                    )

            # Remove files (DB records + disk)
            if remove_file_ids:
                for fid in remove_file_ids:
                    file_record = session.exec(
                        select(File).where(File.id == fid, File.entry_id == entry_id)
                    ).first()
                    if file_record:
                        # Delete from disk
                        try:
                            disk_path = self.storage.get_disk_path(
                                entry_id, file_record.filename, file_record.path
                            )
                            if disk_path.exists():
                                disk_path.unlink()
                                logger.info("Deleted disk file: %s", disk_path)
                        except Exception as e:
                            logger.warning("Failed to delete disk file: %s", e)
                        session.delete(file_record)

            # Add new files
            if add_files:
                primary_count = sum(1 for fd in add_files if fd.get("is_primary"))
                if primary_count > 1:
                    raise ParameterValidationError("At most one file can be marked as primary")
                processed_add_files = [
                    fi for fi in (self._process_file_input(fd) for fd in add_files) if fi
                ]
                session.flush()
                remaining_files = session.exec(
                    select(File).where(File.entry_id == entry_id)
                ).all()
                existing_eff_paths = [f.path or f.filename for f in remaining_files]
                validate_unique_entry_file_paths(
                    processed_add_files, existing_paths=existing_eff_paths
                )
                if primary_count == 1:
                    for existing_file in session.exec(
                        select(File).where(File.entry_id == entry_id, File.is_primary.is_(True))
                    ).all():
                        existing_file.is_primary = False
                        session.add(existing_file)
                for file_info in processed_add_files:
                    content = file_info.get("content_bytes", b"")
                    file_path = file_info.get("path")
                    filename = file_info["filename"]
                    is_binary = file_info.get("is_binary", False)
                    lang = file_info.get("language")

                    self.storage.write_file(
                        entry_id=entry_id,
                        filename=filename,
                        content=content,
                        file_path=file_path,
                    )

                    file_record = File(
                        entry_id=entry_id,
                        path=file_path,
                        filename=filename,
                        language=lang,
                        is_binary=is_binary,
                        is_primary=bool(file_info.get("is_primary", False)),
                        size=len(content),
                        sha256=self.storage.compute_sha256(content) if content else None,
                    )
                    session.add(file_record)

            # Add directories
            if add_dirs:
                for dd in add_dirs:
                    scanned = scan_directory(
                        dd["path"],
                        allowed_dirs=self.config.allowed_dirs,
                        ignored_dirs=self.config.ignored_dirs,
                    )
                    for sf in scanned:
                        from pathlib import Path

                        content = Path(sf.local_path).read_bytes()
                        self.storage.write_file(
                            entry_id=entry_id,
                            filename=sf.filename,
                            content=content,
                            file_path=sf.path,
                        )
                        file_record = File(
                            entry_id=entry_id,
                            path=sf.path or sf.filename,
                            filename=sf.filename,
                            language=sf.language,
                            is_binary=sf.is_binary,
                            size=len(content),
                            sha256=self.storage.compute_sha256(content) if content else None,
                        )
                        session.add(file_record)

            # Stamp server-side updated_by origin (never modifies created_by_*)
            if resolved_cred is not None:
                entry.updated_by_auth_type = resolved_cred.effective_auth_type
                entry.updated_by_credential_id = resolved_cred.effective_credential_id
                entry.updated_by_snapshot = resolved_cred.build_origin_snapshot()
            safe_declared = sanitize_declared_context(declared_context)
            declared_session_ref = (
                safe_declared.get("client_ref")
                if isinstance(safe_declared, dict) and isinstance(safe_declared.get("client_ref"), str)
                else None
            )
            if safe_declared is not None:
                entry.declared_context = safe_declared
            session.add(entry)

            # Classify audit action
            current_team_ids = entry_team_ids(session, entry.id, entry.team_id)
            visibility_changed = (
                (entry.is_public != prev_is_public)
                or (entry.team_id != prev_team_id)
                or (current_team_ids != prev_team_ids)
            )
            if entry.status == EntryStatus.ARCHIVED and prev_status != EntryStatus.ARCHIVED:
                audit_action = "archive"
            elif prev_status == EntryStatus.ARCHIVED and entry.status == EntryStatus.ACTIVE:
                audit_action = "restore"
            elif (
                visibility_changed
                and summary is None
                and tags is None
                and not add_files
                and not remove_file_ids
                and not add_dirs
                and expires_in is None
            ):
                audit_action = "visibility_change"
            else:
                audit_action = "update"

            diff_summary: dict[str, Any] = {}
            if summary is not None:
                diff_summary["summary_updated"] = True
            if tags is not None:
                diff_summary["tags_updated"] = True
            if entry.status != prev_status:
                diff_summary["status"] = {"from": str(prev_status), "to": str(entry.status)}
            if visibility_changed:
                diff_summary["is_public"] = {"from": prev_is_public, "to": entry.is_public}
                diff_summary["team_id"] = {"from": prev_team_id, "to": entry.team_id}
            if add_files:
                diff_summary["files_added"] = len(add_files)
            if remove_file_ids:
                diff_summary["files_removed"] = len(remove_file_ids)

            touch_credential_usage(
                session,
                resolved_cred,
                mcp_tool_name=mcp_tool_name,
            )
            record_audit_event(
                session,
                entry_id=entry.id,
                entry_slug=entry.slug,
                team_id=entry.team_id,
                owner_user_id=entry.owner_id,
                action=audit_action,
                credential=resolved_cred,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
                declared_session_ref=declared_session_ref,
                diff_summary=diff_summary or None,
            )

            session.commit()
            session.refresh(entry)

            self._update_fts_content(entry_id)

            # Get all remaining files
            files = session.exec(_files_of_entry_query(entry.id)).all()

            visible_teams = visible_entry_team_refs(
                session, entry, effective_user_id, is_global_api_key=is_api_key_auth
            )
            response = self._build_response(
                entry,
                list(files),
                team=visible_teams[0] if visible_teams else None,
                teams=visible_teams,
                team_id_override=entry.team_id if visible_teams else None,
            )
            if revoked_shares is not None:
                response.revoked_shares = revoked_shares
            return response

    def delete_entry(
        self,
        slug: str,
        current_user_id: int | None = None,
        is_api_key_auth: bool = False,
        allow_local: bool = False,
        is_admin: bool = False,
        credential: Credential | None = None,
        mcp_tool_name: str | None = None,
        request_id: str | None = None,
    ) -> None:
        """Delete entry and all associated files.

        Only the owner or admin (for non-team entries, or archived) can delete
        an entry. Admin can also delete owner_id=NULL entries. Anonymous users
        cannot delete any entries unless allow_local=True.

        Args:
            slug: Entry slug.
            current_user_id: JWT user ID (None for anonymous/API Key).
            is_api_key_auth: True if authenticated via API Key (service-level).
            allow_local: True for local/CLI mode (no auth, backward compat).
            is_admin: True if user has admin role.
            credential: Classified request credential for L3/L2/L4 decision.
        """
        # Local mode: bypass all auth checks (CLI operates directly on DB)
        if allow_local:
            return self.delete_entry_by_api_key(slug)

        # API Key auth bypasses owner checks
        if is_api_key_auth:
            return self.delete_entry_by_api_key(slug)

        effective_user_id = credential.user_id if credential is not None else current_user_id

        # No auth at all — cannot delete
        if effective_user_id is None:
            raise NotFoundError(f"Entry not found: {slug}")

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            cred = (
                credential
                if credential is not None
                else _fallback_credential(session, effective_user_id, is_admin=is_admin)
            )
            hydrate_credential(session, cred)
            decision = decide(cred, "delete", Resource.for_entry(entry))
            if not decision.allow:
                record_audit_event(
                    session,
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action="permission_denied",
                    credential=cred,
                    mcp_tool_name=mcp_tool_name,
                    request_id=request_id,
                    diff_summary={"attempted_action": "delete", "reason": decision.reason},
                )
                session.commit()
            raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            entry_id = entry.id
            actor = session.get(User, effective_user_id)
            deleted_by = actor.username if actor else "unknown"
            touch_credential_usage(session, cred, mcp_tool_name=mcp_tool_name)
            record_audit_event(
                session,
                entry_id=entry.id,
                entry_slug=entry.slug,
                team_id=entry.team_id,
                owner_user_id=entry.owner_id,
                action="delete",
                credential=cred,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
                diff_summary={"deleted_by": deleted_by},
            )
            self._delete_with_tombstone(session, entry, deleted_by)

        self._cleanup_reads(entry_id)
        self.storage.delete_entry_files(entry_id)

    def delete_entry_by_api_key(self, slug: str) -> None:
        """Delete entry via API Key (service-level auth).

        This bypasses owner checks — API Key holders can delete any entry,
        including owner_id=NULL legacy entries.
        """
        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            entry_id = entry.id
            # API-key/cleanup path has no user → snapshot the owner's username
            # (D8: deleted_by = author identity).
            deleted_by = self._resolve_username(session, entry.owner_id) or "unknown"
            self._delete_with_tombstone(session, entry, deleted_by)

        self._cleanup_reads(entry_id)
        self.storage.delete_entry_files(entry_id)

    def _delete_with_tombstone(
        self,
        session: Session,
        entry: Entry,
        deleted_by: str,
        reason: str = "author_deleted",
    ) -> None:
        """Delete an entry inside the given session (same transaction).

        If the entry has ≥1 live star, create an EntryTombstone (reason
        author_deleted) and bind all live stars to it via tombstone_id before
        deleting the entry row. EntryStar has no relationship to Entry (plain
        integer entry_id) so stars survive the deletion; tombstones stay until
        the last referencing star is removed.
        """
        entry_id = entry.id
        live_stars = session.exec(
            select(EntryStar).where(
                EntryStar.entry_id == entry_id,
                EntryStar.tombstone_id.is_(None),
            )
        ).all()

        if live_stars:
            tombstone = EntryTombstone(
                entry_id=entry_id,
                slug=entry.slug,
                title=entry.summary,
                cover=None,
                deleted_by=deleted_by,
                deleted_at=datetime.now(timezone.utc),
                reason=reason,
            )
            session.add(tombstone)
            session.flush()  # obtain tombstone.id for binding
            for star in live_stars:
                star.tombstone_id = tombstone.id
                session.add(star)

        session.delete(entry)
        session.commit()

    def _cleanup_reads(self, entry_id: int) -> None:
        from recteon.models import EntryRead

        with Session(self.engine) as session:
            for r in session.exec(select(EntryRead).where(EntryRead.entry_id == entry_id)).all():
                session.delete(r)
            session.commit()

    def _find_by_idempotency_key(self, key: str) -> CreateEntryResponse | None:
        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.idempotency_key == key)).first()
            if not entry:
                return None
            files = session.exec(_files_of_entry_query(entry.id)).all()
            file_responses = [
                FileResponse(
                    id=f.id,
                    path=f.path,
                    filename=f.filename,
                    language=f.language,
                    is_binary=f.is_binary,
                    is_primary=f.is_primary,
                    size=f.size,
                    line_count=f.line_count,
                )
                for f in files
            ]
            return CreateEntryResponse(
                id=entry.id,
                slug=entry.slug,
                url=self.config.build_view_url(entry.slug),
                is_public=entry.is_public,
                owner_id=entry.owner_id,
                expires_at=entry.expires_at,
                created_at=entry.created_at,
                files=file_responses,
            )

    def _retry_with_slug_suffix(
        self,
        summary: str,
        original_slug: str,
        tags: list[str] | None,
        files_data: list[dict[str, Any]] | None,
        dirs_data: list[dict[str, str]] | None,
        expires_in: str | None,
        is_public: bool = True,
        current_user_id: int | None = None,
        idempotency_key: str | None = None,
        team_id: str | None = None,
        team_ids: list[str] | None = None,
        credential: Credential | None = None,
        is_api_key_auth: bool = False,
        primary_path: str | None = None,
    ) -> tuple[CreateEntryResponse, bool]:
        """Retry entry creation with slug-N suffix on IntegrityError (TOCTOU protection)."""
        for n in range(2, 100):
            new_slug = f"{original_slug}-{n}"
            try:
                return self.create_entry(
                    summary=summary,
                    slug=new_slug,
                    tags=tags,
                    files_data=files_data,
                    dirs_data=dirs_data,
                    expires_in=expires_in,
                    is_public=is_public,
                    current_user_id=current_user_id,
                    idempotency_key=idempotency_key,
                    team_id=team_id,
                    team_ids=team_ids,
                    credential=credential,
                    is_api_key_auth=is_api_key_auth,
                    primary_path=primary_path,
                )
            except IntegrityError:
                continue
        raise ValidationError(f"Could not resolve slug conflict for: {original_slug}")

    def _collect_files(
        self,
        files_data: list[dict[str, Any]],
        dirs_data: list[dict[str, str]],
    ) -> list[dict[str, Any]]:
        """Collect and process file data from inline content, local_path, and dirs."""
        result = []

        for fd in files_data:
            file_info = self._process_file_input(fd)
            if file_info:
                result.append(file_info)

        for dd in dirs_data:
            scanned = scan_directory(
                dd["path"],
                allowed_dirs=self.config.allowed_dirs,
                ignored_dirs=self.config.ignored_dirs,
            )
            for sf in scanned:
                from pathlib import Path

                content = Path(sf.local_path).read_bytes()
                result.append(
                    {
                        "path": sf.path or sf.filename,
                        "filename": sf.filename,
                        "content_bytes": content,
                        "language": sf.language,
                        "is_binary": sf.is_binary,
                        "is_primary": False,
                        "size": len(content),
                    }
                )

        return result

    def _process_file_input(self, fd: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single file input dict with canonical (filename, path) normalization."""

        raw_path = fd.get("path")
        raw_filename = fd.get("filename")
        is_primary = bool(fd.get("is_primary", False))

        # Content inline
        if "content" in fd and fd["content"] is not None:
            filename, path = normalize_entry_file_identity(raw_filename, raw_path)
            content = fd["content"]
            content_bytes = content.encode("utf-8") if isinstance(content, str) else content
            binary = is_binary_content(content_bytes)
            return {
                "path": path,
                "filename": filename,
                "content_bytes": content_bytes,
                "language": (None if filename.lower().endswith(".svg") else detect_language(filename)) if not binary else None,
                "is_binary": binary,
                "is_primary": is_primary,
                "size": len(content_bytes),
            }

        # Base64 content
        if "content_base64" in fd and fd["content_base64"] is not None:
            filename, path = normalize_entry_file_identity(raw_filename, raw_path)
            content_bytes = decode_base64_content(fd["content_base64"])
            return {
                "path": path,
                "filename": filename,
                "content_bytes": content_bytes,
                "language": None,
                "is_binary": True,
                "is_primary": is_primary,
                "size": len(content_bytes),
            }

        # Local path reference
        if "local_path" in fd and fd["local_path"] is not None:
            resolved = validate_local_path(
                fd["local_path"],
                allowed_dirs=self.config.allowed_dirs,
                data_dir=self.config.data_dir,
            )
            eff_raw_filename = raw_filename if raw_filename else (resolved.name if not raw_path else None)
            filename, path = normalize_entry_file_identity(eff_raw_filename, raw_path)
            content_bytes = resolved.read_bytes()
            binary = is_binary_content(content_bytes)
            return {
                "path": path,
                "filename": filename,
                "content_bytes": content_bytes,
                "language": detect_language(resolved.name) if not binary else None,
                "is_binary": binary,
                "is_primary": is_primary,
                "size": len(content_bytes),
            }

        return None

    def _validate_limits(self, files_info: list[dict[str, Any]]) -> None:
        """Validate resource limits before creating entry."""
        if len(files_info) > self.config.limits.max_entry_files:
            raise PayloadTooLargeError(
                f"Too many files: {len(files_info)} > {self.config.limits.max_entry_files}"
            )

        total_size = sum(f.get("size", 0) for f in files_info)
        if total_size > self.config.limits.max_entry_size:
            raise PayloadTooLargeError(
                f"Entry total size exceeded: {total_size} > {self.config.limits.max_entry_size}"
            )

        for f in files_info:
            if f.get("size", 0) > self.config.limits.max_file_size:
                raise PayloadTooLargeError(
                    f"File too large: {f['filename']} ({f['size']} > {self.config.limits.max_file_size})"
                )

    def get_user_quota(
        self, user_id: int, session: Session | None = None
    ) -> UserQuotaResponse:
        """Compute active entry count, file count, and storage bytes for a user."""
        def _query(sess: Session) -> UserQuotaResponse:
            used_entries = sess.exec(
                select(func.count(Entry.id)).where(
                    Entry.owner_id == user_id,
                    Entry.status != EntryStatus.ARCHIVED,
                )
            ).one()
            row = sess.exec(
                select(
                    func.count(File.id),
                    func.coalesce(func.sum(File.size), 0),
                )
                .select_from(File)
                .join(Entry, File.entry_id == Entry.id)
                .where(
                    Entry.owner_id == user_id,
                    Entry.status != EntryStatus.ARCHIVED,
                )
            ).one()
            used_files = int(row[0] or 0)
            used_bytes = int(row[1] or 0)
            return UserQuotaResponse(
                used_entries=int(used_entries or 0),
                max_entries=self.config.limits.max_user_entries,
                used_files=used_files,
                max_files=self.config.limits.max_user_files,
                used_storage_bytes=used_bytes,
                max_storage_bytes=self.config.limits.max_user_storage_bytes,
            )

        if session is not None:
            return _query(session)
        with Session(self.engine) as sess:
            return _query(sess)

    def _validate_user_quota(
        self,
        user_id: int,
        added_entries: int = 0,
        added_files: int = 0,
        added_bytes: int = 0,
        session: Session | None = None,
    ) -> None:
        """Enforce per-user tenant quotas on entries, files, and total storage bytes."""
        quota = self.get_user_quota(user_id, session=session)
        if (
            quota.max_entries > 0
            and added_entries > 0
            and quota.used_entries + added_entries > quota.max_entries
        ):
            raise PayloadTooLargeError(
                f"User entry quota exceeded: {quota.used_entries + added_entries} > {quota.max_entries}",
                limit_type="user_entries",
                max_bytes=quota.max_entries,
                actual_bytes=quota.used_entries + added_entries,
            )
        if (
            quota.max_files > 0
            and added_files > 0
            and quota.used_files + added_files > quota.max_files
        ):
            raise PayloadTooLargeError(
                f"User file quota exceeded: {quota.used_files + added_files} > {quota.max_files}",
                limit_type="user_files",
                max_bytes=quota.max_files,
                actual_bytes=quota.used_files + added_files,
            )
        if (
            quota.max_storage_bytes > 0
            and added_bytes > 0
            and quota.used_storage_bytes + added_bytes > quota.max_storage_bytes
        ):
            raise PayloadTooLargeError(
                f"User storage quota exceeded: {quota.used_storage_bytes + added_bytes} > {quota.max_storage_bytes}",
                limit_type="user_storage_bytes",
                max_bytes=quota.max_storage_bytes,
                actual_bytes=quota.used_storage_bytes + added_bytes,
            )

    def _resolve_username(self, session: Session, owner_id: int | None) -> str | None:
        """Resolve username for an owner_id. Returns None for anonymous entries."""
        if owner_id is None:
            return None
        user = session.exec(select(User).where(User.id == owner_id)).first()
        return user.username if user else None

    def remove_entry_from_team(
        self,
        slug: str,
        team_slug: str,
        current_user_id: int | None = None,
        *,
        is_api_key_auth: bool = False,
        credential: Credential | None = None,
        mcp_tool_name: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Unbind an entry from a single team without deleting the entry (G8-C1).

        Authorized for:
        - The Team Owner of `team_slug` (revoke-only moderation),
        - The Entry Owner, or
        - Instance-level global API key.
        Non-privileged callers / missing entry / missing team / non-linked team
        all return 404 NotFoundError (anti-enumeration).
        """
        effective_user_id = credential.user_id if credential is not None else current_user_id
        with Session(self.engine) as session:
            if not is_api_key_auth:
                resolved_cred = (
                    credential
                    if credential is not None
                    else _fallback_credential(session, effective_user_id)
                )
                hydrate_credential(session, resolved_cred)
                pre = decide(resolved_cred, "write", None)
                raise_for_decision(pre, ResourceKind.ENTRY, message=f"Entry not found: {slug}")
            else:
                resolved_cred = None

            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            team = session.exec(select(Team).where(Team.slug == team_slug)).first()
            if entry is None or team is None or entry.id is None or team.id is None:
                raise NotFoundError(f"Entry or team not found: {slug}")

            is_entry_owner = (
                effective_user_id is not None and entry.owner_id == effective_user_id
            )
            is_team_owner = (
                effective_user_id is not None and team.owner_id == effective_user_id
            )
            if not (is_api_key_auth or is_entry_owner or is_team_owner):
                raise NotFoundError(f"Entry or team not found: {slug}")

            share = session.exec(
                select(EntryTeamShare).where(
                    EntryTeamShare.entry_id == entry.id,
                    EntryTeamShare.team_id == team.id,
                )
            ).first()
            if share is None:
                if entry.team_id == team.id:
                    entry.team_id = None
                    session.add(entry)
                else:
                    raise NotFoundError(f"Entry is not shared with team: {team_slug}")
            else:
                session.delete(share)
                session.flush()
                sync_entry_primary_team_id(session, entry.id)

            entry.updated_at = datetime.now(timezone.utc)
            session.add(entry)
            record_audit_event(
                session,
                entry_id=entry.id,
                entry_slug=entry.slug,
                team_id=team.id,
                owner_user_id=entry.owner_id,
                action="visibility_change",
                credential=resolved_cred,
                mcp_tool_name=mcp_tool_name,
                request_id=request_id,
                diff_summary={"removed_team": team.slug, "remaining_team_id": entry.team_id},
            )
            session.commit()
            return {
                "ok": True,
                "slug": entry.slug,
                "removed_team": team.slug,
                "remaining_team_count": len(entry_team_ids(session, entry.id, entry.team_id)),
            }

    def _resolve_teams_for_user(
        self,
        session: Session,
        team_slugs: list[str],
        current_user_id: int | None,
    ) -> list[int]:
        """Atomically validate and resolve all team slugs for a user (G8-C2).

        Raises unified 422 ParameterValidationError if ANY slug does not exist
        or the caller is neither team owner nor member.
        """
        if not team_slugs:
            return []
        if current_user_id is None:
            raise ParameterValidationError("Team not found or not accessible")
        resolved: list[int] = []
        for t_slug in team_slugs:
            team = session.exec(select(Team).where(Team.slug == t_slug)).first()
            if (
                team is None
                or team.id is None
                or not (
                    team.owner_id == current_user_id
                    or team_membership_exists(session, current_user_id, team.id)
                )
            ):
                raise ParameterValidationError("Team not found or not accessible")
            resolved.append(team.id)
        return resolved

    def _resolve_team_ref(self, session: Session, team_id: int | None) -> TeamRef | None:
        """Resolve a team id to its {slug, name} ref (None for no team)."""
        if team_id is None:
            return None
        team = session.get(Team, team_id)
        if team is None:
            return None
        return TeamRef(slug=team.slug, name=team.name)

    def _resolve_team_for_user(self, team_slug: str, current_user_id: int | None) -> int:
        """Resolve a team slug to its row id for a create/update request.

        The user must be the team owner or a member; otherwise (or when the
        team does not exist, or the caller is anonymous) a unified 422
        ParameterValidationError is raised — no existence/membership oracle.
        """
        if current_user_id is None:
            raise ParameterValidationError("Team not found or not accessible")
        with Session(self.engine) as session:
            team = session.exec(select(Team).where(Team.slug == team_slug)).first()
            if team is None or not (
                team.owner_id == current_user_id
                or team_membership_exists(session, current_user_id, team.id)
            ):
                raise ParameterValidationError("Team not found or not accessible")
            return team.id

    def _build_response(
        self,
        entry: Entry,
        files: list[File],
        username: str | None = None,
        include_read_stats: bool = False,
        star_count: int = 0,
        is_starred: bool = False,
        team: TeamRef | None = None,
        teams: list[TeamRef] | None = None,
        team_id_override: int | None = _UNSET,
    ) -> EntryResponse:
        """Build EntryResponse from Entry + File records."""
        file_responses = []
        for f in files:
            file_responses.append(
                FileResponse(
                    id=f.id,
                    path=f.path,
                    filename=f.filename,
                    language=f.language,
                    is_binary=f.is_binary,
                    is_primary=f.is_primary,
                    size=f.size,
                    line_count=f.line_count,
                )
            )

        read_stats = None
        if include_read_stats:
            tracking_service = self._read_tracking_service
            if tracking_service is None:
                from recteon.services.read_tracking_service import ReadTrackingService

                tracking_service = ReadTrackingService(self.engine)
            read_stats = tracking_service.get_read_stats(entry.id)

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
            team_id=entry.team_id if team_id_override is _UNSET else team_id_override,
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
        )

    def _get_share_service(self):
        if self._share_service is not None:
            return self._share_service
        from recteon.services.share_service import ShareService

        return ShareService(self.engine, self.config)

    def get_entry_with_share(
        self, slug: str, share_token: str, share_service
    ) -> tuple[EntryResponse, Any] | None:
        """Get entry with share token validation.

        Returns (EntryResponse, EntryShare) on success, None on failure.
        For share access, share_context is set in the response.
        """
        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                return None

            if entry.is_public:
                return None

            now = datetime.now(timezone.utc)
            if entry.expires_at:
                entry_exp = (
                    entry.expires_at.replace(tzinfo=timezone.utc)
                    if entry.expires_at.tzinfo is None
                    else entry.expires_at
                )
                if entry_exp <= now:
                    return None

            entry_share = share_service.verify_share_token(entry.id, share_token)
            if not entry_share:
                return None

            files = session.exec(_files_of_entry_query(entry.id)).all()

            username = self._resolve_username(session, entry.owner_id)
            shared_by = self._resolve_username(session, entry_share.created_by)

            response = self._build_response(entry, list(files), username)
            from recteon.models import EntryShareContext

            # Share access never discloses team membership (shared contract).
            response.team_id = None
            response.team = None
            response.teams = []
            response.share_context = EntryShareContext(
                is_share_access=True,
                shared_by=shared_by,
            )
            return response, entry_share

    def get_file_record(self, entry_id: int, file_id: int) -> File | None:
        """Query a file record by entry_id and file_id."""
        with Session(self.engine) as session:
            return session.exec(
                select(File).where(File.id == file_id, File.entry_id == entry_id)
            ).first()

    def read_file_content(self, entry_id: int, filename: str, path: str | None) -> bytes:
        """Read file content from disk via storage."""
        return self.storage.read_file(entry_id, filename, path)

    def get_entry_record(self, entry_id: int) -> Entry | None:
        """Query an entry record by ID."""
        with Session(self.engine) as session:
            return session.exec(select(Entry).where(Entry.id == entry_id)).first()

    def get_entry_by_slug(self, slug: str) -> Entry | None:
        """Query an entry record by slug."""
        with Session(self.engine) as session:
            return session.exec(select(Entry).where(Entry.slug == slug)).first()

    def get_entry_by_api_key(self, slug: str) -> Entry:
        """Fetch an entry row for the global master key (reads everything).

        The global key bypasses visibility checks (same semantics as raw/file
        global-key branches). Raises NotFoundError when the slug is unknown.
        """
        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")
            # Refresh file relationship for the caller (download iterates files).
            entry.files = session.exec(_files_of_entry_query(entry.id)).all()
            return entry

    def get_entry_files(self, entry_id: int) -> list[File]:
        """Query all files for an entry, in the contract order (BDD-13)."""
        with Session(self.engine) as session:
            return list(session.exec(_files_of_entry_query(entry_id)).all())

    def get_files_by_ids(self, entry_id: int, file_ids: list[int]) -> list[File]:
        """Query files by IDs within an entry."""
        with Session(self.engine) as session:
            return list(
                session.exec(
                    select(File).where(
                        File.id.in_(file_ids),
                        File.entry_id == entry_id,
                    )
                ).all()
            )
