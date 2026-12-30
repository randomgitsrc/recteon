"""Regression & contract tests for G14: Explore search overhaul, platform-neutral origin filtering & DB pushdown.

# contract: G14-C1, G14-C2, G14-C3, G14-C4
"""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest
from sqlalchemy import event
from sqlmodel import Session

from recteon.auth import _load_or_generate_secret_key, create_access_token
from recteon.database import backfill_fts_content, rebuild_fts_index
from recteon.main import create_app
from recteon.models import Entry, Team, TeamMember, User


def _setup_app(tmp_path: Path):
    app = create_app(data_dir=tmp_path / "data")
    with Session(app.state.engine) as session:
        alice = User(username="alice", password_hash="x", is_active=True, is_admin=False)
        bob = User(username="bob", password_hash="x", is_active=True, is_admin=False)
        session.add(alice)
        session.add(bob)
        session.commit()
        session.refresh(alice)
        session.refresh(bob)

    secret_key = _load_or_generate_secret_key(app.state.config.auth.secret_key)
    alice_headers = {"Authorization": f"Bearer {create_access_token(user_id=alice.id, secret_key=secret_key)}"}
    bob_headers = {"Authorization": f"Bearer {create_access_token(user_id=bob.id, secret_key=secret_key)}"}
    return app, alice, bob, alice_headers, bob_headers


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_search_positive_negative_matrix_and_no_silent_fallback(tmp_path: Path):
    """Verify punctuation, versions, C++, Forge:, filenames/paths, CJK, phrases & negative queries."""
    app, _alice, _bob, alice_headers, _bob_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        # 1. Forge v0.5.25 + release-plan.md
        r1 = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={
                "summary": "Forge v0.5.25 发布说明与整改方案",
                "slug": "forge-v0525",
                "tags": ["forge", "release-notes"],
                "files": [
                    {
                        "path": "docs/release-plan.md",
                        "filename": "release-plan.md",
                        "content": "Forge: ready for release plan verification in 0.5.25.",
                    }
                ],
            },
        )
        assert r1.status_code == 201, r1.text

        # 2. C++ guide
        r2 = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={
                "summary": "Modern C++20 内存模型笔记",
                "slug": "cpp-memory",
                "tags": ["c++", "systems"],
                "files": [
                    {"filename": "notes.md", "content": "Using C++ atomics and memory_order."}
                ],
            },
        )
        assert r2.status_code == 201, r2.text

        # 3. Unrelated entry containing standalone 'c' and 'Forge' without colon
        r3 = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={
                "summary": "Simple C language primer and Forge overview",
                "slug": "c-primer",
                "tags": ["tutorial"],
                "files": [
                    {"filename": "primer.txt", "content": "Basic c syntax without pluses."}
                ],
            },
        )
        assert r3.status_code == 201, r3.text

        async def search_slugs(q: str, **extra) -> list[str]:
            resp = await client.get("/api/v1/entries", headers=alice_headers, params={"q": q, **extra})
            assert resp.status_code == 200, resp.text
            return [item["slug"] for item in resp.json()["items"]]

        # Version number inside v0.5.25
        assert await search_slugs("0.5.25") == ["forge-v0525"]
        assert await search_slugs("Forge v0.5.25") == ["forge-v0525"]
        # Punctuation: C++ MUST NOT match standalone 'c'
        assert await search_slugs("C++") == ["cpp-memory"]
        # Punctuation: Forge: MUST NOT match 'Forge' without colon
        assert await search_slugs("Forge:") == ["forge-v0525"]
        # Filename & path
        assert await search_slugs("release-plan.md") == ["forge-v0525"]
        assert await search_slugs("docs/release-plan.md") == ["forge-v0525"]
        # Slug search
        assert await search_slugs("cpp-memory") == ["cpp-memory"]
        # CJK & mixed
        assert await search_slugs("整改方案") == ["forge-v0525"]
        assert await search_slugs("内存模型") == ["cpp-memory"]
        assert await search_slugs("Forge 发布说明") == ["forge-v0525"]
        # Partial ASCII word
        assert await search_slugs("prim") == ["c-primer"]
        # Exact double-quoted phrase & unmatched quote
        assert await search_slugs('"release plan"') == ["forge-v0525"]
        assert await search_slugs('"Forge') == ["forge-v0525", "c-primer"] or set(
            await search_slugs('"Forge')
        ) == {"forge-v0525", "c-primer"}
        # Negative queries & punctuation-only MUST return 0 (never all 3!)
        assert await search_slugs("+++") == []
        assert await search_slugs(":::") == []
        assert await search_slugs("nonexistent-query-xyz-999") == []


