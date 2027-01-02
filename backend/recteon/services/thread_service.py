"""Anchored review threads and events service (G16 Phase C1).

Provides:
- Anchor validation for ``entry``, ``file``, ``text_line_range`` (1-indexed UTF-8,
  CRLF normalized as a single newline), and ``image_rect`` (PNG/static JPEG with
  EXIF orientation correction).
- Audience-generation isolation so team-set changes isolate prior discussions.
- Monotonic cursor-based incremental consumption that never drops ``resolve`` /
  ``reopen`` transitions even when filtering by status.
- Idempotency-Key replay and 409 Conflict detection on payload mismatch.
- Untrusted content sanitization (control-char stripping + HTML-escaped ``body_safe``).
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import math
import re
import struct
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, select

from recteon.exceptions import ConflictError, NotFoundError, ParameterValidationError
from recteon.models import Entry, EntryThread, ThreadEvent, User
from recteon.security.credential import Credential
from recteon.services.revision_resolver import (
    ResolvedMember,
    is_version_authorized,
    load_revision_members,
    read_member_bytes,
)
from recteon.services.revision_service import canonicalize_member_path
from recteon.storage import StorageManager

VALID_ANCHOR_TYPES: frozenset[str] = frozenset(
    {"entry", "file", "text_line_range", "image_rect"}
)
VALID_THREAD_STATUSES: frozenset[str] = frozenset({"open", "resolved"})
VALID_EVENT_TYPES: frozenset[str] = frozenset({"comment", "reply", "resolve", "reopen"})
VALID_FOLLOWUP_EVENT_TYPES: frozenset[str] = frozenset({"reply", "resolve", "reopen"})

MAX_COMMENT_BODY_BYTES = 32 * 1024
MAX_QUOTE_PREVIEW_CHARS = 500
MAX_IDEMPOTENCY_KEY_LEN = 128
MAX_ATTACHMENT_REF_LEN = 500
_RECT_EPS = 1e-6

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UNSAFE_URI_SCHEME_RE = re.compile(r"^\s*(javascript|vbscript|data)\s*:", re.IGNORECASE)


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _conflict(code: str, message: str, details: dict[str, Any] | None = None) -> ConflictError:
    err = ConflictError(message, details or {})
    err.error_code = code
    return err


_WHITESPACE_OR_CTRL_RE = re.compile(r"[\x00-\x20\x7f]")
_CURSOR_RE = re.compile(r"^g(\d+):e(\d+)$")


def _encode_cursor(audience_generation: int, event_id: int) -> str:
    return f"g{audience_generation}:e{event_id}"


def _decode_cursor(raw: str, current_generation: int) -> int:
    match = _CURSOR_RE.match(raw.strip())
    if not match:
        raise ParameterValidationError("Invalid cursor format; expected 'g<gen>:e<event_id>'")
    cursor_gen = int(match.group(1))
    cursor_event_id = int(match.group(2))
    if cursor_gen != current_generation:
        raise _conflict(
            "CURSOR_EXPIRED",
            "Cursor is invalidated by an audience generation change; resync required",
            {
                "requires_resync": True,
                "cursor_generation": cursor_gen,
                "audience_generation": current_generation,
            },
        )
    return cursor_event_id


def sanitize_untrusted_text(raw: str, *, allow_empty: bool = False) -> tuple[str, str]:
    """Validate and sanitize untrusted comment text.

    Returns ``(clean_plain_text, html_escaped_safe_text)``.
    """
    if not isinstance(raw, str):
        raise ParameterValidationError("Comment body must be a string")
    cleaned = _CONTROL_CHAR_RE.sub("", raw).replace("\r\n", "\n").replace("\r", "\n")
    encoded = cleaned.encode("utf-8")
    if len(encoded) > MAX_COMMENT_BODY_BYTES:
        raise ParameterValidationError(
            f"Comment body exceeds maximum size of {MAX_COMMENT_BODY_BYTES} bytes"
        )
    if not allow_empty and not cleaned.strip():
        raise ParameterValidationError("Comment body cannot be empty")
    safe = html.escape(cleaned, quote=True)
    return cleaned, safe


def validate_attachment_ref(raw: str | None) -> str | None:
    """Validate optional link-only attachment reference against a strict allowlist.

    Only ``https://...``, ``http://...``, or single-slash relative ``/...`` paths
    (not ``//...`` and with no ``:`` before the first ``/``) are allowed.
    """
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ParameterValidationError("attachment_ref must be a string")
    if raw == "":
        return None
    # Reject any embedded ASCII control characters or whitespace (e.g. java\tscript:, java\nscript:)
    if _WHITESPACE_OR_CTRL_RE.search(raw):
        raise ParameterValidationError("attachment_ref must not contain whitespace or control characters")
    if len(raw) > MAX_ATTACHMENT_REF_LEN:
        raise ParameterValidationError(
            f"attachment_ref exceeds maximum length of {MAX_ATTACHMENT_REF_LEN}"
        )
    collapsed = _WHITESPACE_OR_CTRL_RE.sub("", raw)
    if _UNSAFE_URI_SCHEME_RE.match(collapsed):
        raise ParameterValidationError("Unsafe URI scheme in attachment_ref")
    lower = collapsed.lower()
    if lower.startswith(("https://", "http://")):
        return raw
    if raw.startswith("/") and not raw.startswith("//"):
        first_slash_after = raw.find("/", 1)
        prefix = raw[:first_slash_after] if first_slash_after != -1 else raw
        if ":" not in prefix:
            return raw
    raise ParameterValidationError(
        "attachment_ref must be an http(s):// URL or a relative path starting with '/'"
    )


def validate_idempotency_key(raw: str | None) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ParameterValidationError("Idempotency-Key must be a string")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_IDEMPOTENCY_KEY_LEN:
        raise ParameterValidationError(
            f"Idempotency-Key exceeds maximum length of {MAX_IDEMPOTENCY_KEY_LEN}"
        )
    if _CONTROL_CHAR_RE.search(cleaned):
        raise ParameterValidationError("Idempotency-Key contains invalid control characters")
    return cleaned


def _compute_request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _count_utf8_lines(text: str) -> list[str]:
    """Split UTF-8 text into 1-indexed lines with CRLF treated as a single newline."""
    if not text:
        return []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.endswith("\n"):
        normalized = normalized[:-1]
    return normalized.split("\n")


def _parse_png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ParameterValidationError("Invalid PNG image header")
    chunk_len, chunk_type = struct.unpack(">I4s", data[8:16])
    if chunk_type != b"IHDR" or chunk_len < 8:
        raise ParameterValidationError("Invalid PNG IHDR chunk")
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise ParameterValidationError("PNG image has non-positive dimensions")
    return int(width), int(height)


def _parse_exif_orientation(tiff_data: bytes) -> int:
    """Parse EXIF IFD0 Orientation tag (0x0112) from a TIFF payload."""
    if len(tiff_data) < 8:
        return 1
    byte_order = tiff_data[:2]
    if byte_order == b"II":
        endian = "<"
    elif byte_order == b"MM":
        endian = ">"
    else:
        return 1
    magic = struct.unpack(f"{endian}H", tiff_data[2:4])[0]
    if magic != 42:
        return 1
    ifd_offset = struct.unpack(f"{endian}I", tiff_data[4:8])[0]
    if ifd_offset + 2 > len(tiff_data):
        return 1
    entry_count = struct.unpack(f"{endian}H", tiff_data[ifd_offset : ifd_offset + 2])[0]
    pos = ifd_offset + 2
    for _ in range(entry_count):
        if pos + 12 > len(tiff_data):
            break
        tag, field_type, count = struct.unpack(f"{endian}HHI", tiff_data[pos : pos + 8])
        if tag == 0x0112 and count >= 1 and field_type == 3:  # SHORT
            orient = struct.unpack(f"{endian}H", tiff_data[pos + 8 : pos + 10])[0]
            if 1 <= orient <= 8:
                return int(orient)
        pos += 12
    return 1


def _parse_jpeg_dimensions_and_orientation(data: bytes) -> tuple[int, int, int]:
    """Extract raw (width, height) and EXIF orientation from a static JPEG."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ParameterValidationError("Invalid JPEG image header")
    i = 2
    n = len(data)
    orientation = 1
    width: int | None = None
    height: int | None = None
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3,
        0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB,
        0xCD, 0xCE, 0xCF,
    }
    while i < n:
        if data[i] != 0xFF:
            break
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xDA:  # SOS - image data starts
            break
        if i + 2 > n:
            break
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        if seg_len < 2 or i + seg_len > n:
            break
        seg_start = i + 2
        seg_end = i + seg_len
        if marker == 0xE1:  # APP1 (EXIF)
            seg_data = data[seg_start:seg_end]
            if seg_data.startswith(b"Exif\x00\x00"):
                orientation = _parse_exif_orientation(seg_data[6:])
        elif marker in sof_markers and seg_len >= 7:
            height, width = struct.unpack(">HH", data[seg_start + 1 : seg_start + 5])
        i = seg_end

    if not width or not height or width <= 0 or height <= 0:
        raise ParameterValidationError("Could not read valid JPEG dimensions")
    return int(width), int(height), int(orientation)


