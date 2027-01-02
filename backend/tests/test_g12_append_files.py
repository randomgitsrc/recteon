"""Contract tests for G12-C1: existing-entry file append & hardened update_entry.

# contract: G12-C1
"""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, select

from recteon.auth import create_access_token
from recteon.exceptions import ConflictError, PayloadTooLargeError
from recteon.main import create_app
from recteon.models import Entry, EntryAuditEvent, EntryStatus, User

# Minimal valid PNG & JPEG binary headers + payload bytes
_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)
_JPG_BYTES = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c"
    b"\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c"
    b"\xff\xd9"
)
_BANNER_BYTES = _PNG_BYTES + b"nested-banner-payload-bytes"
_UNICODE_BYTES = _PNG_BYTES + b"unicode-design-final-v2"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _setup_app(tmp_path: Path):
    app = create_app(data_dir=tmp_path / "data")
    with Session(app.state.engine) as session:
        owner = User(username="alice", password_hash="x", is_active=True, is_admin=False)
        other = User(username="bob", password_hash="x", is_active=True, is_admin=False)
        session.add(owner)
        session.add(other)
        session.commit()
        session.refresh(owner)
        session.refresh(other)
    from recteon.auth import _load_or_generate_secret_key

    secret_key = _load_or_generate_secret_key(app.state.config.auth.secret_key)
    owner_token = create_access_token(user_id=owner.id, secret_key=secret_key)
    other_token = create_access_token(user_id=other.id, secret_key=secret_key)
    return (
        app,
        owner,
        other,
        {"Authorization": f"Bearer {owner_token}"},
        {"Authorization": f"Bearer {other_token}"},
    )


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_append_multifile_binary_nested_unicode_and_sha256_roundtrip(tmp_path: Path):
    """POST /api/v1/entries/{slug}/files preserves PNG, JPG, nested subdir, and Unicode filenames byte-for-byte."""
    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        create_resp = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "G12 append binary test",
                "is_public": True,
                "files": [
                    {
                        "filename": "index.html",
                        "content": "<h1>Original Primary</h1>",
                        "is_primary": True,
                    }
                ],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        slug = create_resp.json()["slug"]
        orig_primary_id = create_resp.json()["files"][0]["id"]

        append_resp = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=owner_headers,
            files=[
                ("files", ("photo.png", _PNG_BYTES, "image/png")),
                ("files", ("cover.jpg", _JPG_BYTES, "image/jpeg")),
                ("files", ("banner.png", _BANNER_BYTES, "image/png")),
                ("files", ("设计稿_最终版.png", _UNICODE_BYTES, "image/png")),
            ],
            data={
                "paths": [
                    "photo.png",
                    "cover.jpg",
                    "assets/ui/banner.png",
                    "设计稿_最终版.png",
                ]
            },
        )
        assert append_resp.status_code == 200, append_resp.text
        body = append_resp.json()
        assert len(body["files"]) == 5

        by_eff = {(f["path"] or f["filename"]): f for f in body["files"]}

        # Original is_primary file MUST remain untouched
        assert by_eff["index.html"]["id"] == orig_primary_id
        assert by_eff["index.html"]["is_primary"] is True
        for key in ("photo.png", "cover.jpg", "assets/ui/banner.png", "设计稿_最终版.png"):
            assert by_eff[key]["is_primary"] is False

        # Verify byte-exact SHA-256 download via /content
        expected = {
            "photo.png": _PNG_BYTES,
            "cover.jpg": _JPG_BYTES,
            "assets/ui/banner.png": _BANNER_BYTES,
            "设计稿_最终版.png": _UNICODE_BYTES,
        }
        for eff_path, raw_expected in expected.items():
            fid = by_eff[eff_path]["id"]
            dl = await client.get(f"/api/v1/entries/{slug}/files/{fid}/content")
            assert dl.status_code == 200, f"failed download for {eff_path}: {dl.text}"
            assert dl.content == raw_expected
            assert _sha256(dl.content) == _sha256(raw_expected)

        # Verify audit event recorded the appended files
        with Session(app.state.engine) as session:
            events = session.exec(
                select(EntryAuditEvent)
                .where(EntryAuditEvent.entry_slug == slug, EntryAuditEvent.action == "update")
                .order_by(EntryAuditEvent.id.desc())
            ).all()
            assert len(events) >= 1
            diff = events[0].diff_summary or {}
            assert diff.get("files_added") == 4
            assert "assets/ui/banner.png" in (diff.get("added_paths") or [])


