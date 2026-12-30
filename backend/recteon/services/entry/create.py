"""Entry creation, idempotency lookup, and slug conflict retry logic."""

# contract: G11-C5

from __future__ import annotations

import contextlib
import hashlib
import json
import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from recteon.database import allocate_monotonic_id
from recteon.exceptions import (
    ConflictError,
    InvalidSlugError,
    ParameterValidationError,
    ValidationError,
)
from recteon.models import (
    CreateEntryResponse,
    Entry,
    EntryTeamShare,
    File,
    FileResponse,
    Team,
    TeamRef,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.file_service import (
    parse_expires_in,
)
from recteon.services.origin_service import (
    hydrate_credential,
    record_audit_event,
    resolve_effective_credential_defaults,
    resolve_effective_is_public,
    sanitize_declared_context,
    touch_credential_usage,
)
from recteon.services.team_membership import (
    team_membership_exists,
)

from .helpers import (
    SLUG_PATTERN,
    _fallback_credential,
    _files_of_entry_query,
    _resolve_primary_file_flags,
    validate_unique_entry_file_paths,
)


def _compute_create_idempotency_fingerprint(
    *,
    summary: str,
    explicit_slug: str | None,
    tags: list[str] | None,
    is_public: bool,
    team_ids: list[int],
    primary_path: str | None,
    expires_in: str | None,
    files_info: list[dict[str, Any]],
) -> str:
    """Compute canonical SHA-256 fingerprint for create_entry idempotency validation."""
    canonical_files = sorted(
        [
            [
                fi.get("path") or fi["filename"],
                fi["filename"],
                hashlib.sha256(fi.get("content_bytes", b"")).hexdigest(),
                bool(fi.get("is_primary", False)),
            ]
            for fi in files_info
        ]
    )
    payload = {
        "summary": summary.strip(),
        "slug": explicit_slug,
        "tags": sorted(tags or []),
        "is_public": bool(is_public),
        "team_ids": sorted(team_ids),
        "primary_path": primary_path,
        "expires_in": (expires_in or "").strip() or None,
        "files": canonical_files,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class EntryCreateMixin:
    """Mixin implementing entry creation and idempotency handling."""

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

        explicit_slug = slug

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

        idem_fingerprint: str | None = None
        if idempotency_key:
            idem_fingerprint = _compute_create_idempotency_fingerprint(
                summary=summary,
                explicit_slug=explicit_slug,
                tags=tags,
                is_public=is_public,
                team_ids=resolved_team_ids,
                primary_path=primary_path,
                expires_in=expires_in,
                files_info=files_info,
            )
            existing = self._find_by_idempotency_key(
                idempotency_key,
                effective_user_id=effective_user_id,
                expected_fingerprint=idem_fingerprint,
                expected_summary=summary.strip(),
                expected_is_public=is_public,
                expected_files_info=files_info,
            )
            if existing is not None:
                return existing, True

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
            idempotency_fingerprint=idem_fingerprint,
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
                            sha256=self.storage.compute_sha256(content),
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
                            sha256=f.sha256,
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
                existing = self._find_by_idempotency_key(
                    idempotency_key,
                    effective_user_id=effective_user_id,
                    expected_fingerprint=idem_fingerprint,
                    expected_summary=summary.strip(),
                    expected_is_public=is_public,
                    expected_files_info=files_info,
                )
                if existing is not None:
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


    def _find_by_idempotency_key(
        self,
        key: str,
        *,
        effective_user_id: int | None = None,
        expected_fingerprint: str | None = None,
        expected_summary: str | None = None,
        expected_is_public: bool | None = None,
        expected_files_info: list[dict[str, Any]] | None = None,
    ) -> CreateEntryResponse | None:
        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.idempotency_key == key)).first()
            if not entry:
                return None
            if entry.owner_id != effective_user_id:
                raise ConflictError("idempotency_key already used by another user")
            files = session.exec(_files_of_entry_query(entry.id)).all()
            if expected_fingerprint is not None:
                if entry.idempotency_fingerprint is not None:
                    if entry.idempotency_fingerprint != expected_fingerprint:
                        raise ConflictError(
                            "idempotency_key already used with different request payload"
                        )
                else:
                    # Legacy row created before idempotency_fingerprint existed:
                    # verify core invariants (summary, visibility, file list) without destructive migration.
                    if expected_summary is not None and entry.summary != expected_summary:
                        raise ConflictError(
                            "idempotency_key already used with different request payload"
                        )
                    if expected_is_public is not None and bool(entry.is_public) != bool(expected_is_public):
                        raise ConflictError(
                            "idempotency_key already used with different request payload"
                        )
                    if expected_files_info is not None:
                        existing_sig = sorted((f.path or f.filename, f.filename) for f in files)
                        incoming_sig = sorted(
                            (fi.get("path") or fi["filename"], fi["filename"])
                            for fi in expected_files_info
                        )
                        if existing_sig != incoming_sig:
                            raise ConflictError(
                                "idempotency_key already used with different request payload"
                            )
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
                    sha256=f.sha256,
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
