# @contract: G16-C3
"""Comprehensive tests for G16 Phase C1: read+comment capability, anchored threads/events, and REST API."""

from __future__ import annotations

import base64
import hashlib
import struct
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from recteon.config import RecteonConfig
from recteon.database import migrate_g16_revisions
from recteon.main import create_app
from recteon.models import Entry, OAuthClient, OAuthGrant, OAuthToken, User


def _make_png(width: int = 100, height: int = 60) -> bytes:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    idat = zlib.compress(raw)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _make_jpeg_with_exif_orientation(width: int = 80, height: int = 40, orientation: int = 6) -> bytes:
    """Build a minimal valid static JPEG header with APP1 EXIF orientation and SOF0 dimensions."""
    # Little-endian TIFF header + IFD0 with 1 entry: tag 0x0112 (Orientation), type SHORT (3), count 1
    tiff = (
        b"II"
        + struct.pack("<HI", 42, 8)
        + struct.pack("<H", 1)
        + struct.pack("<HHII", 0x0112, 3, 1, orientation)
        + struct.pack("<I", 0)
    )
    app1_payload = b"Exif\x00\x00" + tiff
    app1 = b"\xff\xe1" + struct.pack(">H", len(app1_payload) + 2) + app1_payload

    # SOF0 segment: precision=8, height, width, num_components=3, dummy component bytes
    sof0_payload = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload

    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00\xff\xd9"
    return b"\xff\xd8" + app1 + sof0 + sos


@pytest.fixture()
def env(tmp_path: Path):
    cfg = RecteonConfig()
    cfg.storage.data_dir = tmp_path / "data"
    cfg.storage.db_path = tmp_path / "data" / "recteon.db"
    cfg.auth.secret_key = "test-secret-key-for-g16-c1"
    cfg.server.base_url = "http://testserver"
    cfg.server.rate_limit_enabled = False
    cfg.oauth.enabled = True
    cfg.oauth.allowed_scopes = ["read", "comment", "write"]
    app = create_app(config=cfg)
    client = TestClient(app)

    # Create owner user
    r = client.post(
        "/api/v1/auth/register",
        json={"username": "owner", "password": "password1234"},
    )
    assert r.status_code in (200, 201), r.text
    owner_token = client.post(
        "/api/v1/auth/login",
        json={"username": "owner", "password": "password1234"},
    ).json()["access_token"]
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    # Create second user (team member / outsider)
    r2 = client.post(
        "/api/v1/auth/register",
        json={"username": "reviewer", "password": "password1234"},
    )
    assert r2.status_code in (200, 201), r2.text
    rev_token = client.post(
        "/api/v1/auth/login",
        json={"username": "reviewer", "password": "password1234"},
    ).json()["access_token"]
    reviewer_headers = {"Authorization": f"Bearer {rev_token}"}

    # Create an entry with text (CRLF), PNG, and EXIF-rotated JPEG
    png_b64 = base64.b64encode(_make_png(100, 60)).decode("ascii")
    jpg_b64 = base64.b64encode(_make_jpeg_with_exif_orientation(80, 40, orientation=6)).decode("ascii")
    create_resp = client.post(
        "/api/v1/entries",
        headers=owner_headers,
        json={
            "summary": "G16 C1 Thread Test Entry",
            "is_public": True,
            "files": [
                {
                    "filename": "notes.md",
                    "content": "line one\r\nline two\r\nline three\r\n",
                },
            ],
        },
    )
    assert create_resp.status_code in (200, 201), create_resp.text
    slug = create_resp.json()["slug"]
    entry_uid = create_resp.json().get("entry_uid")

    # Add real binary PNG and EXIF-rotated JPEG via revisions API (content_base64)
    rev_resp = client.post(
        f"/api/v1/entries/{slug}/revisions",
        headers=owner_headers,
        json={
            "base_version": 1,
            "upsert_files": [
                {
                    "path": "diagram.png",
                    "content_base64": png_b64,
                    "is_binary": True,
                },
                {
                    "path": "rotated.jpg",
                    "content_base64": jpg_b64,
                    "is_binary": True,
                },
            ],
        },
    )
    assert rev_resp.status_code == 201, rev_resp.text

    return {
        "app": app,
        "client": client,
        "slug": slug,
        "entry_uid": entry_uid,
        "owner_headers": owner_headers,
        "reviewer_headers": reviewer_headers,
        "data_dir": cfg.storage.data_dir,
    }


