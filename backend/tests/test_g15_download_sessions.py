"""Contract tests for G15-T102: scoped short-lived read-only download sessions & upload limit discovery."""

# contract: G15-T102

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlmodel import Session, select

from recteon.auth import _load_or_generate_secret_key, create_access_token
from recteon.main import create_app
from recteon.models import (
    ApiKey,
    DownloadSession,
    Entry,
    EntryAuditEvent,
    EntryStatus,
    Team,
    TeamMember,
    User,
)

_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _setup_app(tmp_path: Path, *, global_api_key: str = ""):
    app = create_app(data_dir=tmp_path / "data")
    if global_api_key:
        app.state.config.server.api_key = global_api_key
        # Rebuild middleware stack if needed via create_app config arg
        from recteon.config import RecteonConfig

        cfg = RecteonConfig()
        cfg.storage.data_dir = tmp_path / "data_master"
        cfg.storage.db_path = tmp_path / "data_master" / "recteon.db"
        cfg.server.api_key = global_api_key
        cfg.server.rate_limit_enabled = False
        app = create_app(config=cfg)

    with Session(app.state.engine) as session:
        alice = User(username="alice", password_hash="x", is_active=True, is_admin=False)
        bob = User(username="bob", password_hash="x", is_active=True, is_admin=False)
        carol = User(username="carol", password_hash="x", is_active=True, is_admin=False)
        admin = User(username="rootadmin", password_hash="x", is_active=True, is_admin=True)
        session.add_all([alice, bob, carol, admin])
        session.commit()
        session.refresh(alice)
        session.refresh(bob)
        session.refresh(carol)
        session.refresh(admin)

        team = Team(name="Alpha", slug="alpha", owner_id=alice.id)
        session.add(team)
        session.commit()
        session.refresh(team)
        session.add(TeamMember(team_id=team.id, user_id=alice.id))
        session.add(TeamMember(team_id=team.id, user_id=bob.id))
        session.commit()

        secret = _load_or_generate_secret_key(app.state.config.auth.secret_key)
        tokens = {
            "alice": create_access_token(user_id=alice.id, secret_key=secret),
            "bob": create_access_token(user_id=bob.id, secret_key=secret),
            "carol": create_access_token(user_id=carol.id, secret_key=secret),
            "admin": create_access_token(user_id=admin.id, secret_key=secret),
        }
        users = {"alice": alice, "bob": bob, "carol": carol, "admin": admin}
        team_slug = team.slug

    return app, users, tokens, team_slug


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_private_download_session_single_file_and_archive(tmp_path: Path):
    app, _users, tokens, _team = _setup_app(tmp_path)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            text_body = "hello download session\nline 2\n"
            create_resp = await client.post(
                "/api/v1/entries",
                headers=_auth(tokens["alice"]),
                json={
                    "summary": "Private bundle",
                    "is_public": False,
                    "files": [
                        {"path": "notes/readme.txt", "filename": "readme.txt", "content": text_body},
                        {
                            "path": "img/dot.png",
                            "filename": "dot.png",
                            "content_base64": base64.b64encode(_PNG_BYTES).decode("ascii"),
                        },
                    ],
                },
            )
            assert create_resp.status_code == 201, create_resp.text
            entry = create_resp.json()
            slug = entry["slug"]
            text_file = next(f for f in entry["files"] if f["filename"] == "readme.txt")
            png_file = next(f for f in entry["files"] if f["filename"] == "dot.png")

            # Unauthorized caller gets 404 anti-enumeration
            unauth = await client.post(
                f"/api/v1/entries/{slug}/download-sessions",
                headers=_auth(tokens["carol"]),
                json={},
            )
            assert unauth.status_code == 404

            # Owner creates download session
            ds_resp = await client.post(
                f"/api/v1/entries/{slug}/download-sessions",
                headers=_auth(tokens["alice"]),
                json={"ttl_seconds": 300, "max_requests": 5},
            )
            assert ds_resp.status_code == 201, ds_resp.text
            ds = ds_resp.json()
            dl_token = ds["download_token"]
            assert dl_token.startswith("dl_")
            assert ds["token_prefix"] == dl_token[:11]
            assert ds["entry_slug"] == slug
            assert ds["status"] == "active"
            assert ds["max_requests"] == 5
            assert ds["request_count"] == 0
            assert "{file_id}" in ds["file_download_url_template"]
            assert ds["archive_download_url"].endswith("/api/v1/download-sessions/archive.zip")

            # List does not expose plaintext token
            list_resp = await client.get(
                f"/api/v1/entries/{slug}/download-sessions",
                headers=_auth(tokens["alice"]),
            )
            assert list_resp.status_code == 200
            listing = list_resp.json()
            assert listing["total"] == 1
            assert dl_token not in str(listing)

            # Download text file via dl_ token
            f_txt = await client.get(
                f"/api/v1/download-sessions/files/{text_file['id']}/content",
                headers=_auth(dl_token),
            )
            assert f_txt.status_code == 200
            assert f_txt.content == text_body.encode("utf-8")
            assert f_txt.headers["x-content-sha256"] == _sha256(text_body.encode("utf-8"))
            assert "attachment" in f_txt.headers["content-disposition"]
            assert f_txt.headers["x-download-session-remaining"] == "4"
            assert f_txt.headers["cache-control"] == "no-store"
            assert f_txt.headers["referrer-policy"] == "no-referrer"
            assert f_txt.headers["x-content-type-options"] == "nosniff"

            # Download binary PNG via dl_ token
            f_png = await client.get(
                f"/api/v1/download-sessions/files/{png_file['id']}/content",
                headers=_auth(dl_token),
            )
            assert f_png.status_code == 200
            assert f_png.content == _PNG_BYTES
            assert f_png.headers["x-content-sha256"] == _sha256(_PNG_BYTES)
            assert f_png.headers["content-type"] == "image/png"
            assert f_png.headers["x-download-session-remaining"] == "3"
            assert f_png.headers["cache-control"] == "no-store"
            assert f_png.headers["referrer-policy"] == "no-referrer"
            assert f_png.headers["x-content-type-options"] == "nosniff"

            # Download archive.zip via dl_ token
            zip_resp = await client.get(
                "/api/v1/download-sessions/archive.zip",
                headers=_auth(dl_token),
            )
            assert zip_resp.status_code == 200
            assert zip_resp.headers["content-type"] == "application/zip"
            assert zip_resp.headers["x-download-session-remaining"] == "2"
            assert zip_resp.headers["cache-control"] == "no-store"
            assert zip_resp.headers["referrer-policy"] == "no-referrer"
            assert zip_resp.headers["x-content-type-options"] == "nosniff"
            with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
                names = set(zf.namelist())
                assert names == {"notes/readme.txt", "img/dot.png"}
                assert zf.read("notes/readme.txt") == text_body.encode("utf-8")
                assert zf.read("img/dot.png") == _PNG_BYTES

            # Audit event recorded for creation
            with Session(app.state.engine) as session:
                events = session.exec(
                    select(EntryAuditEvent).where(
                        EntryAuditEvent.entry_slug == slug,
                        EntryAuditEvent.action == "download_session_create",
                    )
                ).all()
                assert len(events) == 1

    asyncio.run(_run())


