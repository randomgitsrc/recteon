"""Idempotency fingerprint computation and legacy row verification for entry creation."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlmodel import Session, select

from recteon.exceptions import ConflictError
from recteon.models import Entry, EntryTeamShare, File


def compute_create_idempotency_fingerprint(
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
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def verify_legacy_idempotency_match(
    *,
    session: Session,
    storage: Any,
    entry: Entry,
    files: list[File],
    expected_summary: str | None,
    expected_explicit_slug: str | None,
    expected_tags: list[str] | None,
    expected_is_public: bool | None,
    expected_team_ids: list[int] | None,
    expected_files_info: list[dict[str, Any]] | None,
) -> None:
    """Verify legacy rows (idempotency_fingerprint IS NULL) against metadata and raw file bytes.

    Fails closed with ConflictError (409) if any business metadata or file hash differs,
    or if a legacy file has sha256=None and cannot be read from storage for verification.
    """
    if expected_summary is not None and entry.summary != expected_summary:
        raise ConflictError("idempotency_key already used with different request payload")
    if expected_explicit_slug is not None and entry.slug != expected_explicit_slug:
        raise ConflictError("idempotency_key already used with different request payload")
    if expected_is_public is not None and bool(entry.is_public) != bool(expected_is_public):
        raise ConflictError("idempotency_key already used with different request payload")
    if expected_tags is not None and sorted(entry.tags or []) != sorted(expected_tags):
        raise ConflictError("idempotency_key already used with different request payload")
    if expected_team_ids is not None:
        share_rows = session.exec(
            select(EntryTeamShare.team_id).where(EntryTeamShare.entry_id == entry.id)
        ).all()
        existing_tids = sorted(set(share_rows))
        if not existing_tids and entry.team_id is not None:
            existing_tids = [entry.team_id]
        if existing_tids != sorted(set(expected_team_ids)):
            raise ConflictError("idempotency_key already used with different request payload")
    if expected_files_info is not None:
        existing_sig: list[tuple[str, str, bool, str]] = []
        for f in files:
            file_sha = f.sha256
            if file_sha is None:
                try:
                    raw_bytes = storage.read_file(
                        entry_id=entry.id,
                        filename=f.filename,
                        file_path=f.path,
                    )
                    file_sha = storage.compute_sha256(raw_bytes)
                except Exception as exc:
                    raise ConflictError(
                        "idempotency_key matches a legacy entry whose file bytes cannot be "
                        "verified; please use a new idempotency_key"
                    ) from exc
            existing_sig.append((f.path or f.filename, f.filename, bool(f.is_primary), file_sha))
        existing_sig.sort()
        incoming_sig = sorted(
            (
                fi.get("path") or fi["filename"],
                fi["filename"],
                bool(fi.get("is_primary", False)),
                hashlib.sha256(fi.get("content_bytes", b"")).hexdigest(),
            )
            for fi in expected_files_info
        )
        if existing_sig != incoming_sig:
            raise ConflictError("idempotency_key already used with different request payload")