@pytest.mark.asyncio
async def test_search_index_lifecycle_and_relevance_vs_time_sort(tmp_path: Path):
    """Verify FTS survives archive/restore/visibility changes, upload-session append, and supports sorting."""
    app, _alice, _bob, alice_headers, _bob_headers = _setup_app(tmp_path)
    async with _client(app) as client:
        # Entry A: mentions 'alpha' only in file body (older)
        r_a = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={
                "summary": "General notes older",
                "slug": "entry-body-alpha",
                "files": [{"filename": "a.txt", "content": "mentions alpha once in body"}],
            },
        )
        assert r_a.status_code == 201
        # Entry B: 'alpha' directly in summary & slug (newer)
        r_b = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={
                "summary": "Alpha architecture spec",
                "slug": "alpha",
                "files": [{"filename": "b.txt", "content": "architecture details"}],
            },
        )
        assert r_b.status_code == 201

        # Relevance sort puts exact slug/title match first
        rel = await client.get("/api/v1/entries", headers=alice_headers, params={"q": "alpha", "sort": "relevance"})
        assert rel.status_code == 200
        assert [i["slug"] for i in rel.json()["items"]] == ["alpha", "entry-body-alpha"]

        # Oldest sort puts older entry first
        oldest = await client.get("/api/v1/entries", headers=alice_headers, params={"q": "alpha", "sort": "oldest"})
        assert oldest.status_code == 200
        assert [i["slug"] for i in oldest.json()["items"]] == ["entry-body-alpha", "alpha"]

        # Invalid sort rejected with 422
        bad_sort = await client.get("/api/v1/entries", headers=alice_headers, params={"sort": "invalid"})
        assert bad_sort.status_code == 422

        # Archive & restore MUST NOT wipe FTS row!
        arch = await client.patch("/api/v1/entries/alpha", headers=alice_headers, json={"status": "archived"})
        assert arch.status_code == 200
        found_arch = await client.get(
            "/api/v1/entries", headers=alice_headers, params={"q": "alpha", "status": "archived"}
        )
        assert [i["slug"] for i in found_arch.json()["items"]] == ["alpha"]

        rest = await client.patch("/api/v1/entries/alpha", headers=alice_headers, json={"status": "active"})
        assert rest.status_code == 200
        found_active = await client.get("/api/v1/entries", headers=alice_headers, params={"q": "alpha"})
        assert "alpha" in [i["slug"] for i in found_active.json()["items"]]

        # Visibility change MUST NOT wipe FTS row!
        vis = await client.patch("/api/v1/entries/alpha", headers=alice_headers, json={"is_public": False})
        assert vis.status_code == 200
        found_priv = await client.get("/api/v1/entries", headers=alice_headers, params={"q": "alpha"})
        assert "alpha" in [i["slug"] for i in found_priv.json()["items"]]

        # Upload-session append makes new text & filename searchable (binary body stays unindexed)
        sess_res = await client.post(
            "/api/v1/entries/alpha/upload-sessions",
            headers=alice_headers,
            json={"max_requests": 2},
        )
        assert sess_res.status_code == 201
        tok = sess_res.json()["upload_token"]
        up = await client.post(
            "/api/v1/upload-sessions/files",
            headers={"Authorization": f"Bearer {tok}"},
            files=[
                ("files", ("appended-guide.md", b"unique-appended-token-7741", "text/markdown")),
                ("files", ("chart.png", b"\x89PNG\r\n\x1a\n\x00\x00SECRETBIN99", "image/png")),
            ],
            data={"finalize": "true"},
        )
        assert up.status_code == 200

        assert [i["slug"] for i in (await client.get("/api/v1/entries", headers=alice_headers, params={"q": "unique-appended-token-7741"})).json()["items"]] == ["alpha"]
        assert [i["slug"] for i in (await client.get("/api/v1/entries", headers=alice_headers, params={"q": "chart.png"})).json()["items"]] == ["alpha"]
        assert (await client.get("/api/v1/entries", headers=alice_headers, params={"q": "SECRETBIN99"})).json()["items"] == []

        # Idempotent rebuild & backfill preserve searchability
        rebuild_fts_index(app.state.engine, app.state.entry_service.storage)
        backfill_fts_content(app.state.engine, app.state.entry_service.storage)
        assert [i["slug"] for i in (await client.get("/api/v1/entries", headers=alice_headers, params={"q": "appended-guide.md"})).json()["items"]] == ["alpha"]