def test_team_access_cross_entry_rejection_exhaustion_expiry_and_revoke(tmp_path: Path):
    app, _users, tokens, team_slug = _setup_app(tmp_path)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Create team entry owned by alice (bob is member, carol is outsider)
            e1 = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Team entry",
                        "is_public": False,
                        "team_id": team_slug,
                        "files": [{"filename": "a.txt", "content": "team secret"}],
                    },
                )
            ).json()
            # Create second entry to test cross-entry file_id rejection
            e2 = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["carol"]),
                    json={
                        "summary": "Carol private entry",
                        "is_public": False,
                        "files": [{"filename": "b.txt", "content": "other secret"}],
                    },
                )
            ).json()
            e1_file_id = e1["files"][0]["id"]
            e2_file_id = e2["files"][0]["id"]

            # Outsider carol gets 404 creating download session for team entry
            assert (
                await client.post(
                    f"/api/v1/entries/{e1['slug']}/download-sessions",
                    headers=_auth(tokens["carol"]),
                    json={},
                )
            ).status_code == 404

            # Team member bob can create download session with max_requests=2
            ds_bob = (
                await client.post(
                    f"/api/v1/entries/{e1['slug']}/download-sessions",
                    headers=_auth(tokens["bob"]),
                    json={"ttl_seconds": 300, "max_requests": 2},
                )
            )
            assert ds_bob.status_code == 201
            ds_bob_data = ds_bob.json()
            bob_token = ds_bob_data["download_token"]

            # Cross-entry file_id is strictly rejected (404) and does not consume quota
            cross = await client.get(
                f"/api/v1/download-sessions/files/{e2_file_id}/content",
                headers=_auth(bob_token),
            )
            assert cross.status_code == 404

            # Valid download #1 and #2 succeed
            r1 = await client.get(
                f"/api/v1/download-sessions/files/{e1_file_id}/content",
                headers=_auth(bob_token),
            )
            assert r1.status_code == 200
            assert r1.headers["x-download-session-remaining"] == "1"

            r2 = await client.get(
                f"/api/v1/download-sessions/files/{e1_file_id}/content",
                headers=_auth(bob_token),
            )
            assert r2.status_code == 200
            assert r2.headers["x-download-session-remaining"] == "0"

            # Request #3 fails with 429 (exhausted)
            r3 = await client.get(
                f"/api/v1/download-sessions/files/{e1_file_id}/content",
                headers=_auth(bob_token),
            )
            assert r3.status_code == 429

            # Expiry test
            ds_exp = (
                await client.post(
                    f"/api/v1/entries/{e1['slug']}/download-sessions",
                    headers=_auth(tokens["alice"]),
                    json={"ttl_seconds": 60, "max_requests": 5},
                )
            ).json()
            with Session(app.state.engine) as session:
                row = session.get(DownloadSession, ds_exp["session_id"])
                row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
                session.add(row)
                session.commit()
            exp_resp = await client.get(
                f"/api/v1/download-sessions/files/{e1_file_id}/content",
                headers=_auth(ds_exp["download_token"]),
            )
            assert exp_resp.status_code == 410

            # Revoke test
            ds_rev = (
                await client.post(
                    f"/api/v1/entries/{e1['slug']}/download-sessions",
                    headers=_auth(tokens["alice"]),
                    json={"ttl_seconds": 300, "max_requests": 5},
                )
            ).json()
            # Bob (non-owner, non-creator, non-admin) cannot revoke alice's session
            bob_rev = await client.delete(
                f"/api/v1/entries/{e1['slug']}/download-sessions/{ds_rev['session_id']}",
                headers=_auth(tokens["bob"]),
            )
            assert bob_rev.status_code == 404
            # Owner alice revokes it
            rev_resp = await client.delete(
                f"/api/v1/entries/{e1['slug']}/download-sessions/{ds_rev['session_id']}",
                headers=_auth(tokens["alice"]),
            )
            assert rev_resp.status_code == 200
            assert rev_resp.json()["status"] == "revoked"
            # Using revoked token returns 410
            after_rev = await client.get(
                f"/api/v1/download-sessions/files/{e1_file_id}/content",
                headers=_auth(ds_rev["download_token"]),
            )
            assert after_rev.status_code == 410

    asyncio.run(_run())


