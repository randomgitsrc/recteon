"""Shared single-transaction atomic file-append core for EntryService and UploadSessionService."""

# contract: G13-W1

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from recteon.exceptions import ConflictError
from recteon.models import (
    Entry,
    EntryStatus,
    File,
    UploadSession,
    UploadSessionIdempotency,
    UploadSessionStatus,
)
from recteon.services.entry.helpers import (
    validate_entry_append_limits,
)

# Shared lock serializing concurrent file-append mutations and quota checks
# across both EntryService.update_entry and UploadSessionService.upload_files.
_ENTRY_APPEND_LOCK = threading.RLock()


def begin_immediate_write(session: Session, *, max_retries: int = 3) -> None:
    """Acquire SQLite's RESERVED write lock immediately before reading mutable state.

    SQLAlchemy's default pysqlite transaction is DEFERRED, which lets multiple
    Uvicorn worker processes read the same pre-write snapshot concurrently before
    upgrading to a write lock. Calling ``BEGIN IMMEDIATE`` on a fresh session
    serializes cross-process read-check-write transactions via SQLite's native
    ``busy_timeout``.
    """
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "sqlite":
        return
    conn = session.connection()
    raw = getattr(conn.connection, "dbapi_connection", None)
    if raw is not None and getattr(raw, "in_transaction", False):
        return
    for attempt in range(max_retries):
        try:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            return
        except OperationalError as exc:
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt + 1 < max_retries:
                time.sleep(0.05 * (attempt + 1))
                continue
            raise


def ensure_entry_appendable(entry: Entry, slug: str) -> None:
    """Reject appending files to archived or expired entries with 409 Conflict."""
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


def ensure_no_append_path_conflicts(
    *,
    new_files: list[dict[str, Any]],
    existing_files: list[File],
) -> None:
    """Reject appending files whose normalized target path collides with existing entry files (409)."""
    existing_paths: set[str] = set()
    for ef in existing_files:
        eff = (ef.path or ef.filename).strip().replace("\\", "/").lstrip("/")
        if eff:
            existing_paths.add(eff)
    for fi in new_files:
        eff = (fi.get("path") or fi["filename"]).strip().replace("\\", "/").lstrip("/")
        if eff in existing_paths:
            raise ConflictError(f"File path already exists in entry: '{eff}'")
        for other in existing_paths:
            if eff.startswith(other + "/") or other.startswith(eff + "/"):
                raise ConflictError(
                    f"Conflicting file and directory path in entry: '{other}' conflicts with '{eff}'"
                )


