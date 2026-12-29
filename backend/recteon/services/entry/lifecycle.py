"""Entry update, deletion, tombstone handling, read cleanup, and FTS indexing."""

# contract: G11-C5
# contract: G12-C1

from __future__ import annotations

import contextlib
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, select

from recteon.database import FTS_CONTENT_MAX_PER_ENTRY, FTS_CONTENT_TRUNCATE
from recteon.exceptions import (
    ConflictError,
    NotFoundError,
    ParameterValidationError,
    PayloadTooLargeError,
)
from recteon.models import (
    Entry,
    EntryResponse,
    EntryStar,
    EntryStatus,
    EntryTeamShare,
    EntryTombstone,
    File,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.file_service import (
    parse_expires_in,
    scan_directory,
)
from recteon.services.origin_service import (
    hydrate_credential,
    record_audit_event,
    sanitize_declared_context,
    touch_credential_usage,
)
from recteon.services.team_membership import (
    entry_team_ids,
    visible_entry_team_refs,
)

from .helpers import (
    _fallback_credential,
    _files_of_entry_query,
    logger,
    validate_unique_entry_file_paths,
)

_ENTRY_APPEND_LOCK = threading.RLock()


class EntryLifecycleMixin:
    """Mixin implementing entry update, delete, tombstone, and FTS operations."""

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
        has_file_appends = bool(add_files) or bool(add_dirs)
        lock_ctx = _ENTRY_APPEND_LOCK if has_file_appends else contextlib.nullcontext()

        with lock_ctx, Session(self.engine) as session:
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

            # G12-C1: Block appending files to ARCHIVED or expired entries.
            if has_file_appends:
                if entry.status == EntryStatus.ARCHIVED:
                    raise ConflictError(f"Cannot append files to archived entry: {slug}")
                if entry.expires_at is not None:
                    exp = (
                        entry.expires_at.replace(tzinfo=timezone.utc)
                        if entry.expires_at.tzinfo is None
                        else entry.expires_at
                    )
                    if exp <= datetime.now(timezone.utc):
                        raise ConflictError(f"Cannot append files to expired entry: {slug}")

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

            # Pre-collect files to add and validate per-entry + tenant limits before mutating disk/DB
            pending_add_infos = self._collect_files(add_files or [], add_dirs or [])
            primary_count = sum(1 for fd in (add_files or []) if fd.get("is_primary"))
            if primary_count > 1:
                raise ParameterValidationError("At most one file can be marked as primary")
            processed_add_files = [
                fi for fi in (self._process_file_input(fd) for fd in (add_files or [])) if fi
            ]
            processed_add_dirs_files: list[dict[str, Any]] = []
            if add_dirs:
                for dd in add_dirs:
                    scanned = scan_directory(
                        dd["path"],
                        allowed_dirs=self.config.allowed_dirs,
                        ignored_dirs=self.config.ignored_dirs,
                    )
                    for sf in scanned:
                        content = Path(sf.local_path).read_bytes()
                        processed_add_dirs_files.append(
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

            all_new_files = processed_add_files + processed_add_dirs_files
            removed_records: list[File] = []
            removed_ids_set: set[int] = set()
            removed_count = 0
            removed_bytes = 0
            if remove_file_ids:
                for fid in remove_file_ids:
                    fr = session.exec(
                        select(File).where(File.id == fid, File.entry_id == entry_id)
                    ).first()
                    if fr and fr.id not in removed_ids_set:
                        removed_ids_set.add(fr.id)
                        removed_records.append(fr)
                        removed_count += 1
                        removed_bytes += fr.size or 0

            if all_new_files or pending_add_infos:
                for fi in all_new_files:
                    if fi.get("size", 0) > self.config.limits.max_file_size:
                        raise PayloadTooLargeError(
                            f"File too large: {fi['filename']} ({fi['size']} > {self.config.limits.max_file_size})",
                            limit_type="max_file_size",
                            max_bytes=self.config.limits.max_file_size,
                            actual_bytes=fi["size"],
                        )

                existing_files = session.exec(
                    select(File).where(File.entry_id == entry_id)
                ).all()
                remaining_files = [f for f in existing_files if f.id not in removed_ids_set]
                remaining_count = len(remaining_files)
                remaining_bytes = sum(f.size or 0 for f in remaining_files)
                added_bytes_total = sum(f.get("size", 0) for f in all_new_files)

                # G12-C1: Enforce per-entry file count and total size limits before any disk/DB write.
                new_total_files = remaining_count + len(all_new_files)
                if new_total_files > self.config.limits.max_entry_files:
                    raise PayloadTooLargeError(
                        f"Too many files: {new_total_files} > {self.config.limits.max_entry_files}",
                        limit_type="max_entry_files",
                        max_bytes=self.config.limits.max_entry_files,
                        actual_bytes=new_total_files,
                    )
                new_total_bytes = remaining_bytes + added_bytes_total
                if new_total_bytes > self.config.limits.max_entry_size:
                    raise PayloadTooLargeError(
                        f"Entry total size exceeded: {new_total_bytes} > {self.config.limits.max_entry_size}",
                        limit_type="max_entry_size",
                        max_bytes=self.config.limits.max_entry_size,
                        actual_bytes=new_total_bytes,
                    )

                # Validate unique and anti-traversal paths BEFORE deleting or writing any disk files.
                existing_eff_paths = [f.path or f.filename for f in remaining_files]
                validate_unique_entry_file_paths(
                    all_new_files, existing_paths=existing_eff_paths
                )

                if entry.owner_id is not None and not is_api_key_auth:
                    self._validate_user_quota(
                        user_id=entry.owner_id,
                        added_entries=0,
                        added_files=len(all_new_files) - removed_count,
                        added_bytes=added_bytes_total - removed_bytes,
                        session=session,
                    )

            # Remove files (DB records + disk)
            if removed_records:
                for file_record in removed_records:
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

            # Track every newly written disk file for atomic rollback on any mid-batch error.
            written_disk_paths: list[Path] = []
            added_file_paths: list[str] = []
            entry_dir = self.storage.get_entry_data_dir(entry_id) if all_new_files else None

            try:
                # Add new files (preserve existing is_primary unless a new file explicitly sets is_primary=True)
                if processed_add_files:
                    session.flush()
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

                        disk_path = self.storage.write_file(
                            entry_id=entry_id,
                            filename=filename,
                            content=content,
                            file_path=file_path,
                        )
                        written_disk_paths.append(Path(disk_path))
                        added_file_paths.append(file_path or filename)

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
                if processed_add_dirs_files:
                    for file_info in processed_add_dirs_files:
                        content = file_info.get("content_bytes", b"")
                        file_path = file_info.get("path")
                        filename = file_info["filename"]
                        disk_path = self.storage.write_file(
                            entry_id=entry_id,
                            filename=filename,
                            content=content,
                            file_path=file_path,
                        )
                        written_disk_paths.append(Path(disk_path))
                        added_file_paths.append(file_path or filename)

                        file_record = File(
                            entry_id=entry_id,
                            path=file_path or filename,
                            filename=filename,
                            language=file_info.get("language"),
                            is_binary=file_info.get("is_binary", False),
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
                    if isinstance(safe_declared, dict)
                    and isinstance(safe_declared.get("client_ref"), str)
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
                if added_file_paths:
                    diff_summary["files_added"] = len(added_file_paths)
                    diff_summary["added_paths"] = added_file_paths[:50]
                if removed_count:
                    diff_summary["files_removed"] = removed_count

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
            except Exception:
                # Roll back every newly written disk file and empty subdir created in this batch.
                for wp in written_disk_paths:
                    with contextlib.suppress(OSError):
                        wp.unlink(missing_ok=True)
                    if entry_dir is not None:
                        parent = wp.parent
                        while parent != entry_dir and entry_dir in parent.parents:
                            try:
                                parent.rmdir()
                            except OSError:
                                break
                            parent = parent.parent
                session.rollback()
                raise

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