def test_backing_api_key_revocation_invalidates_download_session(tmp_path: Path):
    app, _users, tokens, _team = _setup_app(tmp_path)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Create API key for alice
            ak_resp = await client.post(
                "/api/v1/apikeys",
                headers=_auth(tokens["alice"]),
                json={"name": "dl-test-key"},
            )
            assert ak_resp.status_code == 201, ak_resp.text
            ak = ak_resp.json()

            # Create private entry and download session using the API key
            entry = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(ak["key"]),
                    json={
                        "summary": "Key-backed private entry",
                        "is_public": False,
                        "files": [{"filename": "secret.txt", "content": "top secret"}],
                    },
                )
            ).json()
            ds = (
                await client.post(
                    f"/api/v1/entries/{entry['slug']}/download-sessions",
                    headers=_auth(ak["key"]),
                    json={"ttl_seconds": 300, "max_requests": 5},
                )
            ).json()

            # Download succeeds while backing key exists
            ok = await client.get(
                f"/api/v1/download-sessions/files/{entry['files'][0]['id']}/content",
                headers=_auth(ds["download_token"]),
            )
            assert ok.status_code == 200

            # Delete/revoke backing API key
            with Session(app.state.engine) as session:
                key_row = session.get(ApiKey, ak["id"])
                assert key_row is not None
                session.delete(key_row)
                session.commit()

            # Download now fails closed with 410
            revoked = await client.get(
                f"/api/v1/download-sessions/files/{entry['files'][0]['id']}/content",
                headers=_auth(ds["download_token"]),
            )
            assert revoked.status_code == 410

    asyncio.run(_run())