def _issue_api_key(client: TestClient, headers: dict, name: str, scopes: list[str]) -> str:
    resp = client.post(
        "/api/v1/apikeys",
        headers=headers,
        json={"name": name, "scopes": scopes},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["key"]


def _issue_oauth_token(app, username: str, scope: str) -> str:
    from recteon.oauth.store import OAuthClientWrapper, OAuthStore

    store = OAuthStore(engine=app.state.engine, config=app.state.config)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exp = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(tzinfo=None)
    with Session(app.state.engine) as session:
        user = session.exec(select(User).where(User.username == username)).first()
        assert user is not None
        client_id = f"test-client-{scope.replace(' ', '-')}"
        client_row = session.exec(select(OAuthClient).where(OAuthClient.client_id == client_id)).first()
        if client_row is None:
            client_row = OAuthClient(
                client_id=client_id,
                client_name="Test OAuth Client",
                redirect_uris=["http://127.0.0.1/cb"],
                scope=scope,
                is_active=True,
            )
            session.add(client_row)
            session.flush()
        grant = OAuthGrant(
            user_id=user.id,
            client_id=client_id,
            scopes=scope,
            created_at=now,
            updated_at=now,
        )
        session.add(grant)
        session.flush()
        raw_token = store.generate_access_token(
            client=OAuthClientWrapper(client_row),
            user=user,
            scope=scope,
            credential_id=grant.id,
        )
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        tok = OAuthToken(
            grant_id=grant.id,
            user_id=user.id,
            client_id=client_id,
            token_hash=token_hash,
            token_type="access",
            scope=scope,
            expires_at=exp,
            created_at=now,
        )
        session.add(tok)
        session.commit()
    return raw_token


def test_read_comment_api_key_and_pure_read_denial(env):
    client: TestClient = env["client"]
    slug = env["slug"]
    owner_headers = env["owner_headers"]

    read_only_key = _issue_api_key(client, owner_headers, "read-only", ["read"])
    comment_key = _issue_api_key(client, owner_headers, "read-comment", ["read", "comment"])
    ro_headers = {"Authorization": f"Bearer {read_only_key}"}
    rc_headers = {"Authorization": f"Bearer {comment_key}"}

    # Pure read key CAN list threads
    assert client.get(f"/api/v1/entries/{slug}/threads", headers=ro_headers).status_code == 200

    # Pure read key CANNOT create a thread (403)
    denied = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=ro_headers,
        json={"anchor_type": "entry", "body": "Should fail"},
    )
    assert denied.status_code == 403, denied.text

    # read+comment key CAN create a thread, reply, resolve, reopen
    created = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=rc_headers,
        json={"anchor_type": "entry", "body": "Initial review comment"},
    )
    assert created.status_code == 201, created.text
    tid = created.json()["thread"]["id"]

    # Pure read key CANNOT reply to the thread either
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads/{tid}/events",
            headers=ro_headers,
            json={"event_type": "reply", "body": "nope"},
        ).status_code
        == 403
    )

    # read+comment key CANNOT publish a new revision (write denied: 403)
    write_attempt = client.post(
        f"/api/v1/entries/{slug}/revisions",
        headers=rc_headers,
        json={
            "base_version": 1,
            "upsert_files": [{"path": "notes.md", "content": "hacked"}],
        },
    )
    assert write_attempt.status_code == 403, write_attempt.text

    # read+comment key CANNOT delete the entry (403)
    assert client.delete(f"/api/v1/entries/{slug}", headers=rc_headers).status_code == 403


