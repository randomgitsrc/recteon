# @contract: G16-C2
"""G16 Phase B1 tests: unified version resolver, revisions REST API, conflicts, pinned links & shares."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from recteon.auth import _load_or_generate_secret_key, create_access_token
from recteon.main import create_app
from recteon.models import EntryBlob, Team, TeamMember, User


def _setup_app(tmp_path: Path):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "recteon.db"
    app = create_app(data_dir=data_dir, db_path=db_path)
    engine = app.state.engine

    with Session(engine) as session:
        alice = User(username="alice", password_hash="x", is_active=True, is_admin=False)
        bob = User(username="bob", password_hash="x", is_active=True, is_admin=False)
        carol = User(username="carol", password_hash="x", is_active=True, is_admin=False)
        admin = User(username="admin", password_hash="x", is_active=True, is_admin=True)
        session.add_all([alice, bob, carol, admin])
        session.commit()
        for u in (alice, bob, carol, admin):
            session.refresh(u)

        team = Team(slug="alpha", name="Alpha", owner_id=alice.id)
        session.add(team)
        session.commit()
        session.refresh(team)

        session.add(TeamMember(team_id=team.id, user_id=alice.id, role="owner"))
        session.add(TeamMember(team_id=team.id, user_id=bob.id, role="member"))
        session.commit()

        users = {
            "alice": alice.id,
            "bob": bob.id,
            "carol": carol.id,
            "admin": admin.id,
        }
        secret = _load_or_generate_secret_key(app.state.config.auth.secret_key)
        tokens = {
            name: create_access_token(
                user_id=uid,
                secret_key=secret,
            )
            for name, uid in users.items()
        }
        team_info = {"id": team.id, "slug": team.slug}

    return app, users, tokens, team_info


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_entry(
    client: TestClient,
    token: str,
    *,
    summary: str = "My entry",
    is_public: bool = False,
    files: list[dict] | None = None,
) -> dict:
    payload = {
        "summary": summary,
        "is_public": is_public,
        "files": files
        or [
            {"filename": "index.html", "content": "<link rel='stylesheet' href='style.css'><h1>V1</h1>", "is_primary": True},
            {"filename": "style.css", "content": "body { color: red; }"},
        ],
    }
    resp = client.post("/api/v1/entries", json=payload, headers=_auth(token))
    assert resp.status_code in (200, 201), resp.text
    slug = resp.json()["slug"]
    detail = client.get(f"/api/v1/entries/{slug}", headers=_auth(token))
    assert detail.status_code == 200, detail.text
    return detail.json()


def test_unified_resolver_across_all_read_surfaces(tmp_path: Path):
    app, _users, tokens, _team = _setup_app(tmp_path)
    with TestClient(app) as client:
        created = _create_entry(client, tokens["alice"], is_public=False)
        slug = created["slug"]
        entry_uid = created["entry_uid"]
        assert created["head_version"] == 1
        assert created["resolved_version"] == 1
        assert created["is_historical"] is False
        assert created["pinned_url"] == f"/r/{entry_uid}/1"

        # Commit v2 updating both HTML and CSS, and adding notes.txt
        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(tokens["alice"]), "If-Match": '"v1"'},
            json={
                "base_version": 1,
                "message": "Update to v2",
                "upsert_files": [
                    {"path": "index.html", "content": "<link rel='stylesheet' href='style.css'><h1>V2</h1>", "is_primary": True},
                    {"path": "style.css", "content": "body { color: blue; }"},
                    {"path": "notes.txt", "content": "v2 notes"},
                ],
            },
        )
        assert r2.status_code == 201, r2.text
        body2 = r2.json()
        assert body2["version"] == 2
        assert body2["pinned_url"] == f"/r/{entry_uid}/2"
        assert r2.headers.get("etag") == '"v2"'

        # Owner GET /entries/{slug}?v=1 returns v1 manifest & metadata
        e_v1 = client.get(f"/api/v1/entries/{slug}?v=1", headers=_auth(tokens["alice"]))
        assert e_v1.status_code == 200, e_v1.text
        data_v1 = e_v1.json()
        assert data_v1["head_version"] == 2
        assert data_v1["resolved_version"] == 1
        assert data_v1["is_historical"] is True
        assert data_v1["pinned_url"] == f"/r/{entry_uid}/1"
        v1_files = {f["filename"]: f for f in data_v1["files"]}
        assert "notes.txt" not in v1_files
        assert "index.html" in v1_files

        # GET /raw?v=1 serves v1 bytes from immutable blobs
        raw_v1 = client.get(f"/api/v1/entries/{slug}/raw?v=1", headers=_auth(tokens["alice"]))
        assert raw_v1.status_code == 200
        rd1 = raw_v1.json()
        assert rd1["resolved_version"] == 1
        assert rd1["is_historical"] is True
        assert "<h1>V1</h1>" in next(f["content"] for f in rd1["files"] if f["filename"] == "index.html")

        # GET /files/{id}/content?v=1 and download?v=1 serve v1 bytes
        html_id = v1_files["index.html"]["id"]
        fc1 = client.get(f"/api/v1/entries/{slug}/files/{html_id}/content?v=1", headers=_auth(tokens["alice"]))
        assert fc1.status_code == 200
        assert "<h1>V1</h1>" in fc1.text
        assert fc1.headers.get("x-recteon-version") == "1"

        fd1 = client.get(f"/api/v1/entries/{slug}/files/{html_id}?v=1", headers=_auth(tokens["alice"]))
        assert fd1.status_code == 200
        assert b"<h1>V1</h1>" in fd1.content

        # GET /files/{id}/render?inject=auto&v=1 injects v1 sibling CSS (red), NOT v2 (blue)
        rend1 = client.get(
            f"/api/v1/entries/{slug}/files/{html_id}/render?inject=auto&v=1",
            headers=_auth(tokens["alice"]),
        )
        assert rend1.status_code == 200
        assert "<h1>V1</h1>" in rend1.text
        assert "color: red" in rend1.text
        assert "color: blue" not in rend1.text

        rep1 = client.get(
            f"/api/v1/entries/{slug}/files/{html_id}/render-report?inject=auto&v=1",
            headers=_auth(tokens["alice"]),
        )
        assert rep1.status_code == 200
        assert rep1.json()["inlined"] == 1

        # GET /download?v=1 returns ZIP with v1 files only
        z1 = client.get(f"/api/v1/entries/{slug}/download?v=1", headers=_auth(tokens["alice"]))
        assert z1.status_code == 200
        assert z1.headers.get("x-recteon-version") == "1"
        with zipfile.ZipFile(io.BytesIO(z1.content)) as zf:
            names = set(zf.namelist())
            assert names == {"index.html", "style.css"}
            assert b"color: red" in zf.read("style.css")

        # Pinned API route /api/v1/r/{entry_uid}/1 and web route /r/{entry_uid}/1 (no redirect)
        pin_api = client.get(f"/api/v1/r/{entry_uid}/1", headers=_auth(tokens["alice"]))
        assert pin_api.status_code == 200
        assert pin_api.json()["resolved_version"] == 1
        assert pin_api.headers.get("x-recteon-version") == "1"

        pin_web = client.get(
            f"/r/{entry_uid}/1",
            headers={**_auth(tokens["alice"]), "Accept": "application/json"},
            follow_redirects=False,
        )
        assert pin_web.status_code == 200
        assert pin_web.json()["resolved_version"] == 1


def test_revisions_json_multipart_renames_restore_and_conflicts(tmp_path: Path):
    app, _users, tokens, _team = _setup_app(tmp_path)
    with TestClient(app) as client:
        created = _create_entry(client, tokens["alice"], is_public=False)
        slug = created["slug"]

        # 428 Precondition Required when neither base_version nor If-Match is supplied
        r_428 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(tokens["alice"]),
            json={"upsert_files": [{"path": "a.txt", "content": "hi"}]},
        )
        assert r_428.status_code == 428, r_428.text

        # Multipart single-request revision upload with manifest + binary file part
        manifest = {
            "base_version": 1,
            "message": "Add binary asset",
            "upsert_files": [{"path": "assets/data.bin", "part": "binfile", "is_binary": True}],
        }
        r_mp = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(tokens["alice"]), "Idempotency-Key": "mp-key-1"},
            data={"manifest": json.dumps(manifest)},
            files={"binfile": ("data.bin", b"\x00\x01\x02\x03", "application/octet-stream")},
        )
        assert r_mp.status_code == 201, r_mp.text
        assert r_mp.json()["version"] == 2

        # Idempotent replay returns 200 + X-Idempotent-Replay: true
        r_replay = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(tokens["alice"]), "Idempotency-Key": "mp-key-1"},
            data={"manifest": json.dumps(manifest)},
            files={"binfile": ("data.bin", b"\x00\x01\x02\x03", "application/octet-stream")},
        )
        assert r_replay.status_code == 200, r_replay.text
        assert r_replay.json()["is_replayed"] is True
        assert r_replay.headers.get("x-idempotent-replay") == "true"

        # Same Idempotency-Key with different payload -> 409 Conflict
        manifest_diff = {
            "base_version": 1,
            "message": "Different payload",
            "upsert_files": [{"path": "assets/other.txt", "content": "oops"}],
        }
        r_idem_conflict = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(tokens["alice"]), "Idempotency-Key": "mp-key-1"},
            json=manifest_diff,
        )
        assert r_idem_conflict.status_code == 409, r_idem_conflict.text

        # Stale base_version -> 409 Conflict with current_version
        r_409 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(tokens["alice"]),
            json={"base_version": 1, "upsert_files": [{"path": "stale.txt", "content": "no"}]},
        )
        assert r_409.status_code == 409, r_409.text
        assert r_409.json().get("current_version") == 2

        # If-Match mismatch -> 412 Precondition Failed
        r_412 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers={**_auth(tokens["alice"]), "If-Match": '"v1"'},
            json={"upsert_files": [{"path": "bad-etag.txt", "content": "no"}]},
        )
        assert r_412.status_code == 412, r_412.text

        # Rename + remove in v3
        r_v3 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(tokens["alice"]),
            json={
                "base_version": 2,
                "message": "Rename style",
                "renames": [{"from": "style.css", "to": "theme.css"}],
                "remove_paths": ["assets/data.bin"],
            },
        )
        assert r_v3.status_code == 201, r_v3.text
        assert r_v3.json()["version"] == 3
        v3_paths = {f["path"] or f["filename"] for f in r_v3.json()["files"]}
        assert "theme.css" in v3_paths
        assert "style.css" not in v3_paths
        assert "assets/data.bin" not in v3_paths

        # Restore v1 -> creates forward v4 with restored_from_version=1
        r_v4 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(tokens["alice"]),
            json={
                "base_version": 3,
                "restore_from_version": 1,
                "message": "Rollback to v1",
            },
        )
        assert r_v4.status_code == 201, r_v4.text
        body4 = r_v4.json()
        assert body4["version"] == 4
        assert body4["restored_from_version"] == 1
        v4_paths = {f["path"] or f["filename"] for f in body4["files"]}
        assert v4_paths == {"index.html", "style.css"}

        # History list has all 4 revisions
        hist = client.get(f"/api/v1/entries/{slug}/revisions", headers=_auth(tokens["alice"]))
        assert hist.status_code == 200
        assert hist.json()["total"] == 4
        assert hist.json()["items"][0]["version"] == 4
        assert hist.json()["items"][0]["restored_from_version"] == 1

        # Revision detail returns manifest
        det = client.get(f"/api/v1/entries/{slug}/revisions/1", headers=_auth(tokens["alice"]))
        assert det.status_code == 200
        assert det.json()["version"] == 1
        assert det.headers.get("etag") == '"v1"'

        # Metadata-only PATCH does NOT bump head_version
        patch = client.patch(
            f"/api/v1/entries/{slug}",
            headers=_auth(tokens["alice"]),
            json={"summary": "Renamed summary", "tags": ["docs"]},
        )
        assert patch.status_code == 200, patch.text
        assert patch.json()["head_version"] == 4
        assert patch.json()["summary"] == "Renamed summary"


def test_public_team_history_isolation_and_audience_generation(tmp_path: Path):
    app, _users, tokens, team_info = _setup_app(tmp_path)
    with TestClient(app) as client:
        created = _create_entry(client, tokens["alice"], is_public=True)
        slug = created["slug"]
        entry_uid = created["entry_uid"]
        initial_gen = created["audience_generation"]

        # Create v2
        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(tokens["alice"]),
            json={
                "base_version": 1,
                "upsert_files": [{"path": "index.html", "content": "<h1>V2</h1>", "is_primary": True}],
            },
        )
        assert r2.status_code == 201

        # Public/anonymous reader can read current head (v2) but NOT historical v1 or /revisions
        pub_head = client.get(f"/api/v1/entries/{slug}")
        assert pub_head.status_code == 200
        assert pub_head.json()["resolved_version"] == 2
        assert client.get(f"/api/v1/entries/{slug}?v=1").status_code == 404
        assert client.get(f"/api/v1/r/{entry_uid}/1").status_code == 404
        assert client.get(f"/api/v1/entries/{slug}/revisions").status_code == 404
        # Carol (unrelated user) also denied historical v1 on public entry
        assert client.get(f"/api/v1/entries/{slug}?v=1", headers=_auth(tokens["carol"])).status_code == 404

        # Attach team alpha at head=2 -> bumps audience_generation and sets team_history_start_version=2
        patch = client.patch(
            f"/api/v1/entries/{slug}",
            headers=_auth(tokens["alice"]),
            json={"is_public": False, "team_ids": [team_info["slug"]]},
        )
        assert patch.status_code == 200, patch.text
        assert patch.json()["audience_generation"] == initial_gen + 1
        assert patch.json()["team_history_start_version"] == 2

        # Commit v3
        r3 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(tokens["alice"]),
            json={
                "base_version": 2,
                "upsert_files": [{"path": "index.html", "content": "<h1>V3</h1>", "is_primary": True}],
            },
        )
        assert r3.status_code == 201

        # Bob (team member) can read v2 and v3, but NOT v1
        assert client.get(f"/api/v1/entries/{slug}?v=1", headers=_auth(tokens["bob"])).status_code == 404
        assert client.get(f"/api/v1/entries/{slug}?v=2", headers=_auth(tokens["bob"])).status_code == 200
        assert client.get(f"/api/v1/entries/{slug}?v=3", headers=_auth(tokens["bob"])).status_code == 200

        bob_hist = client.get(f"/api/v1/entries/{slug}/revisions", headers=_auth(tokens["bob"]))
        assert bob_hist.status_code == 200
        bob_versions = [item["version"] for item in bob_hist.json()["items"]]
        assert bob_versions == [3, 2]

        # Owner & Admin still see full history [3, 2, 1]
        alice_hist = client.get(f"/api/v1/entries/{slug}/revisions", headers=_auth(tokens["alice"]))
        assert [item["version"] for item in alice_hist.json()["items"]] == [3, 2, 1]


def test_pinned_vs_legacy_shares_and_version_locked_download_sessions(tmp_path: Path):
    app, _users, tokens, _team = _setup_app(tmp_path)
    with TestClient(app) as client:
        created = _create_entry(client, tokens["alice"], is_public=False)
        slug = created["slug"]
        entry_uid = created["entry_uid"]

        # Create a pinned share at v1 and a legacy dynamic share (no pin)
        s_pin = client.post(
            f"/api/v1/entries/{slug}/shares",
            headers=_auth(tokens["alice"]),
            json={"pinned_version": 1},
        )
        assert s_pin.status_code == 201, s_pin.text
        from urllib.parse import parse_qs, urlparse

        pin_token = parse_qs(urlparse(s_pin.json()["share_url"]).query)["share"][0]
        assert s_pin.json()["pinned_version"] == 1

        s_default = client.post(
            f"/api/v1/entries/{slug}/shares",
            headers=_auth(tokens["alice"]),
            json={},
        )
        assert s_default.status_code == 201, s_default.text
        # R03: newly created shares default to pinning the current head_version
        assert s_default.json()["pinned_version"] == 1
        # Simulate a legacy dynamic share (pinned_version=None) directly in DB
        dyn_token = parse_qs(urlparse(s_default.json()["share_url"]).query)["share"][0]
        from sqlmodel import Session, select

        from recteon.models import EntryShare

        with Session(app.state.engine) as _sess:
            _sh = _sess.exec(select(EntryShare).where(EntryShare.id == s_default.json()["id"])).first()
            assert _sh is not None
            _sh.pinned_version = None
            _sess.add(_sh)
            _sess.commit()

        # Create a download session locked to v1
        ds_resp = client.post(
            f"/api/v1/entries/{slug}/download-sessions",
            headers=_auth(tokens["alice"]),
            json={"version": 1},
        )
        assert ds_resp.status_code == 201, ds_resp.text
        ds_token = ds_resp.json()["download_token"]
        assert ds_resp.json()["locked_version"] == 1

        # Commit v2 changing index.html and style.css
        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(tokens["alice"]),
            json={
                "base_version": 1,
                "upsert_files": [
                    {"path": "index.html", "content": "<h1>V2</h1>", "is_primary": True},
                    {"path": "style.css", "content": "body { color: green; }"},
                ],
            },
        )
        assert r2.status_code == 201

        # Pinned share stays locked to v1 and rejects ?v=2
        pin_view = client.get(f"/api/v1/entries/{slug}/raw?share={pin_token}")
        assert pin_view.status_code == 200
        assert pin_view.json()["resolved_version"] == 1
        assert "<h1>V1</h1>" in next(
            f["content"] for f in pin_view.json()["files"] if f["filename"] == "index.html"
        )
        assert client.get(f"/api/v1/entries/{slug}/raw?share={pin_token}&v=2").status_code == 404

        # Pinned share works via /api/v1/r/{entry_uid}/1?share=...
        pin_r = client.get(f"/api/v1/r/{entry_uid}/1?share={pin_token}")
        assert pin_r.status_code == 200
        assert pin_r.json()["resolved_version"] == 1

        # Legacy dynamic share follows head (v2) and rejects ?v=1
        dyn_view = client.get(f"/api/v1/entries/{slug}/raw?share={dyn_token}")
        assert dyn_view.status_code == 200
        assert dyn_view.json()["resolved_version"] == 2
        assert "<h1>V2</h1>" in next(
            f["content"] for f in dyn_view.json()["files"] if f["filename"] == "index.html"
        )
        assert client.get(f"/api/v1/entries/{slug}/raw?share={dyn_token}&v=1").status_code == 404

        # Download session stays locked to v1 even after v2 was committed
        ds_zip = client.get(
            "/api/v1/download-sessions/archive.zip",
            headers={"Authorization": f"Bearer {ds_token}"},
        )
        assert ds_zip.status_code == 200, ds_zip.text
        assert ds_zip.headers.get("x-recteon-version") == "1"
        with zipfile.ZipFile(io.BytesIO(ds_zip.content)) as zf:
            assert b"color: red" in zf.read("style.css")
            assert b"color: green" not in zf.read("style.css")


def test_heal_missing_entry_blob_on_reupload(tmp_path: Path):
    app, _users, tokens, _team = _setup_app(tmp_path)
    with TestClient(app) as client:
        content = b"heal-me-content"
        sha = hashlib.sha256(content).hexdigest()
        created = _create_entry(
            client,
            tokens["alice"],
            is_public=False,
            files=[{"filename": "note.txt", "content": content.decode("utf-8"), "is_primary": True}],
        )
        slug = created["slug"]
        entry_id = created["id"]

        # Simulate a missing blob row from legacy backfill
        with Session(app.state.engine) as session:
            blob = session.exec(
                select(EntryBlob).where(EntryBlob.entry_id == entry_id, EntryBlob.sha256 == sha)
            ).first()
            assert blob is not None
            blob.is_missing = True
            blob.storage_key = f"missing:{blob.id}"
            session.add(blob)
            session.commit()

        # Re-upload identical bytes in a new revision -> heals EntryBlob row
        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(tokens["alice"]),
            json={
                "base_version": 1,
                "upsert_files": [
                    {"path": "note.txt", "content": content.decode("utf-8"), "is_primary": True},
                    {"path": "extra.txt", "content": "trigger commit"},
                ],
            },
        )
        assert r2.status_code in (200, 201), r2.text

        with Session(app.state.engine) as session:
            healed = session.exec(
                select(EntryBlob).where(EntryBlob.entry_id == entry_id, EntryBlob.sha256 == sha)
            ).first()
            assert healed is not None
            assert healed.is_missing is False
            assert not healed.storage_key.startswith("missing:")