def test_upload_session_limit_discovery_fields(tmp_path: Path):
    app, _users, tokens, _team = _setup_app(tmp_path)
    limits = app.state.config.limits

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Entry created with an inline upload session (empty files)
            e1 = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Empty entry for limit discovery",
                        "is_public": False,
                        "request_upload_session": True,
                    },
                )
            )
            assert e1.status_code == 201, e1.text
            us1 = e1.json()["upload_session"]
            assert us1["max_file_size_bytes"] == limits.max_file_size
            assert us1["max_entry_size_bytes"] == limits.max_entry_size
            assert us1["current_entry_size_bytes"] == 0
            assert us1["remaining_entry_size_bytes"] == limits.max_entry_size

            # Entry with existing content
            payload = b"x" * 2048
            e2 = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Prepopulated entry",
                        "is_public": False,
                        "files": [
                            {
                                "filename": "data.bin",
                                "content_base64": base64.b64encode(payload).decode("ascii"),
                            }
                        ],
                    },
                )
            ).json()
            us2 = (
                await client.post(
                    f"/api/v1/entries/{e2['slug']}/upload-sessions",
                    headers=_auth(tokens["alice"]),
                    json={},
                )
            )
            assert us2.status_code == 201, us2.text
            us2_data = us2.json()
            assert us2_data["max_file_size_bytes"] == limits.max_file_size
            assert us2_data["max_entry_size_bytes"] == limits.max_entry_size
            assert us2_data["current_entry_size_bytes"] == len(payload)
            assert us2_data["remaining_entry_size_bytes"] == limits.max_entry_size - len(payload)

    asyncio.run(_run())


def test_dl_token_passthrough_with_global_api_key(tmp_path: Path):
    app, _users, tokens, _team = _setup_app(tmp_path, global_api_key="master-secret-123")

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            entry = (
                await client.post(
                    "/api/v1/entries",
                    headers={"X-API-Key": "master-secret-123"},
                    json={
                        "summary": "Master-key entry",
                        "is_public": False,
                        "files": [{"filename": "hello.txt", "content": "world"}],
                    },
                )
            ).json()
            ds = (
                await client.post(
                    f"/api/v1/entries/{entry['slug']}/download-sessions",
                    headers={"X-API-Key": "master-secret-123"},
                    json={},
                )
            ).json()
            dl_token = ds["download_token"]

            # dl_ token passes through master api_key middleware for download-sessions routes
            resp = await client.get(
                f"/api/v1/download-sessions/files/{entry['files'][0]['id']}/content",
                headers=_auth(dl_token),
            )
            assert resp.status_code == 200
            assert resp.content == b"world"

            # dl_ token does NOT bypass master api_key middleware on unrelated routes
            blocked = await client.get("/api/v1/entries", headers=_auth(dl_token))
            assert blocked.status_code == 401

    asyncio.run(_run())


