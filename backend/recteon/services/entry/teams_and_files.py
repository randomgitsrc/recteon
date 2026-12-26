"""Entry file processing, limits, user quotas, and team resolution/removal."""

# contract: G11-C5

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, select

from recteon.exceptions import (
    NotFoundError,
    ParameterValidationError,
    PayloadTooLargeError,
)
from recteon.language import detect_language, is_binary_content
from recteon.models import (
    Entry,
    EntryStatus,
    EntryTeamShare,
    File,
    Team,
    TeamRef,
    User,
    UserQuotaResponse,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import ResourceKind
from recteon.services.file_service import (
    decode_base64_content,
    scan_directory,
    validate_local_path,
)
from recteon.services.origin_service import (
    hydrate_credential,
    record_audit_event,
)
from recteon.services.team_membership import (
    entry_team_ids,
    sync_entry_primary_team_id,
    team_membership_exists,
)

from .helpers import (
    _fallback_credential,
    normalize_entry_file_identity,
)


class EntryTeamsAndFilesMixin:
    """Mixin implementing file collection, quotas/limits, and team resolution."""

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
