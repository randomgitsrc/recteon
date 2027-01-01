# @contract: G16-C6
"""G16 Phase D1: Candidate Acceptance Matrix (Scenarios 01-10) & backup/restore/migration drills."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import sqlite3
import struct
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from recteon.auth import _load_or_generate_secret_key, create_access_token
from recteon.config import RecteonConfig
from recteon.database import init_db, migrate_g16_revisions
from recteon.exceptions import PayloadTooLargeError, StorageError
from recteon.main import create_app
from recteon.models import (
    Entry,
    EntryBlob,
    EntryRevision,
    File,
    RevisionMember,
    Team,
    TeamMember,
    User,
)
from recteon.services.entry_service import EntryService
from recteon.services.revision_service import RevisionCommitRequest, RevisionService
from recteon.storage import StorageManager, cleanup_staged_blobs, stage_blob_atomic


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_jpeg_with_exif_orientation(width: int = 80, height: int = 40, orientation: int = 6) -> bytes:
    """Build a minimal valid static JPEG with APP1 EXIF orientation and SOF0 dimensions."""
    tiff = (
        b"II"
        + struct.pack("<HI", 42, 8)
        + struct.pack("<H", 1)
        + struct.pack("<HHII", 0x0112, 3, 1, orientation)
        + struct.pack("<I", 0)
    )
    app1_payload = b"Exif\x00\x00" + tiff
    app1 = b"\xff\xe1" + struct.pack(">H", len(app1_payload) + 2) + app1_payload
    sof0_payload = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00\xff\xd9"
    return b"\xff\xd8" + app1 + sof0 + sos


def _setup_app(tmp_path: Path, *, max_file_size: int | None = None, max_user_storage_bytes: int | None = None):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "recteon.db"
    cfg = RecteonConfig()
    cfg.storage.data_dir = data_dir
    cfg.storage.db_path = db_path
    cfg.auth.secret_key = "g16-acceptance-matrix-test-secret"
    cfg.server.base_url = "http://testserver"
    cfg.server.rate_limit_enabled = False
    if max_file_size is not None:
        cfg.limits.max_file_size = max_file_size
    if max_user_storage_bytes is not None:
        cfg.limits.max_user_storage_bytes = max_user_storage_bytes

    app = create_app(config=cfg)
    engine = app.state.engine

    with Session(engine) as session:
        alice = User(username="alice", password_hash="x", is_active=True, is_admin=False)
        bob = User(username="bob", password_hash="x", is_active=True, is_admin=False)
        carol = User(username="carol", password_hash="x", is_active=True, is_admin=False)
        session.add_all([alice, bob, carol])
        session.commit()
        for u in (alice, bob, carol):
            session.refresh(u)

        team_a = Team(slug="team-alpha", name="Team Alpha", owner_id=alice.id)
        team_b = Team(slug="team-beta", name="Team Beta", owner_id=alice.id)
        session.add_all([team_a, team_b])
        session.commit()
        session.refresh(team_a)
        session.refresh(team_b)

        session.add_all(
            [
                TeamMember(team_id=team_a.id, user_id=alice.id, role="owner"),
                TeamMember(team_id=team_a.id, user_id=bob.id, role="member"),
                TeamMember(team_id=team_b.id, user_id=alice.id, role="owner"),
                TeamMember(team_id=team_b.id, user_id=bob.id, role="member"),
                TeamMember(team_id=team_b.id, user_id=carol.id, role="member"),
            ]
        )
        session.commit()

        secret = _load_or_generate_secret_key(app.state.config.auth.secret_key)
        users = {"alice": alice.id, "bob": bob.id, "carol": carol.id}
        tokens = {name: create_access_token(user_id=uid, secret_key=secret) for name, uid in users.items()}
        teams = {
            "alpha": {"id": team_a.id, "slug": team_a.slug},
            "beta": {"id": team_b.id, "slug": team_b.slug},
        }

    return app, cfg, users, tokens, teams


def _create_entry(
    client: TestClient,
    token: str,
    *,
    summary: str = "Acceptance entry",
    is_public: bool = False,
    slug: str | None = None,
    files: list[dict] | None = None,
    team_ids: list[str] | None = None,
) -> dict:
    payload: dict = {
        "summary": summary,
        "is_public": is_public,
        "files": files
        or [
            {"filename": "index.html", "content": "<h1>V1</h1>", "is_primary": True},
            {"filename": "notes.txt", "content": "v1 notes\n"},
        ],
    }
    if slug is not None:
        payload["slug"] = slug
    if team_ids is not None:
        payload["team_ids"] = team_ids
    resp = client.post("/api/v1/entries", json=payload, headers=_auth(token))
    assert resp.status_code in (200, 201), resp.text
    created_slug = resp.json()["slug"]
    detail = client.get(f"/api/v1/entries/{created_slug}", headers=_auth(token))
    assert detail.status_code == 200, detail.text
    return detail.json()


def _extract_share_token(share_url: str) -> str:
    return parse_qs(urlparse(share_url).query)["share"][0]


def test_scenario_01_single_link_v1_v2_v3_lifecycle(tmp_path: Path):
    """Scenario 01: Create v1, JSON text v2, multipart binary+text v3 with rename/remove/primary."""
    app, _cfg, _users, tokens, _teams = _setup_app(tmp_path)
    alice = tokens["alice"]

    with TestClient(app) as client:
        v1 = _create_entry(
            client,
            alice,
            slug="accept-s01",
            summary="G16 Acceptance Deliverable",
            is_public=False,
            files=[
                {"filename": "index.html", "content": "<h1>V1</h1>", "is_primary": True},
                {"filename": "old.txt", "content": "legacy v1 text\n"},
            ],
        )
        slug = v1["slug"]
        entry_uid = v1["entry_uid"]
        assert v1["head_version"] == 1
        assert v1["pinned_url"] == f"/r/{entry_uid}/1"

        # v2: JSON text revision
        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={
                "base_version": 1,
                "message": "Publish v2 text update",
                "upsert_files": [
                    {"path": "index.html", "content": "<h1>V2</h1>", "is_primary": True},
                    {"path": "guide.md", "content": "# Guide v2\n"},
                ],
            },
        )
        assert r2.status_code == 201, r2.text
        assert r2.json()["version"] == 2
        assert r2.json()["pinned_url"] == f"/r/{entry_uid}/2"

        # v3: multipart binary+text with rename, remove, and primary switch
        bin_payload = b"\x89PNG\r\n\x1a\n\x00\x01\x02\x03binary-v3"
        manifest = {
            "base_version": 2,
            "message": "Publish v3 multipart with rename/remove/primary",
            "upsert_files": [
                {"path": "assets/blob.bin", "part": "binfile", "is_binary": True},
                {"path": "summary.md", "content": "# Summary V3\n", "is_primary": True},
            ],
            "renames": [{"from": "guide.md", "to": "docs/guide-v3.md"}],
            "remove_paths": ["old.txt"],
            "primary_path": "summary.md",
        }
        r3 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            data={"manifest": json.dumps(manifest)},
            files={"binfile": ("blob.bin", bin_payload, "application/octet-stream")},
        )
        assert r3.status_code == 201, r3.text
        body3 = r3.json()
        assert body3["version"] == 3
        assert body3["pinned_url"] == f"/r/{entry_uid}/3"

        # Ordinary link always resolves latest head (v3)
        head = client.get(f"/api/v1/entries/{slug}", headers=_auth(alice))
        assert head.status_code == 200, head.text
        head_data = head.json()
        assert head_data["head_version"] == 3
        assert head_data["resolved_version"] == 3
        assert head_data["is_historical"] is False
        head_paths = {f["path"] or f["filename"] for f in head_data["files"]}
        assert head_paths == {"index.html", "docs/guide-v3.md", "assets/blob.bin", "summary.md"}
        primary_files = [f for f in head_data["files"] if f["is_primary"]]
        assert len(primary_files) == 1
        assert (primary_files[0]["path"] or primary_files[0]["filename"]) == "summary.md"

        # Pinned refs /r/{entry_uid}/1, /2, /3 and /api/v1/r/{entry_uid}/1, /2, /3 return immutable content
        for ver, expected_paths, expected_html in (
            (1, {"index.html", "old.txt"}, "<h1>V1</h1>"),
            (2, {"index.html", "old.txt", "guide.md"}, "<h1>V2</h1>"),
            (3, {"index.html", "docs/guide-v3.md", "assets/blob.bin", "summary.md"}, "<h1>V2</h1>"),
        ):
            pin_api = client.get(f"/api/v1/r/{entry_uid}/{ver}", headers=_auth(alice))
            assert pin_api.status_code == 200, pin_api.text
            assert pin_api.headers.get("x-recteon-version") == str(ver)
            assert pin_api.json()["resolved_version"] == ver
            assert {f["path"] or f["filename"] for f in pin_api.json()["files"]} == expected_paths

            pin_web = client.get(
                f"/r/{entry_uid}/{ver}",
                headers={**_auth(alice), "Accept": "application/json"},
                follow_redirects=False,
            )
            assert pin_web.status_code == 200, pin_web.text
            assert pin_web.json()["resolved_version"] == ver

            raw = client.get(f"/api/v1/entries/{slug}/raw?v={ver}", headers=_auth(alice))
            assert raw.status_code == 200, raw.text
            html_file = next(f for f in raw.json()["files"] if f["filename"] == "index.html")
            assert expected_html in html_file["content"]

        # Verify v3 binary payload round-trips byte-for-byte
        bin_meta = next(f for f in head_data["files"] if (f["path"] or f["filename"]) == "assets/blob.bin")
        bin_dl = client.get(
            f"/api/v1/entries/{slug}/files/{bin_meta['id']}?v=3",
            headers=_auth(alice),
        )
        assert bin_dl.status_code == 200, bin_dl.text
        assert bin_dl.content == bin_payload

        print(f"S01_LINKS ordinary=/{slug} pinned_v1=/r/{entry_uid}/1 pinned_v2=/r/{entry_uid}/2")


def test_scenario_02_write_safety_failure_recovery(tmp_path: Path, monkeypatch):
    """Scenario 02: Remove+oversize failure and mid-batch disk write failure preserve all state."""
    data_dir = tmp_path / "data"
    db_path = tmp_path / "recteon.db"
    cfg = RecteonConfig()
    cfg.storage.data_dir = data_dir
    cfg.storage.db_path = db_path
    cfg.limits.max_file_size = 512
    cfg.limits.max_entry_size = 2048
    cfg.limits.max_entry_files = 10

    engine = init_db(db_path, run_migrations=True, data_dir=data_dir)
    storage = StorageManager(config=cfg)
    entry_service = EntryService(engine=engine, storage=storage, config=cfg)

    with Session(engine) as session:
        user = User(username="alice", password_hash="x", is_active=True, is_admin=False)
        session.add(user)
        session.commit()
        session.refresh(user)
        uid = user.id

    original_bytes = b"immutable original bytes for write safety\n"
    original_sha = _sha256(original_bytes)
    created, _ = entry_service.create_entry(
        summary="Write safety entry",
        slug="accept-s02",
        files_data=[{"filename": "keep.txt", "content": original_bytes.decode("utf-8")}],
        current_user_id=uid,
    )
    old_file_id = created.files[0].id

    # 1. Remove existing file + add oversized file -> fails cleanly
    try:
        entry_service.update_entry(
            slug="accept-s02",
            remove_file_ids=[old_file_id],
            add_files=[{"filename": "too-big.txt", "content": "Z" * 1024}],
            current_user_id=uid,
        )
        raise AssertionError("Expected PayloadTooLargeError")
    except PayloadTooLargeError:
        pass

    # 2. Mid-batch disk write failure (first blob succeeds, second blob raises StorageError)
    orig_stage_blob = storage.stage_blob
    calls = {"n": 0}

    def fail_second_stage(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise StorageError("injected mid-batch disk write failure")
        return orig_stage_blob(*args, **kwargs)

    monkeypatch.setattr(storage, "stage_blob", fail_second_stage)
    try:
        entry_service.update_entry(
            slug="accept-s02",
            remove_file_ids=[old_file_id],
            add_files=[
                {"filename": "first-ok.txt", "content": "first file succeeds"},
                {"filename": "second-boom.txt", "content": "second file fails"},
            ],
            current_user_id=uid,
        )
        raise AssertionError("Expected StorageError")
    except StorageError:
        pass
    finally:
        monkeypatch.setattr(storage, "stage_blob", orig_stage_blob)

    # Assert original files, DB rows, head_version, and SHA-256 digests are 100% preserved
    with Session(engine) as session:
        entry = session.exec(select(Entry).where(Entry.slug == "accept-s02")).one()
        assert entry.head_version == 1
        files = session.exec(select(File).where(File.entry_id == entry.id)).all()
        assert len(files) == 1
        assert files[0].id == old_file_id
        assert files[0].filename == "keep.txt"
        assert files[0].sha256 == original_sha
        revs = session.exec(select(EntryRevision).where(EntryRevision.entry_id == entry.id)).all()
        assert len(revs) == 1
        assert revs[0].version == 1

    disk_bytes = storage.read_file(created.id, "keep.txt", None)
    assert disk_bytes == original_bytes
    assert _sha256(disk_bytes) == original_sha

    staging = Path(storage.data_dir) / ".blobs" / str(created.id) / ".staging"
    assert staging.exists()
    assert list(staging.iterdir()) == []


def test_scenario_03_conflict_contracts_and_idempotency(tmp_path: Path):
    """Scenario 03: 428 missing baseline, 409 stale base_version, 412 If-Match, Idempotency-Key."""
    app, _cfg, _users, tokens, _teams = _setup_app(tmp_path)
    alice = tokens["alice"]

    with TestClient(app) as client:
        created = _create_entry(client, alice, slug="accept-s03")
        slug = created["slug"]

        # 428 Precondition Required on missing baseline
        r_428 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={"upsert_files": [{"path": "a.txt", "content": "no baseline"}]},
        )
        assert r_428.status_code == 428, r_428.text

        # Commit v2 with Idempotency-Key
        payload_v2 = {
            "base_version": 1,
            "message": "Idempotent v2",
            "upsert_files": [{"path": "index.html", "content": "<h1>V2</h1>", "is_primary": True}],
        }
        r_v2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(alice), "Idempotency-Key": "s03-idem-1"},
            json=payload_v2,
        )
        assert r_v2.status_code == 201, r_v2.text
        assert r_v2.json()["version"] == 2

        # Replay identical payload -> 200 with X-Idempotent-Replay: true
        r_replay = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(alice), "Idempotency-Key": "s03-idem-1"},
            json=payload_v2,
        )
        assert r_replay.status_code == 200, r_replay.text
        assert r_replay.headers.get("x-idempotent-replay") == "true"
        assert r_replay.json()["is_replayed"] is True
        assert r_replay.json()["version"] == 2

        # Conflicting payload with same Idempotency-Key -> 409
        r_idem_conflict = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(alice), "Idempotency-Key": "s03-idem-1"},
            json={
                "base_version": 1,
                "message": "Conflicting payload",
                "upsert_files": [{"path": "index.html", "content": "<h1>CONFLICT</h1>"}],
            },
        )
        assert r_idem_conflict.status_code == 409, r_idem_conflict.text

        # Stale base_version -> 409 with current_version
        r_409 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={"base_version": 1, "upsert_files": [{"path": "stale.txt", "content": "stale"}]},
        )
        assert r_409.status_code == 409, r_409.text
        assert r_409.json().get("current_version") == 2

        # Mismatched If-Match -> 412
        r_412 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(alice), "If-Match": '"v1"'},
            json={"upsert_files": [{"path": "bad.txt", "content": "mismatch"}]},
        )
        assert r_412.status_code == 412, r_412.text


def test_scenario_04_05_06_restore_shares_and_download_sessions(tmp_path: Path):
    """Scenarios 04, 05, 06: Forward restore to v4, pinned vs legacy shares, version-locked downloads."""
    app, _cfg, _users, tokens, _teams = _setup_app(tmp_path)
    alice = tokens["alice"]

    with TestClient(app) as client:
        created = _create_entry(
            client,
            alice,
            slug="accept-s04-06",
            is_public=False,
            files=[
                {"filename": "index.html", "content": "<h1>V1</h1>", "is_primary": True},
                {"filename": "data.txt", "content": "exact-v1-bytes\n"},
            ],
        )
        slug = created["slug"]
        entry_uid = created["entry_uid"]

        # Scenario 05 setup: create pinned share (v1) and legacy dynamic share
        s_pin = client.post(
            f"/api/v1/entries/{slug}/shares",
            headers=_auth(alice),
            json={"pinned_version": 1},
        )
        assert s_pin.status_code == 201, s_pin.text
        pin_token = _extract_share_token(s_pin.json()["share_url"])
        assert s_pin.json()["pinned_version"] == 1

        s_legacy = client.post(
            f"/api/v1/entries/{slug}/shares",
            headers=_auth(alice),
            json={},
        )
        assert s_legacy.status_code == 201, s_legacy.text
        legacy_token = _extract_share_token(s_legacy.json()["share_url"])
        # R03: new shares default to current head_version
        assert s_legacy.json()["pinned_version"] == 1
        # Convert to legacy dynamic share row (pinned_version=None) for backward-compat test
        from recteon.models import EntryShare as _ES
        with Session(app.state.engine) as _sess:
            _sh = _sess.exec(select(_ES).where(_ES.id == s_legacy.json()["id"])).first()
            assert _sh is not None
            _sh.pinned_version = None
            _sess.add(_sh)
            _sess.commit()

        # Scenario 06 setup: create download session locked to v1
        ds = client.post(
            f"/api/v1/entries/{slug}/download-sessions",
            headers=_auth(alice),
            json={"version": 1},
        )
        assert ds.status_code == 201, ds.text
        ds_token = ds.json()["download_token"]
        assert ds.json()["locked_version"] == 1

        # Advance to v2 and v3
        for ver, extra in ((2, "added-in-v2.txt"), (3, "added-in-v3.txt")):
            rv = client.post(
                f"/api/v1/entries/{slug}/revisions",
                headers=_auth(alice),
                json={
                    "base_version": ver - 1,
                    "upsert_files": [
                        {"path": "index.html", "content": f"<h1>V{ver}</h1>", "is_primary": True},
                        {"path": extra, "content": f"content {ver}\n"},
                    ],
                },
            )
            assert rv.status_code == 201, rv.text

        # Scenario 06: Download archive from v1 session matches v1 byte-for-byte
        ds_zip = client.get(
            "/api/v1/download-sessions/archive.zip",
            headers={"Authorization": f"Bearer {ds_token}"},
        )
        assert ds_zip.status_code == 200, ds_zip.text
        assert ds_zip.headers.get("x-recteon-version") == "1"
        with zipfile.ZipFile(io.BytesIO(ds_zip.content)) as zf:
            assert set(zf.namelist()) == {"index.html", "data.txt"}
            assert zf.read("index.html") == b"<h1>V1</h1>"
            assert zf.read("data.txt") == b"exact-v1-bytes\n"

        # Scenario 05 at v3: legacy follows v3, pinned stays at v1 and denies v3
        leg_v3 = client.get(f"/api/v1/entries/{slug}/raw?share={legacy_token}")
        assert leg_v3.status_code == 200
        assert leg_v3.json()["resolved_version"] == 3

        pin_v1 = client.get(f"/api/v1/r/{entry_uid}/1?share={pin_token}")
        assert pin_v1.status_code == 200
        assert pin_v1.json()["resolved_version"] == 1
        assert client.get(f"/api/v1/entries/{slug}/raw?share={pin_token}&v=2").status_code == 404
        assert client.get(f"/api/v1/entries/{slug}/raw?share={pin_token}&v=3").status_code == 404

        # Scenario 04: Forward restore v1 -> creates v4 with restored_from_version=1
        r_v4 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={
                "base_version": 3,
                "restore_from_version": 1,
                "message": "Forward restore v1 -> v4",
            },
        )
        assert r_v4.status_code == 201, r_v4.text
        body4 = r_v4.json()
        assert body4["version"] == 4
        assert body4["restored_from_version"] == 1
        assert {f["path"] or f["filename"] for f in body4["files"]} == {"index.html", "data.txt"}

        # v1, v2, v3 are all preserved intact
        hist = client.get(f"/api/v1/entries/{slug}/revisions", headers=_auth(alice))
        assert hist.status_code == 200
        assert [item["version"] for item in hist.json()["items"]] == [4, 3, 2, 1]
        assert hist.json()["items"][0]["restored_from_version"] == 1

        # Scenario 05 at v4: legacy share now follows v4, pinned share still locked to v1
        leg_v4 = client.get(f"/api/v1/entries/{slug}/raw?share={legacy_token}")
        assert leg_v4.status_code == 200
        assert leg_v4.json()["resolved_version"] == 4
        assert "<h1>V1</h1>" in next(f["content"] for f in leg_v4.json()["files"] if f["filename"] == "index.html")
        assert client.get(f"/api/v1/entries/{slug}/raw?share={pin_token}&v=4").status_code == 404


def test_scenario_07_team_audience_generation_isolation(tmp_path: Path):
    """Scenario 07: Team set change bumps audience_generation and isolates pre-change history & threads."""
    app, _cfg, _users, tokens, teams = _setup_app(tmp_path)
    alice = tokens["alice"]
    bob = tokens["bob"]

    with TestClient(app) as client:
        created = _create_entry(
            client,
            alice,
            slug="accept-s07",
            is_public=False,
            team_ids=[teams["alpha"]["slug"]],
        )
        slug = created["slug"]
        gen1 = created["audience_generation"]

        # Create v2 while team-alpha has access
        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={
                "base_version": 1,
                "upsert_files": [{"path": "index.html", "content": "<h1>V2</h1>", "is_primary": True}],
            },
        )
        assert r2.status_code == 201, r2.text

        # Bob (team-alpha member) can read v1 and v2
        assert client.get(f"/api/v1/entries/{slug}?v=1", headers=_auth(bob)).status_code == 200
        assert client.get(f"/api/v1/entries/{slug}?v=2", headers=_auth(bob)).status_code == 200

        # Create a thread in generation 1 and capture cursor
        t_gen1 = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=_auth(bob),
            json={"anchor_type": "entry", "body": "Gen 1 team note"},
        )
        assert t_gen1.status_code == 201, t_gen1.text
        tid_gen1 = t_gen1.json()["thread"]["id"]

        snap = client.get(f"/api/v1/entries/{slug}/threads?status=all", headers=_auth(bob))
        assert snap.status_code == 200, snap.text
        old_cursor = snap.json()["next_cursor"]

        # Change team set (alpha -> beta) -> bumps audience_generation and advances team_history_start_version
        patch = client.patch(
            f"/api/v1/entries/{slug}",
            headers=_auth(alice),
            json={"team_ids": [teams["beta"]["slug"]]},
        )
        assert patch.status_code == 200, patch.text
        assert patch.json()["audience_generation"] == gen1 + 1
        assert patch.json()["team_history_start_version"] == 2

        # Publish v3
        r3 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={
                "base_version": 2,
                "upsert_files": [{"path": "index.html", "content": "<h1>V3</h1>", "is_primary": True}],
            },
        )
        assert r3.status_code == 201, r3.text

        # Bob cannot read pre-change v1 or gen-1 thread, and old cursor returns 409 CURSOR_EXPIRED
        assert client.get(f"/api/v1/entries/{slug}?v=1", headers=_auth(bob)).status_code == 404
        assert client.get(f"/api/v1/entries/{slug}?v=2", headers=_auth(bob)).status_code == 200
        assert client.get(f"/api/v1/entries/{slug}?v=3", headers=_auth(bob)).status_code == 200

        bob_threads = client.get(f"/api/v1/entries/{slug}/threads?status=all", headers=_auth(bob))
        assert bob_threads.status_code == 200
        assert bob_threads.json()["items"] == []
        assert client.get(f"/api/v1/entries/{slug}/threads/{tid_gen1}", headers=_auth(bob)).status_code == 404

        stale = client.get(
            f"/api/v1/entries/{slug}/threads?status=all&cursor={old_cursor}",
            headers=_auth(bob),
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"] == "CURSOR_EXPIRED"
        assert stale.json()["details"]["requires_resync"] is True

        # Make entry public -> public reader sees only current head and zero threads
        pub_patch = client.patch(
            f"/api/v1/entries/{slug}",
            headers=_auth(alice),
            json={"is_public": True, "team_ids": []},
        )
        assert pub_patch.status_code == 200, pub_patch.text

        anon = TestClient(app)
        pub_head = anon.get(f"/api/v1/entries/{slug}")
        assert pub_head.status_code == 200
        assert pub_head.json()["resolved_version"] == 3
        assert anon.get(f"/api/v1/entries/{slug}?v=2").status_code == 404
        assert anon.get(f"/api/v1/entries/{slug}/revisions").status_code == 404
        assert anon.get(f"/api/v1/entries/{slug}/threads").status_code == 404


def test_scenario_08_read_comment_scope_boundary(tmp_path: Path):
    """Scenario 08: read+comment key can read & collaborate, cannot write; pure read key cannot comment."""
    app, _cfg, _users, tokens, _teams = _setup_app(tmp_path)
    alice = tokens["alice"]

    with TestClient(app) as client:
        created = _create_entry(client, alice, slug="accept-s08", is_public=True)
        slug = created["slug"]

        read_key = client.post(
            "/api/v1/apikeys",
            headers=_auth(alice),
            json={"name": "s08-read", "scopes": ["read"]},
        ).json()["key"]
        comment_key = client.post(
            "/api/v1/apikeys",
            headers=_auth(alice),
            json={"name": "s08-comment", "scopes": ["read", "comment"]},
        ).json()["key"]

        ro = _auth(read_key)
        rc = _auth(comment_key)

        # Pure read can read entry & threads, cannot create thread or event
        assert client.get(f"/api/v1/entries/{slug}", headers=ro).status_code == 200
        assert client.get(f"/api/v1/entries/{slug}/threads", headers=ro).status_code == 200
        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads",
                headers=ro,
                json={"anchor_type": "entry", "body": "denied"},
            ).status_code
            == 403
        )

        # read+comment can create, reply, resolve, reopen
        t = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=rc,
            json={"anchor_type": "entry", "body": "Review note"},
        )
        assert t.status_code == 201, t.text
        tid = t.json()["thread"]["id"]

        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads/{tid}/events",
                headers=rc,
                json={"event_type": "reply", "body": "Follow-up"},
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads/{tid}/events",
                headers=rc,
                json={"event_type": "resolve", "body": "Looks good"},
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads/{tid}/events",
                headers=rc,
                json={"event_type": "reopen", "body": "Needs tweak"},
            ).status_code
            == 201
        )

        # read+comment CANNOT publish revisions, PATCH, or DELETE
        assert (
            client.post(
                f"/api/v1/entries/{slug}/revisions",
                headers=rc,
                json={"base_version": 1, "upsert_files": [{"path": "x.txt", "content": "nope"}]},
            ).status_code
            == 403
        )
        assert client.patch(f"/api/v1/entries/{slug}", headers=rc, json={"summary": "hacked"}).status_code == 403
        assert client.delete(f"/api/v1/entries/{slug}", headers=rc).status_code == 403


def test_scenario_09_anchored_annotations_and_cursor_sync(tmp_path: Path):
    """Scenario 09: All 4 anchor types, bounds/URI rejections, XSS safety, cursor transition sync."""
    app, _cfg, _users, tokens, _teams = _setup_app(tmp_path)
    alice = tokens["alice"]

    with TestClient(app) as client:
        jpg_b64 = base64.b64encode(_make_jpeg_with_exif_orientation(80, 40, orientation=6)).decode("ascii")
        created = _create_entry(
            client,
            alice,
            slug="accept-s09",
            files=[{"filename": "notes.md", "content": "line 1\r\nline 2\r\nline 3\r\n", "is_primary": True}],
        )
        slug = created["slug"]

        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={
                "base_version": 1,
                "upsert_files": [{"path": "photo.jpg", "content_base64": jpg_b64, "is_binary": True}],
            },
        )
        assert r2.status_code == 201, r2.text

        # 1. entry anchor + XSS body check
        t_entry = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=_auth(alice),
            json={"anchor_type": "entry", "body": "<script>alert(1)</script>safe"},
        )
        assert t_entry.status_code == 201, t_entry.text
        ev = t_entry.json()["event"]
        assert "<script>" not in ev["body_safe"]
        assert "&lt;script&gt;" in ev["body_safe"]
        tid = t_entry.json()["thread"]["id"]

        # 2. file anchor
        t_file = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=_auth(alice),
            json={"anchor_type": "file", "file_path": "notes.md", "body": "File note"},
        )
        assert t_file.status_code == 201, t_file.text

        # 3. text_line_range (1-indexed UTF-8, CRLF counts as 1 newline)
        t_line = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=_auth(alice),
            json={
                "anchor_type": "text_line_range",
                "file_path": "notes.md",
                "anchor": {"start_line": 2, "end_line": 3, "quote": "line 2"},
                "body": "Line range note",
            },
        )
        assert t_line.status_code == 201, t_line.text
        assert t_line.json()["thread"]["anchor"]["total_lines"] == 3

        # 4. image_rect on EXIF-rotated JPEG (orientation=6 swaps 80x40 -> 40x80)
        t_img = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=_auth(alice),
            json={
                "anchor_type": "image_rect",
                "file_path": "photo.jpg",
                "anchor": {"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5},
                "body": "EXIF rotated rect",
            },
        )
        assert t_img.status_code == 201, t_img.text
        assert t_img.json()["thread"]["anchor"]["width"] == 40
        assert t_img.json()["thread"]["anchor"]["height"] == 80

        # Reject out-of-bounds line range, out-of-bounds image rect, and obfuscated java\tscript: URI
        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads",
                headers=_auth(alice),
                json={
                    "anchor_type": "text_line_range",
                    "file_path": "notes.md",
                    "anchor": {"start_line": 1, "end_line": 4},
                    "body": "OOB line",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads",
                headers=_auth(alice),
                json={
                    "anchor_type": "image_rect",
                    "file_path": "photo.jpg",
                    "anchor": {"x": 0.7, "y": 0.2, "w": 0.5, "h": 0.2},
                    "body": "OOB rect",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads",
                headers=_auth(alice),
                json={
                    "anchor_type": "entry",
                    "body": "Bad URI",
                    "attachment_ref": "java\tscript:alert(1)",
                },
            ).status_code
            == 422
        )

        # Cursor-based polling never drops resolve/reopen transitions even with status=open
        snap = client.get(f"/api/v1/entries/{slug}/threads?status=open", headers=_auth(alice)).json()
        cursor1 = snap["next_cursor"]

        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads/{tid}/events",
                headers=_auth(alice),
                json={"event_type": "resolve", "body": "Done"},
            ).status_code
            == 201
        )
        delta1 = client.get(
            f"/api/v1/entries/{slug}/threads?status=open&cursor={cursor1}",
            headers=_auth(alice),
        ).json()
        assert any(ev["event_type"] == "resolve" and ev["thread_id"] == tid for ev in delta1["events"])
        cursor2 = delta1["next_cursor"]

        assert (
            client.post(
                f"/api/v1/entries/{slug}/threads/{tid}/events",
                headers=_auth(alice),
                json={"event_type": "reopen", "body": "Reopened"},
            ).status_code
            == 201
        )
        delta2 = client.get(
            f"/api/v1/entries/{slug}/threads?status=open&cursor={cursor2}",
            headers=_auth(alice),
        ).json()
        assert any(ev["event_type"] == "reopen" and ev["thread_id"] == tid for ev in delta2["events"])


def test_scenario_10_migration_backup_restore_quota_and_orphan_cleanup(tmp_path: Path):
    """Scenario 10: Re-entrant migration, backup/restore SHA-256 parity, unique-blob quota, orphan cleanup."""
    # --- Part A: Re-entrant migration ---
    mig_dir = tmp_path / "mig"
    mig_db = mig_dir / "legacy.db"
    mig_data = mig_dir / "data"
    (mig_data / "default" / "1").mkdir(parents=True)
    legacy_bytes = b"legacy-entry-content-v1\n"
    (mig_data / "default" / "1" / "hello.txt").write_bytes(legacy_bytes)

    con = sqlite3.connect(mig_db)
    con.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            is_active BOOLEAN DEFAULT 1,
            is_admin BOOLEAN DEFAULT 0
        );
        CREATE TABLE entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            summary TEXT NOT NULL,
            status TEXT DEFAULT 'ACTIVE',
            tags TEXT DEFAULT '[]',
            user_id TEXT DEFAULT 'default',
            is_public BOOLEAN DEFAULT 1,
            owner_id INTEGER,
            team_id INTEGER,
            created_by_credential_id INTEGER,
            created_by_auth_type TEXT,
            expires_at DATETIME DEFAULT NULL,
            archived_at DATETIME DEFAULT NULL,
            archive_delete_at DATETIME DEFAULT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id INTEGER NOT NULL,
            path TEXT,
            filename TEXT NOT NULL,
            language TEXT,
            is_binary BOOLEAN DEFAULT 0,
            is_primary BOOLEAN DEFAULT 0,
            size INTEGER NOT NULL,
            sha256 TEXT,
            line_count INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO users (id, username, password_hash) VALUES (1, 'bob', 'x');
        INSERT INTO entries (id, slug, summary, owner_id) VALUES (1, 'has-file', 'with file', 1);
        INSERT INTO entries (id, slug, summary, owner_id) VALUES (2, 'missing-file', 'missing', 1);
        INSERT INTO entries (id, slug, summary, owner_id) VALUES (3, 'empty-shell', 'empty', 1);
        INSERT INTO files (id, entry_id, path, filename, size, sha256, is_primary)
            VALUES (10, 1, 'hello.txt', 'hello.txt', 24, NULL, 1);
        INSERT INTO files (id, entry_id, path, filename, size, sha256, is_primary)
            VALUES (20, 2, 'gone.txt', 'gone.txt', 42, NULL, 1);
        """
    )
    con.commit()
    con.close()

    mig_engine = init_db(mig_db, run_migrations=True, data_dir=mig_data)
    migrate_g16_revisions(mig_engine, data_dir=mig_data)

    with Session(mig_engine) as s:
        assert len(s.exec(select(EntryRevision)).all()) == 2
        assert len(s.exec(select(RevisionMember)).all()) == 2
        e1 = s.exec(select(Entry).where(Entry.slug == "has-file")).one()
        e2 = s.exec(select(Entry).where(Entry.slug == "missing-file")).one()
        e3 = s.exec(select(Entry).where(Entry.slug == "empty-shell")).one()
        assert e1.head_version == 1
        assert e2.head_version == 1
        assert e3.head_version == 0
        assert s.exec(select(File).where(File.entry_id == e1.id)).one().sha256 == _sha256(legacy_bytes)
        assert s.exec(select(EntryBlob).where(EntryBlob.entry_id == e2.id)).one().is_missing is True
    mig_engine.dispose()

    # --- Part B: Backup/restore SHA-256 parity + unique-blob quota + orphan cleanup ---
    live_dir = tmp_path / "live"
    app, cfg, users, tokens, _teams = _setup_app(
        live_dir,
        max_file_size=1024,
        max_user_storage_bytes=2048,
    )
    alice_id = users["alice"]
    alice = tokens["alice"]
    engine = app.state.engine
    storage = StorageManager(config=cfg)
    rev_service = RevisionService(engine=engine, storage=storage, config=cfg)

    with TestClient(app) as client:
        dup_bytes = b"A" * 900
        created = _create_entry(
            client,
            alice,
            slug="accept-s10",
            files=[{"filename": "a1.txt", "content": dup_bytes.decode("utf-8"), "is_primary": True}],
        )
        slug = created["slug"]

        # Intra-entry dedup: same bytes under a second path reuses blob (unique bytes stays 900 <= 2048)
        r2 = rev_service.commit_revision(
            RevisionCommitRequest(
                slug=slug,
                expected_version=1,
                upsert_files=[{"filename": "a2.txt", "content_bytes": dup_bytes}],
                current_user_id=alice_id,
            )
        )
        assert r2.version == 2

        # Add 900 new unique bytes -> retained unique total = 1800 <= 2048
        r3 = rev_service.commit_revision(
            RevisionCommitRequest(
                slug=slug,
                expected_version=2,
                remove_paths=["a2.txt"],
                upsert_files=[{"filename": "b1.txt", "content_bytes": b"B" * 900}],
                current_user_id=alice_id,
            )
        )
        assert r3.version == 3

        # Over-quota commit (would push unique blobs to 2700 > 2048) rejected with zero dirty rows
        try:
            rev_service.commit_revision(
                RevisionCommitRequest(
                    slug=slug,
                    expected_version=3,
                    upsert_files=[{"filename": "c1.txt", "content_bytes": b"C" * 900}],
                    current_user_id=alice_id,
                )
            )
            raise AssertionError("Expected PayloadTooLargeError for over-quota commit")
        except PayloadTooLargeError:
            pass

        with Session(engine) as s:
            entry = s.exec(select(Entry).where(Entry.slug == slug)).one()
            assert entry.head_version == 3
            assert len(s.exec(select(EntryBlob).where(EntryBlob.entry_id == entry.id)).all()) == 2
            assert len(s.exec(select(EntryRevision).where(EntryRevision.entry_id == entry.id)).all()) == 3

        # Orphan staged blob cleanup via production cleanup_staged_blobs leaves zero .tmp/staged residues
        # and keeps promoted immutable blobs intact.
        entry_id = created["id"]
        entry_blob_dir = Path(storage.data_dir) / ".blobs" / str(entry_id)
        promoted_before = sorted(p for p in entry_blob_dir.rglob("*") if p.is_file() and ".staging" not in p.parts)
        assert len(promoted_before) == 2

        orphan = stage_blob_atomic(storage.data_dir, entry_id, b"orphan-staged-bytes")
        staging_dir = Path(storage.data_dir) / ".blobs" / str(entry_id) / ".staging"
        assert orphan.temp_path.exists()
        assert orphan.temp_path.parent == staging_dir

        cleanup_staged_blobs([orphan])
        assert not orphan.temp_path.exists()
        assert list(staging_dir.iterdir()) == []

        promoted_after = sorted(p for p in entry_blob_dir.rglob("*") if p.is_file() and ".staging" not in p.parts)
        assert promoted_after == promoted_before

    # Collect expected revision member checksums before backup
    expected_members: list[tuple[int, str, str]] = []
    with Session(engine) as s:
        entry = s.exec(select(Entry).where(Entry.slug == "accept-s10")).one()
        revs = s.exec(select(EntryRevision).where(EntryRevision.entry_id == entry.id)).all()
        for rev in revs:
            members = s.exec(select(RevisionMember).where(RevisionMember.revision_id == rev.id)).all()
            for m in members:
                expected_members.append((rev.version, m.path, m.sha256))
    # R01: Use formal AdminService.backup() / restore(replace=True) instead of raw copytree
    from recteon.services.admin_service import AdminService

    backup_tar = tmp_path / "accept-s10-backup.tar.gz"
    src_storage = StorageManager(cfg)
    src_admin = AdminService(app.state.engine, src_storage, cfg)
    src_admin.backup(output_path=backup_tar)
    app.state.engine.dispose()

    restore_dir = tmp_path / "restored"
    restore_dir.mkdir(parents=True, exist_ok=True)
    restored_cfg = RecteonConfig()
    restored_cfg.storage.data_dir = restore_dir / "data"
    restored_cfg.storage.db_path = restore_dir / "recteon.db"
    restored_cfg.auth.secret_key = cfg.auth.secret_key
    restored_cfg.server.rate_limit_enabled = False
    restored_bootstrap = create_app(config=restored_cfg)
    restored_admin = AdminService(
        restored_bootstrap.state.engine,
        StorageManager(restored_cfg),
        restored_cfg,
    )
    restored_admin.restore(backup_tar, dry_run=False, replace=True)
    restored_bootstrap.state.engine.dispose()

    restored_app = create_app(config=restored_cfg)

    with TestClient(restored_app) as restored_client:
        for version, member_path, expected_sha in expected_members:
            raw = restored_client.get(
                f"/api/v1/entries/accept-s10/raw?v={version}",
                headers=_auth(alice),
            )
            assert raw.status_code == 200, raw.text
            f_entry = next(f for f in raw.json()["files"] if (f["path"] or f["filename"]) == member_path)
            actual_sha = _sha256(f_entry["content"].encode("utf-8"))
            assert actual_sha == expected_sha, f"Mismatch at v{version} {member_path}"

    restored_app.state.engine.dispose()
