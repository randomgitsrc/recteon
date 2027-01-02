"""Focused remediation regressions for Recteon G16 independent review (x97b2t): R01, R02, R03."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from recteon.config import RecteonConfig
from recteon.main import create_app
from recteon.models import Entry
from recteon.services.admin_service import AdminService
from recteon.storage import StorageManager

# Minimal valid 1x1 PNG bytes
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2ZkAAAAASUVORK5CYII="
)


def _make_app(tmp_path: Path, name: str):
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    cfg = RecteonConfig()
    cfg.storage.data_dir = root / "data"
    cfg.storage.db_path = root / "recteon.db"
    cfg.auth.secret_key = "g16-x97b2t-remediation-secret"
    cfg.auth.allow_registration = True
    cfg.auth.allow_anonymous_create = False
    cfg.server.base_url = "http://testserver"
    cfg.server.rate_limit_enabled = False
    cfg.limits.max_file_size = 5 * 1024 * 1024
    app = create_app(config=cfg)
    return app, cfg


def _register(client: TestClient, username: str, password: str = "Pass1234!A") -> str:
    r = client.post("/api/v1/auth/register", json={"username": username, "password": password})
    assert r.status_code in (200, 201), r.text
    token = r.json().get("access_token") or r.json().get("token")
    if not token:
        lr = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert lr.status_code == 200, lr.text
        token = lr.json().get("access_token") or lr.json().get("token")
    assert token
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _share_token(share_url: str) -> str:
    return parse_qs(urlparse(share_url).query)["share"][0]


def test_r01_formal_backup_restore_and_delete_blobs(tmp_path: Path):
    # @contract: G16-C1
    # @contract: G16-C6
    src_app, src_cfg = _make_app(tmp_path, "src")
    backup_tar = tmp_path / "formal-backup.tar.gz"

    with TestClient(src_app) as client:
        alice = _register(client, "alice")
        headers = _auth(alice)

        # Entry A: v1 (md + png) -> v2 (updated md) + review thread
        ca = client.post(
            "/api/v1/entries",
            headers=headers,
            json={
                "slug": "r01-entry-a",
                "summary": "Entry A",
                "is_public": False,
                "files": [
                    {"filename": "README.md", "content": "# A v1\nhello", "is_primary": True},
                    {
                        "filename": "shot.png",
                        "content_base64": base64.b64encode(_PNG_1X1).decode(),
                        "is_binary": True,
                    },
                ],
            },
        )
        assert ca.status_code == 201, ca.text
        v1_readme_sha = hashlib.sha256(b"# A v1\nhello").hexdigest()
        v1_png_sha = hashlib.sha256(_PNG_1X1).hexdigest()

        ra2 = client.post(
            "/api/v1/entries/r01-entry-a/revisions",
            headers={**headers, "If-Match": '"v1"'},
            json={
                "base_version": 1,
                "expected_version": 1,
                "message": "Update README to v2",
                "files": [
                    {"filename": "README.md", "content": "# A v2\nupdated", "is_primary": True},
                ],
            },
        )
        assert ra2.status_code == 201, ra2.text

        th = client.post(
            "/api/v1/entries/r01-entry-a/threads",
            headers=headers,
            json={
                "target_version": 1,
                "anchor_type": "entry",
                "body": "Keep v1 screenshot verified",
            },
        )
        assert th.status_code == 201, th.text

        # Entry B: must stay intact when Entry A is deleted
        cb = client.post(
            "/api/v1/entries",
            headers=headers,
            json={
                "slug": "r01-entry-b",
                "summary": "Entry B",
                "is_public": False,
                "files": [{"filename": "note.md", "content": "B content", "is_primary": True}],
            },
        )
        assert cb.status_code == 201, cb.text

        with Session(src_app.state.engine) as sess:
            entry_a_id = sess.exec(select(Entry).where(Entry.slug == "r01-entry-a")).one().id
            entry_b_id = sess.exec(select(Entry).where(Entry.slug == "r01-entry-b")).one().id

        assert (src_cfg.data_dir / ".blobs" / str(entry_a_id)).exists()
        assert (src_cfg.data_dir / ".blobs" / str(entry_b_id)).exists()

        # Formal backup
        admin_svc = AdminService(src_app.state.engine, StorageManager(src_cfg), src_cfg)
        admin_svc.backup(output_path=backup_tar)
        assert backup_tar.exists()

        # Restore into brand-new clean isolated instance
        dst_app, dst_cfg = _make_app(tmp_path, "dst")
        dst_admin = AdminService(dst_app.state.engine, StorageManager(dst_cfg), dst_cfg)

        # Merge mode MUST refuse backups with revision history/blobs before modifying target data
        with pytest.raises(ValueError, match="Merge restore cannot safely preserve revision history"):
            dst_admin.restore(backup_tar, dry_run=False, replace=False)

        # Replace mode restores full history, blobs, permissions, and threads
        res = dst_admin.restore(backup_tar, dry_run=False, replace=True)
        assert res.entries_imported == 2

    # Open restored app and verify v1/v2 content, SHA-256, threads, and deletion cleanup
    dst_app2, dst_cfg2 = _make_app(tmp_path, "dst")
    with TestClient(dst_app2) as dclient:
        login = dclient.post("/api/v1/auth/login", json={"username": "alice", "password": "Pass1234!A"})
        assert login.status_code == 200, login.text
        dheaders = _auth(login.json().get("access_token") or login.json().get("token"))

        # Check revisions list
        revs = dclient.get("/api/v1/entries/r01-entry-a/revisions", headers=dheaders)
        assert revs.status_code == 200, revs.text
        assert [item["version"] for item in revs.json()["items"]] == [2, 1]

        # Verify v1 files & SHA-256
        v1_view = dclient.get("/api/v1/entries/r01-entry-a?v=1", headers=dheaders)
        assert v1_view.status_code == 200, v1_view.text
        v1_files = {f["filename"]: f for f in v1_view.json()["files"]}
        assert v1_files["README.md"]["sha256"] == v1_readme_sha
        assert v1_files["shot.png"]["sha256"] == v1_png_sha

        v1_png = dclient.get(
            f"/api/v1/entries/r01-entry-a/files/{v1_files['shot.png']['id']}/content?v=1",
            headers=dheaders,
        )
        assert v1_png.status_code == 200
        assert hashlib.sha256(v1_png.content).hexdigest() == v1_png_sha

        # Verify thread survived restore
        threads = dclient.get("/api/v1/entries/r01-entry-a/threads", headers=dheaders)
        assert threads.status_code == 200, threads.text
        items = threads.json()["items"]
        assert items, threads.json()
        assert any(
            e.get("body") == "Keep v1 screenshot verified"
            for t in items
            for e in t.get("events", [])
        ) or any(t.get("body") == "Keep v1 screenshot verified" for t in items)

        # Delete Entry A and verify its .blobs/<id> is removed while Entry B stays intact
        del_r = dclient.delete("/api/v1/entries/r01-entry-a", headers=dheaders)
        assert del_r.status_code in (200, 204), del_r.text
        assert not (dst_cfg2.data_dir / ".blobs" / str(entry_a_id)).exists()
        assert (dst_cfg2.data_dir / ".blobs" / str(entry_b_id)).exists()

        b_check = dclient.get("/api/v1/entries/r01-entry-b", headers=dheaders)
        assert b_check.status_code == 200, b_check.text
        b_file_id = b_check.json()["files"][0]["id"]
        b_raw = dclient.get(f"/api/v1/entries/r01-entry-b/files/{b_file_id}/content", headers=dheaders)
        assert b_raw.status_code == 200
        assert b_raw.content == b"B content"


def test_r02_atomic_team_change_and_locked_download_session_auth(tmp_path: Path):
    # @contract: G16-C2
    app, _ = _make_app(tmp_path, "r02")
    with TestClient(app) as client:
        alice = _register(client, "alice")
        bob = _register(client, "bob")

        # Create team and add bob
        tm = client.post("/api/v1/teams", headers=_auth(alice), json={"name": "alpha", "slug": "alpha"})
        assert tm.status_code in (200, 201), tm.text
        tm2 = client.post("/api/v1/teams", headers=_auth(alice), json={"name": "beta", "slug": "beta"})
        assert tm2.status_code in (200, 201), tm2.text
        add_m = client.post("/api/v1/teams/alpha/members", headers=_auth(alice), json={"username": "bob"})
        assert add_m.status_code in (200, 201), add_m.text

        # Alice creates private entry v1 with secret attachment and shares with team alpha
        ce = client.post(
            "/api/v1/entries",
            headers=_auth(alice),
            json={
                "slug": "r02-auth-entry",
                "summary": "Auth entry",
                "is_public": False,
                "team_ids": ["alpha"],
                "files": [
                    {"filename": "doc.md", "content": "v1 doc", "is_primary": True},
                    {"filename": "secret-v1.txt", "content": "top-secret-v1"},
                ],
            },
        )
        assert ce.status_code == 201, ce.text
        v1_secret_id = next(f["id"] for f in ce.json()["files"] if f["filename"] == "secret-v1.txt")

        # Bob creates a download session locked to v1 while he has v1 access
        ds_bob = client.post(
            "/api/v1/entries/r02-auth-entry/download-sessions",
            headers=_auth(bob),
            json={"version": 1},
        )
        assert ds_bob.status_code == 201, ds_bob.text
        bob_ds_token = ds_bob.json()["download_token"]

        # Alice publishes v2 removing secret-v1.txt
        rv2 = client.post(
            "/api/v1/entries/r02-auth-entry/revisions",
            headers={**_auth(alice), "If-Match": '"v1"'},
            json={
                "base_version": 1,
                "expected_version": 1,
                "message": "Remove secret attachment",
                "remove_paths": ["secret-v1.txt"],
                "files": [{"filename": "doc.md", "content": "v2 doc", "is_primary": True}],
            },
        )
        assert rv2.status_code == 201, rv2.text

        # Alice removes beta/updates teams: add beta then remove alpha via dedicated team endpoint
        upd = client.patch(
            "/api/v1/entries/r02-auth-entry",
            headers=_auth(alice),
            json={"team_ids": ["alpha", "beta"]},
        )
        assert upd.status_code == 200, upd.text
        gen_after_add = upd.json()["audience_generation"]
        assert gen_after_add >= 2

        # Removing team alpha via dedicated DELETE endpoint must bump audience_generation & team_history_start_version
        rm_alpha = client.delete(
            "/api/v1/entries/r02-auth-entry/teams/alpha",
            headers=_auth(alice),
        )
        assert rm_alpha.status_code == 200, rm_alpha.text
        with Session(app.state.engine) as sess:
            ent = sess.exec(select(Entry).where(Entry.slug == "r02-auth-entry")).one()
            assert ent.audience_generation == gen_after_add + 1
            assert ent.team_history_start_version == 2

        # Bob's locked v1 download session MUST be rejected now
        dl_res = client.get(
            f"/api/v1/entries/r02-auth-entry/files/{v1_secret_id}/content",
            headers={"X-Download-Token": bob_ds_token},
        )
        assert dl_res.status_code in (404, 410), dl_res.text


def test_r03_public_entry_pinned_historical_share_and_exposure_confirm(tmp_path: Path):
    # @contract: G16-C2
    app, _ = _make_app(tmp_path, "r03")
    with TestClient(app) as client:
        alice = _register(client, "alice")
        headers = _auth(alice)

        # Create public entry v1 with old-only.txt
        ce = client.post(
            "/api/v1/entries",
            headers=headers,
            json={
                "slug": "r03-pub",
                "summary": "Public entry",
                "is_public": True,
                "files": [
                    {"filename": "index.md", "content": "v1 public", "is_primary": True},
                    {"filename": "old-only.txt", "content": "only in v1"},
                ],
            },
        )
        assert ce.status_code == 201, ce.text

        # Publish v2 removing old-only.txt
        r2 = client.post(
            "/api/v1/entries/r03-pub/revisions",
            headers={**headers, "If-Match": '"v1"'},
            json={
                "base_version": 1,
                "expected_version": 1,
                "message": "v2 drops old-only",
                "remove_paths": ["old-only.txt"],
                "files": [{"filename": "index.md", "content": "v2 public", "is_primary": True}],
            },
        )
        assert r2.status_code == 201, r2.text

        # Clear alice's session cookie so subsequent unauthenticated calls are truly anonymous
        client.cookies.clear()
        # Ordinary public visitor only sees v2, cannot traverse v1
        pub_head = client.get("/api/v1/entries/r03-pub")
        assert pub_head.status_code == 200
        assert pub_head.json()["resolved_version"] == 2
        pub_v1 = client.get("/api/v1/entries/r03-pub?v=1")
        assert pub_v1.status_code == 404

        # Creating share without pinned_version (defaults to head v2) or pinning v2 on public entry is rejected
        s_head = client.post("/api/v1/entries/r03-pub/shares", headers=headers, json={})
        assert s_head.status_code in (400, 422), s_head.text

        # Sharing older v1 containing unpublished file without confirm_exposure is rejected
        s_unconf = client.post(
            "/api/v1/entries/r03-pub/shares",
            headers=headers,
            json={"pinned_version": 1},
        )
        assert s_unconf.status_code in (400, 422), s_unconf.text
        assert "old-only.txt" in s_unconf.text

        # Sharing older v1 WITH confirm_exposure=true succeeds
        s_conf = client.post(
            "/api/v1/entries/r03-pub/shares",
            headers=headers,
            json={"pinned_version": 1, "confirm_exposure": True},
        )
        assert s_conf.status_code == 201, s_conf.text
        assert s_conf.json()["pinned_version"] == 1
        share_tok = _share_token(s_conf.json()["share_url"])
        share_id = s_conf.json()["id"]

        # Publish v3: pinned v1 share must NOT drift
        r3 = client.post(
            "/api/v1/entries/r03-pub/revisions",
            headers={**headers, "If-Match": '"v2"'},
            json={
                "base_version": 2,
                "expected_version": 2,
                "message": "v3",
                "files": [{"filename": "index.md", "content": "v3 public", "is_primary": True}],
            },
        )
        assert r3.status_code == 201, r3.text

        sh_view = client.get(f"/api/v1/entries/r03-pub?share={share_tok}")
        assert sh_view.status_code == 200, sh_view.text
        assert sh_view.json()["resolved_version"] == 1
        assert any(f["filename"] == "old-only.txt" for f in sh_view.json()["files"])

        # Pinned share cannot traverse history or other versions or comment/write
        assert client.get(f"/api/v1/entries/r03-pub/revisions?share={share_tok}").status_code in (401, 403, 404)
        assert client.post(
            f"/api/v1/entries/r03-pub/threads?share={share_tok}",
            json={"target_version": 1, "anchor_type": "entry", "body": "should fail"},
        ).status_code in (401, 403, 404)

        # Revoking share blocks access to historical v1 (public head v3 remains public)
        rev = client.post(
            "/api/v1/entries/r03-pub/shares/revoke",
            headers=headers,
            json={"share_ids": [share_id]},
        )
        assert rev.status_code == 200, rev.text
        after_rev = client.get(f"/api/v1/entries/r03-pub?share={share_tok}")
        assert after_rev.status_code == 200
        assert after_rev.json()["resolved_version"] == 3
        assert not any(f["filename"] == "old-only.txt" for f in after_rev.json()["files"])
        assert client.get(f"/api/v1/entries/r03-pub?v=1&share={share_tok}").status_code in (404, 410)


def test_pinned_public_share_consistency_across_all_read_and_download_paths(tmp_path: Path):
    """Pinned historical shares on public entries behave consistently across entry, file, zip, /r/, and cookie without double view consumption."""
    import io
    import zipfile

    app, _cfg = _make_app(tmp_path, "pinned_share_consist")
    with TestClient(app) as client:
        alice = _register(client, "alice_consist")

        # 1. Create public entry v1
        created = client.post(
            "/api/v1/entries",
            headers=_auth(alice),
            json={
                "slug": "pub-pin-consist",
                "summary": "Public pinned consistency",
                "is_public": True,
                "files": [{"filename": "doc.md", "content": "v1-secret-line\n"}],
            },
        )
        assert created.status_code == 201, created.text
        slug = created.json()["slug"]
        det = client.get(f"/api/v1/entries/{slug}", headers=_auth(alice)).json()
        entry_uid = det["entry_uid"]
        v1_file_id = det["files"][0]["id"]

        # 2. Publish v2 replacing doc.md
        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={
                "base_version": 1,
                "message": "update doc to v2",
                "upsert_files": [{"path": "doc.md", "content": "v2-public-head\n"}],
            },
        )
        assert r2.status_code == 201, r2.text

        # 3. Create pinned v1 share with max_views=1 (must succeed once, NOT double-consume!)
        s1 = client.post(
            f"/api/v1/entries/{slug}/shares",
            headers=_auth(alice),
            json={"pinned_version": 1, "confirm_exposure": True, "max_views": 1},
        )
        assert s1.status_code == 201, s1.text
        token_once = _share_token(s1.json()["share_url"])

        anon_once = TestClient(app)
        resp_once = anon_once.get(f"/api/v1/entries/{slug}?share={token_once}")
        assert resp_once.status_code == 200, resp_once.text
        assert resp_once.json()["resolved_version"] == 1

        # Second call with exhausted max_views=1 token falls back to public HEAD (v2), not v1
        anon_once2 = TestClient(app)
        resp_exhausted = anon_once2.get(f"/api/v1/entries/{slug}?share={token_once}")
        assert resp_exhausted.status_code == 200
        assert resp_exhausted.json()["resolved_version"] == 2

        # 4. Create unlimited pinned v1 share for full multi-endpoint consistency check
        s_multi = client.post(
            f"/api/v1/entries/{slug}/shares",
            headers=_auth(alice),
            json={"pinned_version": 1, "confirm_exposure": True},
        )
        assert s_multi.status_code == 201, s_multi.text
        token = _share_token(s_multi.json()["share_url"])

        anon = TestClient(app)
        # a) Entry endpoint with ?share= returns v1 and sets cookie
        g_entry = anon.get(f"/api/v1/entries/{slug}?share={token}")
        assert g_entry.status_code == 200, g_entry.text
        assert g_entry.json()["resolved_version"] == 1

        # b) Entry endpoint with ?v=1 using share cookie returns v1
        g_cookie = anon.get(f"/api/v1/entries/{slug}?v=1")
        assert g_cookie.status_code == 200, g_cookie.text
        assert g_cookie.json()["resolved_version"] == 1

        # c) File content with ?share= returns v1 bytes (not v2 HEAD)
        anon_direct = TestClient(app)
        g_file_tok = anon_direct.get(
            f"/api/v1/entries/{slug}/files/{v1_file_id}/content?share={token}"
        )
        assert g_file_tok.status_code == 200, g_file_tok.text
        assert g_file_tok.text == "v1-secret-line\n"

        # d) File content with ?v=1 using share cookie returns v1 bytes
        g_file_ck = anon.get(f"/api/v1/entries/{slug}/files/{v1_file_id}/content?v=1")
        assert g_file_ck.status_code == 200, g_file_ck.text
        assert g_file_ck.text == "v1-secret-line\n"

        # e) ZIP download with ?share= returns v1 bytes (not v2 HEAD)
        g_zip = anon_direct.get(f"/api/v1/entries/{slug}/download?share={token}")
        assert g_zip.status_code == 200, g_zip.text
        with zipfile.ZipFile(io.BytesIO(g_zip.content)) as zf:
            assert zf.read("doc.md").decode("utf-8") == "v1-secret-line\n"

        # f) /r/{uid}/1 with ?share= and with share cookie both return v1
        g_r_tok = anon_direct.get(f"/api/v1/r/{entry_uid}/1?share={token}")
        assert g_r_tok.status_code == 200, g_r_tok.text
        assert g_r_tok.json()["resolved_version"] == 1

        g_r_ck = anon.get(f"/api/v1/r/{entry_uid}/1")
        assert g_r_ck.status_code == 200, g_r_ck.text
        assert g_r_ck.json()["resolved_version"] == 1


def test_remaining_permissions_thread_history_isolation_and_team_delete_audience_bump(tmp_path: Path):
    """Team member cannot anchor threads to unauthorized pre-boundary versions, and deleting a team bumps audience_generation."""
    app, _cfg = _make_app(tmp_path, "perm_thread_iso")
    with TestClient(app) as client:
        alice = _register(client, "alice_perm")
        carol = _register(client, "carol_perm")

        t_alpha = client.post(
            "/api/v1/teams",
            headers=_auth(alice),
            json={"name": "Perm Alpha"},
        )
        assert t_alpha.status_code == 201, t_alpha.text
        alpha_slug = t_alpha.json()["slug"]
        t_beta = client.post(
            "/api/v1/teams",
            headers=_auth(alice),
            json={"name": "Perm Beta"},
        )
        assert t_beta.status_code == 201, t_beta.text
        beta_slug = t_beta.json()["slug"]
        assert client.post(
            f"/api/v1/teams/{beta_slug}/members",
            headers=_auth(alice),
            json={"username": "carol_perm", "role": "member"},
        ).status_code == 201

        # 1. Create private entry on perm-alpha (v1 with secret line)
        created = client.post(
            "/api/v1/entries",
            headers=_auth(alice),
            json={
                "slug": "perm-thread-iso",
                "summary": "History isolation test",
                "is_public": False,
                "team_ids": [alpha_slug],
                "files": [{"filename": "notes.md", "content": "TOP-SECRET-V1-LINE\n"}],
            },
        )
        assert created.status_code == 201, created.text
        slug = created.json()["slug"]

        # 2. Publish v2 replacing secret line, then switch team to perm-beta (carol joins at v2)
        r2 = client.post(
            f"/api/v1/entries/{slug}/revisions",
            headers=_auth(alice),
            json={
                "base_version": 1,
                "message": "clean v2",
                "upsert_files": [{"path": "notes.md", "content": "CLEAN-V2-LINE\n"}],
            },
        )
        assert r2.status_code == 201, r2.text

        patch = client.patch(
            f"/api/v1/entries/{slug}",
            headers=_auth(alice),
            json={"team_ids": [beta_slug]},
        )
        assert patch.status_code == 200, patch.text
        gen_before_del = client.get(f"/api/v1/entries/{slug}", headers=_auth(alice)).json()[
            "audience_generation"
        ]

        # 3. Carol (perm-beta member, team_history_start_version == 2) MUST NOT create a thread on v1
        th_v1 = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=_auth(carol),
            json={
                "target_version": 1,
                "anchor_type": "text_line_range",
                "file_path": "notes.md",
                "anchor": {"start_line": 1, "end_line": 1},
                "body": "Attempting to leak v1 quote_preview",
            },
        )
        assert th_v1.status_code == 404, th_v1.text
        assert "TOP-SECRET-V1-LINE" not in th_v1.text

        # Carol CAN create a thread on v2
        th_v2 = client.post(
            f"/api/v1/entries/{slug}/threads",
            headers=_auth(carol),
            json={
                "target_version": 2,
                "anchor_type": "text_line_range",
                "file_path": "notes.md",
                "anchor": {"start_line": 1, "end_line": 1},
                "body": "Valid v2 comment",
            },
        )
        assert th_v2.status_code == 201, th_v2.text

        # 4. Deleting perm-beta MUST atomically bump audience_generation on affected entry
        del_t = client.delete(
            f"/api/v1/teams/{beta_slug}",
            headers=_auth(alice),
        )
        assert del_t.status_code in (200, 204), del_t.text
        gen_after_del = client.get(f"/api/v1/entries/{slug}", headers=_auth(alice)).json()[
            "audience_generation"
        ]
        assert gen_after_del > gen_before_del


def test_ci_wires_g16_playwright_e2e_spec() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    e2e_spec = repo_root / "frontend" / "e2e" / "g16-revisions-and-threads.spec.ts"
    ci_yml = repo_root / ".github" / "workflows" / "ci.yml"
    assert e2e_spec.exists(), "Missing G16 Playwright E2E spec"
    ci_text = ci_yml.read_text(encoding="utf-8")
    assert "e2e/g16-revisions-and-threads.spec.ts" in ci_text