def test_oauth_read_comment_vs_pure_read(env):
    app = env["app"]
    client: TestClient = env["client"]
    slug = env["slug"]

    ro_tok = _issue_oauth_token(app, "owner", "read")
    rc_tok = _issue_oauth_token(app, "owner", "read comment")
    ro_headers = {"Authorization": f"Bearer {ro_tok}"}
    rc_headers = {"Authorization": f"Bearer {rc_tok}"}

    # Pure read OAuth token denied comment
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=ro_headers,
            json={"anchor_type": "entry", "body": "No comment scope"},
        ).status_code
        == 403
    )

    # read+comment OAuth token allowed comment
    res = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=rc_headers,
        json={"anchor_type": "entry", "body": "OAuth review comment"},
    )
    assert res.status_code == 201, res.text

    # read+comment OAuth token denied write (publish revision)
    write_res = client.post(
        f"/api/v1/entries/{slug}/revisions",
        headers=rc_headers,
        json={
            "base_version": 1,
            "upsert_files": [{"path": "notes.md", "content": "nope"}],
        },
    )
    assert write_res.status_code == 403, write_res.text


def test_public_and_share_readers_cannot_read_or_comment_threads(env):
    client: TestClient = env["client"]
    slug = env["slug"]
    owner_headers = env["owner_headers"]

    # Create a private entry and share link (public entries do not allow share links)
    priv_resp = client.post(
        "/api/v1/entries",
        headers=owner_headers,
        json={
            "summary": "Private Entry",
            "is_public": False,
            "files": [{"filename": "secret.md", "content": "secret\n"}],
        },
    )
    assert priv_resp.status_code in (200, 201), priv_resp.text
    priv_slug = priv_resp.json()["slug"]
    share_resp = client.post(f"/api/v1/entries/{priv_slug}/shares", headers=owner_headers, json={})
    assert share_resp.status_code in (200, 201), share_resp.text
    share_data = share_resp.json()
    share_token = share_data["share_url"].split("share=")[-1].split("&")[0]

    # Use a fresh client with no persisted login cookies from the env fixture
    anon_client = TestClient(env["app"])

    # Anonymous public reader cannot list or create threads
    assert anon_client.get(f"/api/v1/entries/{slug}/threads").status_code == 404
    assert (
        anon_client.post(
            f"/api/v1/entries/{slug}/threads",
            json={"anchor_type": "entry", "body": "anon"},
        ).status_code
        == 401
    )

    # Share-link-only anonymous reader cannot list or create threads
    assert anon_client.get(f"/api/v1/entries/{priv_slug}/threads?share={share_token}").status_code == 404
    assert (
        anon_client.post(
            f"/api/v1/entries/{priv_slug}/threads?share={share_token}",
            json={"anchor_type": "entry", "body": "share"},
        ).status_code
        == 401
    )


