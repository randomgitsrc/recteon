"""TPV0104 — 后端文件列表顺序确定性契约（BDD-13）

判据（P1-requirements.md §3.2 BDD-13）：
  - 连续两次 `GET /api/v1/entries/{slug}` 的 `files` 顺序**逐元素相同**
  - 且等于按「`path` 非空取 `path`、否则取 `filename`」字典升序、同键按 `id` 升序
  - 素材必须使**构造序 ≠ 字典序**（seed 的 `multi-format-demo` 恰好相等 → 假 PASS）

附加（P2-design.md R1 / G3）：显式断言 **POST 序 ≠ GET 序** ——
`_create_entry` 读的是 POST 响应的 `files`（源为逐条 `session.add` 的构造序，不经 `select(File)`），
`order_by` 只作用于 GET 侧查询。若未来有人把排序也加到 POST 响应构造上，该断言会报出来。

`order_by` 是默认入口 resolver 的**前置条件**（前端「稳定排序首个」需要确定输入）。
"""

import shutil
import tempfile
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from recteon.main import create_app


@pytest.fixture(scope="function")
async def client():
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


def _sort_key(file_entry: dict) -> tuple[str, int]:
    """契约排序键：`path` 非空取 `path`、否则取 `filename`；同键按 `id` 升序。"""
    return ((file_entry.get("path") or file_entry.get("filename") or ""), file_entry["id"])


CONSTRUCTION_ORDER = ["zzz.txt", "aaa.txt", "mmm.txt"]
LEXICOGRAPHIC_ORDER = ["aaa.txt", "mmm.txt", "zzz.txt"]