@pytest.mark.asyncio
async def test_append_path_prefix_and_idempotency_key(tmp_path: Path):
    """path_prefix namespaces uploaded files, and Idempotency-Key returns same response without duplicating."""
    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        created = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "G12 prefix & idem",
                "files": [{"filename": "README.md", "content": "hello"}],
            },
        )
        assert created.status_code == 201
        slug = created.json()["slug"]

        headers = {**owner_headers, "Idempotency-Key": "append-key-001"}
        resp1 = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=headers,
            files=[("files", ("logo.png", _PNG_BYTES, "image/png"))],
            data={"path_prefix": "assets/icons"},
        )
        assert resp1.status_code == 200, resp1.text
        data1 = resp1.json()
        assert any(f["path"] == "assets/icons/logo.png" for f in data1["files"])

        # Retry with identical Idempotency-Key must NOT duplicate or raise 422
        resp2 = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=headers,
            files=[("files", ("logo.png", _PNG_BYTES, "image/png"))],
            data={"path_prefix": "assets/icons"},
        )
        assert resp2.status_code == 200, resp2.text
        assert resp2.json() == data1


@pytest.mark.asyncio
async def test_append_auth_traversal_and_duplicate_guards(tmp_path: Path):
    """Anonymous -> 401, non-owner -> 404 (anti-enum), traversal -> 403, duplicate -> 422."""
    app, _owner, _other, owner_headers, other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        created = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "G12 security",
                "is_public": False,
                "files": [{"filename": "existing.txt", "content": "ok"}],
            },
        )
        assert created.status_code == 201
        slug = created.json()["slug"]

        # Anonymous caller -> 401
        anon = await client.post(
            f"/api/v1/entries/{slug}/files",
            files=[("files", ("a.png", _PNG_BYTES, "image/png"))],
        )
        assert anon.status_code == 401

        # Non-owner -> denied (404 per repo anti-enumeration L4 contract)
        non_owner = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=other_headers,
            files=[("files", ("a.png", _PNG_BYTES, "image/png"))],
        )
        assert non_owner.status_code in (403, 404)

        # Path traversal via filename
        trav1 = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=owner_headers,
            files=[("files", ("../evil.png", _PNG_BYTES, "image/png"))],
        )
        assert trav1.status_code == 403

        # Path traversal via path_prefix
        trav2 = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=owner_headers,
            files=[("files", ("evil.png", _PNG_BYTES, "image/png"))],
            data={"path_prefix": "../../etc"},
        )
        assert trav2.status_code == 403

        # Duplicate path -> 422
        dup = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=owner_headers,
            files=[("files", ("existing.txt", b"new", "text/plain"))],
        )
        assert dup.status_code == 422


@pytest.mark.asyncio
async def test_append_enforces_max_entry_files_and_max_entry_size(tmp_path: Path):
    """Per-entry max_entry_files and max_entry_size limits raise 413 before writing any file."""
    app, owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    app.state.config.limits.max_entry_files = 2
    app.state.config.limits.max_entry_size = 100

    async with _client(app) as client:
        created = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "G12 limits",
                "files": [{"filename": "seed.txt", "content": "a" * 40}],
            },
        )
        assert created.status_code == 201
        slug = created.json()["slug"]
        entry_id = created.json()["id"]
        entry_dir = app.state.entry_service.storage.get_entry_data_dir(entry_id)

        # Exceed max_entry_files (1 existing + 2 new = 3 > 2)
        too_many = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=owner_headers,
            files=[
                ("files", ("f1.txt", b"x", "text/plain")),
                ("files", ("f2.txt", b"y", "text/plain")),
            ],
        )
        assert too_many.status_code == 413

        # Exceed max_entry_size (40 existing + 70 new = 110 > 100)
        too_big = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=owner_headers,
            files=[("files", ("big.bin", b"z" * 70, "application/octet-stream"))],
        )
        assert too_big.status_code == 413

        # Zero extra files written to disk
        assert sorted(p.name for p in entry_dir.rglob("*") if p.is_file()) == ["seed.txt"]