@pytest.mark.asyncio
async def test_platform_neutral_dynamic_origin_options_and_auth_isolation(tmp_path: Path):
    """Custom client_type (opencode, ci), legacy NULL origin, and strict authorization boundaries."""
    app, alice, bob, alice_headers, bob_headers = _setup_app(tmp_path)

    # Create a team owned by alice with bob as member
    with Session(app.state.engine) as sess:
        team = Team(slug="shared-lab", name="Shared Lab", owner_id=alice.id)
        sess.add(team)
        sess.commit()
        sess.refresh(team)
        sess.add(TeamMember(team_id=team.id, user_id=bob.id))
        sess.commit()

    async with _client(app) as client:
        # Alice creates 3 entries: custom 'opencode' (private), custom 'ci' (team shared), and legacy NULL (public)
        e1 = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={"summary": "Private opencode doc", "is_public": False, "files": [{"filename": "a.txt", "content": "1"}]},
        )
        e2 = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={"summary": "Team CI artifact", "team_ids": ["shared-lab"], "files": [{"filename": "b.txt", "content": "2"}]},
        )
        e3 = await client.post(
            "/api/v1/entries",
            headers=alice_headers,
            json={"summary": "Legacy public doc", "is_public": True, "files": [{"filename": "c.txt", "content": "3"}]},
        )
        assert e1.status_code == 201 and e2.status_code == 201 and e3.status_code == 201

        # Stamp realistic custom & legacy origins directly in DB
        with Session(app.state.engine) as sess:
            row1 = sess.get(Entry, e1.json()["id"])
            row1.created_by_auth_type = "api_key"
            row1.created_by_credential_id = 42
            row1.created_by_snapshot = {"client_type": "opencode", "agent_key": "oc-agent", "auth_type": "api_key"}

            row2 = sess.get(Entry, e2.json()["id"])
            row2.created_by_auth_type = "oauth"
            row2.created_by_snapshot = {"client_type": "ci", "agent_key": "gh-runner", "auth_type": "oauth"}

            row3 = sess.get(Entry, e3.json()["id"])
            row3.created_by_auth_type = None
            row3.created_by_snapshot = None

            sess.add_all([row1, row2, row3])
            sess.commit()

        # Anonymous gets empty origin options & zero results when filtering by origin
        anon_opts = await client.get("/api/v1/entries/origin-options")
        assert anon_opts.status_code == 200
        assert anon_opts.json() == {"clients": [], "agents": [], "auth_types": [], "unknown_client_count": 0}
        anon_filt = await client.get("/api/v1/entries", params={"client_type": "opencode"})
        assert anon_filt.json()["total"] == 0

        # Alice sees opencode, ci, and unknown_client_count=1 (and NO credential_id field)
        alice_opts = (await client.get("/api/v1/entries/origin-options", headers=alice_headers)).json()
        assert {c["value"]: c["count"] for c in alice_opts["clients"]} == {"opencode": 1, "ci": 1}
        assert {a["value"]: a["count"] for a in alice_opts["agents"]} == {"oc-agent": 1, "gh-runner": 1}
        assert alice_opts["unknown_client_count"] == 1
        assert "credential" not in str(alice_opts).lower()

        # Bob ONLY sees shared-lab's 'ci' — NEVER Alice's private 'opencode' or Alice's public entry's origin
        bob_opts = (await client.get("/api/v1/entries/origin-options", headers=bob_headers)).json()
        assert {c["value"]: c["count"] for c in bob_opts["clients"]} == {"ci": 1}
        assert bob_opts["unknown_client_count"] == 0

        # Bob filtering by Alice's private client_type gets 0 (zero leakage)
        bob_probe = (await client.get("/api/v1/entries", headers=bob_headers, params={"client_type": "opencode"})).json()
        assert bob_probe["total"] == 0

        # Alice filters by custom client_type='opencode' and legacy '__unknown__'
        oc_res = (await client.get("/api/v1/entries", headers=alice_headers, params={"client_type": "opencode"})).json()
        assert oc_res["total"] == 1
        assert oc_res["items"][0]["summary"] == "Private opencode doc"

        unk_res = (await client.get("/api/v1/entries", headers=alice_headers, params={"client_type": "__unknown__"})).json()
        assert unk_res["total"] == 1
        assert unk_res["items"][0]["summary"] == "Legacy public doc"


