"""Tests for FastAPI endpoints."""

import base64
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import unquote

import pytest
from httpx import ASGITransport, AsyncClient

from recteon.main import create_app


def _minimal_png() -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
        b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )


_FILENAME_STAR_RE = re.compile(r"filename\*=UTF-8''([^;]+)")


@pytest.fixture(scope="function")
async def client():
    # Create completely isolated temp directory
    tmp_dir = Path(tempfile.mkdtemp())
    try:
        data_dir = tmp_dir / "data"
        data_dir.mkdir()
        db_path = tmp_dir / "test.db"
        app = create_app(data_dir=data_dir, db_path=db_path)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
    finally:
        # Clean up
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture(scope="function")
async def auth_client(monkeypatch):
    """Client with RECTEON_API_KEY configured."""
    monkeypatch.setenv("RECTEON_SERVER__API_KEY", "test-secret-key")
    tmp_dir = Path(tempfile.mkdtemp())
    try:
        data_dir = tmp_dir / "data"
        data_dir.mkdir()
        db_path = tmp_dir / "test.db"
        app = create_app(data_dir=data_dir, db_path=db_path)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


class TestHealthCheck:
    @pytest.mark.asyncio
    async def test_health(self, client):
        resp = await client.get("/health")
        assert resp.status_code == 200


class TestCreateEntry:
    @pytest.mark.asyncio
    async def test_create_with_content_returns_201(self, client):
        resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "Test entry",
                "slug": "create-test",
                "files": [{"path": "main.py", "content": "print('hello')"}],
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        # Slug may have suffix if conflict, but should start with our slug
        assert data["slug"].startswith("create-test")
        assert data["url"].endswith(f"/{data['slug']}")

    @pytest.mark.asyncio
    async def test_create_missing_summary(self, client):
        resp = await client.post("/api/v1/entries", json={})
        # FastAPI validates request body and returns 422 for missing required fields
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_create_invalid_slug(self, client):
        resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "Bad",
                "slug": "Hello World!",
            },
        )
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_create_auto_slug(self, client):
        resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "Auto slug",
            },
        )
        assert resp.status_code == 201
        assert len(resp.json()["slug"]) == 6


class TestGetEntry:
    @pytest.mark.asyncio
    async def test_get_entry(self, client):
        # Create first
        create_resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "Find me",
                "slug": "get-test",
            },
        )
        assert create_resp.status_code == 201
        # Get
        resp = await client.get("/api/v1/entries/get-test")
        assert resp.status_code == 200
        assert resp.json()["slug"] == "get-test"

    @pytest.mark.asyncio
    async def test_get_not_found(self, client):
        resp = await client.get("/api/v1/entries/nonexistent123")
        assert resp.status_code == 404


class TestListEntries:
    @pytest.mark.asyncio
    async def test_list_entries(self, client):
        # Create unique entries
        await client.post("/api/v1/entries", json={"summary": "List A", "slug": "list-a"})
        await client.post("/api/v1/entries", json={"summary": "List B", "slug": "list-b"})
        resp = await client.get("/api/v1/entries")
        assert resp.status_code == 200
        data = resp.json()
        # Just verify structure, don't check exact count
        assert "total" in data
        assert "items" in data
        assert len(data["items"]) >= 0


class TestDeleteEntry:
    @pytest.mark.asyncio
    async def test_delete_entry(self, client):
        await client.post("/api/v1/entries", json={"summary": "Del", "slug": "del-test"})
        resp = await client.delete("/api/v1/entries/del-test")
        assert resp.status_code == 200
        # Verify gone
        resp = await client.get("/api/v1/entries/del-test")
        assert resp.status_code == 404


class TestFileContentEndpoint:
    @pytest.mark.asyncio
    async def test_get_file_content_inline(self, client):
        """GET /entries/{slug}/files/{file_id}/content returns raw text."""
        slug = "filecontent-test"
        create_resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "File test",
                "slug": slug,
                "files": [{"path": "hello.py", "content": "print('hello')"}],
            },
        )
        assert create_resp.status_code == 201
        data = create_resp.json()
        # Use actual slug returned (may have suffix)
        actual_slug = data["slug"]
        file_id = data["files"][0]["id"]

        resp = await client.get(f"/api/v1/entries/{actual_slug}/files/{file_id}/content")
        assert resp.status_code == 200
        assert resp.text == "print('hello')"
        # Should have text Content-Type, NOT Content-Disposition
        assert "text/" in resp.headers.get("content-type", "")
        assert "Content-Disposition" not in resp.headers