@pytest.mark.asyncio
async def test_append_rollback_leaves_zero_disk_residue_on_mid_batch_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """If writing file #2 in a batch fails, file #1 and its empty parent dir are rolled back."""
    app, owner, _other, _owner_headers, _other_headers = _setup_app(tmp_path)
    service = app.state.entry_service
    created, _ = service.create_entry(
        summary="G12 rollback",
        files_data=[{"filename": "seed.txt", "content": "seed"}],
        current_user_id=owner.id,
    )
    entry_dir = service.storage.get_entry_data_dir(created.id)
    orig_write = service.storage.write_file
    calls = {"n": 0}

    def _flaky_write(entry_id: int, filename: str, content: bytes, file_path: str | None = None):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("Simulated mid-batch disk failure")
        return orig_write(entry_id=entry_id, filename=filename, content=content, file_path=file_path)

    monkeypatch.setattr(service.storage, "write_file", _flaky_write)

    with pytest.raises(OSError, match="Simulated mid-batch disk failure"):
        service.update_entry(
            slug=created.slug,
            add_files=[
                {"path": "nested/deep/first.png", "filename": "first.png", "content_base64": "iVBORw0KGgo="},
                {"path": "nested/deep/second.png", "filename": "second.png", "content_base64": "iVBORw0KGgo="},
            ],
            current_user_id=owner.id,
        )

    # Zero newly written files or empty directories remain on disk
    remaining_files = sorted(str(p.relative_to(entry_dir)) for p in entry_dir.rglob("*") if p.is_file())
    remaining_dirs = sorted(str(p.relative_to(entry_dir)) for p in entry_dir.rglob("*") if p.is_dir())
    assert remaining_files == ["seed.txt"]
    assert remaining_dirs == []

    # DB also rolled back to 1 file
    entry_after = service.get_entry(created.slug, current_user_id=owner.id)
    assert len(entry_after.files) == 1


@pytest.mark.asyncio
async def test_append_blocks_archived_and_expired_entries(tmp_path: Path):
    """Appending files to ARCHIVED or expired entries raises 409 ConflictError."""
    app, owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    service = app.state.entry_service

    # Archived entry
    archived_entry, _ = service.create_entry(
        summary="G12 archived",
        files_data=[{"filename": "keep.txt", "content": "keep"}],
        current_user_id=owner.id,
    )
    service.update_entry(
        slug=archived_entry.slug,
        status=EntryStatus.ARCHIVED,
        current_user_id=owner.id,
    )
    with pytest.raises(ConflictError, match="archived"):
        service.update_entry(
            slug=archived_entry.slug,
            add_files=[{"filename": "new.txt", "content": "nope"}],
            current_user_id=owner.id,
        )

    # Expired entry
    expired_entry, _ = service.create_entry(
        summary="G12 expired",
        files_data=[{"filename": "keep.txt", "content": "keep"}],
        current_user_id=owner.id,
    )
    with Session(app.state.engine) as session:
        row = session.exec(select(Entry).where(Entry.id == expired_entry.id)).first()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        session.add(row)
        session.commit()

    async with _client(app) as client:
        resp_arch = await client.post(
            f"/api/v1/entries/{archived_entry.slug}/files",
            headers=owner_headers,
            files=[("files", ("new.txt", b"nope", "text/plain"))],
        )
        assert resp_arch.status_code == 409

        resp_exp = await client.post(
            f"/api/v1/entries/{expired_entry.slug}/files",
            headers=owner_headers,
            files=[("files", ("new.txt", b"nope", "text/plain"))],
        )
        assert resp_exp.status_code == 409


@pytest.mark.asyncio
async def test_append_concurrent_quota_consistency(tmp_path: Path):
    """Concurrent appends racing against max_entry_files never exceed the configured cap."""
    app, owner, _other, _owner_headers, _other_headers = _setup_app(tmp_path)
    app.state.config.limits.max_entry_files = 3
    service = app.state.entry_service

    created, _ = service.create_entry(
        summary="G12 concurrent quota",
        files_data=[{"filename": "seed.txt", "content": "seed"}],
        current_user_id=owner.id,
    )

    def _try_append(idx: int) -> str:
        try:
            service.update_entry(
                slug=created.slug,
                add_files=[{"filename": f"c_{idx}.txt", "content": f"data-{idx}"}],
                current_user_id=owner.id,
            )
            return "ok"
        except PayloadTooLargeError:
            return "413"

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(_try_append, range(5)))

    assert results.count("ok") == 2
    assert results.count("413") == 3
    final = service.get_entry(created.slug, current_user_id=owner.id)
    assert len(final.files) == 3