def test_list_sessions_caller_isolation(tmp_path: Path):
    app, _users, tokens, team_slug = _setup_app(tmp_path)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Create team entry owned by alice (bob is member, carol is outsider)
            team_entry = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Team isolation entry",
                        "is_public": False,
                        "team_id": team_slug,
                        "files": [{"filename": "shared.txt", "content": "shared"}],
                    },
                )
            ).json()
            slug = team_entry["slug"]

            ds_alice = (
                await client.post(
                    f"/api/v1/entries/{slug}/download-sessions",
                    headers=_auth(tokens["alice"]),
                    json={},
                )
            ).json()
            ds_bob = (
                await client.post(
                    f"/api/v1/entries/{slug}/download-sessions",
                    headers=_auth(tokens["bob"]),
                    json={},
                )
            ).json()

            # Team member bob sees ONLY his own session
            bob_list = (
                await client.get(
                    f"/api/v1/entries/{slug}/download-sessions",
                    headers=_auth(tokens["bob"]),
                )
            ).json()
            assert bob_list["total"] == 1
            assert [item["session_id"] for item in bob_list["items"]] == [ds_bob["session_id"]]

            # Entry owner alice sees both sessions
            alice_list = (
                await client.get(
                    f"/api/v1/entries/{slug}/download-sessions",
                    headers=_auth(tokens["alice"]),
                )
            ).json()
            assert alice_list["total"] == 2
            assert {item["session_id"] for item in alice_list["items"]} == {
                ds_alice["session_id"],
                ds_bob["session_id"],
            }

            # Non-member admin respects team boundary (404)
            admin_team_list = await client.get(
                f"/api/v1/entries/{slug}/download-sessions",
                headers=_auth(tokens["admin"]),
            )
            assert admin_team_list.status_code == 404

            # Outsider carol still gets 404
            carol_list = await client.get(
                f"/api/v1/entries/{slug}/download-sessions",
                headers=_auth(tokens["carol"]),
            )
            assert carol_list.status_code == 404

            # Public entry: non-owner reader carol sees only her own session
            pub_entry = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Public isolation entry",
                        "is_public": True,
                        "files": [{"filename": "pub.txt", "content": "public"}],
                    },
                )
            ).json()
            pub_slug = pub_entry["slug"]
            ds_pub_alice = (
                await client.post(
                    f"/api/v1/entries/{pub_slug}/download-sessions",
                    headers=_auth(tokens["alice"]),
                    json={},
                )
            ).json()
            ds_carol = (
                await client.post(
                    f"/api/v1/entries/{pub_slug}/download-sessions",
                    headers=_auth(tokens["carol"]),
                    json={},
                )
            ).json()
            carol_pub_list = (
                await client.get(
                    f"/api/v1/entries/{pub_slug}/download-sessions",
                    headers=_auth(tokens["carol"]),
                )
            ).json()
            assert carol_pub_list["total"] == 1
            assert [item["session_id"] for item in carol_pub_list["items"]] == [
                ds_carol["session_id"]
            ]

            # Admin sees both sessions on non-team public entry
            admin_pub_list = (
                await client.get(
                    f"/api/v1/entries/{pub_slug}/download-sessions",
                    headers=_auth(tokens["admin"]),
                )
            ).json()
            assert admin_pub_list["total"] == 2
            assert {item["session_id"] for item in admin_pub_list["items"]} == {
                ds_pub_alice["session_id"],
                ds_carol["session_id"],
            }

    asyncio.run(_run())


