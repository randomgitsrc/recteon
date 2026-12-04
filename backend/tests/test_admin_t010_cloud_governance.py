"""T010 TDD tests: Tenant quotas, Cloud tiered rate limiting, Admin one-click takedown API, and Litestream R2 config & restore drill."""

from __future__ import annotations

import pytest
import yaml
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session, select

from recteon.config import (
    RecteonAuth,
    RecteonConfig,
    RecteonLimits,
    RecteonServer,
    RecteonStorage,
)
from recteon.main import create_app
from recteon.models import EntryTombstone, User


async def _register(client: AsyncClient, username: str, password: str = "pass123456") -> str:
    resp = await client.post(
        "/api/v1/auth/register", json={"username": username, "password": password}
    )
    assert resp.status_code == 201, f"register failed: {resp.status_code} {resp.text}"
    return resp.json()["access_token"]


def _make_admin(app, username: str) -> None:
    with Session(app.state.engine) as s:
        user = s.exec(select(User).where(User.username == username)).first()
        user.is_admin = True
        s.add(user)
        s.commit()


class TestT010TenantQuota:
    """BDD-1: Tenant storage / entry / file count quotas and GET /api/v1/auth/quota."""

    @pytest.mark.asyncio
    async def test_user_entries_quota_enforcement_and_usage_endpoint(self, tmp_path):
        config = RecteonConfig(
            storage=RecteonStorage(data_dir=tmp_path / "data", db_path=tmp_path / "test.db"),
            server=RecteonServer(rate_limit_enabled=False, base_url="https://test"),
            auth=RecteonAuth(captcha_enabled=False),
            limits=RecteonLimits(
                max_user_entries=2,
                max_user_files=5,
                max_user_storage_bytes=1024,
            ),
        )
        app = create_app(data_dir=tmp_path / "data", db_path=tmp_path / "test.db", config=config)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            token = await _register(client, "alice_q")
            hdr = {"Authorization": f"Bearer {token}"}

            # Initial quota usage check
            q0 = await client.get("/api/v1/auth/quota", headers=hdr)
            assert q0.status_code == 200
            d0 = q0.json()
            assert d0["used_entries"] == 0
            assert d0["max_entries"] == 2
            assert d0["used_files"] == 0
            assert d0["max_files"] == 5
            assert d0["used_storage_bytes"] == 0
            assert d0["max_storage_bytes"] == 1024

            # Create 2 entries (within max_user_entries=2)
            r1 = await client.post(
                "/api/v1/entries",
                headers=hdr,
                json={"summary": "e1", "files": [{"filename": "a.txt", "content": "hello"}]},
            )
            assert r1.status_code == 201
            r2 = await client.post(
                "/api/v1/entries",
                headers=hdr,
                json={"summary": "e2", "files": [{"filename": "b.txt", "content": "world!"}]},
            )
            assert r2.status_code == 201

            # Quota usage reflects 2 entries, 2 files, 11 bytes
            q1 = await client.get("/api/v1/auth/quota", headers=hdr)
            assert q1.status_code == 200
            d1 = q1.json()
            assert d1["used_entries"] == 2
            assert d1["used_files"] == 2
            assert d1["used_storage_bytes"] == 11

            # 3rd entry exceeds max_user_entries=2 -> 413
            r3 = await client.post(
                "/api/v1/entries",
                headers=hdr,
                json={"summary": "e3", "files": [{"filename": "c.txt", "content": "x"}]},
            )
            assert r3.status_code == 413

    @pytest.mark.asyncio
    async def test_user_storage_and_files_quota_on_create_and_update(self, tmp_path):
        config = RecteonConfig(
            storage=RecteonStorage(data_dir=tmp_path / "data", db_path=tmp_path / "test.db"),
            server=RecteonServer(rate_limit_enabled=False, base_url="https://test"),
            auth=RecteonAuth(captcha_enabled=False),
            limits=RecteonLimits(
                max_user_entries=10,
                max_user_files=2,
                max_user_storage_bytes=20,
            ),
        )
        app = create_app(data_dir=tmp_path / "data", db_path=tmp_path / "test.db", config=config)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            token = await _register(client, "bob_q")
            hdr = {"Authorization": f"Bearer {token}"}

            r1 = await client.post(
                "/api/v1/entries",
                headers=hdr,
                json={"summary": "e1", "files": [{"filename": "a.txt", "content": "0123456789"}]},
            )
            assert r1.status_code == 201
            slug = r1.json()["slug"]

            # Exceed storage quota via create (10 + 15 = 25 > 20)
            r_big = await client.post(
                "/api/v1/entries",
                headers=hdr,
                json={"summary": "e2", "files": [{"filename": "b.txt", "content": "012345678901234"}]},
            )
            assert r_big.status_code == 413

            # Exceed file count quota via update (1 + 2 = 3 > 2)
            r_upd = await client.patch(
                f"/api/v1/entries/{slug}",
                headers=hdr,
                json={
                    "add_files": [
                        {"filename": "c.txt", "content": "1"},
                        {"filename": "d.txt", "content": "2"},
                    ]
                },
            )
            assert r_upd.status_code == 413