@pytest.mark.asyncio
async def test_origin_filter_db_pushdown_scale_and_query_count(tmp_path: Path):
    """Benchmark 200 entries across teams & custom origins: verify O(1) SQL queries & exact pagination."""
    app, alice, _bob, alice_headers, _bob_headers = _setup_app(tmp_path)

    clients_pool = ["opencode", "ci", "gemini", "cli", None]
    with Session(app.state.engine) as sess:
        for idx in range(200):
            ct = clients_pool[idx % len(clients_pool)]
            snap = {"client_type": ct, "agent_key": f"agent-{ct}", "auth_type": "api_key"} if ct else None
            entry = Entry(
                slug=f"scale-{idx:03d}",
                summary=f"Scale entry {idx}",
                tags=["scale"],
                is_public=True,
                owner_id=alice.id,
                created_by_auth_type="api_key" if ct else None,
                created_by_snapshot=snap,
            )
            sess.add(entry)
        sess.commit()

    # Count SQL queries executed during a filtered paginated request
    sql_count = 0

    def _count_sql(*_args, **_kwargs):
        nonlocal sql_count
        sql_count += 1

    event.listen(app.state.engine, "before_cursor_execute", _count_sql)
    try:
        async with _client(app) as client:
            t0 = time.perf_counter()
            res = await client.get(
                "/api/v1/entries",
                headers=alice_headers,
                params={"client_type": "opencode", "page": 2, "per_page": 10},
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000
    finally:
        event.remove(app.state.engine, "before_cursor_execute", _count_sql)

    assert res.status_code == 200, res.text
    body = res.json()
    # 200 / 5 = 40 entries with client_type == 'opencode'
    assert body["total"] == 40
    assert body["page"] == 2
    assert body["per_page"] == 10
    assert len(body["items"]) == 10
    assert all(item["origin"]["client_type"] == "opencode" for item in body["items"])
    # DB pushdown must NOT loop through pages in Python (must be bounded O(1) SQL queries)
    assert sql_count <= 25, f"Expected O(1) SQL queries for 10-item page with DB pushdown (not 200-row scan), got {sql_count}"
    assert elapsed_ms < 2000, f"Filtered page query unexpectedly slow: {elapsed_ms:.1f}ms"


@pytest.mark.asyncio
async def test_body_only_full_version_search_and_origin_options_tag_scope(tmp_path: Path):
    """Full version strings in file body (e.g. `Forge v0.5.25`) must be searchable,
    and `origin-options` must honor `tags` scope accurately.
    """
    app, _alice, _bob, alice_headers, _bob_headers = _setup_app(tmp_path)

    async with _client(app) as client:
        key_resp = await client.post(
            "/api/v1/apikeys",
            headers=alice_headers,
            json={"name": "oc-key", "agent_key": "oc-bot", "client_type": "opencode"},
        )
        assert key_resp.status_code == 201, key_resp.text
        oc_headers = {"Authorization": f"Bearer {key_resp.json()['key']}"}

        # Version string appears ONLY in file body — not in summary, tags, slug, or filename
        c1 = await client.post(
            "/api/v1/entries",
            headers=oc_headers,
            json={
                "summary": "Unrelated milestone notes",
                "tags": ["alpha"],
                "is_public": True,
                "files": [{"filename": "notes.md", "content": "Upgraded pipeline to Forge v0.5.25 cleanly."}],
            },
        )
        assert c1.status_code == 201, c1.text
        slug1 = c1.json()["slug"]

        c2 = await client.post(
            "/api/v1/entries",
            headers=oc_headers,
            json={
                "summary": "Another doc",
                "tags": ["beta"],
                "is_public": True,
                "files": [{"filename": "other.md", "content": "Plain text without version."}],
            },
        )
        assert c2.status_code == 201, c2.text

        for q in ["Forge v0.5.25", '"Forge v0.5.25"', "v0.5.25", "0.5.25"]:
            res = await client.get("/api/v1/entries", params={"q": q})
            assert res.status_code == 200
            slugs = [item["slug"] for item in res.json()["items"]]
            assert slug1 in slugs, f"Expected body-only version query {q!r} to match {slug1}, got {slugs}"

        miss = await client.get("/api/v1/entries", params={"q": "Forge v0.5.26"})
        assert miss.status_code == 200
        assert miss.json()["total"] == 0

        # origin-options with tags=alpha should count 1 opencode entry, not 2
        opts_all = (await client.get("/api/v1/entries/origin-options", headers=alice_headers)).json()
        opts_alpha = (
            await client.get("/api/v1/entries/origin-options", headers=alice_headers, params={"tags": "alpha"})
        ).json()
        assert {c["value"]: c["count"] for c in opts_all["clients"]}["opencode"] == 2
        assert {c["value"]: c["count"] for c in opts_alpha["clients"]}["opencode"] == 1
