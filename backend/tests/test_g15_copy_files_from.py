"""Tests for G15 T103: server-side zero-copy copy_files_from and JSON inline UTF-8 append."""

from __future__ import annotations

import base64
import hashlib
import json

import pytest
from sqlmodel import Session, select

from recteon.models import EntryAuditEvent


async def _register_and_auth(
    client, username: str = "alice", password: str = "SecurePass123!"
) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _create_source_entry(
    client,
    headers: dict[str, str],
    *,
    is_public: bool = True,
    team_id: str | None = None,
) -> tuple[dict, dict[str, bytes]]:
    crlf_bytes = b"line one\r\nline two\r\nUNIQUE_SOURCE_FTS_TOKEN_987\r\n"
    bin_bytes = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0xFF, 0xFE, 0x42])
    payload: dict = {
        "summary": "Source entry for zero-copy",
        "tags": ["source", "g15"],
        "is_public": is_public,
        "files": [
            {
                "path": "notes.txt",
                "filename": "notes.txt",
                "content": crlf_bytes.decode("utf-8"),
                "is_primary": True,
            },
            {
                "path": "assets/blob.bin",
                "filename": "blob.bin",
                "content_base64": base64.b64encode(bin_bytes).decode("ascii"),
            },
            {
                "path": "dir1/dup.txt",
                "filename": "dup.txt",
                "content": "dup one\n",
            },
            {
                "path": "dir2/dup.txt",
                "filename": "dup.txt",
                "content": "dup two\n",
            },
        ],
    }
    if team_id is not None:
        payload["team_id"] = team_id

    resp = await client.post("/api/v1/entries", headers=headers, json=payload)
    assert resp.status_code == 201, resp.text
    raw_map = {
        "notes.txt": crlf_bytes,
        "assets/blob.bin": bin_bytes,
        "dir1/dup.txt": b"dup one\n",
        "dir2/dup.txt": b"dup two\n",
    }
    return resp.json(), raw_map


def _get_latest_audit(app, slug: str, action: str) -> EntryAuditEvent | None:
    with Session(app.state.engine) as session:
        return session.exec(
            select(EntryAuditEvent)
            .where(EntryAuditEvent.entry_slug == slug, EntryAuditEvent.action == action)
            .order_by(EntryAuditEvent.id.desc())
        ).first()


@pytest.mark.asyncio
async def test_create_entry_copy_all_preserves_exact_bytes_sha256_fts_and_audit(app, client):
    headers = await _register_and_auth(client, "alice")
    source, raw_map = await _create_source_entry(client, headers, is_public=True)
    source_slug = source["slug"]

    resp = await client.post(
        "/api/v1/entries",
        headers=headers,
        json={
            "summary": "Cloned entry all files",
            "tags": ["clone"],
            "is_public": True,
            "files": [],
            "copy_files_from": {"source_slug": source_slug},
        },
    )
    assert resp.status_code == 201, resp.text
    cloned = resp.json()
    cloned_slug = cloned["slug"]
    assert len(cloned["files"]) == 4

    by_path = {(f.get("path") or f["filename"]): f for f in cloned["files"]}
    for rel_path, expected_bytes in raw_map.items():
        assert rel_path in by_path
        assert by_path[rel_path]["size"] == len(expected_bytes)
        assert by_path[rel_path]["sha256"] == _sha256(expected_bytes)

    # Verify raw disk bytes (including CRLF and binary NUL/0xFF) are preserved verbatim
    storage = app.state.entry_service.storage
    for rel_path, expected_bytes in raw_map.items():
        fi = by_path[rel_path]
        disk_bytes = storage.read_file(
            entry_id=cloned["id"],
            filename=fi["filename"],
            file_path=fi["path"],
        )
        assert disk_bytes == expected_bytes

    # Verify FTS searchability of copied text content
    search_resp = await client.get(
        "/api/v1/entries",
        params={"q": "UNIQUE_SOURCE_FTS_TOKEN_987"},
        headers=headers,
    )
    assert search_resp.status_code == 200, search_resp.text
    found_slugs = {item["slug"] for item in search_resp.json()["items"]}
    assert cloned_slug in found_slugs

    # Verify audit metadata
    audit = _get_latest_audit(app, cloned_slug, "create")
    assert audit is not None
    assert isinstance(audit.diff_summary, dict)
    assert audit.diff_summary["copied_from_slug"] == source_slug
    assert audit.diff_summary["copied_file_count"] == 4


