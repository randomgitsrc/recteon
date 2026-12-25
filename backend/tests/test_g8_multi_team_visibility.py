"""G8: Multi-team read-only entry visibility (entry_team_shares) tests."""
# @contract: G8-C1
# @contract: G8-C2
# @contract: G8-C4

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session, select

from recteon.config import RecteonConfig
from recteon.database import init_db
from recteon.main import create_app
from recteon.models import Entry, EntryTeamShare


def _make_app(tmp_path: Path):
    cfg = RecteonConfig(data_dir=tmp_path / "data")
    cfg.auth.allow_anonymous_create = False
    cfg.oauth.enabled = False
    return create_app(config=cfg)


async def _register(ac: AsyncClient, username: str, password: str = "pass123456") -> dict:
    r = await ac.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password},
    )
    assert r.status_code in (200, 201), r.text
    return r.json()


def _hdr(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_g8_c1_migration_backfills_legacy_team_id(tmp_path: Path):
    """Legacy DB with entries.team_id and no entry_team_shares is cleanly backfilled on init."""
    db_file = tmp_path / "legacy.db"
    app = _make_app(tmp_path)
    # Create an entry via normal app then simulate legacy state by dropping entry_team_shares
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        alice = await _register(ac, "migalice")
        t_res = await ac.post("/api/v1/teams", json={"name": "Legacy Team"}, headers=_hdr(alice["access_token"]))
        assert t_res.status_code == 201
        team_slug = t_res.json()["slug"]
        e_res = await ac.post(
            "/api/v1/entries",
            json={
                "summary": "Legacy single-team entry",
                "slug": "legacy-e1",
                "team_id": team_slug,
                "files": [{"filename": "a.txt", "content": "hello"}],
            },
            headers=_hdr(alice["access_token"]),
        )
        assert e_res.status_code == 201

    # Drop entry_team_shares to simulate pre-G8 DB, then re-run init_database
    conn = sqlite3.connect(str(app.state.config.db_path))
    conn.execute("DROP TABLE entry_team_shares")
    conn.commit()
    conn.close()

    engine = init_db(app.state.config.db_path, run_migrations=True, oauth_enabled=False)
    with Session(engine) as session:
        entry = session.exec(select(Entry).where(Entry.slug == "legacy-e1")).first()
        assert entry is not None and entry.team_id is not None
        shares = session.exec(
            select(EntryTeamShare).where(EntryTeamShare.entry_id == entry.id)
        ).all()
        assert len(shares) == 1
        assert shares[0].team_id == entry.team_id
    assert not db_file.exists()


@pytest.mark.asyncio
async def test_g8_c1_c2_multi_team_create_read_anti_enum_and_revoke(tmp_path: Path):
    """End-to-end multi-team visibility, caller-scoped teams anti-enum, and Team Owner revoke-only."""
    app = _make_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        owner_a = await _register(ac, "ownera")
        owner_b = await _register(ac, "ownerb")
        author = await _register(ac, "authorx")
        member_a = await _register(ac, "membera")
        member_b = await _register(ac, "memberb")
        outsider = await _register(ac, "outsider")

        # Owner A creates Team A, adds author + member_a
        ta = (await ac.post("/api/v1/teams", json={"name": "Alpha"}, headers=_hdr(owner_a["access_token"]))).json()
        tb = (await ac.post("/api/v1/teams", json={"name": "Beta"}, headers=_hdr(owner_b["access_token"]))).json()
        ta_slug, tb_slug = ta["slug"], tb["slug"]

        for uname in ("authorx", "membera"):
            r = await ac.post(f"/api/v1/teams/{ta_slug}/members", json={"username": uname}, headers=_hdr(owner_a["access_token"]))
            assert r.status_code in (200, 201)
        for uname in ("authorx", "memberb"):
            r = await ac.post(f"/api/v1/teams/{tb_slug}/members", json={"username": uname}, headers=_hdr(owner_b["access_token"]))
            assert r.status_code in (200, 201)

        # G8-C2: Mutual exclusion is_public=true + team_ids -> 422
        r_excl = await ac.post(
            "/api/v1/entries",
            json={
                "summary": "Mutually exclusive",
                "is_public": True,
                "team_ids": [ta_slug, tb_slug],
                "files": [{"filename": "x.md", "content": "hi"}],
            },
            headers=_hdr(author["access_token"]),
        )
        assert r_excl.status_code == 422

        # G8-C2: Atomic all-or-nothing validation (one valid + one unknown -> 422, no entry created)
        r_atom = await ac.post(
            "/api/v1/entries",
            json={
                "summary": "Atomic reject",
                "slug": "atomic-reject-1",
                "team_ids": [ta_slug, "no-such-team"],
                "files": [{"filename": "x.md", "content": "hi"}],
            },
            headers=_hdr(author["access_token"]),
        )
        assert r_atom.status_code == 422
        assert (await ac.get("/api/v1/entries/atomic-reject-1", headers=_hdr(author["access_token"]))).status_code == 404

        # Create multi-team entry via JSON
        r_create = await ac.post(
            "/api/v1/entries",
            json={
                "summary": "Shared across Alpha and Beta",
                "slug": "multi-ab",
                "team_ids": [ta_slug, tb_slug],
                "files": [{"filename": "doc.md", "content": "# Shared doc"}],
            },
            headers=_hdr(author["access_token"]),
        )
        assert r_create.status_code == 201, r_create.text
        c_data = r_create.json()
        assert c_data["is_public"] is False
        assert [t["slug"] for t in c_data["teams"]] == [ta_slug, tb_slug]

        # Create multi-team entry via multipart/form-data
        r_mp = await ac.post(
            "/api/v1/entries",
            data={
                "summary": "Multipart multi-team",
                "slug": "multi-mp",
                "team_ids": json.dumps([ta_slug, tb_slug]),
            },
            files={"files": ("hello.txt", b"multipart content", "text/plain")},
            headers=_hdr(author["access_token"]),
        )
        assert r_mp.status_code == 201, r_mp.text
        assert [t["slug"] for t in r_mp.json()["teams"]] == [ta_slug, tb_slug]

        # Caller-scoped anti-enumeration on GET /entries/{slug}:
        # Author sees both teams
        g_author = (await ac.get("/api/v1/entries/multi-ab", headers=_hdr(author["access_token"]))).json()
        assert [t["slug"] for t in g_author["teams"]] == [ta_slug, tb_slug]

        # Member A sees ONLY Alpha (never Beta)
        r_ma = await ac.get("/api/v1/entries/multi-ab", headers=_hdr(member_a["access_token"]))
        assert r_ma.status_code == 200
        assert [t["slug"] for t in r_ma.json()["teams"]] == [ta_slug]
        assert r_ma.json()["team"]["slug"] == ta_slug

        # Member B sees ONLY Beta (never Alpha)
        r_mb = await ac.get("/api/v1/entries/multi-ab", headers=_hdr(member_b["access_token"]))
        assert r_mb.status_code == 200
        assert [t["slug"] for t in r_mb.json()["teams"]] == [tb_slug]
        assert r_mb.json()["team"]["slug"] == tb_slug

        # Raw endpoint also caller-scoped
        r_mb_raw = await ac.get("/api/v1/entries/multi-ab/raw", headers=_hdr(member_b["access_token"]))
        assert r_mb_raw.status_code == 200
        assert [t["slug"] for t in r_mb_raw.json()["teams"]] == [tb_slug]

        # List filtering by ?team=slug works for both teams and is caller-scoped
        l_mb = (await ac.get(f"/api/v1/entries?team={tb_slug}", headers=_hdr(member_b["access_token"]))).json()
        mb_item = next(i for i in l_mb["items"] if i["slug"] == "multi-ab")
        assert [t["slug"] for t in mb_item["teams"]] == [tb_slug]

        # Outsider gets 404
        assert (await ac.get("/api/v1/entries/multi-ab", headers=_hdr(outsider["access_token"]))).status_code == 404

        # Team members are read-only: cannot PATCH or DELETE entry
        assert (await ac.patch("/api/v1/entries/multi-ab", json={"summary": "hack"}, headers=_hdr(member_a["access_token"]))).status_code == 404
        assert (await ac.delete("/api/v1/entries/multi-ab", headers=_hdr(owner_a["access_token"]))).status_code == 404

        # Share link for anonymous hides all teams
        sh = (await ac.post("/api/v1/entries/multi-ab/shares", json={}, headers=_hdr(author["access_token"]))).json()
        share_token = sh["share_url"].split("share=")[-1]
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon_ac:
            r_anon_share = await anon_ac.get(f"/api/v1/entries/multi-ab?share={share_token}")
        assert r_anon_share.status_code == 200
        assert r_anon_share.json()["teams"] == []
        assert r_anon_share.json()["team"] is None

        # Regular member cannot revoke from team (404)
        assert (await ac.delete(f"/api/v1/entries/multi-ab/teams/{ta_slug}", headers=_hdr(member_a["access_token"]))).status_code == 404
        # Owner A cannot revoke from Beta (404)
        assert (await ac.delete(f"/api/v1/entries/multi-ab/teams/{tb_slug}", headers=_hdr(owner_a["access_token"]))).status_code == 404

        # Owner A CAN revoke from Alpha without deleting the entry
        r_rev = await ac.delete(f"/api/v1/entries/multi-ab/teams/{ta_slug}", headers=_hdr(owner_a["access_token"]))
        assert r_rev.status_code == 200, r_rev.text
        assert r_rev.json()["ok"] is True
        assert r_rev.json()["removed_team"] == ta_slug
        assert r_rev.json()["remaining_team_count"] == 1

        # Member A loses access; Member B still has access; Author sees only Beta
        assert (await ac.get("/api/v1/entries/multi-ab", headers=_hdr(member_a["access_token"]))).status_code == 404
        r_mb2 = await ac.get("/api/v1/entries/multi-ab", headers=_hdr(member_b["access_token"]))
        assert r_mb2.status_code == 200
        g_author2 = (await ac.get("/api/v1/entries/multi-ab", headers=_hdr(author["access_token"]))).json()
        assert [t["slug"] for t in g_author2["teams"]] == [tb_slug]

        # Owner B revokes from Beta -> entry stays alive as private to Author
        r_rev2 = await ac.delete(f"/api/v1/entries/multi-ab/teams/{tb_slug}", headers=_hdr(owner_b["access_token"]))
        assert r_rev2.status_code == 200
        assert r_rev2.json()["remaining_team_count"] == 0
        assert (await ac.get("/api/v1/entries/multi-ab", headers=_hdr(member_b["access_token"]))).status_code == 404
        g_author3 = (await ac.get("/api/v1/entries/multi-ab", headers=_hdr(author["access_token"]))).json()
        assert g_author3["teams"] == []
        assert g_author3["is_public"] is False


@pytest.mark.asyncio
async def test_g8_c1_lifecycle_leave_remove_team_delete_and_user_delete(tmp_path: Path):
    """Fail-closed author leave/remove unbinding + team/user deletion cascades without harming other teams."""
    app = _make_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin = await _register(ac, "g8admin")  # first user is admin
        owner_a = await _register(ac, "lifea")
        owner_b = await _register(ac, "lifeb")
        author = await _register(ac, "lifeauthor")

        ta = (await ac.post("/api/v1/teams", json={"name": "TeamA"}, headers=_hdr(owner_a["access_token"]))).json()
        tb = (await ac.post("/api/v1/teams", json={"name": "TeamB"}, headers=_hdr(owner_b["access_token"]))).json()
        tc = (await ac.post("/api/v1/teams", json={"name": "TeamC"}, headers=_hdr(author["access_token"]))).json()
        ta_slug, tb_slug, tc_slug = ta["slug"], tb["slug"], tc["slug"]

        await ac.post(f"/api/v1/teams/{ta_slug}/members", json={"username": "lifeauthor"}, headers=_hdr(owner_a["access_token"]))
        await ac.post(f"/api/v1/teams/{tb_slug}/members", json={"username": "lifeauthor"}, headers=_hdr(owner_b["access_token"]))

        # Author creates entry shared with TeamA, TeamB, TeamC
        r_e = await ac.post(
            "/api/v1/entries",
            json={
                "summary": "Lifecycle entry",
                "slug": "life-e1",
                "team_ids": [ta_slug, tb_slug, tc_slug],
                "files": [{"filename": "note.md", "content": "life"}],
            },
            headers=_hdr(author["access_token"]),
        )
        assert r_e.status_code == 201

        # 1. Author leaves TeamA -> fail-closed unbind from TeamA; TeamB & TeamC remain
        r_leave = await ac.post(f"/api/v1/teams/{ta_slug}/leave", headers=_hdr(author["access_token"]))
        assert r_leave.status_code in (200, 204)
        assert (await ac.get("/api/v1/entries/life-e1", headers=_hdr(owner_a["access_token"]))).status_code == 404
        g1 = (await ac.get("/api/v1/entries/life-e1", headers=_hdr(author["access_token"]))).json()
        assert [t["slug"] for t in g1["teams"]] == [tb_slug, tc_slug]

        # Re-add author to TeamA and re-attach via PATCH team_ids, then test owner_a removing member
        await ac.post(f"/api/v1/teams/{ta_slug}/members", json={"username": "lifeauthor"}, headers=_hdr(owner_a["access_token"]))
        r_patch = await ac.patch(
            "/api/v1/entries/life-e1",
            json={"team_ids": [ta_slug, tb_slug, tc_slug]},
            headers=_hdr(author["access_token"]),
        )
        assert r_patch.status_code == 200
        assert {t["slug"] for t in r_patch.json()["teams"]} == {ta_slug, tb_slug, tc_slug}

        # 2. Owner A removes author -> fail-closed unbind from TeamA
        r_rm = await ac.delete(
            f"/api/v1/teams/{ta_slug}/members/{author['user']['id']}",
            headers=_hdr(owner_a["access_token"]),
        )
        assert r_rm.status_code == 200
        assert (await ac.get("/api/v1/entries/life-e1", headers=_hdr(owner_a["access_token"]))).status_code == 404

        # 3. Admin deletes owner_b (cascade-deleting TeamB) -> life-e1 survives with TeamC intact!
        r_del_u = await ac.delete(
            f"/api/v1/admin/users/{owner_b['user']['id']}",
            headers=_hdr(admin["access_token"]),
        )
        assert r_del_u.status_code in (200, 204)
        g2 = (await ac.get("/api/v1/entries/life-e1", headers=_hdr(author["access_token"]))).json()
        assert [t["slug"] for t in g2["teams"]] == [tc_slug]

        # 4. Author deletes TeamC -> life-e1 survives as private (teams=[])
        r_del_t = await ac.delete(f"/api/v1/teams/{tc_slug}", headers=_hdr(author["access_token"]))
        assert r_del_t.status_code in (200, 204)
        g3 = (await ac.get("/api/v1/entries/life-e1", headers=_hdr(author["access_token"]))).json()
        assert g3["teams"] == []
        assert g3["is_public"] is False


@pytest.mark.asyncio
async def test_g8_c2_patch_team_ids_mutual_exclusion_and_clear(tmp_path: Path):
    """PATCH team_ids supports replacement, clearing, and rejects is_public=true + non-empty team_ids."""
    app = _make_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        u = await _register(ac, "patchuser")
        t1 = (await ac.post("/api/v1/teams", json={"name": "P1"}, headers=_hdr(u["access_token"]))).json()["slug"]
        t2 = (await ac.post("/api/v1/teams", json={"name": "P2"}, headers=_hdr(u["access_token"]))).json()["slug"]

        e = (
            await ac.post(
                "/api/v1/entries",
                json={"summary": "Patchable", "slug": "patch-e", "is_public": False, "files": [{"filename": "a.txt", "content": "1"}]},
                headers=_hdr(u["access_token"]),
            )
        ).json()
        assert e["slug"] == "patch-e"

        # Mutual exclusion on PATCH -> 422
        r_bad = await ac.patch(
            "/api/v1/entries/patch-e",
            json={"is_public": True, "team_ids": [t1]},
            headers=_hdr(u["access_token"]),
        )
        assert r_bad.status_code == 422

        # Attach both teams
        r_ok = await ac.patch(
            "/api/v1/entries/patch-e",
            json={"team_ids": [t1, t2]},
            headers=_hdr(u["access_token"]),
        )
        assert r_ok.status_code == 200
        assert [t["slug"] for t in r_ok.json()["teams"]] == [t1, t2]

        # Clear teams and make public
        r_pub = await ac.patch(
            "/api/v1/entries/patch-e",
            json={"team_ids": [], "is_public": True},
            headers=_hdr(u["access_token"]),
        )
        assert r_pub.status_code == 200
        assert r_pub.json()["teams"] == []
        assert r_pub.json()["is_public"] is True
