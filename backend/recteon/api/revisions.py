"""Revisions REST API and pinned link endpoints (G16 Phase B1)."""

from __future__ import annotations

import base64
import json
from typing import Any

import anyio
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlmodel import Session, func, select

from recteon.api._shared import (
    _is_global_api_key_auth,
    _user_or_master_credential,
)
from recteon.api.rate_limit import entries_rate_limit, entries_rate_limit_key, limiter
from recteon.auth import get_current_user, resolve_principal
from recteon.exceptions import (
    ConflictError,
    NotFoundError,
    ParameterValidationError,
    RecteonError,
)
from recteon.language import is_binary_content
from recteon.models import (
    Entry,
    EntryRevision,
    EntryStatus,
    RevisionMember,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import SHARE_COOKIE_PREFIX, Credential, CredentialKind
from recteon.security.grant_model import EntryShareAdapter
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.revision_resolver import (
    build_pinned_url,
    can_read_history,
    determine_access_role,
    history_min_version,
    load_revision_members,
    read_member_bytes,
    resolve_entry_version,
)
from recteon.services.revision_service import (
    RevisionCommitRequest,
    RevisionService,
    canonicalize_member_path,
)
from recteon.services.star_service import find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
)

router = APIRouter(prefix="/api/v1", tags=["revisions"])