@pytest.mark.asyncio
async def test_append_preserves_existing_share_link(tmp_path: Path):
    """Appending files to a private entry keeps an existing share token valid and exposes new files."""
    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        created = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "G12 share safe",
                "is_public": False,
                "files": [{"filename": "orig.txt", "content": "secret-orig"}],
            },
        )
        assert created.status_code == 201
        slug = created.json()["slug"]

        share_resp = await client.post(
            f"/api/v1/entries/{slug}/shares",
            headers=owner_headers,
            json={"expires_in": "1d"},
        )
        assert share_resp.status_code in (200, 201), share_resp.text
        from urllib.parse import parse_qs, urlparse

        token = parse_qs(urlparse(share_resp.json()["share_url"]).query)["share"][0]

        append_resp = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=owner_headers,
            files=[("files", ("extra.png", _PNG_BYTES, "image/png"))],
        )
        assert append_resp.status_code == 200

        # G16: newly created share links pin to head_version (v1) by default and remain valid after append
        shared_view = await client.get(f"/api/v1/entries/{slug}", params={"share": token})
        assert shared_view.status_code == 200
        names = {f["filename"] for f in shared_view.json()["files"]}
        assert names == {"orig.txt"}
        assert shared_view.json()["resolved_version"] == 1
        client.cookies.clear()
        owner_view = await client.get(f"/api/v1/entries/{slug}", headers=owner_headers)
        assert owner_view.status_code == 200
        assert {f["filename"] for f in owner_view.json()["files"]} == {"orig.txt", "extra.png"}


@pytest.mark.asyncio
async def test_append_idempotency_key_checks_payload_fingerprint(tmp_path: Path):
    """Same Idempotency-Key with same payload replays 200; different payload returns 409."""
    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        created = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "G12 idempotency fingerprint",
                "files": [{"filename": "seed.md", "content": "# seed"}],
            },
        )
        assert created.status_code == 201
        slug = created.json()["slug"]
        headers = {**owner_headers, "Idempotency-Key": "g12-fp-key-1"}

        first = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=headers,
            files=[("files", ("note.txt", b"same-content", "text/plain"))],
        )
        assert first.status_code == 200

        replay = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=headers,
            files=[("files", ("note.txt", b"same-content", "text/plain"))],
        )
        assert replay.status_code == 200
        assert replay.json()["files"] == first.json()["files"]

        mismatch = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers=headers,
            files=[("files", ("note.txt", b"different-content", "text/plain"))],
        )
        assert mismatch.status_code == 409


@pytest.mark.asyncio
async def test_w0_idempotency_replay_enforces_write_scope_and_entry_status(tmp_path: Path):
    """W0: Cached Idempotency-Key MUST NOT bypass read-only scope, archived, expired, or deleted checks."""
    app, owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    from recteon.services.apikey_service import get_apikey_service
    raw_ro_key = get_apikey_service(app).create_api_key(user_id=owner.id, name="ro-key", scopes=["read"]).key
    ro_headers = {"Authorization": f"Bearer {raw_ro_key}"}

    async with _client(app) as client:
        created = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "W0 status & scope guard",
                "files": [{"filename": "seed.txt", "content": "seed"}],
            },
        )
        assert created.status_code == 201
        slug = created.json()["slug"]
        entry_id = created.json()["id"]

        idem_key = "w0-guard-key-1"
        first = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers={**owner_headers, "Idempotency-Key": idem_key},
            files=[("files", ("a.txt", b"hello-w0", "text/plain"))],
        )
        assert first.status_code == 200, first.text

        # 1. Read-only API key with same Idempotency-Key -> 403 (must NOT replay cached 200)
        ro_replay = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers={**ro_headers, "Idempotency-Key": idem_key},
            files=[("files", ("a.txt", b"hello-w0", "text/plain"))],
        )
        assert ro_replay.status_code == 403, ro_replay.text

        # 2. Archived entry -> 409 (must NOT replay cached 200)
        app.state.entry_service.update_entry(
            slug=slug,
            status=EntryStatus.ARCHIVED,
            current_user_id=owner.id,
        )
        arch_replay = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers={**owner_headers, "Idempotency-Key": idem_key},
            files=[("files", ("a.txt", b"hello-w0", "text/plain"))],
        )
        assert arch_replay.status_code == 409, arch_replay.text

        # Restore active, then mark expired -> 409
        app.state.entry_service.update_entry(
            slug=slug,
            status=EntryStatus.ACTIVE,
            current_user_id=owner.id,
        )
        with Session(app.state.engine) as session:
            row = session.exec(select(Entry).where(Entry.id == entry_id)).first()
            row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            session.add(row)
            session.commit()

        exp_replay = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers={**owner_headers, "Idempotency-Key": idem_key},
            files=[("files", ("a.txt", b"hello-w0", "text/plain"))],
        )
        assert exp_replay.status_code == 409, exp_replay.text

        # Clear expiry, delete entry -> 404
        with Session(app.state.engine) as session:
            row = session.exec(select(Entry).where(Entry.id == entry_id)).first()
            row.expires_at = None
            session.add(row)
            session.commit()
        del_resp = await client.delete(f"/api/v1/entries/{slug}", headers=owner_headers)
        assert del_resp.status_code in (200, 204), del_resp.text

        del_replay = await client.post(
            f"/api/v1/entries/{slug}/files",
            headers={**owner_headers, "Idempotency-Key": idem_key},
            files=[("files", ("a.txt", b"hello-w0", "text/plain"))],
        )
        assert del_replay.status_code == 404, del_replay.text


