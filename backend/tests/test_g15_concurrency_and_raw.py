"""Tests for G15 T101: event-loop unblocking and on-demand /raw (?file= & ?metadata_only=true)."""

from __future__ import annotations

import asyncio

import pytest


async def _register_and_auth(client, username: str = "alice", password: str = "SecurePass123!") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def _create_multi_file_entry(client, headers: dict[str, str], *, is_public: bool = True) -> dict:
    resp = await client.post(
        "/api/v1/entries",
        headers=headers,
        json={
            "summary": "G15 multi-file entry",
            "tags": ["g15", "raw"],
            "is_public": is_public,
            "files": [
                {
                    "path": "README.md",
                    "filename": "README.md",
                    "content": "# G15\nline 2\nline 3\n",
                    "is_primary": True,
                },
                {
                    "path": "src/app.py",
                    "filename": "app.py",
                    "content": "def main():\n    return 42\n",
                },
                {
                    "path": "a/dup.txt",
                    "filename": "dup.txt",
                    "content": "first dup\n",
                },
                {
                    "path": "b/dup.txt",
                    "filename": "dup.txt",
                    "content": "second dup\n",
                },
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_raw_metadata_only_skips_disk_reads_and_returns_summary(app, client, monkeypatch):
    headers = await _register_and_auth(client)
    entry = await _create_multi_file_entry(client, headers, is_public=True)
    slug = entry["slug"]
    expected_total_size = sum(f["size"] for f in entry["files"])

    storage = app.state.entry_service.storage
    read_calls: list[tuple] = []
    orig_read = storage.read_file

    def _spy_read(*args, **kwargs):
        read_calls.append((args, kwargs))
        return orig_read(*args, **kwargs)

    monkeypatch.setattr(storage, "read_file", _spy_read)

    # Owner request: should include origin metadata and skip all disk reads.
    resp = await client.get(
        f"/api/v1/entries/{slug}/raw",
        params={"metadata_only": "true"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert read_calls == [], f"metadata_only=true must not call storage.read_file, got: {read_calls}"

    body = resp.json()
    assert body["slug"] == slug
    assert body["is_public"] is True
    assert body["primary_file"] == "README.md"
    assert body["file_count"] == len(entry["files"])
    assert body["total_size_bytes"] == expected_total_size
    assert body["origin"] is not None

    by_path = {(f.get("path") or f["filename"]): f for f in body["files"]}
    assert set(by_path.keys()) == {"README.md", "src/app.py", "a/dup.txt", "b/dup.txt"}
    assert by_path["README.md"]["is_primary"] is True
    assert by_path["src/app.py"]["is_primary"] is False
    for f in body["files"]:
        assert f["content"] is None
        assert f["content_encoding"] is None
        assert f["sha256"]
        assert f["file_url"]
        assert f["line_count"] is not None and f["line_count"] >= 1

    # Anonymous request: origin must not be disclosed (clear session cookie from registration).
    client.cookies.clear()
    anon_resp = await client.get(
        f"/api/v1/entries/{slug}/raw",
        params={"metadata_only": "true"},
    )
    assert anon_resp.status_code == 200, anon_resp.text
    assert anon_resp.json()["origin"] is None
    assert read_calls == []


@pytest.mark.asyncio
async def test_raw_file_selector_reads_only_requested_file(app, client, monkeypatch):
    headers = await _register_and_auth(client)
    entry = await _create_multi_file_entry(client, headers, is_public=True)
    slug = entry["slug"]
    expected_total_size = sum(f["size"] for f in entry["files"])

    storage = app.state.entry_service.storage
    read_calls: list[tuple] = []
    orig_read = storage.read_file
    orig_read_blob = storage.read_blob
    target_sha = next(f["sha256"] for f in entry["files"] if f["path"] == "src/app.py")

    def _spy_read(entry_id, filename, path=None):
        read_calls.append(("file", filename, path))
        return orig_read(entry_id, filename, path)

    def _spy_read_blob(entry_id, storage_key):
        read_calls.append(("blob", storage_key))
        return orig_read_blob(entry_id, storage_key)

    monkeypatch.setattr(storage, "read_file", _spy_read)
    monkeypatch.setattr(storage, "read_blob", _spy_read_blob)

    # 1. Exact nested relative path
    resp = await client.get(
        f"/api/v1/entries/{slug}/raw",
        params={"file": "src/app.py"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert len(read_calls) == 1
    assert read_calls[0][0] == "blob" and target_sha in read_calls[0][1]
    body = resp.json()
    assert body["file_count"] == len(entry["files"])
    assert body["total_size_bytes"] == expected_total_size
    assert body["primary_file"] == "README.md"
    assert len(body["files"]) == 1
    assert body["files"][0]["path"] == "src/app.py"
    assert body["files"][0]["content"] == "def main():\n    return 42\n"
    assert body["files"][0]["content_encoding"] == "utf-8"

    # 2. Unique basename fallback
    read_calls.clear()
    resp_base = await client.get(
        f"/api/v1/entries/{slug}/raw",
        params={"file": "app.py"},
        headers=headers,
    )
    assert resp_base.status_code == 200, resp_base.text
    assert len(read_calls) == 1
    assert read_calls[0][0] == "blob" and target_sha in read_calls[0][1]
    assert len(resp_base.json()["files"]) == 1

    # 3. Ambiguous basename -> 400
    read_calls.clear()
    resp_ambig = await client.get(
        f"/api/v1/entries/{slug}/raw",
        params={"file": "dup.txt"},
        headers=headers,
    )
    assert resp_ambig.status_code == 400, resp_ambig.text
    assert read_calls == []

    # 4. Full relative path resolves duplicate basename cleanly
    dup_b_sha = next(f["sha256"] for f in entry["files"] if f["path"] == "b/dup.txt")
    resp_exact_dup = await client.get(
        f"/api/v1/entries/{slug}/raw",
        params={"file": "b/dup.txt"},
        headers=headers,
    )
    assert resp_exact_dup.status_code == 200, resp_exact_dup.text
    assert len(read_calls) == 1
    assert read_calls[0][0] == "blob" and dup_b_sha in read_calls[0][1]
    assert resp_exact_dup.json()["files"][0]["content"] == "second dup\n"

    # 5. Missing file -> 404
    read_calls.clear()
    resp_missing = await client.get(
        f"/api/v1/entries/{slug}/raw",
        params={"file": "does/not/exist.py"},
        headers=headers,
    )
    assert resp_missing.status_code == 404, resp_missing.text
    assert read_calls == []


@pytest.mark.asyncio
async def test_concurrent_mixed_requests_succeed_without_lock_errors(client):
    headers = await _register_and_auth(client)
    entry = await _create_multi_file_entry(client, headers, is_public=True)
    slug = entry["slug"]

    tasks = [
        client.get(f"/api/v1/entries/{slug}/raw", params={"file": "src/app.py"}, headers=headers),
        client.get(f"/api/v1/entries/{slug}/raw", params={"file": "README.md"}, headers=headers),
        client.get(f"/api/v1/entries/{slug}/raw", params={"metadata_only": "true"}, headers=headers),
        client.get(f"/api/v1/entries/{slug}/raw", params={"metadata_only": "true"}, headers=headers),
        client.get(f"/api/v1/entries/{slug}", headers=headers),
        client.get(f"/api/v1/entries/{slug}", headers=headers),
        client.get("/api/v1/auth/me", headers=headers),
        client.get("/api/v1/auth/me", headers=headers),
        client.post(f"/api/v1/entries/{slug}/upload-sessions", headers=headers, json={}),
        client.post(f"/api/v1/entries/{slug}/upload-sessions", headers=headers, json={}),
    ]

    responses = await asyncio.wait_for(asyncio.gather(*tasks), timeout=20.0)
    assert len(responses) == 10
    for idx, resp in enumerate(responses):
        expected_status = 201 if idx >= 8 else 200
        assert resp.status_code == expected_status, (
            f"Request {idx} failed with {resp.status_code}: {resp.text}"
        )