def test_all_four_anchor_types_and_rejections(env):
    client: TestClient = env["client"]
    slug = env["slug"]
    headers = env["owner_headers"]

    # 1. entry anchor
    r_entry = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=headers,
        json={"anchor_type": "entry", "body": "Entry level note"},
    )
    assert r_entry.status_code == 201, r_entry.text
    assert r_entry.json()["thread"]["anchor_state"] == "unchanged"

    # 2. file anchor
    r_file = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=headers,
        json={"anchor_type": "file", "file_path": "notes.md", "body": "Whole file note"},
    )
    assert r_file.status_code == 201, r_file.text
    assert r_file.json()["thread"]["file_sha256"]

    # Missing file rejected
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={"anchor_type": "file", "file_path": "missing.md", "body": "nope"},
        ).status_code
        == 422
    )

    # 3. text_line_range (CRLF counts as 1 newline -> 3 lines total)
    r_line = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=headers,
        json={
            "anchor_type": "text_line_range",
            "file_path": "notes.md",
            "anchor": {"start_line": 2, "end_line": 3, "quote": "line two"},
            "body": "Lines 2-3 feedback",
        },
    )
    assert r_line.status_code == 201, r_line.text
    assert r_line.json()["thread"]["anchor"]["total_lines"] == 3

    # Out-of-bounds line range rejected
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={
                "anchor_type": "text_line_range",
                "file_path": "notes.md",
                "anchor": {"start_line": 1, "end_line": 4},
                "body": "Too far",
            },
        ).status_code
        == 422
    )

    # Binary file rejected for text_line_range
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={
                "anchor_type": "text_line_range",
                "file_path": "diagram.png",
                "anchor": {"start_line": 1, "end_line": 1},
                "body": "Binary",
            },
        ).status_code
        == 422
    )

    # Quote mismatch rejected
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={
                "anchor_type": "text_line_range",
                "file_path": "notes.md",
                "anchor": {"start_line": 1, "end_line": 1, "quote": "line three"},
                "body": "Wrong quote",
            },
        ).status_code
        == 422
    )

    # 4. image_rect on PNG
    r_png = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=headers,
        json={
            "anchor_type": "image_rect",
            "file_path": "diagram.png",
            "anchor": {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.5},
            "body": "Check top-middle",
        },
    )
    assert r_png.status_code == 201, r_png.text
    assert r_png.json()["thread"]["anchor"]["width"] == 100
    assert r_png.json()["thread"]["anchor"]["height"] == 60

    # image_rect on EXIF-rotated JPEG (orientation=6 swaps 80x40 -> 40x80)
    r_jpg = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=headers,
        json={
            "anchor_type": "image_rect",
            "file_path": "rotated.jpg",
            "anchor": {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5},
            "body": "EXIF rotated region",
        },
    )
    assert r_jpg.status_code == 201, r_jpg.text
    jpg_anchor = r_jpg.json()["thread"]["anchor"]
    assert jpg_anchor["exif_orientation"] == 6
    assert jpg_anchor["raw_width"] == 80 and jpg_anchor["raw_height"] == 40
    assert jpg_anchor["width"] == 40 and jpg_anchor["height"] == 80

    # Out-of-bounds image_rect rejected
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={
                "anchor_type": "image_rect",
                "file_path": "diagram.png",
                "anchor": {"x": 0.8, "y": 0.2, "w": 0.5, "h": 0.2},
                "body": "Overflow",
            },
        ).status_code
        == 422
    )

    # Non-image file rejected for image_rect
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={
                "anchor_type": "image_rect",
                "file_path": "notes.md",
                "anchor": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2},
                "body": "Not an image",
            },
        ).status_code
        == 422
    )

    # Modify notes.md in v3 and verify anchor_state transitions without mutating original anchor
    rev3 = client.post(
        f"/api/v1/entries/{slug}/revisions",
        headers=headers,
        json={
            "base_version": 2,
            "upsert_files": [{"path": "notes.md", "content": "completely new text\n"}],
        },
    )
    assert rev3.status_code == 201, rev3.text
    detail = client.get(
        f"/api/v1/entries/{slug}/threads/{r_line.json()['thread']['id']}",
        headers=headers,
    )
    assert detail.status_code == 200
    assert detail.json()["anchor_state"] == "modified"
    assert detail.json()["target_version"] == 2
    assert detail.json()["anchor"]["quote_preview"].startswith("line two")


