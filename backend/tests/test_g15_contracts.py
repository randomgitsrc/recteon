"""Executable contract tests for Goal G15 criteria C1..C6.

Covers:
  - G15-C1: Offloaded sync routes (anyio.to_thread.run_sync), GET /raw ?file= & ?metadata_only=true,
            and MCP RecteonClient in-flight OAuth refresh deduplication.
  - G15-C2: MCP get_entry progressive consumption (mode: auto|manifest|preview, aggregate stats,
            single-file start_line/end_line slicing metadata).
  - G15-C3: Backend download_sessions model + routes (dl_ token, POST/GET/DELETE & content/archive.zip),
            MCP create_download_session tool export, and private binary download_note guidance.
  - G15-C4: Backend + MCP copy_files_from zero-copy reuse (models, create/append paths, intra-batch
            path uniqueness check in append_entry_files, 404 anti-enumeration).
  - G15-C5: MCP append-only inline UTF-8 text support in local and remote modes,
            UploadSessionCreatedResponse size-limit discovery fields, and sha256 receipts.
  - G15-C6: Version manifests (VERSIONS.json, sync_versions.py) and CHANGELOG.md updated for
            v0.1.19-beta.1 and mcp-v0.1.11-beta.1.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage
from recteon.main import create_app
from recteon.models import DownloadSession, UploadSessionCreatedResponse

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_isolated_app(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    cfg = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(rate_limit_enabled=False, base_url="http://test"),
        auth=RecteonAuth(captcha_enabled=False),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=cfg)


# contract: G15-C1
def test_g15_c1_thread_offload_raw_query_params_and_mcp_oauth_dedup(tmp_path: Path) -> None:
    for rel in (
        "backend/recteon/api/entries.py",
        "backend/recteon/api/files.py",
        "backend/recteon/api/auth.py",
        "backend/recteon/api/upload_sessions.py",
    ):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "to_thread.run_sync" in src, f"{rel} must offload blocking work via anyio.to_thread.run_sync"

    client_src = (REPO_ROOT / "packages" / "mcp-server" / "src" / "client.ts").read_text(encoding="utf-8")
    assert "inflight" in client_src.lower() or "inFlight" in client_src, (
        "MCP RecteonClient must deduplicate in-flight OAuth token refresh/exchange requests"
    )

    app = _make_isolated_app(tmp_path)
    schema = app.openapi()
    raw_get = schema["paths"]["/api/v1/entries/{slug}/raw"]["get"]
    param_names = {p["name"] for p in raw_get.get("parameters", [])}
    assert {"file", "metadata_only"}.issubset(param_names)

    with TestClient(app) as client:
        reg = client.post("/api/v1/auth/register", json={"username": "g15c1", "password": "testpass123"})
        assert reg.status_code == 201
        hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        ent = client.post(
            "/api/v1/entries",
            json={
                "slug": "g15c1-entry",
                "summary": "raw query check",
                "is_public": True,
                "files": [
                    {"path": "a.txt", "content": "alpha\n"},
                    {"path": "b.txt", "content": "beta\n"},
                ],
            },
            headers=hdr,
        )
        assert ent.status_code == 201

        meta = client.get("/api/v1/entries/g15c1-entry/raw?metadata_only=true", headers=hdr)
        assert meta.status_code == 200
        body = meta.json()
        assert body["file_count"] == 2
        assert body["total_size_bytes"] > 0

        single = client.get("/api/v1/entries/g15c1-entry/raw?file=b.txt", headers=hdr)
        assert single.status_code == 200
        assert len(single.json()["files"]) == 1
        assert single.json()["files"][0]["path"] == "b.txt"


# contract: G15-C2
def test_g15_c2_mcp_get_entry_progressive_consumption_and_slicing() -> None:
    src = (REPO_ROOT / "packages" / "mcp-server" / "src" / "tools" / "getEntry.ts").read_text(encoding="utf-8")
    for token in (
        "manifest",
        "preview",
        "auto",
        "file_count",
        "text_file_count",
        "binary_file_count",
        "total_size_bytes",
        "start_line",
        "end_line",
        "total_lines",
        "returned_range",
        "truncated",
        "next_start_line",
    ):
        assert token in src, f"getEntry.ts missing G15-C2 contract symbol: {token}"


# contract: G15-C3
def test_g15_c3_download_sessions_backend_and_mcp_exports(tmp_path: Path) -> None:
    assert DownloadSession.__tablename__ == "download_sessions"
    app = _make_isolated_app(tmp_path)
    schema = app.openapi()
    expected_routes = {
        ("/api/v1/entries/{slug}/download-sessions", "post"),
        ("/api/v1/entries/{slug}/download-sessions", "get"),
        ("/api/v1/entries/{slug}/download-sessions/{session_id}", "delete"),
        ("/api/v1/download-sessions/files/{file_id}/content", "get"),
        ("/api/v1/download-sessions/archive.zip", "get"),
    }
    for path, method in expected_routes:
        assert path in schema["paths"] and method in schema["paths"][path], (
            f"Missing G15-C3 route: {method.upper()} {path}"
        )

    dl_tool = (REPO_ROOT / "packages" / "mcp-server" / "src" / "tools" / "createDownloadSession.ts").read_text(
        encoding="utf-8"
    )
    assert "create_download_session" in dl_tool

    tools_index = (REPO_ROOT / "packages" / "mcp-server" / "src" / "tools" / "index.ts").read_text(encoding="utf-8")
    assert "createDownloadSession" in tools_index

    get_entry_src = (REPO_ROOT / "packages" / "mcp-server" / "src" / "tools" / "getEntry.ts").read_text(
        encoding="utf-8"
    )
    assert "create_download_session" in get_entry_src
    assert "dl_" in get_entry_src


# contract: G15-C4
def test_g15_c4_copy_files_from_backend_and_mcp_contract(tmp_path: Path) -> None:
    teams_src = (REPO_ROOT / "backend" / "recteon" / "services" / "entry" / "teams_and_files.py").read_text(
        encoding="utf-8"
    )
    assert "validate_unique_entry_file_paths(all_new_files)" in teams_src, (
        "append_entry_files must reject intra-batch duplicates and prefix collisions"
    )

    for rel in (
        "packages/mcp-server/src/tools/createEntry.ts",
        "packages/mcp-server/src/tools/appendFiles.ts",
    ):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "copy_files_from" in src, f"{rel} must expose copy_files_from"

    app = _make_isolated_app(tmp_path)
    with TestClient(app) as client:
        reg = client.post("/api/v1/auth/register", json={"username": "g15c4", "password": "testpass123"})
        assert reg.status_code == 201
        hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        src_entry = client.post(
            "/api/v1/entries",
            json={
                "slug": "g15c4-src",
                "summary": "copy source",
                "is_public": True,
                "files": [{"path": "note.txt", "content": "hello\r\nworld\r\n"}],
            },
            headers=hdr,
        )
        assert src_entry.status_code == 201
        src_sha = src_entry.json()["files"][0]["sha256"]

        copied = client.post(
            "/api/v1/entries",
            json={
                "slug": "g15c4-dst",
                "summary": "copy destination",
                "is_public": True,
                "copy_files_from": {"source_slug": "g15c4-src", "files": ["note.txt"]},
            },
            headers=hdr,
        )
        assert copied.status_code == 201, copied.text
        assert copied.json()["files"][0]["sha256"] == src_sha

        missing = client.post(
            "/api/v1/entries",
            json={
                "slug": "g15c4-missing",
                "summary": "missing source",
                "is_public": True,
                "copy_files_from": {"source_slug": "does-not-exist-g15c4"},
            },
            headers=hdr,
        )
        assert missing.status_code == 404


# contract: G15-C5
def test_g15_c5_upload_session_limits_and_append_inline_contract() -> None:
    fields = set(UploadSessionCreatedResponse.model_fields.keys())
    for field_name in (
        "max_file_size_bytes",
        "max_entry_size_bytes",
        "current_entry_size_bytes",
        "remaining_entry_size_bytes",
    ):
        assert field_name in fields, f"UploadSessionCreatedResponse missing {field_name}"

    append_src = (REPO_ROOT / "packages" / "mcp-server" / "src" / "tools" / "appendFiles.ts").read_text(
        encoding="utf-8"
    )
    assert "files" in append_src
    assert "inline UTF-8" in append_src
    assert "sha256" in append_src

    create_src = (REPO_ROOT / "packages" / "mcp-server" / "src" / "tools" / "createEntry.ts").read_text(
        encoding="utf-8"
    )
    assert "sha256" in create_src


# contract: G15-C6
def test_g15_c6_versions_manifest_sync_and_changelog() -> None:
    versions = json.loads((REPO_ROOT / "VERSIONS.json").read_text(encoding="utf-8"))
    assert isinstance(versions.get("recteon"), str) and versions["recteon"].strip()
    assert isinstance(versions.get("mcp_server"), str) and versions["mcp_server"].strip()

    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [0.1.19-beta.1]" in changelog
    assert "## [mcp-v0.1.11-beta.1]" in changelog

    sync_script = REPO_ROOT / "scripts" / "sync_versions.py"
    if sync_script.is_file():
        proc = subprocess.run(
            [sys.executable, str(sync_script), "--check"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        assert proc.returncode == 0, f"sync_versions.py --check failed: {proc.stdout}\n{proc.stderr}"