def _inspect_image_exif_dimensions(data: bytes) -> dict[str, Any]:
    """Validate PNG or static JPEG bytes and return EXIF-transposed dimensions."""
    import importlib.util

    pil_image = None
    pil_image_ops = None
    if importlib.util.find_spec("PIL") is not None:
        pil_image = importlib.import_module("PIL.Image")
        pil_image_ops = importlib.import_module("PIL.ImageOps")

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        fmt = "png"
        if pil_image is not None and pil_image_ops is not None:
            try:
                with pil_image.open(io.BytesIO(data)) as img:
                    raw_w, raw_h = img.size
                    transposed = pil_image_ops.exif_transpose(img)
                    eff_w, eff_h = transposed.size
                    exif_orient = int(img.getexif().get(274, 1) or 1)
            except Exception as exc:
                raise ParameterValidationError("Corrupt or unreadable PNG image") from exc
        else:
            raw_w, raw_h = _parse_png_dimensions(data)
            eff_w, eff_h = raw_w, raw_h
            exif_orient = 1
    elif data.startswith(b"\xff\xd8"):
        fmt = "jpeg"
        if pil_image is not None and pil_image_ops is not None:
            try:
                with pil_image.open(io.BytesIO(data)) as img:
                    raw_w, raw_h = img.size
                    exif_orient = int(img.getexif().get(274, 1) or 1)
                    transposed = pil_image_ops.exif_transpose(img)
                    eff_w, eff_h = transposed.size
            except Exception as exc:
                raise ParameterValidationError("Corrupt or unreadable JPEG image") from exc
        else:
            raw_w, raw_h, exif_orient = _parse_jpeg_dimensions_and_orientation(data)
            if exif_orient in (5, 6, 7, 8):
                eff_w, eff_h = raw_h, raw_w
            else:
                eff_w, eff_h = raw_w, raw_h
    else:
        raise ParameterValidationError(
            "image_rect anchor requires a valid PNG or static JPEG image"
        )

    if eff_w <= 0 or eff_h <= 0:
        raise ParameterValidationError("Image has invalid dimensions")
    return {
        "format": fmt,
        "raw_width": raw_w,
        "raw_height": raw_h,
        "width": eff_w,
        "height": eff_h,
        "exif_orientation": exif_orient,
    }