def _resolve_username_map(session: Session, user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    rows = session.exec(select(User).where(User.id.in_(list(user_ids)))).all()
    return {u.id: u.username for u in rows if u.id is not None}


def _check_entry_read_for_history(
    request: Request,
    session: Session,
    slug: str,
    current_user: User | None,
) -> tuple[Entry, str, int]:
    """Verify caller may read entry revision history; return ``(entry, access_role, min_version)``."""
    global_key_auth = _is_global_api_key_auth(request, current_user)
    entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
    if entry is None:
        raise NotFoundError(f"Entry not found: {slug}")

    if global_key_auth:
        return entry, "global_api_key", 1

    cred = _user_or_master_credential(request, current_user)
    pre_decision = decide(cred, "read", None)
    raise_for_decision(pre_decision, ResourceKind.ENTRY)

    user_id = current_user.id if current_user is not None else None
    is_tm = (
        entry_has_team_member(session, user_id, entry.id, entry.team_id)
        if user_id is not None
        else False
    )
    is_to = (
        entry_has_team_owner(session, user_id, entry.id, entry.team_id)
        if user_id is not None
        else False
    )
    has_live_star = (
        find_live_star(session, entry.id, user_id) is not None
        if entry.status == EntryStatus.ARCHIVED and user_id is not None
        else False
    )
    resource = Resource.for_entry(
        entry,
        is_team_member=is_tm,
        is_team_owner=is_to,
        has_live_star=has_live_star,
    )
    decision = decide(cred, "read", resource)
    if not decision.allow:
        raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

    access_role, _tm, _to, _star = determine_access_role(
        session,
        entry,
        principal=cred,
        is_global_api_key=False,
    )
    if not can_read_history(access_role):
        raise NotFoundError(f"Entry not found: {slug}")
    min_v = history_min_version(entry, access_role)
    if min_v is None:
        raise NotFoundError(f"Entry not found: {slug}")
    return entry, access_role, min_v


def _serialize_revision_summary(
    entry: Entry,
    rev: EntryRevision,
    *,
    file_count: int,
    total_size: int,
    author_username: str | None,
) -> dict[str, Any]:
    return {
        "entry_uid": entry.entry_uid,
        "slug": entry.slug,
        "version": rev.version,
        "parent_version": rev.parent_version,
        "message": rev.change_summary,
        "change_summary": rev.change_summary,
        "author": author_username,
        "author_id": rev.created_by,
        "created_at": rev.created_at.isoformat() if rev.created_at else None,
        "file_count": file_count,
        "total_size": total_size,
        "primary_file": rev.primary_path,
        "primary_path": rev.primary_path,
        "manifest_sha256": rev.manifest_sha256,
        "restored_from_version": rev.restored_from_version,
        "pinned_url": build_pinned_url(entry.entry_uid, rev.version),
    }


def _decode_upsert_item(raw: dict[str, Any]) -> dict[str, Any]:
    raw_path = raw.get("path") or raw.get("filename")
    if not raw_path or not isinstance(raw_path, str):
        raise ParameterValidationError("Each file upsert must include a string 'path' or 'filename'")
    canon_path = canonicalize_member_path(raw_path, field_name="path")
    filename = canon_path.rsplit("/", 1)[-1]

    content_bytes: bytes
    is_binary_hint = raw.get("is_binary")
    if raw.get("content_base64") is not None:
        try:
            content_bytes = base64.b64decode(raw["content_base64"], validate=True)
        except Exception as exc:
            raise ParameterValidationError(
                f"Invalid base64 content for '{canon_path}'"
            ) from exc
    elif raw.get("content") is not None:
        content_val = raw["content"]
        if not isinstance(content_val, str):
            raise ParameterValidationError(f"'content' must be a string for '{canon_path}'")
        content_bytes = content_val.encode("utf-8")
    else:
        raise ParameterValidationError(
            f"File upsert for '{canon_path}' must include 'content' or 'content_base64'"
        )

    is_binary = bool(is_binary_hint) if is_binary_hint is not None else is_binary_content(content_bytes)
    return {
        "path": canon_path,
        "filename": filename,
        "content_bytes": content_bytes,
        "is_binary": is_binary,
        "is_primary": bool(raw.get("is_primary", False)),
        "language": raw.get("language"),
    }


def _parse_int_field(val: Any, field_name: str) -> int | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        raise ParameterValidationError(f"'{field_name}' must be an integer")
    try:
        parsed = int(val)
    except (TypeError, ValueError) as exc:
        raise ParameterValidationError(f"'{field_name}' must be an integer") from exc
    if parsed < 0:
        raise ParameterValidationError(f"'{field_name}' must be >= 0")
    return parsed


@router.get("/entries/{slug}/revisions")
async def list_entry_revisions(
    slug: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User | None = Depends(get_current_user),
):
    """List revision history for an entry according to caller's access tier."""

    def _list():
        with Session(request.app.state.engine) as session:
            entry, access_role, min_v = _check_entry_read_for_history(
                request, session, slug, current_user
            )
            base_q = select(EntryRevision).where(
                EntryRevision.entry_id == entry.id,
                EntryRevision.version >= min_v,
            )
            total = session.exec(
                select(func.count()).select_from(base_q.subquery())
            ).one()
            revs = list(
                session.exec(
                    base_q.order_by(EntryRevision.version.desc()).offset(offset).limit(limit)
                ).all()
            )
            rev_ids = [r.id for r in revs if r.id is not None]
            counts: dict[int, tuple[int, int]] = {}
            if rev_ids:
                stats_rows = session.exec(
                    select(
                        RevisionMember.revision_id,
                        func.count(RevisionMember.id),
                        func.coalesce(func.sum(RevisionMember.size), 0),
                    )
                    .where(RevisionMember.revision_id.in_(rev_ids))
                    .group_by(RevisionMember.revision_id)
                ).all()
                for rid, cnt, sz in stats_rows:
                    counts[int(rid)] = (int(cnt or 0), int(sz or 0))
            author_ids = {
                int(r.created_by)
                for r in revs
                if r.created_by is not None
            }
            authors = _resolve_username_map(session, author_ids)
            items = [
                _serialize_revision_summary(
                    entry,
                    r,
                    file_count=counts.get(int(r.id or 0), (0, 0))[0],
                    total_size=counts.get(int(r.id or 0), (0, 0))[1],
                    author_username=authors.get(int(r.created_by))
                    if r.created_by is not None
                    else None,
                )
                for r in revs
            ]
            return {
                "entry_uid": entry.entry_uid,
                "slug": entry.slug,
                "head_version": int(entry.head_version or 0),
                "audience_generation": int(entry.audience_generation or 1),
                "team_history_start_version": int(entry.team_history_start_version or 1),
                "visible_from_version": min_v,
                "access_role": access_role,
                "total": int(total or 0),
                "limit": limit,
                "offset": offset,
                "items": items,
            }

    return await anyio.to_thread.run_sync(_list)


@router.get("/entries/{slug}/revisions/{version}")
async def get_entry_revision_detail(
    slug: str,
    version: int,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Get revision detail and member manifest for a single authorized version."""
    if version < 1:
        raise NotFoundError(f"Revision v{version} not found for entry: {slug}")

    def _detail():
        with Session(request.app.state.engine) as session:
            entry, _access_role, min_v = _check_entry_read_for_history(
                request, session, slug, current_user
            )
            if version < min_v:
                raise NotFoundError(f"Entry not found: {slug}")
            rev, members = load_revision_members(session, entry, version)
            if rev is None:
                raise NotFoundError(f"Revision v{version} not found for entry: {slug}")
            authors = (
                _resolve_username_map(session, {int(rev.created_by)})
                if rev.created_by is not None
                else {}
            )
            total_size = sum(int(m.size or 0) for m in members)
            payload = _serialize_revision_summary(
                entry,
                rev,
                file_count=len(members),
                total_size=total_size,
                author_username=authors.get(int(rev.created_by))
                if rev.created_by is not None
                else None,
            )
            payload["head_version"] = int(entry.head_version or 0)
            payload["is_historical"] = int(entry.head_version or 0) > 0 and version != int(
                entry.head_version or 0
            )
            payload["files"] = [m.to_file_response().model_dump(mode="json") for m in members]
            return payload

    data = await anyio.to_thread.run_sync(_detail)
    return JSONResponse(
        content=data,
        headers={"ETag": f'"v{version}"'},
    )


@router.post("/entries/{slug}/revisions")
@limiter.shared_limit(
    entries_rate_limit,
    scope="entries_write",
    key_func=entries_rate_limit_key,
    override_defaults=False,
)
async def create_entry_revision(
    slug: str,
    request: Request,
    current_user: User | None = Depends(get_current_user),
):
    """Create a new forward revision (JSON or multipart/form-data) with conflict control."""
    content_type = (request.headers.get("content-type") or "").lower()
    if_match = request.headers.get("If-Match")
    header_idem_key = request.headers.get("Idempotency-Key")
    uploaded_parts: list[dict[str, Any]] = []

    if "multipart/form-data" in content_type:
        form = await request.form()
        raw_manifest = form.get("manifest")
        manifest: dict[str, Any] = {}
        if isinstance(raw_manifest, str) and raw_manifest.strip():
            try:
                parsed = json.loads(raw_manifest)
            except json.JSONDecodeError as exc:
                raise ParameterValidationError("Invalid JSON in 'manifest' form field") from exc
            if not isinstance(parsed, dict):
                raise ParameterValidationError("'manifest' form field must be a JSON object")
            manifest = parsed

        # Allow explicit top-level form overrides if manifest omits them
        for field in ("base_version", "expected_version", "message", "change_summary", "primary_path", "primary_file", "idempotency_key", "restore_from_version", "restore_from"):
            if field not in manifest and form.get(field) is not None:
                val = form.get(field)
                if isinstance(val, str):
                    manifest[field] = val

        # Collect uploaded binary file parts
        file_paths = [
            str(item)
            for key, item in form.multi_items()
            if key in {"file_paths", "paths"} and isinstance(item, str)
        ]
        generic_uploads = [
            item
            for key, item in form.multi_items()
            if key in {"files", "file"} and hasattr(item, "read")
        ]
        for idx, upload in enumerate(generic_uploads):
            raw_bytes = await upload.read()
            upload_name = (getattr(upload, "filename", None) or "untitled").replace("\\", "/")
            explicit = file_paths[idx] if idx < len(file_paths) and file_paths[idx].strip() else None
            canon_path = canonicalize_member_path(explicit or upload_name, field_name="path")
            uploaded_parts.append(
                {
                    "path": canon_path,
                    "filename": canon_path.rsplit("/", 1)[-1],
                    "content_bytes": raw_bytes,
                    "is_binary": is_binary_content(raw_bytes),
                    "is_primary": False,
                    "language": None,
                }
            )

        # Named parts referenced by manifest["upsert_files"] / manifest["files"] via `part` or `field`
        named_parts: dict[str, bytes] = {}
        for key, item in form.multi_items():
            if key not in {"files", "file", "manifest"} and hasattr(item, "read"):
                named_parts[key] = await item.read()
    else:
        try:
            manifest = await request.json()
        except Exception as exc:
            raise ParameterValidationError("Invalid JSON request body") from exc
        if not isinstance(manifest, dict):
            raise ParameterValidationError("Request body must be a JSON object")
        named_parts = {}

    global_key_auth = _is_global_api_key_auth(request, current_user)
    cred = _user_or_master_credential(request, current_user)
    current_user_id = current_user.id if current_user else None
    is_admin = bool(current_user.is_admin) if current_user else False

    raw_base = (
        manifest["base_version"]
        if "base_version" in manifest
        else manifest.get("expected_version")
    )
    expected_version = _parse_int_field(raw_base, "base_version")
    raw_restore = (
        manifest["restore_from_version"]
        if "restore_from_version" in manifest
        else manifest.get("restore_from")
    )
    restore_from_version = _parse_int_field(raw_restore, "restore_from_version")
    if restore_from_version == 0:
        raise ParameterValidationError("'restore_from_version' must be >= 1")

    change_summary = manifest.get("change_summary")
    if change_summary is None:
        change_summary = manifest.get("message")
    if change_summary is not None and not isinstance(change_summary, str):
        raise ParameterValidationError("'message' / 'change_summary' must be a string")

    primary_path = manifest.get("primary_path")
    if primary_path is None:
        primary_path = manifest.get("primary_file")
    if primary_path is not None and not isinstance(primary_path, str):
        raise ParameterValidationError("'primary_path' must be a string")

    idempotency_key = header_idem_key or manifest.get("idempotency_key")
    if idempotency_key is not None and not isinstance(idempotency_key, str):
        raise ParameterValidationError("'idempotency_key' must be a string")

    raw_upserts = manifest.get("upsert_files")
    if raw_upserts is None:
        raw_upserts = manifest.get("files")
    raw_renames = manifest.get("renames") or []
    raw_remove_paths = manifest.get("remove_paths") or manifest.get("deletes") or []
    raw_remove_file_ids = manifest.get("remove_file_ids") or []

    if restore_from_version is not None and (
        raw_upserts or uploaded_parts or raw_renames or raw_remove_paths or raw_remove_file_ids
    ):
        raise ParameterValidationError(
            "'restore_from_version' cannot be combined with file edits, renames, or removals"
        )

    upsert_files: list[dict[str, Any]] = list(uploaded_parts)
    if raw_upserts is not None:
        if not isinstance(raw_upserts, list):
            raise ParameterValidationError("'upsert_files' must be a list")
        for item in raw_upserts:
            if not isinstance(item, dict):
                raise ParameterValidationError("Each entry in 'upsert_files' must be an object")
            part_name = item.get("part") or item.get("field")
            if part_name and part_name in named_parts:
                raw_path = item.get("path") or item.get("filename")
                canon_path = canonicalize_member_path(raw_path, field_name="path")
                raw_bytes = named_parts[part_name]
                is_binary_hint = item.get("is_binary")
                upsert_files.append(
                    {
                        "path": canon_path,
                        "filename": canon_path.rsplit("/", 1)[-1],
                        "content_bytes": raw_bytes,
                        "is_binary": bool(is_binary_hint)
                        if is_binary_hint is not None
                        else is_binary_content(raw_bytes),
                        "is_primary": bool(item.get("is_primary", False)),
                        "language": item.get("language"),
                    }
                )
            else:
                upsert_files.append(_decode_upsert_item(item))

    remove_paths: list[str] = []
    if not isinstance(raw_remove_paths, list):
        raise ParameterValidationError("'remove_paths' must be a list")
    for rp in raw_remove_paths:
        if not isinstance(rp, str):
            raise ParameterValidationError("Each entry in 'remove_paths' must be a string")
        remove_paths.append(canonicalize_member_path(rp, field_name="remove_paths"))

    remove_file_ids: list[int] = []
    if not isinstance(raw_remove_file_ids, list):
        raise ParameterValidationError("'remove_file_ids' must be a list")
    for rfid in raw_remove_file_ids:
        parsed_id = _parse_int_field(rfid, "remove_file_ids")
        if parsed_id is not None:
            remove_file_ids.append(parsed_id)

    if not isinstance(raw_renames, list):
        raise ParameterValidationError("'renames' must be a list")

    service = request.app.state.entry_service
    rev_service = RevisionService(
        engine=request.app.state.engine,
        storage=service.storage,
        config=service.config,
    )

    def _commit():
        nonlocal upsert_files, remove_paths, primary_path

        # Resolve renames and restore_from_version against existing immutable blobs.
        if raw_renames or restore_from_version is not None:
            with Session(request.app.state.engine) as session:
                entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
                if entry is None:
                    raise NotFoundError(f"Entry not found: {slug}")

                # Enforce write auth before disclosing any member content for rename/restore.
                is_tm = (
                    entry_has_team_member(session, current_user_id, entry.id, entry.team_id)
                    if current_user_id is not None
                    else False
                )
                is_to = (
                    entry_has_team_owner(session, current_user_id, entry.id, entry.team_id)
                    if current_user_id is not None
                    else False
                )
                if not global_key_auth:
                    dec = decide(
                        cred,
                        "write",
                        Resource.for_entry(entry, is_team_member=is_tm, is_team_owner=is_to),
                    )
                    raise_for_decision(dec, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

                if restore_from_version is not None:
                    target_rev, target_members = load_revision_members(
                        session, entry, restore_from_version
                    )
                    head_v = int(entry.head_version or 0)
                    _, head_members = load_revision_members(session, entry, head_v)
                    restored_paths = {m.canonical_path for m in target_members}
                    upsert_files = [
                        {
                            "path": m.canonical_path,
                            "filename": m.filename,
                            "content_bytes": read_member_bytes(service.storage, m),
                            "is_binary": m.is_binary,
                            "is_primary": m.is_primary,
                            "language": m.language,
                        }
                        for m in target_members
                    ]
                    remove_paths = [
                        m.canonical_path
                        for m in head_members
                        if m.canonical_path not in restored_paths
                    ]
                    if primary_path is None and target_rev is not None:
                        primary_path = target_rev.primary_path
                elif raw_renames:
                    head_v = int(entry.head_version or 0)
                    _, head_members = load_revision_members(session, entry, head_v)
                    by_path = {m.canonical_path: m for m in head_members}
                    for rn in raw_renames:
                        if not isinstance(rn, dict):
                            raise ParameterValidationError("Each rename must be an object")
                        src_raw = rn.get("from") or rn.get("old_path") or rn.get("src")
                        dst_raw = rn.get("to") or rn.get("new_path") or rn.get("dst")
                        if not src_raw or not dst_raw:
                            raise ParameterValidationError(
                                "Each rename must specify 'from' and 'to' paths"
                            )
                        src = canonicalize_member_path(src_raw, field_name="renames.from")
                        dst = canonicalize_member_path(dst_raw, field_name="renames.to")
                        member = by_path.get(src)
                        if member is None:
                            raise NotFoundError(f"Cannot rename missing file: {src}")
                        upsert_files.append(
                            {
                                "path": dst,
                                "filename": dst.rsplit("/", 1)[-1],
                                "content_bytes": read_member_bytes(service.storage, member),
                                "is_binary": member.is_binary,
                                "is_primary": member.is_primary,
                                "language": member.language,
                            }
                        )
                        remove_paths.append(src)
                        if primary_path is None and member.is_primary:
                            primary_path = dst

        req = RevisionCommitRequest(
            slug=slug,
            operation="restore" if restore_from_version is not None else "revision",
            upsert_files=upsert_files,
            remove_paths=remove_paths,
            remove_file_ids=remove_file_ids,
            primary_path=primary_path,
            change_summary=change_summary,
            restored_from_version=restore_from_version,
            expected_version=expected_version,
            entry_uid=manifest.get("entry_uid"),
            audience_generation=_parse_int_field(
                manifest.get("audience_generation"), "audience_generation"
            ),
            if_match=if_match,
            require_baseline=(if_match is None),
            idempotency_key=idempotency_key,
            credential=cred,
            current_user_id=current_user_id,
            is_admin=is_admin,
            is_api_key_auth=global_key_auth,
            request_id=request.headers.get("X-Request-Id"),
        )
        return rev_service.commit_revision(req)

    try:
        result = await anyio.to_thread.run_sync(_commit)
    except ConflictError as exc:
        body: dict[str, Any] = {
            "error": exc.error_code,
            "message": exc.message,
        }
        if exc.details:
            body["details"] = exc.details
            if "current_version" in exc.details:
                body["current_version"] = exc.details["current_version"]
        return JSONResponse(status_code=exc.status_code, content=body)
    except RecteonError:
        raise

    status_code = 201 if result.status == "committed" else 200
    payload = {
        "entry_uid": result.entry_uid,
        "slug": result.slug,
        "version": result.version,
        "parent_version": result.parent_version,
        "head_version": result.version,
        "manifest_sha256": result.manifest_sha256,
        "primary_path": result.primary_path,
        "status": result.status,
        "is_replayed": result.is_replayed,
        "restored_from_version": restore_from_version,
        "pinned_url": build_pinned_url(result.entry_uid, result.version),
        "added": result.added_descriptors,
        "removed_paths": result.removed_paths,
        "files": [
            {
                "id": f.id,
                "path": f.path,
                "filename": f.filename,
                "language": f.language,
                "is_binary": bool(f.is_binary),
                "is_primary": bool(f.is_primary),
                "size": f.size,
                "line_count": f.line_count,
                "sha256": f.sha256,
            }
            for f in result.files
        ],
    }
    headers = {"ETag": f'"v{result.version}"'}
    if result.is_replayed:
        headers["X-Idempotent-Replay"] = "true"
    return JSONResponse(status_code=status_code, content=payload, headers=headers)


@router.get("/r/{entry_uid}/{version}")
async def resolve_pinned_revision(
    entry_uid: str,
    version: int,
    request: Request,
    share: str | None = Query(default=None, max_length=64),
    principal: Credential | None = Depends(resolve_principal),
):
    """Resolve an immutable pinned revision link ``/api/v1/r/{entry_uid}/{version}``."""
    if version < 1:
        raise NotFoundError(f"Pinned revision not found: {entry_uid}/v{version}")
    service = request.app.state.entry_service
    global_key_auth = _is_global_api_key_auth(
        request, principal.user if principal else None
    )

    def _resolve():
        with Session(request.app.state.engine) as session:
            entry = session.exec(select(Entry).where(Entry.entry_uid == entry_uid)).first()
            if entry is None:
                raise NotFoundError(f"Pinned revision not found: {entry_uid}/v{version}")

            if global_key_auth:
                snapshot = resolve_entry_version(
                    session,
                    entry,
                    requested_version=version,
                    is_global_api_key=True,
                )
            else:
                user_id = (
                    principal.user_id if principal and principal.user is not None else None
                )
                is_tm = (
                    entry_has_team_member(session, user_id, entry.id, entry.team_id)
                    if user_id is not None
                    else False
                )
                is_to = (
                    entry_has_team_owner(session, user_id, entry.id, entry.team_id)
                    if user_id is not None
                    else False
                )
                has_live_star = (
                    find_live_star(session, entry.id, user_id) is not None
                    if entry.status == EntryStatus.ARCHIVED and user_id is not None
                    else False
                )
                resource = Resource.for_entry(
                    entry,
                    is_team_member=is_tm,
                    is_team_owner=is_to,
                    has_live_star=has_live_star,
                )
                decision = decide(principal, "read", resource)
                snapshot = None
                if decision.allow:
                    try:
                        snapshot = resolve_entry_version(
                            session,
                            entry,
                            requested_version=version,
                            principal=principal,
                        )
                    except NotFoundError:
                        if not (
                            entry.is_public and version < int(entry.head_version or 0)
                        ):
                            raise
                if snapshot is None:
                    if not decision.allow and decision.failed_layer in ("L3", "L2"):
                        raise_for_decision(
                            decision, ResourceKind.ENTRY, message="Pinned revision not found"
                        )
                    if entry.team_id is not None and user_id is not None:
                        raise NotFoundError("Pinned revision not found")
                    share_service = request.app.state.share_service
                    entry_share = None
                    if share:
                        share_res = service.get_entry_with_share(
                            entry.slug, share, share_service, version=version
                        )
                        if share_res is None:
                            raise NotFoundError("Pinned revision not found")
                        _resp, entry_share = share_res
                        adapter = EntryShareAdapter(entry_share)
                        share_cred = Credential(
                            kind=CredentialKind.SHARE_TOKEN,
                            material=share,
                            scopes=adapter.scopes,
                            resource_keys=frozenset({adapter.resource_key}),
                        )
                        s_dec = decide(
                            share_cred,
                            "read",
                            Resource(
                                kind=ResourceKind.ENTRY,
                                key=entry.id,
                                owner_id=entry.owner_id,
                                team_id=entry.team_id,
                                is_public=entry.is_public,
                            ),
                        )
                        raise_for_decision(
                            s_dec, ResourceKind.ENTRY, message="Pinned revision not found"
                        )
                    else:
                        cookie_val = request.cookies.get(f"{SHARE_COOKIE_PREFIX}{entry.slug}")
                        allow_cookie = (not entry.is_public) or (
                            version < int(entry.head_version or 0)
                        )
                        if cookie_val and allow_cookie:
                            cand_cookie = share_service.verify_share_cookie(
                                entry.id, cookie_val
                            )
                            if cand_cookie is not None and (
                                not entry.is_public
                                or cand_cookie.pinned_version == version
                            ):
                                entry_share = cand_cookie
                    if entry_share is None:
                        raise NotFoundError("Pinned revision not found")
                    snapshot = resolve_entry_version(
                        session,
                        entry,
                        requested_version=version,
                        share=entry_share,
                        visible_teams_override=[],
                    )

            username = service._resolve_username(session, entry.owner_id)
            resp = service._build_response(
                entry,
                snapshot.to_file_responses(),
                username,
                resolved_snapshot=snapshot,
            )
            if snapshot.is_share_access:
                resp.team_id = None
                resp.team = None
                resp.teams = []
            return resp, snapshot.resolved_version

    resp, resolved_v = await anyio.to_thread.run_sync(_resolve)
    return JSONResponse(
        content=resp.model_dump(mode="json"),
        headers={
            "ETag": f'"v{resolved_v}"',
            "X-Recteon-Version": str(resolved_v),
        },
    )
