"""Shared constants, visibility expressions, and file-path helpers for EntryService."""

# contract: G11-C5

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy import exists, func, or_
from sqlmodel import Session, select

from recteon.exceptions import (
    ForbiddenPathError,
    ParameterValidationError,
)
from recteon.models import (
    Entry,
    EntryTeamShare,
    File,
    Team,
    TeamMember,
    User,
)
from recteon.security.access_decision import decide
from recteon.security.credential import SESSION_FULL_SCOPES, Credential, CredentialKind
from recteon.security.resource_policy import Resource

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


def validate_entry_append_limits(
    *,
    all_new_files: list[dict[str, Any]],
    existing_files: list[File],
    removed_ids_set: set[int],
    limits: Any,
) -> tuple[int, int]:
    """Validate per-file, per-entry count/size limits, and unique anti-traversal paths.

    Returns ``(added_bytes_total, removed_count)`` for downstream tenant quota checks.
    """
    from recteon.exceptions import PayloadTooLargeError

    for fi in all_new_files:
        if fi.get("size", 0) > limits.max_file_size:
            raise PayloadTooLargeError(
                f"File too large: {fi['filename']} ({fi['size']} > {limits.max_file_size})",
                limit_type="max_file_size",
                max_bytes=limits.max_file_size,
                actual_bytes=fi["size"],
            )

    remaining_files = [f for f in existing_files if f.id not in removed_ids_set]
    remaining_count = len(remaining_files)
    remaining_bytes = sum(f.size or 0 for f in remaining_files)
    added_bytes_total = sum(f.get("size", 0) for f in all_new_files)

    new_total_files = remaining_count + len(all_new_files)
    if new_total_files > limits.max_entry_files:
        raise PayloadTooLargeError(
            f"Too many files: {new_total_files} > {limits.max_entry_files}",
            limit_type="max_entry_files",
            max_bytes=limits.max_entry_files,
            actual_bytes=new_total_files,
        )
    new_total_bytes = remaining_bytes + added_bytes_total
    if new_total_bytes > limits.max_entry_size:
        raise PayloadTooLargeError(
            f"Entry total size exceeded: {new_total_bytes} > {limits.max_entry_size}",
            limit_type="max_entry_size",
            max_bytes=limits.max_entry_size,
            actual_bytes=new_total_bytes,
        )

    existing_eff_paths = [f.path or f.filename for f in remaining_files]
    validate_unique_entry_file_paths(all_new_files, existing_paths=existing_eff_paths)
    return added_bytes_total, len(existing_files) - remaining_count


def rollback_written_files(written_disk_paths: list[Path], entry_dir: Path | None) -> None:
    """Best-effort unlink of newly written files and any empty parent dirs created in-batch."""
    import contextlib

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