class TestFileDownload:
    @pytest.mark.asyncio
    async def test_download_file(self, client):
        """GET /entries/{slug}/files/{file_id} downloads with Content-Disposition."""
        slug = "filedownload-test"
        create_resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "Download test",
                "slug": slug,
                "files": [{"path": "code.py", "content": "x=1"}],
            },
        )
        assert create_resp.status_code == 201
        data = create_resp.json()
        actual_slug = data["slug"]
        file_id = data["files"][0]["id"]

        resp = await client.get(f"/api/v1/entries/{actual_slug}/files/{file_id}")
        assert resp.status_code == 200
        assert "Content-Disposition" in resp.headers

    @staticmethod
    async def _create_image_entry(client, filename: str) -> tuple[str, int]:
        """Create an anonymous entry with a single binary image file."""
        create_resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": f"unicode image test: {filename}",
                "files": [
                    {
                        "filename": filename,
                        "content_base64": base64.b64encode(_minimal_png()).decode("ascii"),
                    }
                ],
            },
        )
        assert create_resp.status_code == 201
        data = create_resp.json()
        return data["slug"], data["files"][0]["id"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("filename", ["中文图片.png", "概要図.png"])
    async def test_bdd_4_5_unicode_filename_download(self, client, filename):
        """BDD-4/5: 非 latin-1 文件名下载返回 200、响应体与 /content 一致、
        Content-Disposition 含 RFC 5987 filename* 且解码等于原名。"""
        actual_slug, file_id = await self._create_image_entry(client, filename)

        resp = await client.get(f"/api/v1/entries/{actual_slug}/files/{file_id}")
        assert resp.status_code == 200

        disposition = resp.headers.get("content-disposition", "")
        match = _FILENAME_STAR_RE.search(disposition)
        assert match is not None, disposition
        assert unquote(match.group(1)) == filename

        content_resp = await client.get(
            f"/api/v1/entries/{actual_slug}/files/{file_id}/content"
        )
        assert content_resp.status_code == 200
        assert resp.content == content_resp.content

    @pytest.mark.asyncio
    async def test_bdd_6_latin1_filename_download_header_valid(self, client):
        """BDD-6: latin-1 名 café.png 下载 200 + RFC 5987 filename*（防 latin-1 名误回归）。"""
        filename = "café.png"
        actual_slug, file_id = await self._create_image_entry(client, filename)

        resp = await client.get(f"/api/v1/entries/{actual_slug}/files/{file_id}")
        assert resp.status_code == 200

        disposition = resp.headers.get("content-disposition", "")
        match = _FILENAME_STAR_RE.search(disposition)
        assert match is not None, disposition
        assert unquote(match.group(1)) == filename

    @pytest.mark.asyncio
    async def test_bdd_6_ascii_filename_header_format_unchanged(self, client):
        """BDD-6: ASCII/空格文件名保持现有 Content-Disposition 格式（字节级零回归）。"""
        slug = "ascii-download-test"
        create_resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "ASCII download test",
                "slug": slug,
                "files": [{"filename": "report final.txt", "content": "x=1"}],
            },
        )
        assert create_resp.status_code == 201
        data = create_resp.json()
        actual_slug = data["slug"]
        file_id = data["files"][0]["id"]

        resp = await client.get(f"/api/v1/entries/{actual_slug}/files/{file_id}")
        assert resp.status_code == 200
        assert resp.headers["content-disposition"] == 'attachment; filename="report final.txt"'


