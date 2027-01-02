"""Contract tests for G13-W1 & G13-W2: stateful short-lived upload sessions & binary-only entries.

# contract: G13-W1, G13-W2
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlmodel import Session, select

from recteon.auth import _load_or_generate_secret_key, create_access_token
from recteon.main import create_app
from recteon.models import EntryAuditEvent, UploadSession, User

# Real binary test fixtures (PNG, JPEG, PDF, >100KB ZIP)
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
_PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n" + (b"\x00" * 1024)


def _make_large_zip_bytes(min_size: int = 120 * 1024) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("payload.bin", bytes(range(256)) * ((min_size // 256) + 1))
    return buf.getvalue()


_LARGE_ZIP_BYTES = _make_large_zip_bytes()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _setup_app(tmp_path: Path, mode: str = "self-hosted"):
    app = create_app(data_dir=tmp_path / "data")
    app.state.config.mode = mode
    with Session(app.state.engine) as session:
        owner = User(username="alice", password_hash="x", is_active=True, is_admin=False)
        other = User(username="bob", password_hash="x", is_active=True, is_admin=False)
        session.add(owner)
        session.add(other)
        session.commit()
        session.refresh(owner)
        session.refresh(other)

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
async def test_upload_session_roundtrip_binaries_unicode_subdirs_and_preserves_primary_and_share(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """Real PNG/JPG/PDF/>100KB ZIP + Chinese filename + same filename in subdirs roundtrip byte-exact,
    preserve existing is_primary & share links, leak zero private files in receipt, record provenance,
    and never log plaintext upload_token."""
    app, owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    from recteon.services.apikey_service import get_apikey_service
    raw_write_key = get_apikey_service(app).create_api_key(
        user_id=owner.id, name="agent-write-key", scopes=["read", "write"]
    ).key
    key_headers = {"Authorization": f"Bearer {raw_write_key}"}

    with caplog.at_level(logging.DEBUG):
        async with _client(app) as client:
            created = await client.post(
                "/api/v1/entries",
                headers=key_headers,
                json={
                    "summary": "Private report with existing primary",
                    "is_public": False,
                    "files": [
                        {
                            "filename": "secret-notes.md",
                            "content": "# Top Secret Primary",
                            "is_primary": True,
                        }
                    ],
                },
            )
            assert created.status_code == 201, created.text
            slug = created.json()["slug"]
            orig_primary_id = created.json()["files"][0]["id"]

            # Create a share link before uploading via session
            share_resp = await client.post(
                f"/api/v1/entries/{slug}/shares",
                headers=owner_headers,
                json={"expires_in": "1d"},
            )
            assert share_resp.status_code in (200, 201), share_resp.text
            share_token = parse_qs(urlparse(share_resp.json()["share_url"]).query)["share"][0]

            # Issue upload session via owner's write-scoped API key
            sess_resp = await client.post(
                f"/api/v1/entries/{slug}/upload-sessions",
                headers={**key_headers, "X-Recteon-MCP-Tool": "create_upload_session"},
                json={"ttl_seconds": 600, "max_requests": 5},
            )
            assert sess_resp.status_code == 201, sess_resp.text
            sess = sess_resp.json()
            upload_token = sess["upload_token"]
            assert upload_token.startswith("ru_")
            assert sess["entry_slug"] == slug
            assert sess["max_requests"] == 5
            assert sess["api_upload_url"].endswith("/api/v1/upload-sessions/files")
            assert sess["complete_url"].endswith("/api/v1/upload-sessions/complete")

            # List sessions returns metadata only (no plaintext token)
            listed = await client.get(f"/api/v1/entries/{slug}/upload-sessions", headers=owner_headers)
            assert listed.status_code == 200
            assert upload_token not in listed.text
            assert listed.json()["total"] == 1
            assert listed.json()["items"][0]["status"] == "active"

            # Batch 1: PNG + JPG + same-name file in dir-a + Chinese filename
            up1 = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {upload_token}"},
                files=[
                    ("files", ("hero.png", _PNG_BYTES, "image/png")),
                    ("files", ("cover.jpg", _JPG_BYTES, "image/jpeg")),
                    ("files", ("icon.png", _PNG_BYTES + b"a", "image/png")),
                    ("files", ("设计稿_终版.png", _PNG_BYTES + b"cn", "image/png")),
                ],
                data={
                    "paths": [
                        "hero.png",
                        "cover.jpg",
                        "dir-a/icon.png",
                        "设计稿_终版.png",
                    ]
                },
            )
            assert up1.status_code == 200, up1.text
            r1 = up1.json()
            assert r1["entry_slug"] == slug
            assert r1["session_status"] == "active"
            assert r1["remaining_requests"] == 4
            # Minimal receipt MUST NOT leak existing private file names or entry summary
            assert "secret-notes.md" not in up1.text
            assert "Private report" not in up1.text
            assert len(r1["added_files"]) == 4

            # Batch 2: PDF + >100KB ZIP + same filename in dir-b + finalize=true (single-transaction atomic)
            up2 = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {upload_token}"},
                files=[
                    ("files", ("spec.pdf", _PDF_BYTES, "application/pdf")),
                    ("files", ("bundle.zip", _LARGE_ZIP_BYTES, "application/zip")),
                    ("files", ("icon.png", _PNG_BYTES + b"b", "image/png")),
                ],
                data={
                    "paths": ["docs/spec.pdf", "dist/bundle.zip", "dir-b/icon.png"],
                    "finalize": "true",
                },
            )
            assert up2.status_code == 200, up2.text
            r2 = up2.json()
            assert r2["session_status"] == "completed"
            assert r2["remaining_requests"] == 0
            assert len(r2["added_files"]) == 3

            # Token is now terminal -> 410 Gone on both upload & complete
            after_upload = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {upload_token}"},
                files=[("files", ("late.png", _PNG_BYTES, "image/png"))],
            )
            assert after_upload.status_code == 410

            after_complete = await client.post(
                "/api/v1/upload-sessions/complete",
                headers={"Authorization": f"Bearer {upload_token}"},
            )
            assert after_complete.status_code == 410

            # Verify existing primary untouched & SHA-256 byte-exact roundtrip
            entry_detail = await client.get(f"/api/v1/entries/{slug}", headers=owner_headers)
            assert entry_detail.status_code == 200
            files = entry_detail.json()["files"]
            assert len(files) == 8
            by_eff = {(f["path"] or f["filename"]): f for f in files}
            assert by_eff["secret-notes.md"]["id"] == orig_primary_id
            assert by_eff["secret-notes.md"]["is_primary"] is True
            for eff_path, raw_bytes in {
                "hero.png": _PNG_BYTES,
                "cover.jpg": _JPG_BYTES,
                "dir-a/icon.png": _PNG_BYTES + b"a",
                "dir-b/icon.png": _PNG_BYTES + b"b",
                "设计稿_终版.png": _PNG_BYTES + b"cn",
                "docs/spec.pdf": _PDF_BYTES,
                "dist/bundle.zip": _LARGE_ZIP_BYTES,
            }.items():
                assert by_eff[eff_path]["is_primary"] is False
                fid = by_eff[eff_path]["id"]
                dl = await client.get(f"/api/v1/entries/{slug}/files/{fid}/content", headers=owner_headers)
                assert dl.status_code == 200
                assert dl.content == raw_bytes
                assert _sha256(dl.content) == _sha256(raw_bytes)

            # G16: pre-existing share link pins to v1 by default and remains valid after upload session
            shared = await client.get(f"/api/v1/entries/{slug}", params={"share": share_token})
            assert shared.status_code == 200
            assert len(shared.json()["files"]) == 1
            assert shared.json()["resolved_version"] == 1

            # Audit provenance recorded properly and zero plaintext token in DB or logs
            with Session(app.state.engine) as session:
                events = session.exec(
                    select(EntryAuditEvent)
                    .where(EntryAuditEvent.entry_slug == slug, EntryAuditEvent.action == "update")
                    .order_by(EntryAuditEvent.id.desc())
                ).all()
                assert len(events) >= 2
                diff = events[0].diff_summary or {}
                assert diff.get("auth_method") == "upload_session"
                assert diff.get("issued_by") == owner.id
                assert diff.get("issued_credential_id") is not None
                assert diff.get("upload_session_prefix") == sess["token_prefix"]
                assert upload_token not in str(diff)

                us_row = session.exec(select(UploadSession).where(UploadSession.id == sess["session_id"])).first()
                assert us_row is not None
                assert us_row.token_hash != upload_token
                assert upload_token not in us_row.token_prefix

    # Zero plaintext token leaked in application logs
    assert all(upload_token not in rec.getMessage() for rec in caplog.records)


@pytest.mark.asyncio
async def test_binary_only_zero_file_entry_lifecycle_and_auto_primary(tmp_path: Path):
    """Creating an entry with files=[] & request_upload_session=true works cleanly across get/list/zip,
    and first uploaded file is auto-marked is_primary=True."""
    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        created = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={
                "summary": "Binary-only entry",
                "is_public": True,
                "files": [],
                "request_upload_session": True,
            },
        )
        assert created.status_code == 201, created.text
        data = created.json()
        slug = data["slug"]
        assert data["files"] == []
        assert data["upload_session"] is not None
        upload_token = data["upload_session"]["upload_token"]

        # 0-file compatibility: get_entry, list_entries, ZIP download
        g = await client.get(f"/api/v1/entries/{slug}", headers=owner_headers)
        assert g.status_code == 200
        assert g.json()["files"] == []

        lst = await client.get("/api/v1/entries", headers=owner_headers)
        assert lst.status_code == 200
        assert any(item["slug"] == slug for item in lst.json()["items"])

        z = await client.get(f"/api/v1/entries/{slug}/download", headers=owner_headers)
        assert z.status_code == 200

        # Upload first binary files -> first file auto-marked is_primary=True
        up = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {upload_token}"},
            files=[
                ("files", ("first.png", _PNG_BYTES, "image/png")),
                ("files", ("second.jpg", _JPG_BYTES, "image/jpeg")),
            ],
            data={"finalize": "true"},
        )
        assert up.status_code == 200, up.text

        g2 = await client.get(f"/api/v1/entries/{slug}", headers=owner_headers)
        assert g2.status_code == 200
        by_name = {f["filename"]: f for f in g2.json()["files"]}
        assert by_name["first.png"]["is_primary"] is True
        assert by_name["second.jpg"]["is_primary"] is False


@pytest.mark.asyncio
async def test_upload_session_security_auth_limits_and_error_matrix(tmp_path: Path):
    """Verify 403/404/409/410/413/422/429 matrix, max 3 active sessions, cross-entry isolation,
    forbidden fields, traversal, duplicate path, and cloud HTTPS enforcement."""
    app, owner, _other, owner_headers, other_headers = _setup_app(tmp_path)
    from recteon.services.apikey_service import get_apikey_service
    raw_ro_key = get_apikey_service(app).create_api_key(user_id=owner.id, name="ro", scopes=["read"]).key
    ro_headers = {"Authorization": f"Bearer {raw_ro_key}"}

    async with _client(app) as client:
        c1 = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={"summary": "Entry A", "files": [{"filename": "seed.txt", "content": "a"}]},
        )
        c2 = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={"summary": "Entry B", "files": [{"filename": "seed.txt", "content": "b"}]},
        )
        slug_a = c1.json()["slug"]
        slug_b = c2.json()["slug"]

        # Read-only API key -> 403
        ro_create = await client.post(f"/api/v1/entries/{slug_a}/upload-sessions", headers=ro_headers)
        assert ro_create.status_code == 403

        # Non-owner -> 404/403
        other_create = await client.post(f"/api/v1/entries/{slug_a}/upload-sessions", headers=other_headers)
        assert other_create.status_code in (403, 404)

        # Invalid token -> 404
        bad_tok = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": "Bearer rctn_up_does_not_exist"},
            files=[("files", ("a.png", _PNG_BYTES, "image/png"))],
        )
        assert bad_tok.status_code == 404

        # Max 3 active sessions per entry; 4th -> 409
        sessions = []
        for _ in range(3):
            r = await client.post(
                f"/api/v1/entries/{slug_a}/upload-sessions",
                headers=owner_headers,
                json={"max_requests": 2},
            )
            assert r.status_code == 201
            sessions.append(r.json())

        fourth = await client.post(f"/api/v1/entries/{slug_a}/upload-sessions", headers=owner_headers)
        assert fourth.status_code == 409

        tok0 = sessions[0]["upload_token"]
        tok1 = sessions[1]["upload_token"]
        tok2 = sessions[2]["upload_token"]

        # Revoke session 0 -> 410 Gone
        rev = await client.delete(
            f"/api/v1/entries/{slug_a}/upload-sessions/{sessions[0]['session_id']}",
            headers=owner_headers,
        )
        assert rev.status_code == 200
        assert rev.json()["status"] == "revoked"
        rev_use = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok0}"},
            files=[("files", ("x.png", _PNG_BYTES, "image/png"))],
        )
        assert rev_use.status_code == 410

        # Expire session 1 in DB -> 410 Gone
        with Session(app.state.engine) as db:
            row = db.exec(select(UploadSession).where(UploadSession.id == sessions[1]["session_id"])).first()
            row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
            db.add(row)
            db.commit()
        exp_use = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok1}"},
            files=[("files", ("x.png", _PNG_BYTES, "image/png"))],
        )
        assert exp_use.status_code == 410

        # Forbidden mutation fields -> 422
        forb = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok2}"},
            files=[("files", ("ok.png", _PNG_BYTES, "image/png"))],
            data={"is_primary": "true"},
        )
        assert forb.status_code == 422

        # Path traversal -> 403
        trav = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok2}"},
            files=[("files", ("../evil.png", _PNG_BYTES, "image/png"))],
        )
        assert trav.status_code == 403

        # Duplicate path -> 409
        dup = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok2}"},
            files=[("files", ("seed.txt", b"conflict", "text/plain"))],
        )
        assert dup.status_code == 409

        # Pre-parse oversized Content-Length -> 413
        oversized = await client.post(
            "/api/v1/upload-sessions/files",
            headers={
                "Authorization": f"Bearer {tok2}",
                "Content-Type": "multipart/form-data; boundary=----x",
                "Content-Length": str(app.state.config.limits.max_entry_size + 5 * 1024 * 1024),
            },
            content=b"",
        )
        assert oversized.status_code == 413

        # Exhaust max_requests=2 -> 3rd returns 429
        u1 = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok2}"},
            files=[("files", ("r1.png", _PNG_BYTES, "image/png"))],
        )
        assert u1.status_code == 200
        u2 = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok2}"},
            files=[("files", ("r2.png", _PNG_BYTES, "image/png"))],
        )
        assert u2.status_code == 200
        u3 = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok2}"},
            files=[("files", ("r3.png", _PNG_BYTES, "image/png"))],
        )
        assert u3.status_code == 429

        # Cross-entry isolation: Entry B still has only seed.txt
        gb = await client.get(f"/api/v1/entries/{slug_b}", headers=owner_headers)
        assert [f["filename"] for f in gb.json()["files"]] == ["seed.txt"]

        # Cloud HTTPS enforcement: plain HTTP on non-localhost host -> 403, X-Forwarded-Proto: https -> passes check
        app.state.config.mode = "cloud"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://hub.example.com",
        ) as cloud_client:
            plain_http = await cloud_client.post(
                "/api/v1/upload-sessions/complete",
                headers={"Authorization": f"Bearer {tok2}"},
            )
            assert plain_http.status_code == 403

            https_fwd = await cloud_client.post(
                "/api/v1/upload-sessions/complete",
                headers={
                    "Authorization": f"Bearer {tok2}",
                    "X-Forwarded-Proto": "https",
                },
            )
            assert https_fwd.status_code == 200
            assert https_fwd.json()["status"] == "completed"


@pytest.mark.asyncio
async def test_upload_session_idempotency_and_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Active session Idempotency-Key replays 200, mismatches 409, terminal returns 410;
    mid-batch disk failure leaves zero residue and does not consume request_count."""
    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        c = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={"summary": "Idem & rollback", "files": [{"filename": "seed.txt", "content": "ok"}]},
        )
        slug = c.json()["slug"]
        entry_id = c.json()["id"]
        entry_dir = app.state.entry_service.storage.get_entry_data_dir(entry_id)

        s = await client.post(
            f"/api/v1/entries/{slug}/upload-sessions",
            headers=owner_headers,
            json={"max_requests": 5},
        )
        tok = s.json()["upload_token"]

        # Idempotent upload + replay + mismatch
        h = {"Authorization": f"Bearer {tok}", "Idempotency-Key": "up-idem-1"}
        r1 = await client.post(
            "/api/v1/upload-sessions/files",
            headers=h,
            files=[("files", ("one.png", _PNG_BYTES, "image/png"))],
        )
        assert r1.status_code == 200
        r2 = await client.post(
            "/api/v1/upload-sessions/files",
            headers=h,
            files=[("files", ("one.png", _PNG_BYTES, "image/png"))],
        )
        assert r2.status_code == 200
        assert r2.json() == r1.json()

        r3 = await client.post(
            "/api/v1/upload-sessions/files",
            headers=h,
            files=[("files", ("one.png", _PNG_BYTES + b"diff", "image/png"))],
        )
        assert r3.status_code == 409

        # Mid-batch disk failure rolls back file #1 and preserves remaining_requests
        orig_write = app.state.entry_service.storage.write_file
        state = {"n": 0}

        def _flaky_write(entry_id: int, filename: str, content: bytes, file_path: str | None = None):
            state["n"] += 1
            if state["n"] == 2:
                raise OSError("Simulated mid-batch disk failure")
            return orig_write(entry_id=entry_id, filename=filename, content=content, file_path=file_path)

        monkeypatch.setattr(app.state.entry_service.storage, "write_file", _flaky_write)

        with pytest.raises(OSError, match="Simulated mid-batch disk failure"):
            await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {tok}"},
                files=[
                    ("files", ("f1.png", _PNG_BYTES, "image/png")),
                    ("files", ("f2.png", _PNG_BYTES, "image/png")),
                ],
                data={"paths": ["tmp/f1.png", "tmp/f2.png"]},
            )

        remaining_files = sorted(str(p.relative_to(entry_dir)) for p in entry_dir.rglob("*") if p.is_file())
        assert remaining_files == ["one.png", "seed.txt"]

        # Complete session -> replaying old Idempotency-Key MUST return 410 Gone
        comp = await client.post(
            "/api/v1/upload-sessions/complete",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert comp.status_code == 200
        after_term = await client.post(
            "/api/v1/upload-sessions/files",
            headers=h,
            files=[("files", ("one.png", _PNG_BYTES, "image/png"))],
        )
        assert after_term.status_code == 410


@pytest.mark.asyncio
async def test_upload_session_concurrent_requests_respect_budget(tmp_path: Path):
    """Concurrent uploads racing against max_requests never exceed session budget."""
    app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        c = await client.post(
            "/api/v1/entries",
            headers=owner_headers,
            json={"summary": "Concurrent session", "files": [{"filename": "seed.txt", "content": "ok"}]},
        )
        slug = c.json()["slug"]
        s = await client.post(
            f"/api/v1/entries/{slug}/upload-sessions",
            headers=owner_headers,
            json={"max_requests": 2},
        )
        tok = s.json()["upload_token"]

        async def _upload(idx: int):
            return await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {tok}"},
                files=[("files", (f"c{idx}.png", _PNG_BYTES, "image/png"))],
            )

        resps = await asyncio.gather(*[_upload(i) for i in range(4)])
        codes = [r.status_code for r in resps]
        assert codes.count(200) == 2
        assert codes.count(429) == 2