async def _create_multi_file_entry(client):
    files = [{"filename": name, "content": f"content of {name}"} for name in CONSTRUCTION_ORDER]
    resp = await client.post(
        "/api/v1/entries",
        json={"summary": "tpv0104 file order", "files": files},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


class TestEntryFileOrderDeterminism:
    @pytest.mark.asyncio
    async def test_bdd_13_two_consecutive_gets_same_order(self, client):
        entry = await _create_multi_file_entry(client)
        slug = entry["slug"]

        first = await client.get(f"/api/v1/entries/{slug}")
        second = await client.get(f"/api/v1/entries/{slug}")
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text

        names_first = [f["path"] or f["filename"] for f in first.json()["files"]]
        names_second = [f["path"] or f["filename"] for f in second.json()["files"]]
        assert names_first == names_second

    @pytest.mark.asyncio
    async def test_bdd_13_get_order_is_lexicographic_not_construction_order(self, client):
        entry = await _create_multi_file_entry(client)
        slug = entry["slug"]

        resp = await client.get(f"/api/v1/entries/{slug}")
        assert resp.status_code == 200, resp.text
        got = [f["path"] or f["filename"] for f in resp.json()["files"]]

        # 构造序 zzz/aaa/mmm ≠ 字典序 aaa/mmm/zzz
        assert got == LEXICOGRAPHIC_ORDER
        assert got != CONSTRUCTION_ORDER

    @pytest.mark.asyncio
    async def test_bdd_13_order_matches_contract_sort_key(self, client):
        # 含子目录项：`path` 非空取 `path`（不是 basename）
        files = [
            {"filename": "sub.md", "path": "docs/sub.md", "content": "sub"},
            {"filename": "zzz.txt", "content": "z"},
            {"filename": "aaa.txt", "content": "a"},
        ]
        resp = await client.post(
            "/api/v1/entries", json={"summary": "tpv0104 mixed paths", "files": files}
        )
        assert resp.status_code == 201, resp.text
        slug = resp.json()["slug"]

        detail = await client.get(f"/api/v1/entries/{slug}")
        assert detail.status_code == 200, detail.text
        listed = detail.json()["files"]
        expected = sorted(listed, key=_sort_key)
        assert listed == expected

    @pytest.mark.asyncio
    async def test_bdd_13_post_order_differs_from_get_order(self, client):
        """G3：POST 返回构造序、GET 返回契约序 —— 两者不得被「顺手统一」。"""
        entry = await _create_multi_file_entry(client)
        slug = entry["slug"]

        post_order = [f["path"] or f["filename"] for f in entry["files"]]
        detail = await client.get(f"/api/v1/entries/{slug}")
        assert detail.status_code == 200, detail.text
        get_order = [f["path"] or f["filename"] for f in detail.json()["files"]]

        assert post_order == CONSTRUCTION_ORDER
        assert get_order == LEXICOGRAPHIC_ORDER
        assert post_order != get_order


# contract: G3-C4
class TestG3C4PrimaryFileSemantics:
    @pytest.mark.asyncio
    async def test_json_create_primary_path_normalization_and_persistence(self, client):
        files = [
            {"filename": "README.md", "path": "README.md", "content": "# Readme"},
            {"filename": "guide.md", "path": "docs/guide.md", "content": "# Guide"},
            {"filename": "notes.txt", "path": "notes.txt", "content": "notes"},
        ]
        resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "g3-c4 json primary_path",
                "files": files,
                "primary_path": "./docs/guide.md",
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        by_path = {f["path"]: f for f in body["files"]}
        assert by_path["docs/guide.md"]["is_primary"] is True
        assert by_path["README.md"]["is_primary"] is False
        assert by_path["notes.txt"]["is_primary"] is False

        detail = await client.get(f"/api/v1/entries/{body['slug']}")
        assert detail.status_code == 200, detail.text
        got_by_path = {f["path"]: f for f in detail.json()["files"]}
        assert got_by_path["docs/guide.md"]["is_primary"] is True
        assert got_by_path["README.md"]["is_primary"] is False

    @pytest.mark.asyncio
    async def test_json_create_leading_slash_and_per_file_is_primary(self, client):
        resp_slash = await client.post(
            "/api/v1/entries",
            json={
                "summary": "g3-c4 leading slash",
                "files": [
                    {"filename": "README.md", "content": "# R"},
                    {"filename": "main.py", "content": "print(1)"},
                ],
                "primary_path": "/main.py",
            },
        )
        assert resp_slash.status_code == 201, resp_slash.text
        primaries = [f["filename"] for f in resp_slash.json()["files"] if f["is_primary"]]
        assert primaries == ["main.py"]

        resp_flag = await client.post(
            "/api/v1/entries",
            json={
                "summary": "g3-c4 per-file is_primary",
                "files": [
                    {"filename": "README.md", "content": "# R", "is_primary": False},
                    {"filename": "spec.md", "content": "# Spec", "is_primary": True},
                ],
            },
        )
        assert resp_flag.status_code == 201, resp_flag.text
        primaries_flag = [f["filename"] for f in resp_flag.json()["files"] if f["is_primary"]]
        assert primaries_flag == ["spec.md"]

    @pytest.mark.asyncio
    async def test_enforces_at_most_one_primary_and_validates_target(self, client):
        resp_multi = await client.post(
            "/api/v1/entries",
            json={
                "summary": "g3-c4 two primaries rejected",
                "files": [
                    {"filename": "a.md", "content": "a", "is_primary": True},
                    {"filename": "b.md", "content": "b", "is_primary": True},
                ],
            },
        )
        assert resp_multi.status_code == 422, resp_multi.text

        resp_missing = await client.post(
            "/api/v1/entries",
            json={
                "summary": "g3-c4 missing primary rejected",
                "files": [{"filename": "a.md", "content": "a"}],
                "primary_path": "nonexistent.md",
            },
        )
        assert resp_missing.status_code == 422, resp_missing.text

    @pytest.mark.asyncio
    async def test_multipart_create_primary_path(self, client):
        resp = await client.post(
            "/api/v1/entries",
            data={"summary": "g3-c4 multipart primary", "primary_path": "./second.md"},
            files=[
                ("files", ("README.md", b"# Default Readme", "text/markdown")),
                ("files", ("second.md", b"# Second Primary", "text/markdown")),
            ],
        )
        assert resp.status_code == 201, resp.text
        slug = resp.json()["slug"]
        by_name = {f["filename"]: f for f in resp.json()["files"]}
        assert by_name["second.md"]["is_primary"] is True
        assert by_name["README.md"]["is_primary"] is False

        detail = await client.get(f"/api/v1/entries/{slug}")
        assert detail.status_code == 200, detail.text
        got_by_name = {f["filename"]: f for f in detail.json()["files"]}
        assert got_by_name["second.md"]["is_primary"] is True
        assert got_by_name["README.md"]["is_primary"] is False

    def test_idempotent_is_primary_migration(self, tmp_path: Path):
        import sqlite3

        from sqlalchemy import text

        from recteon.database import _run_migrations, init_db

        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                CREATE TABLE entries (
                    id INTEGER PRIMARY KEY,
                    slug VARCHAR NOT NULL UNIQUE,
                    summary VARCHAR NOT NULL,
                    status VARCHAR DEFAULT 'active',
                    tags JSON,
                    user_id VARCHAR DEFAULT 'default',
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE files (
                    id INTEGER PRIMARY KEY,
                    entry_id INTEGER NOT NULL,
                    path VARCHAR,
                    filename VARCHAR NOT NULL,
                    language VARCHAR,
                    is_binary BOOLEAN NOT NULL DEFAULT 0,
                    size INTEGER NOT NULL DEFAULT 0,
                    sha256 VARCHAR,
                    line_count INTEGER,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                "INSERT INTO entries (id, slug, summary, tags) VALUES (1, 'legacy-1', 'Legacy', '[]')"
            )
            conn.execute(
                "INSERT INTO files (id, entry_id, path, filename, is_binary, size) VALUES (1, 1, 'a.md', 'a.md', 0, 5)"
            )
            conn.commit()
        finally:
            conn.close()

        engine = init_db(db_path, run_migrations=True)
        try:
            # Second run must remain idempotent
            _run_migrations(engine)
            with engine.connect() as sa_conn:
                cols = {row[1] for row in sa_conn.execute(text("PRAGMA table_info(files)"))}
                assert "is_primary" in cols
                val = sa_conn.execute(text("SELECT is_primary FROM files WHERE id = 1")).scalar()
                assert val == 0
        finally:
            engine.dispose()

    def test_cli_create_with_primary_option(self, tmp_path: Path, monkeypatch):
        import json

        from click.testing import CliRunner

        from recteon.cli import cli

        f1 = tmp_path / "README.md"
        f2 = tmp_path / "overview.md"
        f1.write_text("# Readme", encoding="utf-8")
        f2.write_text("# Overview", encoding="utf-8")

        data_dir = tmp_path / "data"
        db_path = tmp_path / "cli.db"
        monkeypatch.setenv("RECTEON_STORAGE__DATA_DIR", str(data_dir))
        monkeypatch.setenv("RECTEON_STORAGE__DB_PATH", str(db_path))
        monkeypatch.setenv("RECTEON_REMOTE__URL", "")

        runner = CliRunner()
        res = runner.invoke(
            cli,
            [
                "create",
                str(f1),
                str(f2),
                "-s",
                "CLI primary test",
                "--primary",
                "overview.md",
                "--json-output",
            ],
        )
        assert res.exit_code == 0, res.output
        created = json.loads(res.output)
        slug = created["slug"]

        get_res = runner.invoke(cli, ["get", slug, "--json-output"])
        assert get_res.exit_code == 0, get_res.output
        fetched = json.loads(get_res.output)
        by_name = {f["filename"]: f for f in fetched["files"]}
        assert by_name["overview.md"]["is_primary"] is True
        assert by_name["README.md"]["is_primary"] is False

    def test_remote_client_parse_entry_preserves_is_primary(self):
        from recteon.client import RecteonClient, RemoteFile

        default_file = RemoteFile(1, "a.md", "a.md", "markdown", False, 10, 1)
        assert default_file.is_primary is False

        client = RecteonClient("http://localhost:8000")
        entry = client._parse_entry(
            {
                "id": 10,
                "slug": "remote-primary-test",
                "summary": "remote test",
                "status": "active",
                "tags": [],
                "files": [
                    {
                        "id": 1,
                        "path": "README.md",
                        "filename": "README.md",
                        "language": "markdown",
                        "is_binary": False,
                        "size": 12,
                        "line_count": 1,
                        "is_primary": False,
                    },
                    {
                        "id": 2,
                        "path": "docs/guide.md",
                        "filename": "guide.md",
                        "language": "markdown",
                        "is_binary": False,
                        "size": 24,
                        "line_count": 2,
                        "is_primary": True,
                    },
                    {
                        "id": 3,
                        "path": "notes.txt",
                        "filename": "notes.txt",
                        "language": "text",
                        "is_binary": False,
                        "size": 5,
                        "line_count": 1,
                    },
                ],
            }
        )
        by_name = {f.filename: f for f in entry.files}
        assert by_name["guide.md"].is_primary is True
        assert by_name["README.md"].is_primary is False
        assert by_name["notes.txt"].is_primary is False