def _as_finite_float(val: Any, field_name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ParameterValidationError(f"Anchor field '{field_name}' must be a number")
    num = float(val)
    if not math.isfinite(num):
        raise ParameterValidationError(f"Anchor field '{field_name}' must be finite")
    return num


def _as_int(val: Any, field_name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ParameterValidationError(f"Anchor field '{field_name}' must be an integer")
    return val


def _find_member(members: list[ResolvedMember], raw_path: str) -> ResolvedMember | None:
    canon = canonicalize_member_path(raw_path, field_name="file_path")
    for m in members:
        if m.canonical_path == canon:
            return m
    return None


def _resolve_username_map(session: Session, user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    rows = session.exec(select(User).where(User.id.in_(list(user_ids)))).all()
    return {u.id: u.username for u in rows if u.id is not None}


def _compute_anchor_state(
    thread: EntryThread,
    head_members_by_path: dict[str, ResolvedMember],
) -> str:
    if thread.anchor_type == "entry":
        return "unchanged"
    if not thread.file_path:
        return "deleted"
    head_member = head_members_by_path.get(thread.file_path)
    if head_member is None:
        return "deleted"
    if thread.file_sha256 and head_member.sha256 == thread.file_sha256:
        return "unchanged"
    return "modified"


def _serialize_event(
    ev: ThreadEvent,
    usernames: dict[int, str],
) -> dict[str, Any]:
    return {
        "id": ev.id,
        "thread_id": ev.thread_id,
        "event_type": ev.event_type,
        "body": ev.body,
        "body_safe": ev.body_safe,
        "content_trust": "untrusted_user_content",
        "created_by": ev.created_by,
        "author": usernames.get(ev.created_by) if ev.created_by is not None else None,
        "created_by_auth_type": ev.created_by_auth_type,
        "created_at": ev.created_at.isoformat() if ev.created_at else None,
        "referenced_version": ev.referenced_version,
        "attachment_ref": ev.attachment_ref,
        "attachment_mode": "link_only" if ev.attachment_ref else None,
    }


def _serialize_thread(
    thread: EntryThread,
    *,
    usernames: dict[int, str],
    head_members_by_path: dict[str, ResolvedMember],
    events: list[ThreadEvent] | None = None,
) -> dict[str, Any]:
    anchor_payload: dict[str, Any] = {}
    if thread.anchor_payload_json:
        try:
            parsed = json.loads(thread.anchor_payload_json)
            if isinstance(parsed, dict):
                anchor_payload = parsed
        except json.JSONDecodeError:
            anchor_payload = {}

    data: dict[str, Any] = {
        "id": thread.id,
        "entry_id": thread.entry_id,
        "audience_generation": thread.audience_generation,
        "target_version": thread.target_version,
        "anchor_type": thread.anchor_type,
        "file_path": thread.file_path,
        "file_sha256": thread.file_sha256,
        "anchor": anchor_payload,
        "anchor_state": _compute_anchor_state(thread, head_members_by_path),
        "status": thread.status,
        "created_by": thread.created_by,
        "author": usernames.get(thread.created_by) if thread.created_by is not None else None,
        "created_by_auth_type": thread.created_by_auth_type,
        "created_at": thread.created_at.isoformat() if thread.created_at else None,
        "updated_at": thread.updated_at.isoformat() if thread.updated_at else None,
        "resolved_at": thread.resolved_at.isoformat() if thread.resolved_at else None,
        "resolved_by": thread.resolved_by,
        "resolved_by_author": (
            usernames.get(thread.resolved_by) if thread.resolved_by is not None else None
        ),
        "latest_event_id": thread.latest_event_id,
        "event_count": thread.event_count,
    }
    if events is not None:
        data["events"] = [_serialize_event(ev, usernames) for ev in events]
    return data


def validate_anchor(
    session: Session,
    storage: StorageManager,
    entry: Entry,
    *,
    target_version: int,
    anchor_type: str,
    file_path: str | None,
    anchor_payload: dict[str, Any] | None,
) -> tuple[str | None, str | None, dict[str, Any]]:
    """Validate an anchor against ``target_version`` and return ``(canon_path, sha256, payload)``."""
    if anchor_type not in VALID_ANCHOR_TYPES:
        raise ParameterValidationError(
            f"Invalid anchor_type '{anchor_type}'. Expected one of: {', '.join(sorted(VALID_ANCHOR_TYPES))}"
        )

    payload = anchor_payload if isinstance(anchor_payload, dict) else {}

    if anchor_type == "entry":
        return None, None, {}

    if not file_path or not isinstance(file_path, str):
        raise ParameterValidationError(f"'file_path' is required for anchor_type='{anchor_type}'")

    _rev, members = load_revision_members(session, entry, target_version)
    member = _find_member(members, file_path)
    if member is None:
        raise ParameterValidationError(
            f"Anchored file '{file_path}' not found in version v{target_version}"
        )

    if anchor_type == "file":
        return member.canonical_path, member.sha256, {}

    raw_bytes = read_member_bytes(storage, member)

    if anchor_type == "text_line_range":
        if member.is_binary:
            raise ParameterValidationError(
                f"Cannot attach text_line_range anchor to binary file '{member.canonical_path}'"
            )
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ParameterValidationError(
                f"Anchored file '{member.canonical_path}' is not valid UTF-8 text"
            ) from exc

        lines = _count_utf8_lines(text)
        total_lines = len(lines)
        start_line = _as_int(payload.get("start_line"), "start_line")
        end_line = _as_int(payload.get("end_line"), "end_line")
        if start_line < 1 or end_line < start_line or end_line > total_lines:
            raise ParameterValidationError(
                f"Line range [{start_line}, {end_line}] is out of bounds for "
                f"'{member.canonical_path}' (total_lines={total_lines})"
            )

        selected_slice = "\n".join(lines[start_line - 1 : end_line])
        raw_quote = payload.get("quote")
        if raw_quote is not None:
            if not isinstance(raw_quote, str):
                raise ParameterValidationError("Anchor field 'quote' must be a string")
            norm_quote = raw_quote.replace("\r\n", "\n").replace("\r", "\n").strip()
            if norm_quote and norm_quote not in selected_slice:
                raise ParameterValidationError(
                    "Anchor 'quote' does not match the selected line range"
                )

        preview = selected_slice[:MAX_QUOTE_PREVIEW_CHARS]
        return (
            member.canonical_path,
            member.sha256,
            {
                "start_line": start_line,
                "end_line": end_line,
                "total_lines": total_lines,
                "quote_preview": preview,
            },
        )

    # anchor_type == "image_rect"
    dims = _inspect_image_exif_dimensions(raw_bytes)
    x = _as_finite_float(payload.get("x"), "x")
    y = _as_finite_float(payload.get("y"), "y")
    w = _as_finite_float(payload.get("w"), "w")
    h = _as_finite_float(payload.get("h"), "h")
    if x < 0.0 or y < 0.0 or w <= 0.0 or h <= 0.0:
        raise ParameterValidationError(
            "image_rect requires x >= 0, y >= 0, w > 0, h > 0"
        )
    if x + w > 1.0 + _RECT_EPS or y + h > 1.0 + _RECT_EPS:
        raise ParameterValidationError(
            "image_rect exceeds normalized image bounds [0, 1]"
        )

    return (
        member.canonical_path,
        member.sha256,
        {
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            **dims,
        },
    )


class ThreadService:
    """Service layer for G16 Phase C1 anchored threads and append-only events."""

    def __init__(self, engine: Any, storage: StorageManager) -> None:
        self.engine = engine
        self.storage = storage

    def _head_members_map(self, session: Session, entry: Entry) -> dict[str, ResolvedMember]:
        head_v = int(entry.head_version or 0)
        if head_v <= 0:
            return {}
        _rev, members = load_revision_members(session, entry, head_v)
        return {m.canonical_path: m for m in members}

    def create_thread(
        self,
        session: Session,
        entry: Entry,
        *,
        credential: Credential | None,
        current_user_id: int | None,
        access_role: str | None = None,
        target_version: int | None,
        anchor_type: str,
        file_path: str | None,
        anchor_payload: dict[str, Any] | None,
        body: str,
        referenced_version: int | None = None,
        attachment_ref: str | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        """Create an anchored thread and its initial ``comment`` event.

        Returns ``(serialized_thread, serialized_event, is_replayed)``.
        """
        entry_id = int(entry.id or 0)
        head_v = int(entry.head_version or 0)
        eff_version = int(target_version) if target_version is not None else max(head_v, 1)
        if eff_version < 1 or (head_v > 0 and eff_version > head_v):
            raise NotFoundError(f"Revision v{eff_version} not found for entry: {entry.slug}")
        if access_role is not None and not is_version_authorized(entry, eff_version, access_role):
            raise NotFoundError(f"Revision v{eff_version} not found for entry: {entry.slug}")
        if referenced_version is not None:
            if referenced_version < 1 or (head_v > 0 and referenced_version > head_v):
                raise NotFoundError(
                    f"Revision v{referenced_version} not found for entry: {entry.slug}"
                )
            if access_role is not None and not is_version_authorized(
                entry, referenced_version, access_role
            ):
                raise NotFoundError(
                    f"Revision v{referenced_version} not found for entry: {entry.slug}"
                )

        clean_body, safe_body = sanitize_untrusted_text(body, allow_empty=False)
        clean_att = validate_attachment_ref(attachment_ref)
        idem_key = validate_idempotency_key(idempotency_key)

        canon_path, file_sha256, normalized_anchor = validate_anchor(
            session,
            self.storage,
            entry,
            target_version=eff_version,
            anchor_type=anchor_type,
            file_path=file_path,
            anchor_payload=anchor_payload,
        )

        req_hash = _compute_request_hash(
            {
                "op": "create_thread",
                "target_version": eff_version,
                "anchor_type": anchor_type,
                "file_path": canon_path,
                "anchor": normalized_anchor,
                "body": clean_body,
                "referenced_version": referenced_version,
                "attachment_ref": clean_att,
            }
        )

        gen = int(entry.audience_generation or 1)
        if idem_key is not None:
            actor_filter = (
                ThreadEvent.created_by.is_(None)
                if current_user_id is None
                else ThreadEvent.created_by == current_user_id
            )
            existing_ev = session.exec(
                select(ThreadEvent).where(
                    ThreadEvent.entry_id == entry_id,
                    ThreadEvent.audience_generation == gen,
                    actor_filter,
                    ThreadEvent.idempotency_key == idem_key,
                )
            ).first()
            if existing_ev is not None:
                if existing_ev.request_hash != req_hash:
                    raise _conflict(
                        "IDEMPOTENCY_CONFLICT",
                        "Idempotency-Key was already used with a different request payload",
                    )
                existing_thread = session.get(EntryThread, existing_ev.thread_id)
                if existing_thread is not None and existing_thread.audience_generation == gen:
                    head_map = self._head_members_map(session, entry)
                    uids = {
                        uid
                        for uid in (existing_thread.created_by, existing_ev.created_by)
                        if uid is not None
                    }
                    usernames = _resolve_username_map(session, uids)
                    return (
                        _serialize_thread(
                            existing_thread,
                            usernames=usernames,
                            head_members_by_path=head_map,
                            events=[existing_ev],
                        ),
                        _serialize_event(existing_ev, usernames),
                        True,
                    )

        now = _now_naive_utc()
        auth_type = credential.effective_auth_type if credential is not None else None
        cred_id = credential.effective_credential_id if credential is not None else None

        thread = EntryThread(
            entry_id=entry_id,
            audience_generation=gen,
            target_version=eff_version,
            anchor_type=anchor_type,
            file_path=canon_path,
            file_sha256=file_sha256,
            anchor_payload_json=json.dumps(normalized_anchor, sort_keys=True),
            status="open",
            created_by=current_user_id,
            created_by_auth_type=auth_type,
            created_by_credential_id=cred_id,
            created_at=now,
            updated_at=now,
            event_count=1,
        )
        session.add(thread)
        session.flush()

        ev = ThreadEvent(
            thread_id=int(thread.id or 0),
            entry_id=entry_id,
            audience_generation=gen,
            event_type="comment",
            body=clean_body,
            body_safe=safe_body,
            created_by=current_user_id,
            created_by_auth_type=auth_type,
            created_by_credential_id=cred_id,
            created_at=now,
            idempotency_key=idem_key,
            request_hash=req_hash,
            referenced_version=referenced_version,
            attachment_ref=clean_att,
        )
        session.add(ev)
        session.flush()

        thread.latest_event_id = ev.id
        session.add(thread)
        session.commit()
        session.refresh(thread)
        session.refresh(ev)

        head_map = self._head_members_map(session, entry)
        uids = {uid for uid in (current_user_id,) if uid is not None}
        usernames = _resolve_username_map(session, uids)
        return (
            _serialize_thread(
                thread,
                usernames=usernames,
                head_members_by_path=head_map,
                events=[ev],
            ),
            _serialize_event(ev, usernames),
            False,
        )

    def append_event(
        self,
        session: Session,
        entry: Entry,
        thread_id: int,
        *,
        credential: Credential | None,
        current_user_id: int | None,
        access_role: str | None = None,
        event_type: str,
        body: str = "",
        referenced_version: int | None = None,
        attachment_ref: str | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        """Append a ``reply``, ``resolve``, or ``reopen`` event to an existing thread."""
        if event_type not in VALID_FOLLOWUP_EVENT_TYPES:
            raise ParameterValidationError(
                f"Invalid event_type '{event_type}'. Expected one of: {', '.join(sorted(VALID_FOLLOWUP_EVENT_TYPES))}"
            )

        entry_id = int(entry.id or 0)
        gen = int(entry.audience_generation or 1)
        thread = session.exec(
            select(EntryThread).where(
                EntryThread.id == thread_id,
                EntryThread.entry_id == entry_id,
                EntryThread.audience_generation == gen,
            )
        ).first()
        if thread is None:
            raise NotFoundError(f"Thread not found: {thread_id}")
        head_v = int(entry.head_version or 0)
        if referenced_version is not None:
            if referenced_version < 1 or (head_v > 0 and referenced_version > head_v):
                raise NotFoundError(
                    f"Revision v{referenced_version} not found for entry: {entry.slug}"
                )
            if access_role is not None and not is_version_authorized(
                entry, referenced_version, access_role
            ):
                raise NotFoundError(
                    f"Revision v{referenced_version} not found for entry: {entry.slug}"
                )

        allow_empty = event_type in ("resolve", "reopen")
        clean_body, safe_body = sanitize_untrusted_text(body or "", allow_empty=allow_empty)
        clean_att = validate_attachment_ref(attachment_ref)
        idem_key = validate_idempotency_key(idempotency_key)

        req_hash = _compute_request_hash(
            {
                "op": "append_event",
                "thread_id": thread_id,
                "event_type": event_type,
                "body": clean_body,
                "referenced_version": referenced_version,
                "attachment_ref": clean_att,
            }
        )

        if idem_key is not None:
            actor_filter = (
                ThreadEvent.created_by.is_(None)
                if current_user_id is None
                else ThreadEvent.created_by == current_user_id
            )
            existing_ev = session.exec(
                select(ThreadEvent).where(
                    ThreadEvent.entry_id == entry_id,
                    ThreadEvent.audience_generation == gen,
                    actor_filter,
                    ThreadEvent.idempotency_key == idem_key,
                )
            ).first()
            if existing_ev is not None:
                if existing_ev.thread_id != thread_id or existing_ev.request_hash != req_hash:
                    raise _conflict(
                        "IDEMPOTENCY_CONFLICT",
                        "Idempotency-Key was already used with a different request payload",
                    )
                head_map = self._head_members_map(session, entry)
                uids = {
                    uid
                    for uid in (thread.created_by, thread.resolved_by, existing_ev.created_by)
                    if uid is not None
                }
                usernames = _resolve_username_map(session, uids)
                return (
                    _serialize_thread(
                        thread,
                        usernames=usernames,
                        head_members_by_path=head_map,
                    ),
                    _serialize_event(existing_ev, usernames),
                    True,
                )

        if event_type == "resolve" and thread.status == "resolved":
            raise _conflict("INVALID_THREAD_TRANSITION", "Thread is already resolved")
        if event_type == "reopen" and thread.status == "open":
            raise _conflict("INVALID_THREAD_TRANSITION", "Thread is already open")

        now = _now_naive_utc()
        auth_type = credential.effective_auth_type if credential is not None else None
        cred_id = credential.effective_credential_id if credential is not None else None

        ev = ThreadEvent(
            thread_id=int(thread.id or 0),
            entry_id=entry_id,
            audience_generation=gen,
            event_type=event_type,
            body=clean_body,
            body_safe=safe_body,
            created_by=current_user_id,
            created_by_auth_type=auth_type,
            created_by_credential_id=cred_id,
            created_at=now,
            idempotency_key=idem_key,
            request_hash=req_hash,
            referenced_version=referenced_version,
            attachment_ref=clean_att,
        )
        session.add(ev)
        session.flush()

        if event_type == "resolve":
            thread.status = "resolved"
            thread.resolved_at = now
            thread.resolved_by = current_user_id
        elif event_type == "reopen":
            thread.status = "open"
            thread.resolved_at = None
            thread.resolved_by = None

        thread.updated_at = now
        thread.latest_event_id = ev.id
        thread.event_count = int(thread.event_count or 0) + 1
        session.add(thread)
        session.commit()
        session.refresh(thread)
        session.refresh(ev)

        head_map = self._head_members_map(session, entry)
        uids = {
            uid
            for uid in (thread.created_by, thread.resolved_by, ev.created_by)
            if uid is not None
        }
        usernames = _resolve_username_map(session, uids)
        return (
            _serialize_thread(
                thread,
                usernames=usernames,
                head_members_by_path=head_map,
            ),
            _serialize_event(ev, usernames),
            False,
        )

    def get_thread(
        self,
        session: Session,
        entry: Entry,
        thread_id: int,
    ) -> dict[str, Any]:
        """Retrieve a single thread and its ordered events within the current audience generation."""
        entry_id = int(entry.id or 0)
        gen = int(entry.audience_generation or 1)
        thread = session.exec(
            select(EntryThread).where(
                EntryThread.id == thread_id,
                EntryThread.entry_id == entry_id,
                EntryThread.audience_generation == gen,
            )
        ).first()
        if thread is None:
            raise NotFoundError(f"Thread not found: {thread_id}")

        events = list(
            session.exec(
                select(ThreadEvent)
                .where(
                    ThreadEvent.thread_id == thread_id,
                    ThreadEvent.entry_id == entry_id,
                    ThreadEvent.audience_generation == gen,
                )
                .order_by(ThreadEvent.id.asc())
            ).all()
        )
        uids: set[int] = set()
        if thread.created_by is not None:
            uids.add(thread.created_by)
        if thread.resolved_by is not None:
            uids.add(thread.resolved_by)
        for ev in events:
            if ev.created_by is not None:
                uids.add(ev.created_by)
        usernames = _resolve_username_map(session, uids)
        head_map = self._head_members_map(session, entry)
        return _serialize_thread(
            thread,
            usernames=usernames,
            head_members_by_path=head_map,
            events=events,
        )

    def list_threads(
        self,
        session: Session,
        entry: Entry,
        *,
        status: str = "open",
        cursor: str | None = None,
        version: int | None = None,
        include_events: bool = True,
        limit: int = 50,
    ) -> dict[str, Any]:
        """List threads with optional monotonic cursor incremental sync.

        When ``cursor`` is supplied, ALL threads touched by events with ``id > cursor``
        are returned regardless of ``status`` filter so ``resolve`` / ``reopen``
        transitions are never dropped.
        """
        if status not in ("open", "resolved", "all"):
            raise ParameterValidationError(
                f"Invalid status filter '{status}'. Expected 'open', 'resolved', or 'all'"
            )

        entry_id = int(entry.id or 0)
        gen = int(entry.audience_generation or 1)
        head_map = self._head_members_map(session, entry)

        if cursor is not None and cursor.strip() != "":
            cursor_id = _decode_cursor(cursor, gen)

            delta_events = list(
                session.exec(
                    select(ThreadEvent)
                    .where(
                        ThreadEvent.entry_id == entry_id,
                        ThreadEvent.audience_generation == gen,
                        ThreadEvent.id > cursor_id,
                    )
                    .order_by(ThreadEvent.id.asc())
                    .limit(limit + 1)
                ).all()
            )
            has_more = len(delta_events) > limit
            if has_more:
                delta_events = delta_events[:limit]

            # Deduplicate by event ID (defensive)
            seen_ev_ids: set[int] = set()
            unique_events: list[ThreadEvent] = []
            for ev in delta_events:
                if ev.id is not None and ev.id not in seen_ev_ids:
                    seen_ev_ids.add(ev.id)
                    unique_events.append(ev)

            touched_ids = list(dict.fromkeys(ev.thread_id for ev in unique_events))
            threads_by_id: dict[int, EntryThread] = {}
            if touched_ids:
                t_stmt = select(EntryThread).where(
                    EntryThread.entry_id == entry_id,
                    EntryThread.audience_generation == gen,
                    EntryThread.id.in_(touched_ids),
                )
                if version is not None:
                    t_stmt = t_stmt.where(EntryThread.target_version == version)
                for th in session.exec(t_stmt).all():
                    if th.id is not None:
                        threads_by_id[th.id] = th

            # Group returned delta events by thread
            events_by_thread: dict[int, list[ThreadEvent]] = {}
            uids: set[int] = set()
            for ev in unique_events:
                events_by_thread.setdefault(ev.thread_id, []).append(ev)
                if ev.created_by is not None:
                    uids.add(ev.created_by)
            for th in threads_by_id.values():
                if th.created_by is not None:
                    uids.add(th.created_by)
                if th.resolved_by is not None:
                    uids.add(th.resolved_by)

            usernames = _resolve_username_map(session, uids)
            items = [
                _serialize_thread(
                    threads_by_id[tid],
                    usernames=usernames,
                    head_members_by_path=head_map,
                    events=events_by_thread.get(tid, []) if include_events else None,
                )
                for tid in touched_ids
                if tid in threads_by_id
            ]
            next_cursor = (
                _encode_cursor(gen, unique_events[-1].id)
                if unique_events and unique_events[-1].id is not None
                else _encode_cursor(gen, cursor_id)
            )
            return {
                "entry_uid": entry.entry_uid,
                "slug": entry.slug,
                "head_version": int(entry.head_version or 0),
                "audience_generation": gen,
                "cursor": _encode_cursor(gen, cursor_id),
                "next_cursor": next_cursor,
                "has_more": has_more,
                "items": items,
                "events": [_serialize_event(ev, usernames) for ev in unique_events]
                if include_events
                else [],
            }

        # Non-cursor full snapshot listing
        stmt = select(EntryThread).where(
            EntryThread.entry_id == entry_id,
            EntryThread.audience_generation == gen,
        )
        if status != "all":
            stmt = stmt.where(EntryThread.status == status)
        if version is not None:
            stmt = stmt.where(EntryThread.target_version == version)
        stmt = stmt.order_by(EntryThread.updated_at.desc(), EntryThread.id.desc()).limit(limit)
        threads = list(session.exec(stmt).all())

        max_ev_id = session.exec(
            select(func.max(ThreadEvent.id)).where(
                ThreadEvent.entry_id == entry_id,
                ThreadEvent.audience_generation == gen,
            )
        ).one()

        events_by_thread = {}
        all_events: list[ThreadEvent] = []
        if include_events and threads:
            t_ids = [t.id for t in threads if t.id is not None]
            ev_rows = list(
                session.exec(
                    select(ThreadEvent)
                    .where(
                        ThreadEvent.entry_id == entry_id,
                        ThreadEvent.audience_generation == gen,
                        ThreadEvent.thread_id.in_(t_ids),
                    )
                    .order_by(ThreadEvent.id.asc())
                ).all()
            )
            for ev in ev_rows:
                events_by_thread.setdefault(ev.thread_id, []).append(ev)
                all_events.append(ev)

        uids = set()
        for t in threads:
            if t.created_by is not None:
                uids.add(t.created_by)
            if t.resolved_by is not None:
                uids.add(t.resolved_by)
        for ev in all_events:
            if ev.created_by is not None:
                uids.add(ev.created_by)
        usernames = _resolve_username_map(session, uids)

        items = [
            _serialize_thread(
                t,
                usernames=usernames,
                head_members_by_path=head_map,
                events=events_by_thread.get(int(t.id or 0), []) if include_events else None,
            )
            for t in threads
        ]
        return {
            "entry_uid": entry.entry_uid,
            "slug": entry.slug,
            "head_version": int(entry.head_version or 0),
            "audience_generation": gen,
            "cursor": None,
            "next_cursor": _encode_cursor(gen, int(max_ev_id or 0)),
            "has_more": False,
            "items": items,
            "events": [_serialize_event(ev, usernames) for ev in all_events]
            if include_events
            else [],
        }