def test_cursor_sync_never_drops_resolve_or_reopen_and_state_transitions(env):
    client: TestClient = env["client"]
    slug = env["slug"]
    headers = env["owner_headers"]

    t1 = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=headers,
        json={"anchor_type": "entry", "body": "First thread"},
    ).json()["thread"]

    # Initial poll (open threads) captures cursor
    snap = client.get(f"/api/v1/entries/{slug}/threads?status=open", headers=headers).json()
    cursor = snap["next_cursor"]
    assert len(snap["items"]) == 1

    # Resolve thread t1
    res = client.post(
        f"/api/v1/entries/{slug}/threads/{t1['id']}/events",
        headers=headers,
        json={"event_type": "resolve", "body": "Fixed in v2"},
    )
    assert res.status_code == 201, res.text
    assert res.json()["thread"]["status"] == "resolved"

    # Double-resolve returns 409
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads/{t1['id']}/events",
            headers=headers,
            json={"event_type": "resolve"},
        ).status_code
        == 409
    )

    # Incremental poll WITH status=open MUST still deliver the resolve event!
    delta = client.get(
        f"/api/v1/entries/{slug}/threads?status=open&cursor={cursor}",
        headers=headers,
    ).json()
    assert any(ev["event_type"] == "resolve" for ev in delta["events"])
    assert any(item["id"] == t1["id"] and item["status"] == "resolved" for item in delta["items"])
    cursor2 = delta["next_cursor"]

    # Reopen thread t1
    reopen = client.post(
        f"/api/v1/entries/{slug}/threads/{t1['id']}/events",
        headers=headers,
        json={"event_type": "reopen", "body": "Regression found"},
    )
    assert reopen.status_code == 201, reopen.text
    assert reopen.json()["thread"]["status"] == "open"

    # Incremental poll delivers reopen event
    delta2 = client.get(
        f"/api/v1/entries/{slug}/threads?status=resolved&cursor={cursor2}",
        headers=headers,
    ).json()
    assert any(ev["event_type"] == "reopen" for ev in delta2["events"])


def test_idempotency_replay_and_conflict(env):
    client: TestClient = env["client"]
    slug = env["slug"]
    headers = env["owner_headers"]

    idem_headers = {**headers, "Idempotency-Key": "create-thread-key-1"}
    p1 = {"anchor_type": "entry", "body": "Hello idempotency"}
    r1 = client.post(f"/api/v1/entries/{slug}/threads", headers=idem_headers, json=p1)
    assert r1.status_code == 201, r1.text

    # Same key + same payload replays 200 with same ID
    r2 = client.post(f"/api/v1/entries/{slug}/threads", headers=idem_headers, json=p1)
    assert r2.status_code == 200, r2.text
    assert r2.headers.get("X-Idempotent-Replay") == "true"
    assert r2.json()["thread"]["id"] == r1.json()["thread"]["id"]
    assert r2.json()["event"]["id"] == r1.json()["event"]["id"]

    # Same key + different payload -> 409 conflict
    r3 = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=idem_headers,
        json={"anchor_type": "entry", "body": "Different body"},
    )
    assert r3.status_code == 409, r3.text
    assert r3.json()["error"] == "IDEMPOTENCY_CONFLICT"

    # Event-level idempotency replay & conflict
    tid = r1.json()["thread"]["id"]
    ev_headers = {**headers, "Idempotency-Key": "reply-key-1"}
    e1 = client.post(
        f"/api/v1/entries/{slug}/threads/{tid}/events",
        headers=ev_headers,
        json={"event_type": "reply", "body": "Replying once"},
    )
    assert e1.status_code == 201, e1.text
    e2 = client.post(
        f"/api/v1/entries/{slug}/threads/{tid}/events",
        headers=ev_headers,
        json={"event_type": "reply", "body": "Replying once"},
    )
    assert e2.status_code == 200, e2.text
    assert e2.json()["event"]["id"] == e1.json()["event"]["id"]
    e3 = client.post(
        f"/api/v1/entries/{slug}/threads/{tid}/events",
        headers=ev_headers,
        json={"event_type": "reply", "body": "Different reply"},
    )
    assert e3.status_code == 409, e3.text