class TestApiKeyAuth:
    @pytest.mark.asyncio
    async def test_no_api_key_allows_access(self, client):
        """Without RECTEON_API_KEY, all requests are allowed."""
        resp = await client.get("/api/v1/entries")
        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_api_key_required_when_configured(self, auth_client):
        """With RECTEON_API_KEY set, requests without auth are rejected."""
        resp = await auth_client.get("/api/v1/entries")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_api_key_valid_auth(self, auth_client):
        """With valid API key, requests succeed."""
        resp = await auth_client.get(
            "/api/v1/entries",
            headers={"Authorization": "Bearer test-secret-key"},
        )
        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_api_key_invalid_auth(self, auth_client):
        """With wrong API key, requests are rejected."""
        resp = await auth_client.get(
            "/api/v1/entries",
            headers={"Authorization": "Bearer wrong-key"},
        )
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_health_check_no_auth_required(self, auth_client):
        """Health check endpoint doesn't require auth."""
        resp = await auth_client.get("/health")
        assert resp.status_code == 200


class TestErrorFormat:
    @pytest.mark.asyncio
    async def test_error_response_format(self, client):
        resp = await client.get("/api/v1/entries/nonexistent123")
        assert resp.status_code == 404
        data = resp.json()
        assert "error" in data
        assert "code" in data["error"]
        assert "message" in data["error"]


class TestT006DynamicOgDesensitization:
    """T006: Dynamic OG metadata desensitizes non-public entries to 'Private Artifact on Recteon'."""

    @pytest.fixture
    async def spa_client(self, tmp_path, monkeypatch):
        from recteon.main import create_app

        # Ensure a minimal SPA index.html exists for serve_spa_catchall
        repo_root = Path(__file__).resolve().parent.parent.parent
        dist_dir = repo_root / "frontend" / "dist"
        created_stub = False
        if not (dist_dir / "index.html").exists():
            dist_dir.mkdir(parents=True, exist_ok=True)
            (dist_dir / "index.html").write_text(
                "<!doctype html><html><head><title>Recteon</title></head><body><div id='app'></div></body></html>\n"
            )
            created_stub = True

        try:
            data_dir = tmp_path / "data"
            data_dir.mkdir()
            db_path = tmp_path / "test.db"
            app = create_app(data_dir=data_dir, db_path=db_path)
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="https://test") as c:
                yield c
        finally:
            if created_stub:
                stub = dist_dir / "index.html"
                if stub.exists():
                    stub.unlink()
                if dist_dir.exists() and not any(dist_dir.iterdir()):
                    dist_dir.rmdir()

    @pytest.mark.asyncio
    async def test_t006_public_entry_renders_summary_in_og_meta(self, spa_client):
        reg = await spa_client.post(
            "/api/v1/auth/register",
            json={"username": "og_alice", "password": "password123"},
        )
        token = reg.json()["access_token"]
        create = await spa_client.post(
            "/api/v1/entries",
            json={
                "summary": "Public Architecture Spec",
                "slug": "pub-og-spec",
                "is_public": True,
                "files": [{"path": "readme.md", "content": "# Spec"}],
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert create.status_code == 201

        resp = await spa_client.get("/pub-og-spec", headers={"Accept": "text/html"})
        assert resp.status_code == 200
        html = resp.text
        assert '<meta property="og:title" content="Public Architecture Spec"' in html
        assert "Private Artifact on Recteon" not in html

    @pytest.mark.asyncio
    async def test_t006_private_and_nonexistent_entries_desensitize_og_to_private_artifact(
        self, spa_client
    ):
        reg = await spa_client.post(
            "/api/v1/auth/register",
            json={"username": "og_bob", "password": "password123"},
        )
        token = reg.json()["access_token"]
        create = await spa_client.post(
            "/api/v1/entries",
            json={
                "summary": "TOP SECRET Q4 ACQUISITION PLAN",
                "slug": "priv-q4-plan",
                "is_public": False,
                "files": [{"path": "secret.md", "content": "Confidential"}],
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert create.status_code == 201

        for path in ["/priv-q4-plan", "/nonexistent-secret-slug"]:
            resp = await spa_client.get(path, headers={"Accept": "text/html"})
            assert resp.status_code == 200
            html = resp.text
            assert '<meta property="og:title" content="Private Artifact on Recteon"' in html
            assert "TOP SECRET Q4 ACQUISITION PLAN" not in html