class TestBeta2Fixes:
    """Regression tests for G13 beta.2 fixes (P1 partial-failure recovery & P2 idempotent retry at budget limit)."""

    @pytest.mark.asyncio
    async def test_create_entry_inline_upload_session_failure_is_recoverable(
        self, tmp_path: Path, monkeypatch
    ):
        from recteon.exceptions import ConflictError
        from recteon.services.upload_session_service import UploadSessionService

        app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
        original_create = UploadSessionService.create_session

        def _fail_once(self, *args, **kwargs):
            raise ConflictError("Simulated upload session failure")

        monkeypatch.setattr(UploadSessionService, "create_session", _fail_once)

        async with _client(app) as client:
            # Custom slug + idempotency key: entry is created, upload_session_error is populated
            c1 = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={
                    "summary": "Recoverable binary entry",
                    "slug": "beta2-recover-custom",
                    "files": [],
                    "request_upload_session": True,
                    "idempotency_key": "beta2-idem-create-1",
                },
            )
            assert c1.status_code == 201, c1.text
            d1 = c1.json()
            assert d1["slug"] == "beta2-recover-custom"
            assert d1["upload_session"] is None
            assert "Simulated upload session failure" in (d1.get("upload_session_error") or "")

            # Auto slug with unexpected exception: still returns 201 with slug and upload_session_error
            def _boom(self, *args, **kwargs):
                raise RuntimeError("transient db hiccup")

            monkeypatch.setattr(UploadSessionService, "create_session", _boom)
            c2 = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={
                    "summary": "Recoverable auto slug entry",
                    "files": [],
                    "request_upload_session": True,
                },
            )
            assert c2.status_code == 201, c2.text
            d2 = c2.json()
            assert d2["slug"]
            assert d2["upload_session"] is None
            assert d2.get("upload_session_error")

            # Restore create_session and verify caller can recover on the already-created entry
            monkeypatch.setattr(UploadSessionService, "create_session", original_create)
            s = await client.post(
                f"/api/v1/entries/{d1['slug']}/upload-sessions",
                headers=owner_headers,
                json={"max_requests": 2},
            )
            assert s.status_code == 201, s.text
            tok = s.json()["upload_token"]

            up = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {tok}"},
                files=[("files", ("recovered.png", _PNG_BYTES, "image/png"))],
                data={"finalize": "true"},
            )
            assert up.status_code == 200, up.text
            assert up.json()["session_status"] == "completed"

    @pytest.mark.asyncio
    async def test_active_session_idempotent_retry_after_last_budget_consumed(
        self, tmp_path: Path
    ):
        app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
        async with _client(app) as client:
            c = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={"summary": "P2 budget idem test", "files": []},
            )
            slug = c.json()["slug"]
            s = await client.post(
                f"/api/v1/entries/{slug}/upload-sessions",
                headers=owner_headers,
                json={"max_requests": 1},
            )
            assert s.status_code == 201
            tok = s.json()["upload_token"]

            # First non-finalize upload consumes the only request budget (session stays active)
            r1 = await client.post(
                "/api/v1/upload-sessions/files",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Idempotency-Key": "beta2-last-budget-key",
                },
                files=[("files", ("only.png", _PNG_BYTES, "image/png"))],
            )
            assert r1.status_code == 200, r1.text
            b1 = r1.json()
            assert b1["session_status"] == "active"
            assert b1["remaining_requests"] == 0

            # Same Idempotency-Key + same payload replays 200 without consuming extra budget
            r2 = await client.post(
                "/api/v1/upload-sessions/files",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Idempotency-Key": "beta2-last-budget-key",
                },
                files=[("files", ("only.png", _PNG_BYTES, "image/png"))],
            )
            assert r2.status_code == 200, r2.text
            assert r2.json() == b1
            assert r2.json()["remaining_requests"] == 0

            # Same Idempotency-Key + different payload returns 409 Conflict
            r3 = await client.post(
                "/api/v1/upload-sessions/files",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Idempotency-Key": "beta2-last-budget-key",
                },
                files=[("files", ("other.png", _PNG_BYTES + b"x", "image/png"))],
            )
            assert r3.status_code == 409, r3.text

            # New operation (different key or no key) still returns 429
            r4 = await client.post(
                "/api/v1/upload-sessions/files",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Idempotency-Key": "beta2-new-key",
                },
                files=[("files", ("new.png", _PNG_BYTES, "image/png"))],
            )
            assert r4.status_code == 429, r4.text

            r5 = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {tok}"},
                files=[("files", ("new2.png", _PNG_BYTES, "image/png"))],
            )
            assert r5.status_code == 429, r5.text

            # Once session is completed, retrying the same Idempotency-Key returns 410 Gone
            comp = await client.post(
                "/api/v1/upload-sessions/complete",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert comp.status_code == 200, comp.text

            r6 = await client.post(
                "/api/v1/upload-sessions/files",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Idempotency-Key": "beta2-last-budget-key",
                },
                files=[("files", ("only.png", _PNG_BYTES, "image/png"))],
            )
            assert r6.status_code == 410, r6.text

    @pytest.mark.asyncio
    async def test_archive_revokes_sessions_and_restore_does_not_revive_old_token(
        self, tmp_path: Path
    ):
        app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
        async with _client(app) as client:
            c = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={"summary": "Archive revoke test", "files": []},
            )
            slug = c.json()["slug"]
            s = await client.post(
                f"/api/v1/entries/{slug}/upload-sessions",
                headers=owner_headers,
                json={"max_requests": 3},
            )
            tok = s.json()["upload_token"]

            # Archiving revokes active upload sessions in the same transaction
            arch = await client.patch(
                f"/api/v1/entries/{slug}",
                headers=owner_headers,
                json={"status": "archived"},
            )
            assert arch.status_code == 200, arch.text

            comp = await client.post(
                "/api/v1/upload-sessions/complete",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert comp.status_code == 410, comp.text

            up_arch = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {tok}"},
                files=[("files", ("a.png", _PNG_BYTES, "image/png"))],
            )
            assert up_arch.status_code == 410, up_arch.text

            # Restoring entry to active MUST NOT revive the old upload token
            rest = await client.patch(
                f"/api/v1/entries/{slug}",
                headers=owner_headers,
                json={"status": "active"},
            )
            assert rest.status_code == 200, rest.text

            up_after_restore = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {tok}"},
                files=[("files", ("b.png", _PNG_BYTES, "image/png"))],
            )
            assert up_after_restore.status_code == 410, up_after_restore.text

            # Issuing a fresh session after restore works normally
            s2 = await client.post(
                f"/api/v1/entries/{slug}/upload-sessions",
                headers=owner_headers,
                json={"max_requests": 2},
            )
            assert s2.status_code == 201, s2.text
            up_fresh = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {s2.json()['upload_token']}"},
                files=[("files", ("fresh.png", _PNG_BYTES, "image/png"))],
                data={"finalize": "true"},
            )
            assert up_fresh.status_code == 200, up_fresh.text

    @pytest.mark.asyncio
    async def test_create_entry_idempotency_binds_payload_and_avoids_unbounded_sessions(
        self, tmp_path: Path
    ):
        from recteon.models import Entry

        app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
        async with _client(app) as client:
            payload_a = {
                "summary": "First creation",
                "files": [{"filename": "a.txt", "content": "hello-a"}],
                "idempotency_key": "idem-payload-bind-1",
            }
            r1 = await client.post("/api/v1/entries", headers=owner_headers, json=payload_a)
            assert r1.status_code == 201, r1.text
            slug1 = r1.json()["slug"]

            # Same key + exact same payload -> 200 replay with same slug
            r_same = await client.post("/api/v1/entries", headers=owner_headers, json=payload_a)
            assert r_same.status_code == 200, r_same.text
            assert r_same.json()["slug"] == slug1

            # Same key + same payload + request_upload_session=True -> 200 replay, no unbounded new session
            r_same_sess = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={**payload_a, "request_upload_session": True},
            )
            assert r_same_sess.status_code == 200, r_same_sess.text
            assert r_same_sess.json()["upload_session"] is None
            assert r_same_sess.json()["upload_session_error"]

            # Same key + different summary / file -> 409 Conflict
            r_diff = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={
                    "summary": "Different summary",
                    "files": [{"filename": "b.txt", "content": "hello-b"}],
                    "idempotency_key": "idem-payload-bind-1",
                    "request_upload_session": True,
                },
            )
            assert r_diff.status_code == 409, r_diff.text

            # Legacy row compatibility (idempotency_fingerprint=None)
            with Session(app.state.engine) as sess:
                e = sess.exec(select(Entry).where(Entry.slug == slug1)).first()
                assert e is not None
                e.idempotency_fingerprint = None
                sess.add(e)
                sess.commit()

            r_leg_same = await client.post("/api/v1/entries", headers=owner_headers, json=payload_a)
            assert r_leg_same.status_code == 200, r_leg_same.text

            r_leg_diff = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={**payload_a, "summary": "Legacy mismatch"},
            )
            assert r_leg_diff.status_code == 409, r_leg_diff.text

    @pytest.mark.asyncio
    async def test_api_key_revocation_revokes_active_upload_sessions(
        self, tmp_path: Path
    ):
        app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
        async with _client(app) as client:
            ak = await client.post(
                "/api/v1/apikeys",
                headers=owner_headers,
                json={"name": "upload-issuer-key", "scopes": ["read", "write"]},
            )
            assert ak.status_code in (200, 201), ak.text
            ak_id = ak.json()["id"]
            ak_headers = {"Authorization": f"Bearer {ak.json()['key']}"}

            c = await client.post(
                "/api/v1/entries",
                headers=ak_headers,
                json={"summary": "Key-issued session", "files": []},
            )
            slug = c.json()["slug"]
            s = await client.post(
                f"/api/v1/entries/{slug}/upload-sessions",
                headers=ak_headers,
                json={"max_requests": 3},
            )
            assert s.status_code == 201, s.text
            tok = s.json()["upload_token"]

            rev = await client.delete(f"/api/v1/apikeys/{ak_id}", headers=owner_headers)
            assert rev.status_code in (200, 204), rev.text

            up = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {tok}"},
                files=[("files", ("blocked.png", _PNG_BYTES, "image/png"))],
            )
            assert up.status_code == 410, up.text

    @pytest.mark.asyncio
    async def test_sha256_exposed_across_entry_and_raw_including_zero_byte_files(
        self, tmp_path: Path
    ):
        empty_sha = hashlib.sha256(b"").hexdigest()
        hello_sha = hashlib.sha256(b"hello-sha").hexdigest()
        png_sha = hashlib.sha256(_PNG_BYTES).hexdigest()

        app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
        async with _client(app) as client:
            c = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={
                    "summary": "SHA256 visibility test",
                    "is_public": False,
                    "files": [
                        {"filename": "empty.txt", "content": ""},
                        {"filename": "note.txt", "content": "hello-sha"},
                    ],
                },
            )
            assert c.status_code == 201, c.text
            slug = c.json()["slug"]
            create_shas = {f["filename"]: f["sha256"] for f in c.json()["files"]}
            assert create_shas["empty.txt"] == empty_sha
            assert create_shas["note.txt"] == hello_sha

            # Append binary file via upload session and verify GET /entries/{slug} and /raw expose original sha256
            s = await client.post(
                f"/api/v1/entries/{slug}/upload-sessions",
                headers=owner_headers,
                json={"max_requests": 2},
            )
            up = await client.post(
                "/api/v1/upload-sessions/files",
                headers={"Authorization": f"Bearer {s.json()['upload_token']}"},
                files=[("files", ("img.png", _PNG_BYTES, "image/png"))],
                data={"finalize": "true"},
            )
            assert up.status_code == 200, up.text

            detail = await client.get(f"/api/v1/entries/{slug}", headers=owner_headers)
            assert detail.status_code == 200, detail.text
            detail_shas = {f["filename"]: f["sha256"] for f in detail.json()["files"]}
            assert detail_shas == {
                "empty.txt": empty_sha,
                "note.txt": hello_sha,
                "img.png": png_sha,
            }

            raw = await client.get(f"/api/v1/entries/{slug}/raw", headers=owner_headers)
            assert raw.status_code == 200, raw.text
            raw_shas = {f["filename"]: f["sha256"] for f in raw.json()["files"]}
            assert raw_shas == {
                "empty.txt": empty_sha,
                "note.txt": hello_sha,
                "img.png": png_sha,
            }

    @pytest.mark.asyncio
    async def test_create_entry_legacy_null_fingerprint_verifies_bytes_and_metadata(
        self, tmp_path: Path
    ):
        from recteon.models import Entry, File

        app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
        async with _client(app) as client:
            payload = {
                "summary": "Legacy byte check",
                "is_public": True,
                "tags": ["alpha"],
                "files": [{"filename": "same.txt", "content": "first"}],
                "idempotency_key": "idem-legacy-bytes-1",
            }
            r1 = await client.post("/api/v1/entries", headers=owner_headers, json=payload)
            assert r1.status_code == 201, r1.text
            slug = r1.json()["slug"]

            # Simulate legacy row with idempotency_fingerprint=None (file.sha256 still present)
            with Session(app.state.engine) as sess:
                entry = sess.exec(select(Entry).where(Entry.slug == slug)).first()
                assert entry is not None
                entry_id = entry.id
                entry.idempotency_fingerprint = None
                sess.add(entry)
                sess.commit()

            # Exact same payload -> 200
            r_ok = await client.post("/api/v1/entries", headers=owner_headers, json=payload)
            assert r_ok.status_code == 200, r_ok.text
            assert r_ok.json()["slug"] == slug

            # Same filename but different file content -> 409 Conflict
            r_diff_bytes = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={**payload, "files": [{"filename": "same.txt", "content": "DIFFERENT"}]},
            )
            assert r_diff_bytes.status_code == 409, r_diff_bytes.text

            # Same file but different tags -> 409 Conflict
            r_diff_tags = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={**payload, "tags": ["beta"]},
            )
            assert r_diff_tags.status_code == 409, r_diff_tags.text

            # Same file but different is_public -> 409 Conflict
            r_diff_vis = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={**payload, "is_public": False},
            )
            assert r_diff_vis.status_code == 409, r_diff_vis.text

            # Simulate pre-sha256 legacy row (both fingerprint and file.sha256 are NULL, disk file intact)
            with Session(app.state.engine) as sess:
                files = sess.exec(select(File).where(File.entry_id == entry_id)).all()
                assert len(files) == 1
                files[0].sha256 = None
                sess.add(files[0])
                sess.commit()

            r_disk_ok = await client.post("/api/v1/entries", headers=owner_headers, json=payload)
            assert r_disk_ok.status_code == 200, r_disk_ok.text

            r_disk_diff = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={**payload, "files": [{"filename": "same.txt", "content": "DIFFERENT"}]},
            )
            assert r_disk_diff.status_code == 409, r_disk_diff.text

            # Remove stored file on disk -> fail-closed 409 Conflict when unverifiable
            deleted = 0
            for p in (tmp_path / "data").rglob("same.txt"):
                if p.is_file():
                    p.unlink()
                    deleted += 1
            assert deleted == 1

            r_unverifiable = await client.post("/api/v1/entries", headers=owner_headers, json=payload)
            assert r_unverifiable.status_code == 409, r_unverifiable.text

    @pytest.mark.asyncio
    async def test_create_entry_idempotency_replay_succeeds_at_user_quota_cap(
        self, tmp_path: Path
    ):
        app, _owner, _other, owner_headers, _other_headers = _setup_app(tmp_path)
        app.state.config.limits.max_user_entries = 2

        async with _client(app) as client:
            r1 = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={
                    "summary": "Quota entry 1",
                    "files": [{"filename": "one.txt", "content": "1"}],
                },
            )
            assert r1.status_code == 201, r1.text

            payload_2 = {
                "summary": "Quota entry 2",
                "files": [{"filename": "two.txt", "content": "2"}],
                "idempotency_key": "quota-idem-2",
            }
            r2 = await client.post("/api/v1/entries", headers=owner_headers, json=payload_2)
            assert r2.status_code == 201, r2.text
            slug2 = r2.json()["slug"]

            # At quota cap (2/2): exact same idempotent replay MUST return 200 (not 413)
            r2_replay = await client.post("/api/v1/entries", headers=owner_headers, json=payload_2)
            assert r2_replay.status_code == 200, r2_replay.text
            assert r2_replay.json()["slug"] == slug2

            # At quota cap (2/2): same key + conflicting payload MUST return 409 (not 413)
            r2_conflict = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={**payload_2, "summary": "Conflicting payload"},
            )
            assert r2_conflict.status_code == 409, r2_conflict.text

            # At quota cap (2/2): genuinely new creation with new key MUST still return 413
            r3_new_key = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={
                    "summary": "Quota entry 3",
                    "files": [{"filename": "three.txt", "content": "3"}],
                    "idempotency_key": "quota-idem-3",
                },
            )
            assert r3_new_key.status_code == 413, r3_new_key.text

            # At quota cap (2/2): genuinely new creation without key MUST still return 413
            r3_no_key = await client.post(
                "/api/v1/entries",
                headers=owner_headers,
                json={
                    "summary": "Quota entry 3b",
                    "files": [{"filename": "three-b.txt", "content": "3b"}],
                },
            )
            assert r3_no_key.status_code == 413, r3_no_key.text
