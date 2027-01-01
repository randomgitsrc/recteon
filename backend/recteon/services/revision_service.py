"""Single atomic revision commit service for Recteon (G16 Phase A)."""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, select

from recteon.database import FTS_CONTENT_MAX_PER_ENTRY, FTS_CONTENT_TRUNCATE
from recteon.exceptions import (
    ConflictError,
    ForbiddenPathError,
    NotFoundError,
    ParameterValidationError,
    PayloadTooLargeError,
    RecteonError,
)
from recteon.models import (
    Entry,
    EntryAuditEvent,
    EntryBlob,
    EntryRevision,
    EntryStatus,
    File,
    RevisionIdempotencyReceipt,
    RevisionMember,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.entry.append_core import (
    _ENTRY_APPEND_LOCK,
    begin_immediate_write,
    ensure_entry_appendable,
)
from recteon.services.entry.helpers import _fallback_credential
from recteon.services.origin_service import (
    hydrate_credential,
    record_audit_event,
    sanitize_declared_context,
    touch_credential_usage,
)
from recteon.storage import (
    StagedBlob,
    StorageManager,
    cleanup_staged_blobs,
    write_file_atomic,
)
from recteon.text_utils import tokenize_for_fts

logger = logging.getLogger(__name__)

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class RevisionPreconditionRequiredError(RecteonError):
    """Required concurrency baseline (expected_version) was omitted (428)."""

    status_code = 428
    error_code = "PRECONDITION_REQUIRED"


class RevisionPreconditionFailedError(RecteonError):
    """If-Match ETag precondition failed (412)."""

    status_code = 412
    error_code = "PRECONDITION_FAILED"


@dataclass
class RevisionCommitRequest:
    """Parameters for a single atomic revision commit."""

    slug: str | None = None
    entry_id: int | None = None
    operation: str = "revision"
    upsert_files: list[dict[str, Any]] = field(default_factory=list)
    remove_paths: list[str] = field(default_factory=list)
    remove_file_ids: list[int] = field(default_factory=list)
    primary_path: str | None = None
    change_summary: str | None = None
    restored_from_version: int | None = None
    expected_version: int | None = None
    entry_uid: str | None = None
    audience_generation: int | None = None
    if_match: str | None = None
    require_baseline: bool = False
    pure_append: bool = False
    allow_primary_override: bool = True
    auto_primary_if_empty: bool = False
    idempotency_key: str | None = None
    actor_key: str | None = None
    credential: Credential | None = None
    current_user_id: int | None = None
    is_admin: bool = False
    is_api_key_auth: bool = False
    declared_context: dict[str, Any] | None = None
    mcp_tool_name: str | None = None
    request_id: str | None = None
    audit_action: str = "update"
    audit_actor_auth_type: str | None = None
    audit_actor_snapshot: dict[str, Any] | None = None
    audit_actor_credential_id: int | None = None
    audit_actor_user_id: int | None = None
    audit_diff_extra: dict[str, Any] | None = None
    skip_auth_check: bool = False
    skip_appendable_check: bool = False
    skip_fts_update: bool = False
    validate_user_quota_fn: Callable[..., None] | None = None
    extra_in_tx_fn: Callable[[Session, Entry, RevisionCommitResult], None] | None = None
    session: Session | None = None
    # Internal metadata mutations executed atomically with revision commit
    entry_update_fn: Callable[[Session, Entry], dict[str, Any]] | None = None


@dataclass
class RevisionCommitResult:
    """Result returned by RevisionService.commit_revision."""

    entry_id: int
    entry_uid: str
    slug: str
    version: int
    parent_version: int | None
    manifest_sha256: str
    primary_path: str | None
    status: str  # "committed" | "unchanged" | "replayed"
    added_descriptors: list[dict[str, Any]] = field(default_factory=list)
    removed_paths: list[str] = field(default_factory=list)
    files: list[File] = field(default_factory=list)
    is_replayed: bool = False
    receipt: dict[str, Any] = field(default_factory=dict)


@dataclass
class _MemberSpec:
    path: str
    filename: str
    language: str | None
    is_binary: bool
    is_primary: bool
    size: int
    sha256: str
    line_count: int | None
    mime_type: str | None
    staged: StagedBlob | None = None
    existing_blob_id: int | None = None
    existing_storage_key: str | None = None
    existing_file_id: int | None = None
    content_bytes: bytes | None = None
    is_new_or_changed: bool = False
    db_path: str | None = None


def canonicalize_member_path(raw: str | None, *, field_name: str = "path") -> str:
    """Validate and canonicalize a relative entry member path.

    Rejects empty paths, NUL bytes, absolute paths, Windows drive prefixes,
    and ``..`` traversal segments.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ParameterValidationError(f"Invalid empty {field_name}: {raw!r}")
    if "\x00" in raw:
        raise ParameterValidationError(f"Invalid NUL byte in {field_name}: {raw!r}")
    if raw.startswith("/") or raw.startswith("\\") or _WINDOWS_DRIVE_RE.match(raw):
        raise ForbiddenPathError(f"Absolute path not allowed in {field_name}: {raw!r}")

    normalized = raw.strip().replace("\\", "/")
    if normalized.startswith("/"):
        raise ForbiddenPathError(f"Absolute path not allowed in {field_name}: {raw!r}")

    segments: list[str] = []
    for seg in normalized.split("/"):
        if seg == "" or seg == ".":
            continue
        if seg == "..":
            raise ForbiddenPathError(f"Path traversal (..) not allowed in {field_name}: {raw!r}")
        segments.append(seg)
    if not segments:
        raise ParameterValidationError(f"Invalid empty {field_name}: {raw!r}")
    return "/".join(segments)


def _nfc_key(path: str) -> str:
    return unicodedata.normalize("NFC", path)


def _validate_path_set_no_collisions(paths: list[str], *, error_cls=ParameterValidationError) -> None:
    """Reject duplicate paths, NFC normalization collisions, and file/dir prefix collisions."""
    seen_exact: dict[str, str] = {}
    for p in paths:
        norm = _nfc_key(p)
        if norm in seen_exact:
            raise error_cls(f"Duplicate or normalization-colliding file path: '{p}' vs '{seen_exact[norm]}'")
        for existing_norm, existing_raw in seen_exact.items():
            if norm.startswith(existing_norm + "/") or existing_norm.startswith(norm + "/"):
                raise error_cls(
                    f"Conflicting file and directory path in entry: '{existing_raw}' conflicts with '{p}'"
                )
        seen_exact[norm] = p


def compute_manifest_sha256(members: list[tuple[str, str, bool]]) -> str:
    """Deterministic manifest hash from (path, sha256, is_primary) tuples."""
    ordered = sorted(([p, s, bool(prim)] for p, s, prim in members), key=lambda x: x[0])
    payload = json.dumps(ordered, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _compute_line_count(content: bytes, is_binary: bool) -> int | None:
    if not content or is_binary:
        return None
    try:
        return content.decode("utf-8").count("\n") + 1
    except (UnicodeDecodeError, AttributeError):
        return None


def _compute_request_fingerprint(
    req: RevisionCommitRequest,
    upsert_items: list[tuple[str, str, bool]],
    remove_paths: list[str],
) -> str:
    """Compute a deterministic fingerprint for revision idempotency verification."""
    canonical = {
        "operation": req.operation,
        "expected_version": req.expected_version,
        "entry_uid": req.entry_uid,
        "audience_generation": req.audience_generation,
        "primary_path": req.primary_path,
        "change_summary": req.change_summary,
        "restored_from_version": req.restored_from_version,
        "upsert": sorted(upsert_items, key=lambda x: x[0]),
        "remove_paths": sorted(remove_paths),
        "remove_file_ids": sorted(set(req.remove_file_ids)),
    }
    raw = json.dumps(canonical, separators=(",", ":"), sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _resolve_actor_key(req: RevisionCommitRequest, resolved_cred: Credential | None) -> str:
    if req.actor_key:
        return req.actor_key
    if resolved_cred is not None:
        return f"{resolved_cred.effective_auth_type}:{resolved_cred.user_id}:{resolved_cred.effective_credential_id}"
    if req.current_user_id is not None:
        return f"user:{req.current_user_id}"
    if req.is_api_key_auth:
        return "global_api_key"
    return "anonymous"


def _parse_if_match_version(raw: str) -> int | None:
    cleaned = raw.strip()
    if cleaned.startswith("W/"):
        cleaned = cleaned[2:].strip()
    cleaned = cleaned.strip('"').strip("'")
    if cleaned.startswith("v"):
        cleaned = cleaned[1:]
    try:
        return int(cleaned)
    except ValueError:
        return None


class RevisionService:
    """Single atomic revision commit kernel backed by entry-scoped immutable blobs."""

    def __init__(self, engine, storage: StorageManager, config) -> None:
        self.engine = engine
        self.storage = storage
        self.config = config

    def commit_revision(self, req: RevisionCommitRequest) -> RevisionCommitResult:
        """Stage bytes outside DB lock, then commit atomically in a single BEGIN IMMEDIATE tx."""
        # 1. Canonicalize and validate input paths BEFORE disk staging or DB lock
        canon_upserts: list[tuple[str, dict[str, Any]]] = []
        for fi in req.upsert_files:
            raw_path = fi.get("path") or fi.get("filename")
            canon_path = canonicalize_member_path(raw_path, field_name="path")
            size = len(fi.get("content_bytes", b""))
            if size > self.config.limits.max_file_size:
                raise PayloadTooLargeError(
                    f"File too large: {fi.get('filename') or canon_path} "
                    f"({size} > {self.config.limits.max_file_size})",
                    limit_type="max_file_size",
                    max_bytes=self.config.limits.max_file_size,
                    actual_bytes=size,
                )
            canon_upserts.append((canon_path, fi))

        _validate_path_set_no_collisions([p for p, _ in canon_upserts])

        canon_remove_paths: list[str] = []
        for rp in req.remove_paths:
            canon_remove_paths.append(canonicalize_member_path(rp, field_name="remove_paths"))

        # Resolve target entry_id for blob staging directory (outside write lock)
        target_entry_id = req.entry_id
        if target_entry_id is None:
            if not req.slug:
                raise ParameterValidationError("Either slug or entry_id is required")
            with Session(self.engine) as lookup_session:
                row = lookup_session.exec(
                    select(Entry.id).where(Entry.slug == req.slug)
                ).first()
                if row is None:
                    raise NotFoundError(f"Entry not found: {req.slug}")
                target_entry_id = int(row)

        # 2. Stage new bytes to temp files with streaming sha256 + fsync (outside write lock)
        staged_blobs: list[StagedBlob] = []
        staged_by_path: dict[str, StagedBlob] = {}
        try:
            for canon_path, fi in canon_upserts:
                content = fi.get("content_bytes", b"")
                staged = self.storage.stage_blob(target_entry_id, content)
                staged_blobs.append(staged)
                staged_by_path[canon_path] = staged

            # Compute request fingerprint once staged sha256s are known
            upsert_fp_items = [
                (p, staged_by_path[p].sha256, bool(fi.get("is_primary", False)))
                for p, fi in canon_upserts
            ]
            req_fingerprint = _compute_request_fingerprint(req, upsert_fp_items, canon_remove_paths)

            # 3. Execute short BEGIN IMMEDIATE atomic commit transaction
            owns_session = req.session is None
            lock_ctx = _ENTRY_APPEND_LOCK if owns_session else _NullCtx()
            post_commit_mirrors: list[tuple[int, str, str, str]] = []

            with lock_ctx:
                session = req.session if req.session is not None else Session(self.engine)
                try:
                    if owns_session:
                        begin_immediate_write(session)

                    result, post_commit_mirrors = self._commit_in_session(
                        session=session,
                        req=req,
                        target_entry_id=target_entry_id,
                        canon_upserts=canon_upserts,
                        canon_remove_paths=canon_remove_paths,
                        staged_by_path=staged_by_path,
                        req_fingerprint=req_fingerprint,
                    )
                    if owns_session:
                        session.commit()
                        for fr in result.files:
                            session.refresh(fr)
                        # Refresh receipt file_ids after commit if needed
                except Exception:
                    if owns_session:
                        session.rollback()
                    raise
                finally:
                    if owns_session:
                        session.close()

            # 4. Post-commit mirror to legacy disk paths strictly AFTER DB commit succeeded
            for eid, fname, fpath, storage_key in post_commit_mirrors:
                try:
                    raw = self.storage.read_blob(eid, storage_key)
                    legacy_target = self.storage.get_disk_path(eid, fname, fpath)
                    write_file_atomic(legacy_target, raw)
                except Exception as exc:
                    logger.warning(
                        "Post-commit legacy mirror skipped for entry=%s path=%s: %s",
                        eid,
                        fpath or fname,
                        exc,
                    )

            return result
        finally:
            cleanup_staged_blobs(staged_blobs)

    def _commit_in_session(
        self,
        *,
        session: Session,
        req: RevisionCommitRequest,
        target_entry_id: int,
        canon_upserts: list[tuple[str, dict[str, Any]]],
        canon_remove_paths: list[str],
        staged_by_path: dict[str, StagedBlob],
        req_fingerprint: str,
    ) -> tuple[RevisionCommitResult, list[tuple[int, str, str, str]]]:
        entry = session.get(Entry, target_entry_id)
        if not entry or entry.id is None:
            raise NotFoundError(f"Entry not found: {req.slug or target_entry_id}")

        effective_user_id = (
            req.credential.user_id if req.credential is not None else req.current_user_id
        )
        resolved_cred = (
            req.credential
            if req.credential is not None
            else _fallback_credential(session, effective_user_id, is_admin=req.is_admin)
        )
        if resolved_cred is not None:
            hydrate_credential(session, resolved_cred)

        # Re-verify auth inside write lock
        if not req.skip_auth_check and not req.is_api_key_auth:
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
                    mcp_tool_name=req.mcp_tool_name,
                    request_id=req.request_id,
                    diff_summary={"attempted_action": req.operation, "reason": decision.reason},
                )
                session.commit()
            raise_for_decision(
                decision, ResourceKind.ENTRY, message=f"Entry not found: {entry.slug}"
            )

        if not req.skip_appendable_check:
            ensure_entry_appendable(entry, entry.slug)

        # Idempotency replay / conflict check
        clean_idem = (req.idempotency_key or "").strip() or None
        actor_key = _resolve_actor_key(req, resolved_cred)
        if clean_idem is not None:
            existing_receipt = session.exec(
                select(RevisionIdempotencyReceipt).where(
                    RevisionIdempotencyReceipt.actor_key == actor_key,
                    RevisionIdempotencyReceipt.entry_uid == entry.entry_uid,
                    RevisionIdempotencyReceipt.operation == req.operation,
                    RevisionIdempotencyReceipt.idempotency_key == clean_idem,
                )
            ).first()
            if existing_receipt is not None:
                if existing_receipt.request_fingerprint != req_fingerprint:
                    raise ConflictError(
                        "Idempotency-Key already used with different request parameters"
                    )
                cached = json.loads(existing_receipt.response_json)
                head_files = list(
                    session.exec(
                        select(File)
                        .where(File.entry_id == entry.id)
                        .order_by(func.coalesce(File.path, File.filename), File.id)
                    ).all()
                )
                return RevisionCommitResult(
                    entry_id=entry.id,
                    entry_uid=entry.entry_uid,
                    slug=entry.slug,
                    version=int(cached.get("version", entry.head_version)),
                    parent_version=cached.get("parent_version"),
                    manifest_sha256=cached.get("manifest_sha256", ""),
                    primary_path=cached.get("primary_path"),
                    status="replayed",
                    added_descriptors=cached.get("added_descriptors", []),
                    removed_paths=cached.get("removed_paths", []),
                    files=head_files,
                    is_replayed=True,
                    receipt=cached,
                ), []

        # Baseline concurrency verification
        if req.require_baseline and not req.pure_append and req.expected_version is None:
            raise RevisionPreconditionRequiredError(
                "expected_version is required for this revision operation"
            )
        if req.entry_uid is not None and req.entry_uid != entry.entry_uid:
            raise ConflictError(
                f"Entry identity mismatch: expected {req.entry_uid}, got {entry.entry_uid}"
            )
        if (
            req.audience_generation is not None
            and req.audience_generation != entry.audience_generation
        ):
            raise ConflictError(
                f"Audience generation mismatch: expected {req.audience_generation}, "
                f"current {entry.audience_generation}"
            )
        if req.expected_version is not None and req.expected_version != entry.head_version:
            raise ConflictError(
                f"Stale expected_version: expected v{req.expected_version}, "
                f"current head is v{entry.head_version}",
                details={"current_version": int(entry.head_version or 0)},
            )
        if req.if_match is not None:
            parsed_etag = _parse_if_match_version(req.if_match)
            if parsed_etag is None or parsed_etag != entry.head_version:
                raise RevisionPreconditionFailedError(
                    f"If-Match precondition failed: expected {req.if_match}, "
                    f"current head is v{entry.head_version}"
                )

        # Load current head state (revision_members if head_version > 0, else compat files)
        current_files = list(
            session.exec(
                select(File)
                .where(File.entry_id == entry.id)
                .order_by(func.coalesce(File.path, File.filename), File.id)
            ).all()
        )
        current_files_by_path: dict[str, File] = {}
        current_files_by_id: dict[int, File] = {}
        for cf in current_files:
            cp = (cf.path or cf.filename).strip().replace("\\", "/").lstrip("/")
            current_files_by_path[cp] = cf
            if cf.id is not None:
                current_files_by_id[cf.id] = cf

        current_members_map: dict[str, _MemberSpec] = {}
        current_primary_path: str | None = None
        current_manifest_sha: str | None = None

        if entry.head_version > 0:
            head_rev = session.exec(
                select(EntryRevision).where(
                    EntryRevision.entry_id == entry.id,
                    EntryRevision.version == entry.head_version,
                )
            ).first()
            if head_rev is not None and head_rev.id is not None:
                current_primary_path = head_rev.primary_path
                current_manifest_sha = head_rev.manifest_sha256
                rev_members = session.exec(
                    select(RevisionMember).where(RevisionMember.revision_id == head_rev.id)
                ).all()
                blobs_by_id = {
                    b.id: b
                    for b in session.exec(
                        select(EntryBlob).where(EntryBlob.entry_id == entry.id)
                    ).all()
                    if b.id is not None
                }
                for rm in rev_members:
                    b = blobs_by_id.get(rm.blob_id) if rm.blob_id is not None else None
                    cf = current_files_by_path.get(rm.path)
                    current_members_map[rm.path] = _MemberSpec(
                        path=rm.path,
                        filename=rm.filename,
                        language=rm.language,
                        is_binary=bool(rm.is_binary),
                        is_primary=bool(rm.is_primary),
                        size=rm.size,
                        sha256=rm.sha256,
                        line_count=rm.line_count,
                        mime_type=rm.mime_type,
                        existing_blob_id=rm.blob_id,
                        existing_storage_key=b.storage_key if b is not None else None,
                        existing_file_id=cf.id if cf is not None else rm.file_id,
                        db_path=cf.path if cf is not None else None,
                    )
        else:
            for cp, cf in current_files_by_path.items():
                current_members_map[cp] = _MemberSpec(
                    path=cp,
                    filename=cf.filename,
                    language=cf.language,
                    is_binary=bool(cf.is_binary),
                    is_primary=bool(cf.is_primary),
                    size=int(cf.size or 0),
                    sha256=cf.sha256 or "",
                    line_count=cf.line_count,
                    mime_type=mimetypes.guess_type(cf.filename)[0],
                    existing_file_id=cf.id,
                    db_path=cf.path,
                )
                if cf.is_primary and current_primary_path is None:
                    current_primary_path = cp

        # Apply removals
        target_map = dict(current_members_map)
        removed_paths_actual: list[str] = []
        rm_ids = set(req.remove_file_ids)
        for fid in rm_ids:
            cf = current_files_by_id.get(fid)
            if cf is not None:
                cp = (cf.path or cf.filename).strip().replace("\\", "/").lstrip("/")
                if cp in target_map:
                    del target_map[cp]
                    removed_paths_actual.append(cp)

        for rp in canon_remove_paths:
            if rp in target_map:
                del target_map[rp]
                if rp not in removed_paths_actual:
                    removed_paths_actual.append(rp)

        # Pure append conflict check (never overwrites existing paths)
        if req.pure_append:
            existing_nfc = {_nfc_key(p): p for p in target_map}
            for canon_path, _ in canon_upserts:
                norm_new = _nfc_key(canon_path)
                if norm_new in existing_nfc:
                    raise ConflictError(
                        f"File path already exists in entry: '{existing_nfc[norm_new]}'"
                    )
                for ex_norm, ex_raw in existing_nfc.items():
                    if norm_new.startswith(ex_norm + "/") or ex_norm.startswith(norm_new + "/"):
                        raise ConflictError(
                            f"Conflicting file and directory path in entry: "
                            f"'{ex_raw}' conflicts with '{canon_path}'"
                        )

        # Apply upserts
        explicit_primary_path: str | None = None
        if req.primary_path is not None:
            explicit_primary_path = canonicalize_member_path(
                req.primary_path, field_name="primary_path"
            )

        explicit_upsert_primaries = [
            p for p, fi in canon_upserts if req.allow_primary_override and fi.get("is_primary")
        ]
        if len(explicit_upsert_primaries) > 1:
            raise ParameterValidationError("At most one file can be marked as primary")

        for canon_path, fi in canon_upserts:
            staged = staged_by_path[canon_path]
            content = fi.get("content_bytes", b"")
            filename = fi.get("filename") or Path(canon_path).name
            is_binary = bool(fi.get("is_binary", False))
            lang = fi.get("language")
            target_map[canon_path] = _MemberSpec(
                path=canon_path,
                filename=filename,
                language=lang,
                is_binary=is_binary,
                is_primary=(
                    bool(fi.get("is_primary", False)) if req.allow_primary_override else False
                ),
                size=staged.size,
                sha256=staged.sha256,
                line_count=_compute_line_count(content, is_binary),
                mime_type=mimetypes.guess_type(filename)[0],
                staged=staged,
                existing_file_id=(
                    current_members_map[canon_path].existing_file_id
                    if canon_path in current_members_map
                    else None
                ),
                content_bytes=content,
                is_new_or_changed=True,
                db_path=(canon_path if (fi.get("path") or "/" in canon_path) else None),
            )

        # Validate final path set has no duplicate/NFC/file-vs-dir collisions
        _validate_path_set_no_collisions(
            list(target_map.keys()),
            error_cls=ConflictError if req.pure_append else ParameterValidationError,
        )

        # Resolve primary flag across target_map
        chosen_primary: str | None = None
        if explicit_primary_path is not None:
            if explicit_primary_path not in target_map:
                raise ParameterValidationError(
                    f"Primary file not found in entry files: {req.primary_path}"
                )
            chosen_primary = explicit_primary_path
        elif explicit_upsert_primaries:
            chosen_primary = explicit_upsert_primaries[0]
        else:
            existing_primaries = [
                p for p, m in target_map.items() if m.is_primary
            ]
            if existing_primaries:
                chosen_primary = sorted(existing_primaries)[0]
            elif req.auto_primary_if_empty and target_map:
                chosen_primary = sorted(target_map.keys())[0]

        for p, m in target_map.items():
            m.is_primary = p == chosen_primary

        # Validate entry limits (count + total bytes of target head)
        limits = self.config.limits
        if len(target_map) > limits.max_entry_files:
            raise PayloadTooLargeError(
                f"Too many files: {len(target_map)} > {limits.max_entry_files}",
                limit_type="max_entry_files",
                max_bytes=limits.max_entry_files,
                actual_bytes=len(target_map),
            )
        target_head_bytes = sum(m.size for m in target_map.values())
        if target_head_bytes > limits.max_entry_size:
            raise PayloadTooLargeError(
                f"Entry total size exceeded: {target_head_bytes} > {limits.max_entry_size}",
                limit_type="max_entry_size",
                max_bytes=limits.max_entry_size,
                actual_bytes=target_head_bytes,
            )

        # Apply optional metadata updates from caller (e.g. PATCH summary/tags/visibility)
        meta_diff: dict[str, Any] = {}
        if req.entry_update_fn is not None:
            meta_diff = req.entry_update_fn(session, entry) or {}

        # Compute manifest hash & check no-op
        new_manifest_sha = compute_manifest_sha256(
            [(p, m.sha256, m.is_primary) for p, m in target_map.items()]
        )
        now = datetime.now(timezone.utc)

        is_content_noop = (
            entry.head_version > 0
            and current_manifest_sha is not None
            and new_manifest_sha == current_manifest_sha
            and chosen_primary == current_primary_path
        )
        # Empty shell with no files stays at head_version=0 (no v0)
        is_empty_shell = entry.head_version == 0 and not target_map

        if is_content_noop or is_empty_shell:
            if resolved_cred is not None and (meta_diff or req.declared_context is not None):
                entry.updated_by_auth_type = resolved_cred.effective_auth_type
                entry.updated_by_credential_id = resolved_cred.effective_credential_id
                entry.updated_by_snapshot = resolved_cred.build_origin_snapshot()
            safe_declared = sanitize_declared_context(req.declared_context)
            declared_session_ref = (
                safe_declared.get("client_ref")
                if isinstance(safe_declared, dict)
                and isinstance(safe_declared.get("client_ref"), str)
                else None
            )
            if safe_declared is not None:
                entry.declared_context = safe_declared
            if meta_diff:
                entry.updated_at = now
                session.add(entry)
                touch_credential_usage(session, resolved_cred, mcp_tool_name=req.mcp_tool_name)
                record_audit_event(
                    session,
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action=req.audit_action,
                    credential=resolved_cred,
                    mcp_tool_name=req.mcp_tool_name,
                    request_id=req.request_id,
                    declared_session_ref=declared_session_ref,
                    diff_summary=meta_diff or None,
                )
                if not req.skip_fts_update:
                    self._update_fts_in_session(session, entry, target_map)

            receipt = {
                "entry_id": entry.id,
                "entry_uid": entry.entry_uid,
                "slug": entry.slug,
                "version": entry.head_version,
                "parent_version": entry.head_version if entry.head_version > 0 else None,
                "manifest_sha256": current_manifest_sha or new_manifest_sha,
                "primary_path": chosen_primary,
                "status": "unchanged",
                "added_descriptors": [],
                "removed_paths": [],
            }
            if clean_idem is not None:
                session.add(
                    RevisionIdempotencyReceipt(
                        actor_key=actor_key,
                        entry_uid=entry.entry_uid,
                        operation=req.operation,
                        idempotency_key=clean_idem,
                        request_fingerprint=req_fingerprint,
                        response_json=json.dumps(receipt, ensure_ascii=True),
                        created_at=now,
                    )
                )
            res = RevisionCommitResult(
                entry_id=entry.id,
                entry_uid=entry.entry_uid,
                slug=entry.slug,
                version=entry.head_version,
                parent_version=entry.head_version if entry.head_version > 0 else None,
                manifest_sha256=current_manifest_sha or new_manifest_sha,
                primary_path=chosen_primary,
                status="unchanged",
                files=current_files,
                receipt=receipt,
            )
            if req.extra_in_tx_fn is not None:
                req.extra_in_tx_fn(session, entry, res)
            return res, []

        # Retained unique-blob quota check across ALL retained versions of this entry
        existing_blobs_by_sha: dict[str, EntryBlob] = {
            b.sha256: b
            for b in session.exec(select(EntryBlob).where(EntryBlob.entry_id == entry.id)).all()
        }
        new_unique_bytes = 0
        seen_new_shas: set[str] = set()
        for m in target_map.values():
            if m.staged is None:
                continue
            existing_b = existing_blobs_by_sha.get(m.sha256)
            if (
                existing_b is None or existing_b.is_missing
            ) and m.sha256 not in seen_new_shas:
                seen_new_shas.add(m.sha256)
                new_unique_bytes += m.size

        if entry.owner_id is not None and not req.is_api_key_auth:
            if req.validate_user_quota_fn is not None:
                added_files_delta = len(target_map) - len(current_members_map)
                req.validate_user_quota_fn(
                    user_id=entry.owner_id,
                    added_entries=0,
                    added_files=max(0, added_files_delta),
                    added_bytes=0,
                    session=session,
                )
            # Retained unique-blob quota across ALL retained versions of the user's active entries
            max_storage = self.config.limits.max_user_storage_bytes
            if max_storage > 0 and new_unique_bytes > 0:
                retained_bytes = int(
                    session.exec(
                        select(func.coalesce(func.sum(EntryBlob.size), 0))
                        .select_from(EntryBlob)
                        .join(Entry, EntryBlob.entry_id == Entry.id)
                        .where(
                            Entry.owner_id == entry.owner_id,
                            Entry.status != EntryStatus.ARCHIVED,
                            EntryBlob.is_missing.is_(False),
                        )
                    ).one()
                    or 0
                )
                if retained_bytes + new_unique_bytes > max_storage:
                    raise PayloadTooLargeError(
                        f"User storage quota exceeded (retained blobs): "
                        f"{retained_bytes + new_unique_bytes} > {max_storage}",
                        limit_type="user_storage_bytes",
                        max_bytes=max_storage,
                        actual_bytes=retained_bytes + new_unique_bytes,
                    )

        # Promote staged blobs into immutable entry-scoped paths (never overwrites existing)
        post_commit_mirrors: list[tuple[int, str, str, str]] = []
        blob_id_by_sha: dict[str, int] = {
            sha: b.id for sha, b in existing_blobs_by_sha.items() if b.id is not None
        }
        blob_key_by_sha: dict[str, str] = {
            sha: b.storage_key for sha, b in existing_blobs_by_sha.items()
        }

        for m in target_map.values():
            if m.staged is None:
                continue
            existing_b = existing_blobs_by_sha.get(m.sha256)
            if existing_b is None and m.sha256 not in blob_id_by_sha:
                self.storage.promote_blob(entry.id, m.staged)
                blob_row = EntryBlob(
                    entry_id=entry.id,
                    sha256=m.sha256,
                    storage_key=m.staged.storage_key,
                    size=m.size,
                    is_missing=False,
                    created_at=now,
                )
                session.add(blob_row)
                session.flush()
                if blob_row.id is not None:
                    blob_id_by_sha[m.sha256] = blob_row.id
                blob_key_by_sha[m.sha256] = m.staged.storage_key
                existing_blobs_by_sha[m.sha256] = blob_row
            elif existing_b is not None and existing_b.is_missing:
                # Heal missing blob placeholder by promoting real verified bytes
                self.storage.promote_blob(entry.id, m.staged)
                existing_b.storage_key = m.staged.storage_key
                existing_b.size = m.size
                existing_b.is_missing = False
                session.add(existing_b)
                session.flush()
                if existing_b.id is not None:
                    blob_id_by_sha[m.sha256] = existing_b.id
                blob_key_by_sha[m.sha256] = m.staged.storage_key
            else:
                # Intra-entry dedup: blob already exists; remove temp file without overwriting
                m.staged.temp_path.unlink(missing_ok=True)
                m.staged.promoted = True
            m.existing_blob_id = blob_id_by_sha[m.sha256]
            m.existing_storage_key = blob_key_by_sha[m.sha256]
            post_commit_mirrors.append(
                (entry.id, m.filename, m.path, m.existing_storage_key)
            )

        # Create new EntryRevision row
        parent_version = entry.head_version if entry.head_version > 0 else None
        new_version = entry.head_version + 1
        rev_row = EntryRevision(
            entry_id=entry.id,
            version=new_version,
            parent_version=parent_version,
            primary_path=chosen_primary,
            manifest_sha256=new_manifest_sha,
            created_at=now,
            created_by=(
                req.audit_actor_user_id
                if req.audit_actor_user_id is not None
                else (resolved_cred.user_id if resolved_cred is not None else entry.owner_id)
            ),
            credential_id=(
                req.audit_actor_credential_id
                if req.audit_actor_credential_id is not None
                else (resolved_cred.effective_credential_id if resolved_cred is not None else None)
            ),
            credential_auth_type=(
                req.audit_actor_auth_type
                if req.audit_actor_auth_type is not None
                else (resolved_cred.effective_auth_type if resolved_cred is not None else None)
            ),
            change_summary=req.change_summary,
            restored_from_version=req.restored_from_version,
        )
        session.add(rev_row)
        session.flush()
        rev_id = rev_row.id

        # Sync compat `files` table for the new head (preserving File.id for unchanged paths)
        for rm_path in removed_paths_actual:
            old_f = current_files_by_path.get(rm_path)
            if old_f is not None:
                session.delete(old_f)

        head_file_rows: list[File] = []
        added_descriptors: list[dict[str, Any]] = []
        upsert_path_set = {p for p, _ in canon_upserts}

        for p, m in target_map.items():
            db_path = m.db_path
            existing_f = current_files_by_path.get(p)
            if existing_f is not None:
                existing_f.filename = m.filename
                existing_f.path = db_path
                existing_f.language = m.language
                existing_f.is_binary = m.is_binary
                existing_f.is_primary = m.is_primary
                existing_f.size = m.size
                existing_f.sha256 = m.sha256
                existing_f.line_count = m.line_count
                session.add(existing_f)
                f_row = existing_f
            else:
                f_row = File(
                    entry_id=entry.id,
                    path=db_path,
                    filename=m.filename,
                    language=m.language,
                    is_binary=m.is_binary,
                    is_primary=m.is_primary,
                    size=m.size,
                    sha256=m.sha256,
                    line_count=m.line_count,
                )
                session.add(f_row)
            session.flush()
            head_file_rows.append(f_row)

            session.add(
                RevisionMember(
                    revision_id=rev_id,
                    path=m.path,
                    blob_id=m.existing_blob_id or blob_id_by_sha.get(m.sha256),
                    file_id=f_row.id,
                    filename=m.filename,
                    mime_type=m.mime_type,
                    language=m.language,
                    size=m.size,
                    sha256=m.sha256,
                    line_count=m.line_count,
                    is_binary=m.is_binary,
                    is_primary=m.is_primary,
                )
            )
            if p in upsert_path_set:
                added_descriptors.append(
                    {
                        "path": m.path,
                        "filename": m.filename,
                        "size": m.size,
                        "sha256": m.sha256,
                        "file_id": f_row.id,
                    }
                )

        # Update Entry head_version, updated_at, provenance, declared_context
        entry.head_version = new_version
        entry.updated_at = now
        if (
            resolved_cred is not None
            and req.audit_actor_auth_type is None
            and req.operation != "create"
        ):
            entry.updated_by_auth_type = resolved_cred.effective_auth_type
            entry.updated_by_credential_id = resolved_cred.effective_credential_id
            entry.updated_by_snapshot = resolved_cred.build_origin_snapshot()
        safe_declared = sanitize_declared_context(req.declared_context)
        declared_session_ref = (
            safe_declared.get("client_ref")
            if isinstance(safe_declared, dict) and isinstance(safe_declared.get("client_ref"), str)
            else None
        )
        if safe_declared is not None:
            entry.declared_context = safe_declared
        session.add(entry)

        # Update FTS index for current head ONLY, inside the same transaction
        if not req.skip_fts_update:
            self._update_fts_in_session(session, entry, target_map)

        # Audit event
        diff_summary: dict[str, Any] = dict(meta_diff)
        diff_summary["version"] = new_version
        diff_summary["parent_version"] = parent_version
        if added_descriptors:
            diff_summary["files_added"] = len(added_descriptors)
            diff_summary["added_paths"] = [d["path"] for d in added_descriptors[:50]]
        if removed_paths_actual:
            diff_summary["files_removed"] = len(removed_paths_actual)
            diff_summary["removed_paths"] = removed_paths_actual[:50]
        if req.audit_diff_extra:
            diff_summary.update(req.audit_diff_extra)

        if req.audit_actor_auth_type is not None:
            session.add(
                EntryAuditEvent(
                    entry_id=entry.id,
                    entry_slug=entry.slug,
                    team_id=entry.team_id,
                    owner_user_id=entry.owner_id,
                    action=req.audit_action,
                    actor_user_id=req.audit_actor_user_id,
                    actor_auth_type=req.audit_actor_auth_type,
                    actor_credential_id=req.audit_actor_credential_id,
                    actor_snapshot=req.audit_actor_snapshot,
                    mcp_tool_name=req.mcp_tool_name,
                    request_id=req.request_id,
                    declared_session_ref=declared_session_ref,
                    diff_summary=diff_summary,
                )
            )
        else:
            touch_credential_usage(session, resolved_cred, mcp_tool_name=req.mcp_tool_name)
            record_audit_event(
                session,
                entry_id=entry.id,
                entry_slug=entry.slug,
                team_id=entry.team_id,
                owner_user_id=entry.owner_id,
                action=req.audit_action,
                credential=resolved_cred,
                mcp_tool_name=req.mcp_tool_name,
                request_id=req.request_id,
                declared_session_ref=declared_session_ref,
                diff_summary=diff_summary,
            )

        receipt = {
            "entry_id": entry.id,
            "entry_uid": entry.entry_uid,
            "slug": entry.slug,
            "version": new_version,
            "parent_version": parent_version,
            "manifest_sha256": new_manifest_sha,
            "primary_path": chosen_primary,
            "status": "committed",
            "added_descriptors": added_descriptors,
            "removed_paths": removed_paths_actual,
        }
        result = RevisionCommitResult(
            entry_id=entry.id,
            entry_uid=entry.entry_uid,
            slug=entry.slug,
            version=new_version,
            parent_version=parent_version,
            manifest_sha256=new_manifest_sha,
            primary_path=chosen_primary,
            status="committed",
            added_descriptors=added_descriptors,
            removed_paths=removed_paths_actual,
            files=head_file_rows,
            receipt=receipt,
        )

        if req.extra_in_tx_fn is not None:
            req.extra_in_tx_fn(session, entry, result)

        if clean_idem is not None:
            session.add(
                RevisionIdempotencyReceipt(
                    actor_key=actor_key,
                    entry_uid=entry.entry_uid,
                    operation=req.operation,
                    idempotency_key=clean_idem,
                    request_fingerprint=req_fingerprint,
                    response_json=json.dumps(receipt, ensure_ascii=True),
                    created_at=now,
                )
            )

        return result, post_commit_mirrors

    def _update_fts_in_session(
        self,
        session: Session,
        entry: Entry,
        target_map: dict[str, _MemberSpec],
    ) -> None:
        """Update entries_fts for the current head revision only inside the active transaction."""
        file_name_parts: list[str] = []
        content_parts: list[str] = []
        total_len = 0

        for path in sorted(target_map.keys()):
            m = target_map[path]
            file_name_parts.append(m.path)
            if m.filename and m.filename != m.path:
                file_name_parts.append(m.filename)
            if m.is_binary:
                continue
            raw: bytes | None = m.content_bytes
            if raw is None and m.existing_storage_key:
                try:
                    raw = self.storage.read_blob(entry.id, m.existing_storage_key)
                except Exception:
                    raw = None
            if raw is None:
                try:
                    disk_path = self.storage.get_disk_path(entry.id, m.filename, m.path)
                    if disk_path.is_file():
                        raw = disk_path.read_bytes()
                except Exception:
                    raw = None
            if not raw:
                continue
            text_content = raw.decode("utf-8", errors="replace")[:FTS_CONTENT_TRUNCATE]
            if total_len + len(text_content) > FTS_CONTENT_MAX_PER_ENTRY:
                remaining = FTS_CONTENT_MAX_PER_ENTRY - total_len
                if remaining > 0:
                    content_parts.append(text_content[:remaining])
                break
            content_parts.append(text_content)
            total_len += len(text_content)

        session.exec(text("DELETE FROM entries_fts WHERE rowid = :id").bindparams(id=entry.id))
        session.exec(
            text(
                "INSERT INTO entries_fts(rowid, summary, tags, files, slug, content) "
                "VALUES (:id, :summary, :tags, :files, :slug, :content)"
            ).bindparams(
                id=entry.id,
                summary=tokenize_for_fts(entry.summary),
                tags=tokenize_for_fts(" ".join(entry.tags or [])),
                files=tokenize_for_fts(" ".join(file_name_parts)),
                slug=tokenize_for_fts(entry.slug),
                content=tokenize_for_fts(" ".join(content_parts)),
            )
        )


class _NullCtx:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *args: object) -> bool:
        return False


def stage_and_commit_in_session(
    *,
    engine,
    storage: StorageManager,
    config,
    session: Session,
    entry_id: int,
    req: RevisionCommitRequest,
) -> tuple[RevisionCommitResult, list[tuple[int, str, str, str]]]:
    """Stage bytes, execute atomic revision commit in an existing BEGIN IMMEDIATE session.

    Caller must call ``mirror_blobs_post_commit(storage, mirrors)`` ONLY AFTER
    ``session.commit()`` succeeds. On any exception, unpromoted staged temp files
    are cleaned up automatically and old DB rows/files/blobs remain untouched.
    """
    canon_upserts: list[tuple[str, dict[str, Any]]] = []
    for fi in req.upsert_files:
        raw_path = fi.get("path") or fi.get("filename")
        canon_path = canonicalize_member_path(raw_path, field_name="path")
        size = len(fi.get("content_bytes", b""))
        if size > config.limits.max_file_size:
            raise PayloadTooLargeError(
                f"File too large: {fi.get('filename') or canon_path} "
                f"({size} > {config.limits.max_file_size})",
                limit_type="max_file_size",
                max_bytes=config.limits.max_file_size,
                actual_bytes=size,
            )
        canon_upserts.append((canon_path, fi))

    _validate_path_set_no_collisions([p for p, _ in canon_upserts])
    canon_remove_paths = [
        canonicalize_member_path(rp, field_name="remove_paths") for rp in req.remove_paths
    ]

    staged_blobs: list[StagedBlob] = []
    staged_by_path: dict[str, StagedBlob] = {}
    try:
        for canon_path, fi in canon_upserts:
            staged = storage.stage_blob(entry_id, fi.get("content_bytes", b""))
            staged_blobs.append(staged)
            staged_by_path[canon_path] = staged

        upsert_fp_items = [
            (p, staged_by_path[p].sha256, bool(fi.get("is_primary", False)))
            for p, fi in canon_upserts
        ]
        req_fp = _compute_request_fingerprint(req, upsert_fp_items, canon_remove_paths)
        rev_svc = RevisionService(engine, storage, config)
        result, mirrors = rev_svc._commit_in_session(
            session=session,
            req=req,
            target_entry_id=entry_id,
            canon_upserts=canon_upserts,
            canon_remove_paths=canon_remove_paths,
            staged_by_path=staged_by_path,
            req_fingerprint=req_fp,
        )
        # Mirror brand-new (non-existing) compat paths via storage.write_file before DB commit
        # so mid-batch disk failures roll back cleanly without touching any pre-existing files.
        remaining_mirrors: list[tuple[int, str, str, str]] = []
        written_compat: list[Path] = []
        entry_dir = storage.get_entry_data_dir(entry_id)
        try:
            for eid, fname, fpath, storage_key in mirrors:
                disk_path = storage.get_disk_path(eid, fname, fpath)
                if disk_path.exists():
                    remaining_mirrors.append((eid, fname, fpath, storage_key))
                else:
                    raw = storage.read_blob(eid, storage_key)
                    storage.write_file(eid, fname, raw, file_path=fpath)
                    written_compat.append(disk_path)
        except Exception:
            for p in reversed(written_compat):
                try:
                    p.unlink(missing_ok=True)
                    parent = p.parent
                    while parent != entry_dir and parent.exists():
                        try:
                            parent.rmdir()
                        except OSError:
                            break
                        parent = parent.parent
                except OSError:
                    pass
            raise
        return result, remaining_mirrors
    finally:
        cleanup_staged_blobs(staged_blobs)


def mirror_blobs_post_commit(
    storage: StorageManager,
    mirrors: list[tuple[int, str, str, str]],
) -> None:
    """Mirror newly committed immutable blobs to legacy paths strictly AFTER DB commit."""
    for eid, fname, fpath, storage_key in mirrors:
        try:
            raw = storage.read_blob(eid, storage_key)
            write_file_atomic(storage.get_disk_path(eid, fname, fpath), raw)
        except Exception as exc:
            logger.warning(
                "Post-commit legacy mirror skipped for entry=%s path=%s: %s",
                eid,
                fpath or fname,
                exc,
            )