@pytest.mark.asyncio
async def test_create_entry_copy_subset_by_path_and_unambiguous_basename(client):
    headers = await _register_and_auth(client, "alice")
    source, raw_map = await _create_source_entry(client, headers, is_public=True)

    resp = await client.post(
        "/api/v1/entries",
        headers=headers,
        json={
            "summary": "Subset clone",
            "is_public": True,
            "copy_files_from": {
                "source_slug": source["slug"],
                "files": ["blob.bin", "dir2/dup.txt"],
            },
        },
    )
    assert resp.status_code == 201, resp.text
    cloned = resp.json()
    by_path = {(f.get("path") or f["filename"]): f for f in cloned["files"]}
    assert set(by_path.keys()) == {"assets/blob.bin", "dir2/dup.txt"}
    assert by_path["assets/blob.bin"]["sha256"] == _sha256(raw_map["assets/blob.bin"])
    assert by_path["dir2/dup.txt"]["sha256"] == _sha256(raw_map["dir2/dup.txt"])


@pytest.mark.asyncio
async def test_create_entry_copy_all_with_override_file(app, client):
    headers = await _register_and_auth(client, "alice")
    source, raw_map = await _create_source_entry(client, headers, is_public=True)

    updated_notes = b"updated revision notes\n"
    resp = await client.post(
        "/api/v1/entries",
        headers=headers,
        json={
            "summary": "Revision clone overriding notes.txt",
            "is_public": True,
            "files": [
                {
                    "path": "notes.txt",
                    "filename": "notes.txt",
                    "content": updated_notes.decode("utf-8"),
                    "is_primary": True,
                }
            ],
            "copy_files_from": {"source_slug": source["slug"]},
        },
    )
    assert resp.status_code == 201, resp.text
    cloned = resp.json()
    by_path = {(f.get("path") or f["filename"]): f for f in cloned["files"]}
    assert len(by_path) == 4
    assert by_path["notes.txt"]["sha256"] == _sha256(updated_notes)
    assert by_path["assets/blob.bin"]["sha256"] == _sha256(raw_map["assets/blob.bin"])

    audit = _get_latest_audit(app, cloned["slug"], "create")
    assert audit is not None
    assert audit.diff_summary["copied_from_slug"] == source["slug"]
    assert audit.diff_summary["copied_file_count"] == 3


@pytest.mark.asyncio
async def test_create_entry_multipart_with_copy_files_from(app, client):
    headers = await _register_and_auth(client, "alice")
    source, raw_map = await _create_source_entry(client, headers, is_public=True)

    # Multipart create with zero uploads, only copy_files_from
    resp = await client.post(
        "/api/v1/entries",
        headers=headers,
        files=[
            ("summary", (None, "Multipart zero-copy clone")),
            ("is_public", (None, "true")),
            ("copy_files_from", (None, json.dumps({"source_slug": source["slug"]}))),
        ],
    )
    assert resp.status_code == 201, resp.text
    cloned = resp.json()
    assert len(cloned["files"]) == 4

    # Multipart create overriding one file
    override_bytes = b"multipart override content\n"
    resp2 = await client.post(
        "/api/v1/entries",
        headers=headers,
        data={
            "summary": "Multipart override clone",
            "is_public": "true",
            "copy_files_from": json.dumps({"source_slug": source["slug"]}),
        },
        files=[("files", ("notes.txt", override_bytes, "text/plain"))],
    )
    assert resp2.status_code == 201, resp2.text
    cloned2 = resp2.json()
    by_path = {(f.get("path") or f["filename"]): f for f in cloned2["files"]}
    assert by_path["notes.txt"]["sha256"] == _sha256(override_bytes)
    assert by_path["assets/blob.bin"]["sha256"] == _sha256(raw_map["assets/blob.bin"])

    audit = _get_latest_audit(app, cloned2["slug"], "create")
    assert audit is not None
    assert audit.diff_summary["copied_from_slug"] == source["slug"]
    assert audit.diff_summary["copied_file_count"] == 3