def test_audience_generation_isolation_and_xss_safety(env):
    app = env["app"]
    client: TestClient = env["client"]
    slug = env["slug"]
    headers = env["owner_headers"]

    # XSS sanitization + untrusted marker
    xss_body = '<script>alert("xss")</script><img src=x onerror=alert(1)>'
    r = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=headers,
        json={
            "anchor_type": "entry",
            "body": xss_body,
            "attachment_ref": "https://example.com/private-shot.png",
        },
    )
    assert r.status_code == 201, r.text
    ev = r.json()["event"]
    assert ev["content_trust"] == "untrusted_user_content"
    assert "<script>" not in ev["body_safe"]
    assert "&lt;script&gt;" in ev["body_safe"]
    assert ev["attachment_mode"] == "link_only"
    tid = r.json()["thread"]["id"]

    # Unsafe javascript: URI scheme rejected
    assert (
        client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={
                "anchor_type": "entry",
                "body": "Bad attachment",
                "attachment_ref": "javascript:alert(1)",
            },
        ).status_code
        == 422
    )

    # Bump audience_generation (simulating team-set change)
    with Session(app.state.engine) as session:
        entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
        assert entry is not None
        entry.audience_generation = int(entry.audience_generation or 1) + 1
        session.add(entry)
        session.commit()

    # Old-generation threads are isolated and no longer listed or accessible
    listing = client.get(f"/api/v1/entries/{slug}/threads?status=all", headers=headers).json()
    assert listing["items"] == []
    assert listing["audience_generation"] == 2
    assert client.get(f"/api/v1/entries/{slug}/threads/{tid}", headers=headers).status_code == 404

    # Re-running migration is idempotent
    migrate_g16_revisions(app.state.engine, data_dir=env["data_dir"])


def test_idempotency_scoped_by_generation_and_actor(env):
    """P1-1: Idempotency keys are scoped by (entry, audience_generation, actor) and thread_id."""
    app = env["app"]
    client: TestClient = env["client"]
    slug = env["slug"]
    owner_headers = env["owner_headers"]
    reviewer_headers = env["reviewer_headers"]

    # Put owner and reviewer on the same team assigned to the entry so both can comment
    team_resp = client.post(
        "/api/v1/teams",
        headers=owner_headers,
        json={"name": "Review Team"},
    )
    assert team_resp.status_code in (200, 201), team_resp.text
    team_slug = team_resp.json()["slug"]
    add_member = client.post(
        f"/api/v1/teams/{team_slug}/members",
        headers=owner_headers,
        json={"username": "reviewer"},
    )
    assert add_member.status_code in (200, 201), add_member.text

    from recteon.models import Team

    with Session(app.state.engine) as session:
        team = session.exec(select(Team).where(Team.slug == team_slug)).first()
        entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
        assert team is not None and entry is not None
        entry.team_id = team.id
        entry.is_public = False
        session.add(entry)
        session.commit()

    shared_key = "shared-idem-key-001"
    payload = {"anchor_type": "entry", "body": "Same payload text"}

    # 1. Owner creates thread in generation 1
    r_owner_g1 = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers={**owner_headers, "Idempotency-Key": shared_key},
        json=payload,
    )
    assert r_owner_g1.status_code == 201, r_owner_g1.text
    tid_owner_g1 = r_owner_g1.json()["thread"]["id"]
    assert r_owner_g1.json()["thread"]["audience_generation"] == 1

    # 2. Reviewer reusing the SAME Idempotency-Key and payload MUST NOT replay owner's receipt
    r_reviewer_g1 = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers={**reviewer_headers, "Idempotency-Key": shared_key},
        json=payload,
    )
    assert r_reviewer_g1.status_code == 201, r_reviewer_g1.text
    assert r_reviewer_g1.headers.get("X-Idempotent-Replay") is None
    tid_reviewer_g1 = r_reviewer_g1.json()["thread"]["id"]
    assert tid_reviewer_g1 != tid_owner_g1

    # 3. append_event with an existing key on a DIFFERENT thread_id MUST return 409 IDEMPOTENCY_CONFLICT
    ev_key = "reply-cross-thread-key"
    ev_ok = client.post(
        f"/api/v1/entries/{slug}/threads/{tid_owner_g1}/events",
        headers={**owner_headers, "Idempotency-Key": ev_key},
        json={"event_type": "reply", "body": "Reply on thread 1"},
    )
    assert ev_ok.status_code == 201, ev_ok.text
    ev_mismatch = client.post(
        f"/api/v1/entries/{slug}/threads/{tid_reviewer_g1}/events",
        headers={**owner_headers, "Idempotency-Key": ev_key},
        json={"event_type": "reply", "body": "Reply on thread 1"},
    )
    assert ev_mismatch.status_code == 409, ev_mismatch.text
    assert ev_mismatch.json()["error"] == "IDEMPOTENCY_CONFLICT"

    # 4. Bump audience_generation -> reusing same key + payload creates a FRESH thread in gen 2
    with Session(app.state.engine) as session:
        entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
        assert entry is not None
        entry.audience_generation = 2
        session.add(entry)
        session.commit()

    r_owner_g2 = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers={**owner_headers, "Idempotency-Key": shared_key},
        json=payload,
    )
    assert r_owner_g2.status_code == 201, r_owner_g2.text
    assert r_owner_g2.headers.get("X-Idempotent-Replay") is None
    assert r_owner_g2.json()["thread"]["id"] != tid_owner_g1
    assert r_owner_g2.json()["thread"]["audience_generation"] == 2