@pytest.mark.asyncio
async def test_w0_idempotency_bound_to_entry_id_not_reused_slug(tmp_path: Path):
    """W0: Deleting an entry and recreating the same slug must NOT hit the old entry's cache."""
    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        c1 = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "slug": "reused-w0-slug",
                "summary": "First entry",
                "files": [{"filename": "seed1.txt", "content": "one"}],
            },
        )
        assert c1.status_code == 201, c1.text
        id1 = c1.json()["id"]

        idem_key = "w0-slug-reuse-key"
        r1 = await client.post(
            "/api/v1/entries/reused-w0-slug/files",
            headers={**owner_headers, "Idempotency-Key": idem_key},
            files=[("files", ("shared.txt", b"payload-v1", "text/plain"))],
        )
        assert r1.status_code == 200
        assert r1.json()["id"] == id1

        # Hard-delete and remove tombstone so slug can be recreated cleanly with a new entry_id
        await client.delete("/api/v1/entries/reused-w0-slug", headers=owner_headers)
        from recteon.models import EntryTombstone

        with Session(app.state.engine) as session:
            tomb = session.exec(select(EntryTombstone).where(EntryTombstone.slug == "reused-w0-slug")).first()
            if tomb:
                session.delete(tomb)
                session.commit()

        c2 = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "slug": "reused-w0-slug",
                "summary": "Second entry",
                "files": [{"filename": "seed2.txt", "content": "two"}],
            },
        )
        assert c2.status_code == 201, c2.text
        id2 = c2.json()["id"]
        assert id2 != id1

        r2 = await client.post(
            "/api/v1/entries/reused-w0-slug/files",
            headers={**owner_headers, "Idempotency-Key": idem_key},
            files=[("files", ("shared.txt", b"payload-v1", "text/plain"))],
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["id"] == id2
        assert any(f["filename"] == "seed2.txt" for f in r2.json()["files"])


@pytest.mark.asyncio
async def test_w0_concurrent_same_idempotency_key_succeeds_without_duplicate_error(tmp_path: Path):
    """W0: Concurrent identical Idempotency-Key requests serialize and both return 200."""
    import asyncio

    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        created = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "W0 concurrent idem",
                "files": [{"filename": "seed.txt", "content": "seed"}],
            },
        )
        assert created.status_code == 201
        slug = created.json()["slug"]
        headers = {**owner_headers, "Idempotency-Key": "w0-concurrent-key-1"}

        async def _send():
            return await client.post(
                f"/api/v1/entries/{slug}/files",
                headers=headers,
                files=[("files", ("concurrent.png", _PNG_BYTES, "image/png"))],
            )

        res1, res2 = await asyncio.gather(_send(), _send())
        assert res1.status_code == 200, res1.text
        assert res2.status_code == 200, res2.text
        assert res1.json()["files"] == res2.json()["files"]
        assert len(res1.json()["files"]) == 2