@pytest.mark.asyncio
async def test_append_files_json_inline_copy_and_combined(app, client):
    headers = await _register_and_auth(client, "alice")
    source, raw_map = await _create_source_entry(client, headers, is_public=True)

    target_resp = await client.post(
        "/api/v1/entries",
        headers=headers,
        json={
            "summary": "Append target",
            "is_public": True,
            "files": [{"path": "base.txt", "filename": "base.txt", "content": "base\n"}],
        },
    )
    assert target_resp.status_code == 201, target_resp.text
    target_slug = target_resp.json()["slug"]

    # 1. Inline UTF-8 JSON append
    inline_text = "inline hello\nAPPEND_FTS_MARKER_442\n"
    r1 = await client.post(
        f"/api/v1/entries/{target_slug}/files",
        headers=headers,
        json={
            "files": [
                {
                    "path": "added/inline.txt",
                    "filename": "inline.txt",
                    "content": inline_text,
                }
            ]
        },
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    by_path1 = {(f.get("path") or f["filename"]): f for f in b1["files"]}
    assert "added/inline.txt" in by_path1
    assert by_path1["added/inline.txt"]["sha256"] == _sha256(inline_text.encode("utf-8"))
    assert by_path1["added/inline.txt"]["line_count"] is not None

    # Verify FTS searchability
    search_resp = await client.get(
        "/api/v1/entries",
        params={"q": "APPEND_FTS_MARKER_442"},
        headers=headers,
    )
    assert search_resp.status_code == 200
    assert target_slug in {item["slug"] for item in search_resp.json()["items"]}

    # 2. Combined JSON inline + copy_files_from
    extra_text = "extra inline note\n"
    r2 = await client.post(
        f"/api/v1/entries/{target_slug}/files",
        headers=headers,
        json={
            "files": [
                {
                    "path": "extra.txt",
                    "filename": "extra.txt",
                    "content": extra_text,
                }
            ],
            "copy_files_from": {
                "source_slug": source["slug"],
                "files": ["notes.txt", "assets/blob.bin"],
            },
        },
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["added_file_count"] == 3
    assert set(b2["added_files"]) == {"extra.txt", "notes.txt", "assets/blob.bin"}
    by_path2 = {(f.get("path") or f["filename"]): f for f in b2["files"]}
    assert by_path2["extra.txt"]["sha256"] == _sha256(extra_text.encode("utf-8"))
    assert by_path2["notes.txt"]["sha256"] == _sha256(raw_map["notes.txt"])
    assert by_path2["assets/blob.bin"]["sha256"] == _sha256(raw_map["assets/blob.bin"])

    audit = _get_latest_audit(app, target_slug, "update")
    assert audit is not None
    assert audit.diff_summary["copied_from_slug"] == source["slug"]
    assert audit.diff_summary["copied_file_count"] == 2

    # 3. Multipart backward compatibility + copy_files_from form field
    mp_bytes = b"multipart append file\n"
    r3 = await client.post(
        f"/api/v1/entries/{target_slug}/files",
        headers=headers,
        data={
            "copy_files_from": json.dumps(
                {"source_slug": source["slug"], "files": ["dir1/dup.txt"]}
            )
        },
        files=[("files", ("mp.txt", mp_bytes, "text/plain"))],
    )
    assert r3.status_code == 200, r3.text
    b3 = r3.json()
    assert b3["added_file_count"] == 2
    assert set(b3["added_files"]) == {"mp.txt", "dir1/dup.txt"}
    by_path3 = {(f.get("path") or f["filename"]): f for f in b3["files"]}
    assert by_path3["mp.txt"]["sha256"] == _sha256(mp_bytes)
    assert by_path3["dir1/dup.txt"]["sha256"] == _sha256(raw_map["dir1/dup.txt"])

    # 4. Full-entry copy_files_from (omitting files) reports exact copied count
    target2_resp = await client.post(
        "/api/v1/entries",
        headers=headers,
        json={
            "summary": "Full copy target",
            "is_public": True,
            "files": [{"path": "existing.txt", "filename": "existing.txt", "content": "keep\n"}],
        },
    )
    assert target2_resp.status_code == 201, target2_resp.text
    target2_slug = target2_resp.json()["slug"]
    r4 = await client.post(
        f"/api/v1/entries/{target2_slug}/files",
        headers=headers,
        json={"copy_files_from": {"source_slug": source["slug"]}},
    )
    assert r4.status_code == 200, r4.text
    b4 = r4.json()
    assert b4["added_file_count"] == 4
    assert set(b4["added_files"]) == set(raw_map.keys())
    assert len(b4["files"]) == 5


@pytest.mark.asyncio
async def test_copy_files_from_auth_anti_enumeration_and_errors(app, client):
    alice_headers = await _register_and_auth(client, "alice")
    bob_headers = await _register_and_auth(client, "bob")

    # Alice creates a private entry
    priv_source, _ = await _create_source_entry(client, alice_headers, is_public=False)
    priv_slug = priv_source["slug"]

    # Bob gets 404 (anti-enumeration) on create
    r_priv_create = await client.post(
        "/api/v1/entries",
        headers=bob_headers,
        json={
            "summary": "Steal private",
            "copy_files_from": {"source_slug": priv_slug},
        },
    )
    assert r_priv_create.status_code == 404, r_priv_create.text

    # Unknown source also gets 404
    r_missing_create = await client.post(
        "/api/v1/entries",
        headers=bob_headers,
        json={
            "summary": "Missing source",
            "copy_files_from": {"source_slug": "does-not-exist-xyz"},
        },
    )
    assert r_missing_create.status_code == 404, r_missing_create.text

    # Bob creates his own target entry; append from Alice's private entry gets 404
    bob_target = await client.post(
        "/api/v1/entries",
        headers=bob_headers,
        json={
            "summary": "Bob target",
            "is_public": True,
            "files": [{"path": "bob.txt", "filename": "bob.txt", "content": "bob\n"}],
        },
    )
    assert bob_target.status_code == 201
    bob_slug = bob_target.json()["slug"]

    r_priv_append = await client.post(
        f"/api/v1/entries/{bob_slug}/files",
        headers=bob_headers,
        json={"copy_files_from": {"source_slug": priv_slug}},
    )
    assert r_priv_append.status_code == 404, r_priv_append.text

    # Missing file in explicit list -> 400
    r_missing_file = await client.post(
        "/api/v1/entries",
        headers=alice_headers,
        json={
            "summary": "Missing file ref",
            "copy_files_from": {"source_slug": priv_slug, "files": ["nope.txt"]},
        },
    )
    assert r_missing_file.status_code == 400, r_missing_file.text

    # Ambiguous basename -> 400
    r_ambig = await client.post(
        "/api/v1/entries",
        headers=alice_headers,
        json={
            "summary": "Ambiguous basename",
            "copy_files_from": {"source_slug": priv_slug, "files": ["dup.txt"]},
        },
    )
    assert r_ambig.status_code == 400, r_ambig.text

    # Duplicate target path in copy_files_from.files -> 400
    r_dup = await client.post(
        "/api/v1/entries",
        headers=alice_headers,
        json={
            "summary": "Duplicate copy ref",
            "copy_files_from": {
                "source_slug": priv_slug,
                "files": ["notes.txt", "notes.txt"],
            },
        },
    )
    assert r_dup.status_code == 400, r_dup.text

    # Explicit copy_files_from.files colliding with inline file -> 400
    r_collide_create = await client.post(
        "/api/v1/entries",
        headers=alice_headers,
        json={
            "summary": "Collide explicit copy",
            "files": [{"path": "notes.txt", "filename": "notes.txt", "content": "new\n"}],
            "copy_files_from": {
                "source_slug": priv_slug,
                "files": ["notes.txt"],
            },
        },
    )
    assert r_collide_create.status_code == 400, r_collide_create.text

    # Append colliding with existing target file -> 409
    r_collide_append = await client.post(
        f"/api/v1/entries/{bob_slug}/files",
        headers=bob_headers,
        json={"files": [{"path": "bob.txt", "filename": "bob.txt", "content": "overwrite\n"}]},
    )
    assert r_collide_append.status_code == 409, r_collide_append.text

    # Size / file-count limit enforced on copy_files_from (413)
    orig_max_files = app.state.config.limits.max_entry_files
    try:
        app.state.config.limits.max_entry_files = 2
        r_limit = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={
                "summary": "Exceeds max_entry_files",
                "copy_files_from": {"source_slug": priv_slug},
            },
        )
        assert r_limit.status_code == 413, r_limit.text
    finally:
        app.state.config.limits.max_entry_files = orig_max_files


@pytest.mark.asyncio
async def test_copy_files_from_team_visibility(client):
    alice_headers = await _register_and_auth(client, "alice")
    member_headers = await _register_and_auth(client, "member")
    outsider_headers = await _register_and_auth(client, "outsider")

    team_resp = await client.post(
        "/api/v1/teams",
        headers=alice_headers,
        json={"name": "CopyTeam"},
    )
    assert team_resp.status_code == 201, team_resp.text
    team_slug = team_resp.json()["slug"]

    add_mem = await client.post(
        f"/api/v1/teams/{team_slug}/members",
        headers=alice_headers,
        json={"username": "member"},
    )
    assert add_mem.status_code in (200, 201), add_mem.text

    team_source, _ = await _create_source_entry(
        client, alice_headers, is_public=False, team_id=team_slug
    )

    # Team member can copy
    r_mem = await client.post(
        "/api/v1/entries",
        headers=member_headers,
        json={
            "summary": "Member copy from team",
            "is_public": False,
            "copy_files_from": {"source_slug": team_source["slug"], "files": ["notes.txt"]},
        },
    )
    assert r_mem.status_code == 201, r_mem.text

    # Outsider gets 404 anti-enumeration
    r_out = await client.post(
        "/api/v1/entries",
        headers=outsider_headers,
        json={
            "summary": "Outsider copy from team",
            "is_public": False,
            "copy_files_from": {"source_slug": team_source["slug"], "files": ["notes.txt"]},
        },
    )
    assert r_out.status_code == 404, r_out.text