class TestT010CloudTieredRateLimit:
    """BDD-2: Cloud tiered rate limiting (authenticated write vs default IP rate limit)."""

    @pytest.mark.asyncio
    async def test_cloud_tiered_rate_limit_separates_anonymous_and_authenticated(self, tmp_path):
        config = RecteonConfig(
            mode="self-hosted",
            storage=RecteonStorage(data_dir=tmp_path / "data", db_path=tmp_path / "test.db"),
            server=RecteonServer(
                rate_limit_enabled=True,
                rate_limit_per_minute=2,
                rate_limit_authenticated_per_minute=4,
                base_url="https://test",
            ),
            auth=RecteonAuth(captcha_enabled=False, allow_anonymous_create=True),
        )
        app = create_app(data_dir=tmp_path / "data", db_path=tmp_path / "test.db", config=config)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            token = await _register(client, "tier_user")
            client.cookies.clear()

            # Anonymous requests hit 2/minute limit on 3rd request
            for i in range(2):
                r = await client.post("/api/v1/entries", json={"summary": f"anon {i}"})
                assert r.status_code == 201
            r_anon_over = await client.post("/api/v1/entries", json={"summary": "anon over"})
            assert r_anon_over.status_code == 429

            # Authenticated user has separate bucket & higher tier (4/minute)
            hdr = {"Authorization": f"Bearer {token}"}
            for i in range(4):
                r = await client.post("/api/v1/entries", headers=hdr, json={"summary": f"auth {i}"})
                assert r.status_code == 201, f"auth request {i+1} got {r.status_code}"
            r_auth_over = await client.post(
                "/api/v1/entries", headers=hdr, json={"summary": "auth over"}
            )
            assert r_auth_over.status_code == 429


class TestT010AdminTakedownAPI:
    """BDD-3: Admin one-click takedown API (POST /api/v1/admin/entries/{slug}/takedown)."""

    @pytest.mark.asyncio
    async def test_admin_takedown_removes_entry_files_shares_and_records_tombstone(self, tmp_path):
        config = RecteonConfig(
            storage=RecteonStorage(data_dir=tmp_path / "data", db_path=tmp_path / "test.db"),
            server=RecteonServer(rate_limit_enabled=False, base_url="https://test"),
            auth=RecteonAuth(captcha_enabled=False),
        )
        app = create_app(data_dir=tmp_path / "data", db_path=tmp_path / "test.db", config=config)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            admin_token = await _register(client, "admin_tk")
            _make_admin(app, "admin_tk")
            client.cookies.clear()
            author_token = await _register(client, "author_tk")
            client.cookies.clear()
            fan_token = await _register(client, "fan_tk")
            client.cookies.clear()

            # Author creates entry with file
            create_resp = await client.post(
                "/api/v1/entries",
                headers={"Authorization": f"Bearer {author_token}"},
                json={
                    "summary": "Bad phishing page",
                    "is_public": True,
                    "files": [{"filename": "index.html", "content": "<h1>phish</h1>"}],
                },
            )
            assert create_resp.status_code == 201
            slug = create_resp.json()["slug"]
            entry_id = create_resp.json()["id"]

            # Fan stars the entry
            star_resp = await client.post(
                f"/api/v1/entries/{slug}/star",
                headers={"Authorization": f"Bearer {fan_token}"},
            )
            assert star_resp.status_code in (200, 201)

            # Non-admin cannot call takedown
            forbidden_resp = await client.post(
                f"/api/v1/admin/entries/{slug}/takedown",
                headers={"Authorization": f"Bearer {fan_token}"},
                json={"reason": "abuse"},
            )
            assert forbidden_resp.status_code == 403

            # Admin performs one-click takedown with disable_owner=True
            tk_resp = await client.post(
                f"/api/v1/admin/entries/{slug}/takedown",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"reason": "dmca_violation", "disable_owner": True},
            )
            assert tk_resp.status_code == 200
            tk_data = tk_resp.json()
            assert tk_data["slug"] == slug
            assert tk_data["takedown"] is True
            assert tk_data["reason"] == "dmca_violation"
            assert tk_data["owner_disabled"] is True

            # Entry is gone from DB & API (404) and disk files removed
            get_resp = await client.get(f"/api/v1/entries/{slug}")
            assert get_resp.status_code == 404
            assert not (tmp_path / "data" / "default" / str(entry_id)).exists()

            # Tombstone preserved for starred user with reason="admin_takedown"
            with Session(app.state.engine) as s:
                tomb = s.exec(select(EntryTombstone).where(EntryTombstone.slug == slug)).first()
                assert tomb is not None
                assert tomb.reason == "admin_takedown"
                author = s.exec(select(User).where(User.username == "author_tk")).first()
                assert author.is_active is False


class TestT010LitestreamR2AndRestoreDrill:
    """BDD-4: Litestream R2 configuration template and automated SQLite WAL disaster recovery drill."""

    def test_litestream_r2_config_and_restore_drill(self, tmp_path):
        from pathlib import Path

        from recteon.services.admin_service import run_litestream_restore_drill

        repo_root = Path(__file__).resolve().parent.parent.parent
        litestream_cfg = repo_root / "deploy" / "litestream.yml"
        assert litestream_cfg.exists(), "deploy/litestream.yml must exist"

        parsed = yaml.safe_load(litestream_cfg.read_text(encoding="utf-8"))
        assert "dbs" in parsed and len(parsed["dbs"]) >= 1
        db_item = parsed["dbs"][0]
        assert "replicas" in db_item and len(db_item["replicas"]) >= 1
        replica = db_item["replicas"][0]
        assert replica.get("type") == "s3"

        # Execute end-to-end disaster recovery drill (source DB + WAL -> replica snapshot -> restored DB verification)
        drill_result = run_litestream_restore_drill(tmp_path)
        assert drill_result["ok"] is True
        assert drill_result["entries_restored"] >= 1
        assert drill_result["fts_searchable"] is True
        assert drill_result["integrity_check"] == "ok"
