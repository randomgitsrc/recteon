"""Real non-mock ASGI integration tests for ?share=TOKEN download & file content delivery.

Verifies the delivery contract on:
- GET /api/v1/entries/{slug}/raw?share=TOKEN
- GET /api/v1/entries/{slug}/files/{file_id}/content?share=TOKEN
- GET /api/v1/entries/{slug}/files/{file_id}?share=TOKEN
- GET /api/v1/entries/{slug}/download?share=TOKEN

Also verifies all share security boundaries:
- unauthenticated access without token -> 404
- invalid / expired / revoked / exhausted (max_views) token -> 404
- logged-in non-member accessing team entry via ?share=TOKEN -> 404 (anti-enumeration)
"""

from __future__ import annotations

import base64
import hashlib
import io
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session, select

from recteon.main import create_app
from recteon.models import EntryShare
from tests._team_helpers import auth, get_user, make_team, register_user


@pytest.fixture
async def share_client(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = tmp_path / "test.db"
    app = create_app(data_dir=data_dir, db_path=db_path)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        ac.cookies.clear()
        ac._app = app
        yield ac


async def _create_private_binary_entry(
    client: AsyncClient,
    token: str,
    *,
    slug: str,
    team_id: str | None = None,
) -> tuple[str, bytes, str]:
    raw_bytes = bytes((i * 37 + 13) % 256 for i in range(128 * 1024))
    expected_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    payload: dict = {
        "slug": slug,
        "summary": "Private multi-file delivery bundle",
        "is_public": False,
        "files": [
            {
                "filename": "index.html",
                "path": "index.html",
                "content": "<html><body><h1>Bundle</h1></body></html>",
            },
            {
                "filename": "app.js",
                "path": "assets/app.js",
                "content": "console.log('ready');",
            },
            {
                "filename": "attachment.bin",
                "path": "attachment.bin",
                "content_base64": base64.b64encode(raw_bytes).decode("ascii"),
            },
        ],
    }
    if team_id is not None:
        payload["team_id"] = team_id

    resp = await client.post("/api/v1/entries", json=payload, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()["slug"], raw_bytes, expected_sha256


@pytest.mark.asyncio
async def test_share_token_direct_download_and_file_content_without_cookie(share_client):
    alice_token = await register_user(share_client, "alice")
    slug, raw_bytes, expected_sha256 = await _create_private_binary_entry(
        share_client, alice_token, slug="priv-pack"
    )

    share_resp = await share_client.post(
        f"/api/v1/entries/{slug}/shares",
        json={"expires_in": "7d"},
        headers=auth(alice_token),
    )
    assert share_resp.status_code == 201, share_resp.text
    share_token = share_resp.json()["share_url"].split("?share=")[1]

    # Ensure no prior session or share cookie exists.
    share_client.cookies.clear()

    # 1. /raw?share= returns 200 with file ids.
    raw_resp = await share_client.get(f"/api/v1/entries/{slug}/raw", params={"share": share_token})
    assert raw_resp.status_code == 200, raw_resp.text
    raw_data = raw_resp.json()
    bin_meta = next(f for f in raw_data["files"] if f["filename"] == "attachment.bin")
    assert isinstance(bin_meta["id"], int)
    assert bin_meta["is_binary"] is True
    assert bin_meta["content"] is None
    bin_id = bin_meta["id"]

    # 2. /files/{id}/content?share= returns exact binary bytes with Referrer-Policy.
    share_client.cookies.clear()
    content_resp = await share_client.get(
        f"/api/v1/entries/{slug}/files/{bin_id}/content",
        params={"share": share_token},
    )
    assert content_resp.status_code == 200, content_resp.text
    assert content_resp.headers.get("referrer-policy") == "no-referrer"
    assert len(content_resp.content) == len(raw_bytes)
    assert hashlib.sha256(content_resp.content).hexdigest() == expected_sha256

    # 3. /files/{id}?share= returns attachment download with exact binary bytes.
    share_client.cookies.clear()
    file_dl_resp = await share_client.get(
        f"/api/v1/entries/{slug}/files/{bin_id}",
        params={"share": share_token},
    )
    assert file_dl_resp.status_code == 200, file_dl_resp.text
    assert file_dl_resp.headers.get("referrer-policy") == "no-referrer"
    assert "attachment" in (file_dl_resp.headers.get("content-disposition") or "").lower()
    assert hashlib.sha256(file_dl_resp.content).hexdigest() == expected_sha256

    # 4. /download?share= returns valid ZIP with nested paths and exact binary SHA-256.
    share_client.cookies.clear()
    zip_resp = await share_client.get(
        f"/api/v1/entries/{slug}/download",
        params={"share": share_token},
    )
    assert zip_resp.status_code == 200, zip_resp.text
    assert zip_resp.headers.get("referrer-policy") == "no-referrer"
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = sorted(zf.namelist())
        assert names == ["assets/app.js", "attachment.bin", "index.html"]
        zip_bin = zf.read("attachment.bin")
        assert hashlib.sha256(zip_bin).hexdigest() == expected_sha256


@pytest.mark.asyncio
async def test_share_token_security_boundaries_invalid_revoked_expired_exhausted(share_client):
    alice_token = await register_user(share_client, "alice")
    slug, _raw_bytes, _sha = await _create_private_binary_entry(
        share_client, alice_token, slug="sec-pack"
    )

    detail = await share_client.get(f"/api/v1/entries/{slug}", headers=auth(alice_token))
    assert detail.status_code == 200
    bin_id = next(f["id"] for f in detail.json()["files"] if f["filename"] == "attachment.bin")

    # Missing token & invalid token -> 404 everywhere.
    share_client.cookies.clear()
    for url in (
        f"/api/v1/entries/{slug}/download",
        f"/api/v1/entries/{slug}/files/{bin_id}/content",
        f"/api/v1/entries/{slug}/files/{bin_id}",
    ):
        assert (await share_client.get(url)).status_code == 404
        assert (await share_client.get(url, params={"share": "bogus_token_123"})).status_code == 404

    # Revoked token -> 404 everywhere.
    s_rev = await share_client.post(
        f"/api/v1/entries/{slug}/shares",
        json={"expires_in": "7d"},
        headers=auth(alice_token),
    )
    assert s_rev.status_code == 201
    rev_id = s_rev.json()["id"]
    rev_token = s_rev.json()["share_url"].split("?share=")[1]
    del_resp = await share_client.post(
        f"/api/v1/entries/{slug}/shares/revoke",
        json={"share_ids": [rev_id]},
        headers=auth(alice_token),
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["revoked_count"] == 1

    share_client.cookies.clear()
    assert (
        await share_client.get(f"/api/v1/entries/{slug}/download", params={"share": rev_token})
    ).status_code == 404
    assert (
        await share_client.get(
            f"/api/v1/entries/{slug}/files/{bin_id}/content", params={"share": rev_token}
        )
    ).status_code == 404

    # Expired token -> 404 everywhere.
    s_exp = await share_client.post(
        f"/api/v1/entries/{slug}/shares",
        json={"expires_in": "7d"},
        headers=auth(alice_token),
    )
    assert s_exp.status_code == 201
    exp_id = s_exp.json()["id"]
    exp_token = s_exp.json()["share_url"].split("?share=")[1]
    with Session(share_client._app.state.engine) as session:
        row = session.exec(select(EntryShare).where(EntryShare.id == exp_id)).first()
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        session.add(row)
        session.commit()

    share_client.cookies.clear()
    assert (
        await share_client.get(f"/api/v1/entries/{slug}/download", params={"share": exp_token})
    ).status_code == 404
    assert (
        await share_client.get(
            f"/api/v1/entries/{slug}/files/{bin_id}/content", params={"share": exp_token}
        )
    ).status_code == 404

    # max_views=2: 1st /raw + 2nd /download succeed, 3rd /files/{id}/content & 4th /download -> 404.
    s_cap = await share_client.post(
        f"/api/v1/entries/{slug}/shares",
        json={"expires_in": "7d", "max_views": 2},
        headers=auth(alice_token),
    )
    assert s_cap.status_code == 201
    cap_token = s_cap.json()["share_url"].split("?share=")[1]

    share_client.cookies.clear()
    assert (
        await share_client.get(f"/api/v1/entries/{slug}/raw", params={"share": cap_token})
    ).status_code == 200
    assert (
        await share_client.get(f"/api/v1/entries/{slug}/download", params={"share": cap_token})
    ).status_code == 200
    assert (
        await share_client.get(
            f"/api/v1/entries/{slug}/files/{bin_id}/content", params={"share": cap_token}
        )
    ).status_code == 404
    assert (
        await share_client.get(f"/api/v1/entries/{slug}/download", params={"share": cap_token})
    ).status_code == 404


@pytest.mark.asyncio
async def test_team_entry_share_download_preserves_logged_in_non_member_anti_enumeration(share_client):
    alice_token = await register_user(share_client, "alice")
    carol_token = await register_user(share_client, "carol")

    with Session(share_client._app.state.engine) as session:
        alice = get_user(session, "alice")
        make_team(
            share_client._app,
            session,
            slug="team-alpha",
            name="Team Alpha",
            owner_id=alice.id,
            member_ids=[],
        )

    slug, _raw_bytes, expected_sha256 = await _create_private_binary_entry(
        share_client, alice_token, slug="team-pack", team_id="team-alpha"
    )
    detail = await share_client.get(f"/api/v1/entries/{slug}", headers=auth(alice_token))
    assert detail.status_code == 200
    bin_id = next(f["id"] for f in detail.json()["files"] if f["filename"] == "attachment.bin")

    s_resp = await share_client.post(
        f"/api/v1/entries/{slug}/shares",
        json={"expires_in": "7d"},
        headers=auth(alice_token),
    )
    assert s_resp.status_code == 201
    share_token = s_resp.json()["share_url"].split("?share=")[1]

    # Logged-in non-member (carol) MUST still receive 404 even with a valid share token.
    share_client.cookies.clear()
    assert (
        await share_client.get(
            f"/api/v1/entries/{slug}/download",
            params={"share": share_token},
            headers=auth(carol_token),
        )
    ).status_code == 404
    assert (
        await share_client.get(
            f"/api/v1/entries/{slug}/files/{bin_id}/content",
            params={"share": share_token},
            headers=auth(carol_token),
        )
    ).status_code == 404

    # External anonymous visitor with the same share token succeeds.
    share_client.cookies.clear()
    anon_content = await share_client.get(
        f"/api/v1/entries/{slug}/files/{bin_id}/content",
        params={"share": share_token},
    )
    assert anon_content.status_code == 200
    assert hashlib.sha256(anon_content.content).hexdigest() == expected_sha256

    anon_zip = await share_client.get(
        f"/api/v1/entries/{slug}/download",
        params={"share": share_token},
    )
    assert anon_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(anon_zip.content)) as zf:
        assert hashlib.sha256(zf.read("attachment.bin")).hexdigest() == expected_sha256