def test_download_session_rechecks_archive_expiry_and_permissions(tmp_path: Path):
    app, users, tokens, team_slug = _setup_app(tmp_path)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Entry archived after issuing dl_ token -> 410 Gone
            e_arch = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Will archive",
                        "is_public": False,
                        "files": [{"filename": "arch.txt", "content": "data"}],
                    },
                )
            ).json()
            ds_arch = (
                await client.post(
                    f"/api/v1/entries/{e_arch['slug']}/download-sessions",
                    headers=_auth(tokens["alice"]),
                    json={"ttl_seconds": 300, "max_requests": 5},
                )
            ).json()
            with Session(app.state.engine) as session:
                row = session.get(Entry, e_arch["id"])
                row.status = EntryStatus.ARCHIVED
                row.archived_at = datetime.now(timezone.utc)
                session.add(row)
                session.commit()

            assert (
                await client.get(
                    f"/api/v1/download-sessions/files/{e_arch['files'][0]['id']}/content",
                    headers=_auth(ds_arch["download_token"]),
                )
            ).status_code == 410
            assert (
                await client.get(
                    "/api/v1/download-sessions/archive.zip",
                    headers=_auth(ds_arch["download_token"]),
                )
            ).status_code == 410

            # 2. Entry expired after issuing dl_ token -> 410 Gone
            e_exp = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Will expire",
                        "is_public": False,
                        "files": [{"filename": "exp.txt", "content": "data"}],
                    },
                )
            ).json()
            ds_exp = (
                await client.post(
                    f"/api/v1/entries/{e_exp['slug']}/download-sessions",
                    headers=_auth(tokens["alice"]),
                    json={"ttl_seconds": 300, "max_requests": 5},
                )
            ).json()
            with Session(app.state.engine) as session:
                row = session.get(Entry, e_exp["id"])
                row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
                session.add(row)
                session.commit()

            assert (
                await client.get(
                    f"/api/v1/download-sessions/files/{e_exp['files'][0]['id']}/content",
                    headers=_auth(ds_exp["download_token"]),
                )
            ).status_code == 410
            assert (
                await client.get(
                    "/api/v1/download-sessions/archive.zip",
                    headers=_auth(ds_exp["download_token"]),
                )
            ).status_code == 410

            # 3. Public entry switched to private after non-owner issued dl_ token -> 410 + revoked
            e_priv = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Will go private",
                        "is_public": True,
                        "files": [{"filename": "pub.txt", "content": "data"}],
                    },
                )
            ).json()
            ds_carol = (
                await client.post(
                    f"/api/v1/entries/{e_priv['slug']}/download-sessions",
                    headers=_auth(tokens["carol"]),
                    json={"ttl_seconds": 300, "max_requests": 5},
                )
            ).json()
            with Session(app.state.engine) as session:
                row = session.get(Entry, e_priv["id"])
                row.is_public = False
                session.add(row)
                session.commit()

            assert (
                await client.get(
                    f"/api/v1/download-sessions/files/{e_priv['files'][0]['id']}/content",
                    headers=_auth(ds_carol["download_token"]),
                )
            ).status_code == 410
            assert (
                await client.get(
                    "/api/v1/download-sessions/archive.zip",
                    headers=_auth(ds_carol["download_token"]),
                )
            ).status_code == 410
            with Session(app.state.engine) as session:
                ds_row = session.get(DownloadSession, ds_carol["session_id"])
                assert ds_row is not None
                assert ds_row.status == "revoked"

            # 4. Team member removed from team after issuing dl_ token -> 410 + revoked
            e_team = (
                await client.post(
                    "/api/v1/entries",
                    headers=_auth(tokens["alice"]),
                    json={
                        "summary": "Team entry revoke test",
                        "is_public": False,
                        "team_id": team_slug,
                        "files": [{"filename": "team.txt", "content": "data"}],
                    },
                )
            ).json()
            ds_bob = (
                await client.post(
                    f"/api/v1/entries/{e_team['slug']}/download-sessions",
                    headers=_auth(tokens["bob"]),
                    json={"ttl_seconds": 300, "max_requests": 5},
                )
            ).json()
            with Session(app.state.engine) as session:
                tm = session.exec(
                    select(TeamMember).where(TeamMember.user_id == users["bob"].id)
                ).first()
                assert tm is not None
                session.delete(tm)
                session.commit()

            assert (
                await client.get(
                    f"/api/v1/download-sessions/files/{e_team['files'][0]['id']}/content",
                    headers=_auth(ds_bob["download_token"]),
                )
            ).status_code == 410
            assert (
                await client.get(
                    "/api/v1/download-sessions/archive.zip",
                    headers=_auth(ds_bob["download_token"]),
                )
            ).status_code == 410
            with Session(app.state.engine) as session:
                ds_row = session.get(DownloadSession, ds_bob["session_id"])
                assert ds_row is not None
                assert ds_row.status == "revoked"

    asyncio.run(_run())

