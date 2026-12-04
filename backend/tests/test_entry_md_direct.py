"""TDD tests for T015: zero-friction `GET /{slug}.md` direct markdown link.

BDD contract:
- BDD-1  A public entry whose root README.md exists is served as text/markdown
         at `/{slug}.md`, byte-for-byte identical to the stored file.
- BDD-2  README.md wins over index.md and over other nested markdown files.
- BDD-3  Without README.md/index.md the first markdown file (contract order) is used.
- BDD-4  An entry with no markdown file → 404 (never HTML or JSON fallback).
- BDD-5  Unknown slug → 404.
- BDD-6  Private entry: 404 anonymously, 200 with a valid `?share=` token.
- BDD-7  Response carries `X-Robots-Tag: noindex, nofollow` + `Referrer-Policy: no-referrer`.
- BDD-8  Archived entry → 404.
- BDD-9  A global server API key must not shadow the public `.md` shortlink.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from recteon.main import create_app

README = "# Entry Readme\n\nRendered for humans. Structured for agents.\n"
INDEX = "# Index page\n"
GUIDE = "# Deep guide\n"


@pytest.fixture
async def client():
    tmp_dir = Path(tempfile.mkdtemp())
    try:
        data_dir = tmp_dir / "data"
        data_dir.mkdir()
        app = create_app(data_dir=data_dir, db_path=tmp_dir / "test.db")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture
async def client_with_key(monkeypatch):
    monkeypatch.setenv("RECTEON_SERVER__API_KEY", "test-key-abc")
    tmp_dir = Path(tempfile.mkdtemp())
    try:
        data_dir = tmp_dir / "data"
        data_dir.mkdir()
        app = create_app(data_dir=data_dir, db_path=tmp_dir / "test.db")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(client: AsyncClient, username: str) -> dict:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "testpass123"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _create_entry(
    client: AsyncClient,
    *,
    slug: str,
    files: list[dict],
    is_public: bool = True,
    token: str | None = None,
) -> dict:
    resp = await client.post(
        "/api/v1/entries",
        json={"slug": slug, "summary": f"summary of {slug}", "is_public": is_public, "files": files},
        headers=_auth(token) if token else {},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _create_share(client: AsyncClient, slug: str, token: str) -> str:
    resp = await client.post(
        f"/api/v1/entries/{slug}/shares",
        json={"expires_in": "7d"},
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["share_url"].split("?share=")[1]


# --- BDD-1 ---


async def test_bdd_1_serves_root_readme_as_markdown(client):
    await _create_entry(
        client,
        slug="md-bdd1",
        files=[
            {"filename": "README.md", "content": README, "language": "markdown"},
            {"filename": "main.py", "content": "print(1)\n", "language": "python"},
        ],
    )

    resp = await client.get("/md-bdd1.md")

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/markdown")
    assert resp.text == README


# --- BDD-2 ---


async def test_bdd_2_readme_wins_over_index_and_nested(client):
    await _create_entry(
        client,
        slug="md-bdd2",
        files=[
            {"filename": "index.md", "content": INDEX, "language": "markdown"},
            {"filename": "guide.md", "path": "docs/guide.md", "content": GUIDE, "language": "markdown"},
            {"filename": "README.md", "content": README, "language": "markdown"},
        ],
    )

    resp = await client.get("/md-bdd2.md")

    assert resp.status_code == 200
    assert resp.text == README


# --- BDD-3 ---


async def test_bdd_3_falls_back_to_first_markdown_file(client):
    await _create_entry(
        client,
        slug="md-bdd3",
        files=[
            {"filename": "a.txt", "content": "plain\n", "language": "text"},
            {"filename": "guide.md", "path": "docs/guide.md", "content": GUIDE, "language": "markdown"},
            {"filename": "notes.md", "path": "docs/notes.md", "content": "# notes\n", "language": "markdown"},
        ],
    )

    resp = await client.get("/md-bdd3.md")

    assert resp.status_code == 200
    assert resp.text == GUIDE


# --- BDD-4 ---


async def test_bdd_4_404_when_entry_has_no_markdown(client):
    await _create_entry(
        client,
        slug="md-bdd4",
        files=[{"filename": "main.py", "content": "print(1)\n", "language": "python"}],
    )

    resp = await client.get("/md-bdd4.md")

    assert resp.status_code == 404
    assert "text/markdown" not in resp.headers.get("content-type", "")


# --- BDD-5 ---


async def test_bdd_5_404_for_unknown_slug(client):
    resp = await client.get("/no-such-entry-md.md")

    assert resp.status_code == 404


# --- BDD-6 ---


async def test_bdd_6_private_entry_requires_share_token(client):
    auth = await _register(client, "md-owner6")
    await _create_entry(
        client,
        slug="md-bdd6",
        is_public=False,
        files=[{"filename": "README.md", "content": README, "language": "markdown"}],
        token=auth["access_token"],
    )
    client.cookies.clear()

    anon = await client.get("/md-bdd6.md")
    assert anon.status_code == 404

    share = await _create_share(client, "md-bdd6", auth["access_token"])
    with_share = await client.get(f"/md-bdd6.md?share={share}")
    assert with_share.status_code == 200
    assert with_share.text == README


# --- BDD-7 ---


async def test_bdd_7_privacy_headers_present(client):
    await _create_entry(
        client,
        slug="md-bdd7",
        files=[{"filename": "README.md", "content": README, "language": "markdown"}],
    )

    resp = await client.get("/md-bdd7.md")

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/markdown")
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"
    assert resp.headers["referrer-policy"] == "no-referrer"


# --- BDD-8 ---


async def test_bdd_8_archived_entry_is_404(client):
    auth = await _register(client, "md-owner8")
    await _create_entry(
        client,
        slug="md-bdd8",
        files=[{"filename": "README.md", "content": README, "language": "markdown"}],
        token=auth["access_token"],
    )
    deleted = await client.delete("/api/v1/entries/md-bdd8", headers=_auth(auth["access_token"]))
    assert deleted.status_code in (200, 204), deleted.text

    resp = await client.get("/md-bdd8.md")

    assert resp.status_code == 404


# --- BDD-9 ---


async def test_bdd_9_global_api_key_does_not_shadow_public_md_shortlink(client_with_key):
    resp = await client_with_key.post(
        "/api/v1/entries",
        json={
            "slug": "md-bdd9",
            "summary": "public with global key",
            "is_public": True,
            "files": [{"filename": "README.md", "content": README, "language": "markdown"}],
        },
        headers={"Authorization": "Bearer test-key-abc"},
    )
    assert resp.status_code == 201, resp.text

    resp = await client_with_key.get("/md-bdd9.md")

    assert resp.status_code == 200, resp.text
    assert resp.text == README