def append_files_in_session(
    *,
    session: Session,
    entry: Entry,
    processed_add_files: list[dict[str, Any]],
    processed_add_dirs_files: list[dict[str, Any]] | None = None,
    removed_ids_set: set[int] | None = None,
    removed_count: int = 0,
    removed_bytes: int = 0,
    storage: Any,
    limits: Any,
    validate_user_quota_fn: Callable[..., None],
    is_api_key_auth: bool = False,
    allow_primary_override: bool = True,
    auto_primary_if_empty: bool = True,
    written_disk_paths: list[Path] | None = None,
) -> tuple[list[dict[str, Any]], list[Path]]:
    """Validate limits/quotas, write files to disk, and add File rows in an active DB session.

    Does NOT commit the session. Caller must wrap in try/except and invoke
    ``rollback_written_files(written_disk_paths, entry_dir)`` + ``session.rollback()``
    on any error.
    """
    entry_id = entry.id
    dir_files = processed_add_dirs_files or []
    all_new_files = list(processed_add_files) + list(dir_files)
    if not all_new_files:
        return [], []

    rm_ids = removed_ids_set or set()
    existing_files = session.exec(select(File).where(File.entry_id == entry_id)).all()
    added_bytes_total, _ = validate_entry_append_limits(
        all_new_files=all_new_files,
        existing_files=existing_files,
        removed_ids_set=rm_ids,
        limits=limits,
    )
    if entry.owner_id is not None and not is_api_key_auth:
        validate_user_quota_fn(
            user_id=entry.owner_id,
            added_entries=0,
            added_files=len(all_new_files) - removed_count,
            added_bytes=added_bytes_total - removed_bytes,
            session=session,
        )

    remaining_existing = [f for f in existing_files if f.id not in rm_ids]
    existing_has_primary = any(bool(f.is_primary) for f in remaining_existing)

    explicit_primary = (
        any(bool(fi.get("is_primary")) for fi in processed_add_files)
        if allow_primary_override
        else False
    )

    if written_disk_paths is None:
        written_disk_paths = []
    added_descriptors: list[dict[str, Any]] = []

    if processed_add_files:
        session.flush()
        if explicit_primary:
            for existing_file in session.exec(
                select(File).where(File.entry_id == entry_id, File.is_primary.is_(True))
            ).all():
                existing_file.is_primary = False
                session.add(existing_file)

        for idx, file_info in enumerate(processed_add_files):
            content = file_info.get("content_bytes", b"")
            file_path = file_info.get("path")
            filename = file_info["filename"]
            is_binary = file_info.get("is_binary", False)
            lang = file_info.get("language")

            if allow_primary_override:
                mark_primary = bool(file_info.get("is_primary", False))
            else:
                mark_primary = False

            if auto_primary_if_empty and not existing_has_primary and not explicit_primary and idx == 0:
                mark_primary = True

            disk_path = storage.write_file(
                entry_id=entry_id,
                filename=filename,
                content=content,
                file_path=file_path,
            )
            written_disk_paths.append(Path(disk_path))
            sha256_hex = storage.compute_sha256(content)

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
                is_primary=mark_primary,
                size=len(content),
                sha256=sha256_hex,
                line_count=line_count,
            )
            session.add(file_record)
            added_descriptors.append(
                {
                    "path": file_path or filename,
                    "filename": filename,
                    "size": len(content),
                    "sha256": sha256_hex,
                }
            )

    if dir_files:
        for file_info in dir_files:
            content = file_info.get("content_bytes", b"")
            file_path = file_info.get("path")
            filename = file_info["filename"]
            disk_path = storage.write_file(
                entry_id=entry_id,
                filename=filename,
                content=content,
                file_path=file_path,
            )
            written_disk_paths.append(Path(disk_path))
            sha256_hex = storage.compute_sha256(content)

            file_record = File(
                entry_id=entry_id,
                path=file_path or filename,
                filename=filename,
                language=file_info.get("language"),
                is_binary=file_info.get("is_binary", False),
                size=len(content),
                sha256=sha256_hex,
            )
            session.add(file_record)
            added_descriptors.append(
                {
                    "path": file_path or filename,
                    "filename": filename,
                    "size": len(content),
                    "sha256": sha256_hex,
                }
            )

    return added_descriptors, written_disk_paths


def cleanup_entry_upload_sessions(session: Session, entry_id: int) -> None:
    """Remove all upload sessions and idempotency rows linked to an entry being deleted."""
    sessions = session.exec(
        select(UploadSession).where(UploadSession.entry_id == entry_id)
    ).all()
    if not sessions:
        return
    session_ids = [s.id for s in sessions if s.id is not None]
    if session_ids:
        idem_rows = session.exec(
            select(UploadSessionIdempotency).where(
                UploadSessionIdempotency.session_id.in_(session_ids)
            )
        ).all()
        for row in idem_rows:
            session.delete(row)
    for us in sessions:
        session.delete(us)


def revoke_entry_upload_sessions(session: Session, entry_id: int) -> int:
    """Revoke all active upload sessions for an entry inside the caller's transaction."""
    now = datetime.now(timezone.utc)
    active_sessions = session.exec(
        select(UploadSession).where(
            UploadSession.entry_id == entry_id,
            UploadSession.status == UploadSessionStatus.ACTIVE.value,
        )
    ).all()
    for us in active_sessions:
        us.status = UploadSessionStatus.REVOKED.value
        us.revoked_at = now
        session.add(us)
    return len(active_sessions)