def test_attachment_ref_rejects_obfuscated_schemes_and_allows_safe_links(env):
    """P1-2: Reject control/whitespace-obfuscated dangerous schemes and enforce strict URI allowlist."""
    client: TestClient = env["client"]
    slug = env["slug"]
    headers = env["owner_headers"]

    bad_refs = [
        "java\tscript:alert(1)",
        "java\nscript:alert(1)",
        "java\rscript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "//evil.example/x",
        "vbscript:msgbox(1)",
        "/foo:bar/baz",
        "https://example.com/a b.png",
    ]
    for bad in bad_refs:
        resp = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={
                "anchor_type": "entry",
                "body": "Testing bad ref",
                "attachment_ref": bad,
            },
        )
        assert resp.status_code == 422, f"Expected 422 for {bad!r}, got {resp.status_code}: {resp.text}"

    good_refs = [
        "https://example.com/shot.png",
        "http://example.com/shot.png",
        "/r/abc/1",
    ]
    for good in good_refs:
        resp = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=headers,
            json={
                "anchor_type": "entry",
                "body": "Testing valid ref",
                "attachment_ref": good,
            },
        )
        assert resp.status_code == 201, f"Expected 201 for {good!r}, got {resp.status_code}: {resp.text}"
        assert resp.json()["event"]["attachment_ref"] == good


def test_cursor_bound_to_audience_generation_rejects_stale_cursor(env):
    """P2: Cursor encodes audience_generation and rejects polls from a prior generation with 409."""
    app = env["app"]
    client: TestClient = env["client"]
    slug = env["slug"]
    headers = env["owner_headers"]

    r = client.post(
        f"/api/v1/entries/{slug}/threads",
        headers=headers,
        json={"anchor_type": "entry", "body": "Gen 1 thread"},
    )
    assert r.status_code == 201, r.text

    snap = client.get(f"/api/v1/entries/{slug}/threads?status=all", headers=headers)
    assert snap.status_code == 200, snap.text
    old_cursor = snap.json()["next_cursor"]
    assert old_cursor.startswith("g1:e"), old_cursor

    # Bump audience_generation to 2
    with Session(app.state.engine) as session:
        entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
        assert entry is not None
        entry.audience_generation = 2
        session.add(entry)
        session.commit()

    stale = client.get(
        f"/api/v1/entries/{slug}/threads?status=all&cursor={old_cursor}",
        headers=headers,
    )
    assert stale.status_code == 409, stale.text
    body = stale.json()
    assert body["error"] == "CURSOR_EXPIRED"
    assert body["details"]["requires_resync"] is True
    assert body["details"]["cursor_generation"] == 1
    assert body["details"]["audience_generation"] == 2

