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
    ValidationError,
)
from recteon.language import detect_language, is_binary_content
from recteon.models import (
    Entry,
    EntryResponse,
    EntryStatus,
    EntryTeamShare,
    File,
    FileResponse,
    Team,
    TeamRef,
    User,
    UserQuotaResponse,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.file_service import decode_base64_content, scan_directory, validate_local_path
from recteon.services.origin_service import (
    hydrate_credential,
    record_audit_event,
    sanitize_declared_context,
    touch_credential_usage,
)
from recteon.services.star_service import find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
    entry_team_ids,
    sync_entry_primary_team_id,
    team_membership_exists,
    visible_entry_team_refs,
)

from .append_core import (
    _ENTRY_APPEND_LOCK,
    append_files_in_session,
    begin_immediate_write,
    ensure_entry_appendable,
    ensure_no_append_path_conflicts,
)
from .helpers import (
    _clean_relative_segments,
    _fallback_credential,
    _files_of_entry_query,
    normalize_entry_file_identity,
    rollback_written_files,
    validate_unique_entry_file_paths,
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

    def get_user_quota(self, user_id: int, session: Session | None = None) -> UserQuotaResponse:
        """Compute active entry count, file count, and storage bytes for a user."""
        def _query(sess: Session) -> UserQuotaResponse:
            used_entries = sess.exec(
                select(func.count(Entry.id)).where(Entry.owner_id == user_id, Entry.status != EntryStatus.ARCHIVED)
            ).one()
            row = sess.exec(
                select(func.count(File.id), func.coalesce(func.sum(File.size), 0))
                .select_from(File).join(Entry, File.entry_id == Entry.id)
                .where(Entry.owner_id == user_id, Entry.status != EntryStatus.ARCHIVED)
            ).one()
            return UserQuotaResponse(
                used_entries=int(used_entries or 0),
                max_entries=self.config.limits.max_user_entries,
                used_files=int(row[0] or 0),
                max_files=self.config.limits.max_user_files,
                used_storage_bytes=int(row[1] or 0),
                max_storage_bytes=self.config.limits.max_user_storage_bytes,
            )

        if session is not None:
            return _query(session)
        with Session(self.engine) as sess:
            return _query(sess)

    def _validate_user_quota(
        self, user_id: int, added_entries: int = 0, added_files: int = 0,
        added_bytes: int = 0, session: Session | None = None,
    ) -> None:
        """Enforce per-user tenant quotas on entries, files, and total storage bytes."""
        quota = self.get_user_quota(user_id, session=session)
        checks = (
            (quota.max_entries, added_entries, quota.used_entries, "User entry quota exceeded", "user_entries"),
            (quota.max_files, added_files, quota.used_files, "User file quota exceeded", "user_files"),
            (quota.max_storage_bytes, added_bytes, quota.used_storage_bytes, "User storage quota exceeded", "user_storage_bytes"),
        )
        for max_val, added, used, label, limit_type in checks:
            if max_val > 0 and added > 0 and used + added > max_val:
                raise PayloadTooLargeError(
                    f"{label}: {used + added} > {max_val}",
                    limit_type=limit_type, max_bytes=max_val, actual_bytes=used + added,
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

    def _resolve_copy_files_from(
        self,
        *,
        session: Session,
        source_slug: str,
        requested_files: list[str] | None,
        override_paths: set[str] | None = None,
        effective_user_id: int | None,
        is_admin: bool = False,
        is_api_key_auth: bool = False,
        credential: Credential | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        """Resolve server-side zero-copy files from ``source_slug`` (G15-T103).

        Enforces read auth (404 anti-enumeration), exact path or unambiguous basename
        matching, duplicate/override checks, and raw-byte storage reads.
        """
        cleaned_slug = (source_slug or "").strip()
        if not cleaned_slug:
            raise ValidationError("copy_files_from.source_slug must not be empty")

        source_entry = session.exec(select(Entry).where(Entry.slug == cleaned_slug)).first()
        if source_entry is None or source_entry.id is None:
            raise NotFoundError(f"Entry not found: {cleaned_slug}")

        if not is_api_key_auth:
            resolved_cred = credential if credential is not None else _fallback_credential(session, effective_user_id, is_admin=is_admin)
            if resolved_cred is not None:
                hydrate_credential(session, resolved_cred)
            is_team_member = entry_has_team_member(session, effective_user_id, source_entry.id, source_entry.team_id) if effective_user_id is not None else False
            is_team_owner = entry_has_team_owner(session, effective_user_id, source_entry.id, source_entry.team_id) if effective_user_id is not None else False
            has_live_star = (
                find_live_star(session, source_entry.id, effective_user_id) is not None
                if source_entry.status == EntryStatus.ARCHIVED and effective_user_id is not None
                else False
            )
            resource = Resource.for_entry(
                source_entry, is_team_member=is_team_member, is_team_owner=is_team_owner, has_live_star=has_live_star
            )
            decision = decide(resolved_cred, "read", resource)
            if not decision.allow:
                raise NotFoundError(f"Entry not found: {cleaned_slug}")

        source_files = list(session.exec(_files_of_entry_query(source_entry.id)).all())

        def _norm_eff(file_obj: File) -> str:
            raw = file_obj.path or file_obj.filename
            segs = _clean_relative_segments(raw, field_name="path")
            return "/".join(segs) if segs else file_obj.filename

        override_set = set(override_paths or ())
        selected_files: list[File] = []

        if requested_files is None:
            for sf in source_files:
                if _norm_eff(sf) in override_set:
                    continue
                selected_files.append(sf)
        else:
            if not requested_files:
                raise ValidationError(
                    "copy_files_from.files must be omitted or contain at least one file"
                )
            by_eff: dict[str, File] = {}
            by_basename: dict[str, list[File]] = {}
            for sf in source_files:
                eff = _norm_eff(sf)
                by_eff[eff] = sf
                by_basename.setdefault(sf.filename, []).append(sf)

            selected_eff_paths: set[str] = set()
            for raw_req in requested_files:
                if not isinstance(raw_req, str) or not raw_req.strip():
                    raise ValidationError("copy_files_from.files entries must be non-empty strings")
                segs = _clean_relative_segments(raw_req, field_name="copy_files_from.files")
                if not segs:
                    raise ValidationError(f"Invalid file reference in copy_files_from: {raw_req!r}")
                norm_req = "/".join(segs)

                matched: File | None = by_eff.get(norm_req)
                if matched is None and len(segs) == 1:
                    candidates = by_basename.get(norm_req, [])
                    if len(candidates) == 1:
                        matched = candidates[0]
                    elif len(candidates) > 1:
                        raise ValidationError(
                            f"Ambiguous file reference in copy_files_from: {raw_req!r}"
                        )
                if matched is None:
                    raise ValidationError(
                        f"File not found in source entry '{cleaned_slug}': {raw_req!r}"
                    )

                matched_eff = _norm_eff(matched)
                if matched_eff in selected_eff_paths:
                    raise ValidationError(
                        f"Duplicate file path in copy_files_from: '{matched_eff}'"
                    )
                if matched_eff in override_set:
                    raise ValidationError(
                        f"File path in copy_files_from collides with uploaded file: '{matched_eff}'"
                    )
                selected_eff_paths.add(matched_eff)
                selected_files.append(matched)

        copied_infos: list[dict[str, Any]] = []
        for sf in selected_files:
            try:
                raw_bytes = self.storage.read_file(
                    entry_id=source_entry.id,
                    filename=sf.filename,
                    file_path=sf.path,
                )
            except (FileNotFoundError, OSError) as exc:
                raise NotFoundError(
                    f"Source file missing from storage: '{sf.path or sf.filename}'"
                ) from exc

            copied_infos.append(
                {
                    "path": sf.path,
                    "filename": sf.filename,
                    "content_bytes": raw_bytes,
                    "language": sf.language,
                    "is_binary": bool(sf.is_binary),
                    "is_primary": False,
                    "size": len(raw_bytes),
                    "copied_from_slug": source_entry.slug,
                }
            )

        return copied_infos, source_entry.slug

    def append_entry_files(
        self,
        *,
        slug: str,
        add_files: list[dict[str, Any]] | None = None,
        copy_files_from: dict[str, Any] | None = None,
        current_user_id: int | None = None,
        is_admin: bool = False,
        is_api_key_auth: bool = False,
        credential: Credential | None = None,
        declared_context: dict[str, Any] | None = None,
        mcp_tool_name: str | None = None,
        request_id: str | None = None,
    ) -> EntryResponse:
        """Atomically append uploaded/inline files and/or server-side copied files (G15-T103)."""
        effective_user_id = credential.user_id if credential is not None else current_user_id
        from pathlib import Path

        with _ENTRY_APPEND_LOCK, Session(self.engine) as session:
            begin_immediate_write(session)
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry or entry.id is None:
                raise NotFoundError(f"Entry not found: {slug}")

            resolved_cred = (
                credential
                if credential is not None
                else _fallback_credential(session, effective_user_id, is_admin=is_admin)
            )
            hydrate_credential(session, resolved_cred)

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
                        diff_summary={"attempted_action": "append_files", "reason": decision.reason},
                    )
                    session.commit()
                raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            ensure_entry_appendable(entry, slug)

            primary_count = sum(1 for fd in (add_files or []) if fd.get("is_primary"))
            if primary_count > 1:
                raise ParameterValidationError("At most one file can be marked as primary")
            processed_add_files = [
                fi for fi in (self._process_file_input(fd) for fd in (add_files or [])) if fi
            ]

            copied_from_slug: str | None = None
            copied_infos: list[dict[str, Any]] = []
            if copy_files_from is not None:
                inline_eff_paths = {
                    (fi.get("path") or fi["filename"]).strip().replace("\\", "/").lstrip("/")
                    for fi in processed_add_files
                }
                copied_infos, copied_from_slug = self._resolve_copy_files_from(
                    session=session,
                    source_slug=str(copy_files_from.get("source_slug") or ""),
                    requested_files=copy_files_from.get("files"),
                    override_paths=inline_eff_paths,
                    effective_user_id=effective_user_id,
                    is_admin=is_admin,
                    is_api_key_auth=is_api_key_auth,
                    credential=resolved_cred,
                )

            all_new_files = processed_add_files + copied_infos
            if not all_new_files:
                raise ValidationError("At least one file or copy_files_from source file is required")
            validate_unique_entry_file_paths(all_new_files)
            existing_files = list(session.exec(select(File).where(File.entry_id == entry.id)).all())
            ensure_no_append_path_conflicts(new_files=all_new_files, existing_files=existing_files)

            written_disk_paths: list[Path] = []
            entry_dir = self.storage.get_entry_data_dir(entry.id)
            try:
                added_descriptors, written_disk_paths = append_files_in_session(
                    session=session,
                    entry=entry,
                    processed_add_files=all_new_files,
                    storage=self.storage,
                    limits=self.config.limits,
                    validate_user_quota_fn=self._validate_user_quota,
                    is_api_key_auth=is_api_key_auth,
                    allow_primary_override=True,
                    auto_primary_if_empty=True,
                    written_disk_paths=written_disk_paths,
                )

                entry.updated_at = datetime.now(timezone.utc)
                if resolved_cred is not None:
                    entry.updated_by_auth_type = resolved_cred.effective_auth_type
                    entry.updated_by_credential_id = resolved_cred.effective_credential_id
                    entry.updated_by_snapshot = resolved_cred.build_origin_snapshot()
                safe_declared = sanitize_declared_context(declared_context)
                declared_session_ref = (
                    safe_declared.get("client_ref")
                    if isinstance(safe_declared, dict)
                    and isinstance(safe_declared.get("client_ref"), str)
                    else None
                )
                if safe_declared is not None:
                    entry.declared_context = safe_declared
                session.add(entry)

                touch_credential_usage(
                    session,
                    resolved_cred,
                    mcp_tool_name=mcp_tool_name,
                )
                diff_summary: dict[str, Any] = {
                    "files_added": len(added_descriptors),
                    "added_files": [d["path"] for d in added_descriptors],
                    "added_file_count": len(added_descriptors),
                }
                if copied_from_slug is not None:
                    diff_summary["copied_from_slug"] = copied_from_slug
                    diff_summary["copied_file_count"] = len(copied_infos)

                record_audit_event(
                    session,
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action="update",
                    credential=resolved_cred,
                    mcp_tool_name=mcp_tool_name,
                    request_id=request_id,
                    declared_session_ref=declared_session_ref,
                    diff_summary=diff_summary,
                )
                session.commit()
            except Exception:
                rollback_written_files(written_disk_paths, entry_dir)
                session.rollback()
                raise

            entry_id = entry.id
            files = list(session.exec(_files_of_entry_query(entry_id)).all())
            username = self._resolve_username(session, entry.owner_id)
            team_refs = visible_entry_team_refs(
                session, entry, effective_user_id, is_global_api_key=is_api_key_auth
            )
            response = EntryResponse(
                id=entry.id,
                slug=entry.slug,
                summary=entry.summary,
                status=entry.status.value if hasattr(entry.status, "value") else str(entry.status),
                tags=entry.tags or [],
                files=[
                    FileResponse(
                        id=f.id, path=f.path, filename=f.filename, language=f.language,
                        is_binary=f.is_binary, is_primary=f.is_primary, size=f.size,
                        line_count=f.line_count, sha256=f.sha256,
                    )
                    for f in files
                ],
                is_public=entry.is_public,
                owner_id=entry.owner_id,
                username=username,
                team_id=entry.team_id,
                team=team_refs[0] if team_refs else None,
                teams=team_refs,
                expires_at=entry.expires_at,
                archived_at=entry.archived_at,
                created_at=entry.created_at,
                updated_at=entry.updated_at,
                added_file_count=len(all_new_files),
                added_files=[str(f.get("path") or f.get("filename") or "") for f in all_new_files],
            )

        self._update_fts_content(entry_id)
        return response
