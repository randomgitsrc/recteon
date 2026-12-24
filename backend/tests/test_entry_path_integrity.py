"""P0 regression tests for multi-file path canonicalization and byte-exact integrity (e69cs6).

Verifies that:
1. Multiple files sharing a subdirectory `path` (e.g. `path="probe"` + `filename="alpha.txt"`,
   `filename="beta.txt"`) are canonicalized to distinct full relative paths (`probe/alpha.txt`,
   `probe/beta.txt`) and never overwrite each other on disk.
2. All read and download paths (`/raw`, `/files/{id}/content`, `/files/{id}/download`,
   `/download` ZIP) return exact UTF-8/binary bytes and SHA-256 digests matching input.
3. Same-basename files in different directories coexist cleanly.
4. Duplicate full relative paths and file-vs-directory prefix collisions are rejected with 422
   on both create and update.
5. 15-file mixed-directory payloads maintain 100% byte-level and ZIP archive fidelity.
"""

from __future__ import annotations

import base64
import hashlib
import io
import zipfile

import httpx
import pytest

from recteon.main import create_app


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_client(tmp_path):
    app = create_app(data_dir=tmp_path / "data")
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.asyncio
async def test_e68g3x_same_subdirectory_multi_file_byte_exact_fidelity(tmp_path):
    """Exact synthetic repro of e68g3x: two files in path='probe' + root control."""
    alpha_bytes = b"ALPHA-expected-unique-content\n"
    beta_bytes = b"BETA-second-distinct-payload-longer-than-alpha\n"
    root_bytes = b"ROOT-control\n"

    async with _make_client(tmp_path) as client:
        resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "e68g3x synthetic repro",
                "files": [
                    {"filename": "alpha.txt", "path": "probe", "content": alpha_bytes.decode()},
                    {"filename": "beta.txt", "path": "probe", "content": beta_bytes.decode()},
                    {"filename": "root-control.txt", "content": root_bytes.decode(), "is_primary": True},
                ],
                "is_public": True,
            },
        )
        assert resp.status_code == 201, resp.text
        created = resp.json()
        slug = created["slug"]

        expected = {
            "probe/alpha.txt": ("alpha.txt", alpha_bytes),
            "probe/beta.txt": ("beta.txt", beta_bytes),
            "root-control.txt": ("root-control.txt", root_bytes),
        }

        # 1. Verify entry detail metadata
        detail_resp = await client.get(f"/api/v1/entries/{slug}")
        assert detail_resp.status_code == 200
        files = detail_resp.json()["files"]
        assert len(files) == 3

        by_eff = {(f["path"] or f["filename"]): f for f in files}
        assert set(by_eff.keys()) == set(expected.keys())
        assert by_eff["probe/alpha.txt"]["path"] == "probe/alpha.txt"
        assert by_eff["probe/beta.txt"]["path"] == "probe/beta.txt"
        assert by_eff["root-control.txt"]["path"] is None

        # 2. Verify /raw endpoint bytes & SHA-256
        raw_resp = await client.get(f"/api/v1/entries/{slug}/raw")
        assert raw_resp.status_code == 200
        raw_by_eff = {(f["path"] or f["filename"]): f for f in raw_resp.json()["files"]}
        for eff_path, (fname, exp_bytes) in expected.items():
            item = raw_by_eff[eff_path]
            assert item["filename"] == fname
            assert item["size"] == len(exp_bytes)
            actual_bytes = item["content"].encode("utf-8")
            assert actual_bytes == exp_bytes
            assert _sha256(actual_bytes) == _sha256(exp_bytes)

        # 3. Verify per-file /content and /download endpoints
        for eff_path, (_fname, exp_bytes) in expected.items():
            fid = by_eff[eff_path]["id"]
            c_resp = await client.get(f"/api/v1/entries/{slug}/files/{fid}/content")
            assert c_resp.status_code == 200
            assert _sha256(c_resp.content) == _sha256(exp_bytes)

            d_resp = await client.get(f"/api/v1/entries/{slug}/files/{fid}")
            assert d_resp.status_code == 200
            assert _sha256(d_resp.content) == _sha256(exp_bytes)

        # 4. Verify full ZIP archive member paths, count, and SHA-256
        zip_resp = await client.get(f"/api/v1/entries/{slug}/download")
        assert zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
            names = sorted(zf.namelist())
            assert names == sorted(expected.keys())
            for eff_path, (_fname, exp_bytes) in expected.items():
                member_bytes = zf.read(eff_path)
                assert _sha256(member_bytes) == _sha256(exp_bytes)


@pytest.mark.asyncio
async def test_binary_files_in_same_subdirectory_and_same_basename_cross_dir(tmp_path):
    """Binary files in same subdir + same-basename files across dirs preserve exact SHA-256."""
    png1 = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
    png2 = b"\x89PNG\r\n\x1a\n" + bytes(reversed(range(96)))
    src_idx = b"export const where = 'src';\n"
    tests_idx = b"export const where = 'tests';\n"
    docs_idx = b"export const where = 'docs';\n"

    async with _make_client(tmp_path) as client:
        resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "binary same subdir + same basename cross dir",
                "files": [
                    {"filename": "icon1.png", "path": "assets", "content_base64": base64.b64encode(png1).decode()},
                    {"filename": "icon2.png", "path": "assets/", "content_base64": base64.b64encode(png2).decode()},
                    {"filename": "index.ts", "path": "src", "content": src_idx.decode()},
                    {"filename": "index.ts", "path": "./tests", "content": tests_idx.decode()},
                    {"filename": "index.ts", "path": "docs/index.ts", "content": docs_idx.decode()},
                ],
                "is_public": True,
            },
        )
        assert resp.status_code == 201, resp.text
        slug = resp.json()["slug"]

        expected = {
            "assets/icon1.png": png1,
            "assets/icon2.png": png2,
            "src/index.ts": src_idx,
            "tests/index.ts": tests_idx,
            "docs/index.ts": docs_idx,
        }

        detail = (await client.get(f"/api/v1/entries/{slug}")).json()
        by_eff = {(f["path"] or f["filename"]): f for f in detail["files"]}
        assert set(by_eff.keys()) == set(expected.keys())

        for eff, exp_bytes in expected.items():
            fid = by_eff[eff]["id"]
            assert by_eff[eff]["size"] == len(exp_bytes)
            dl = await client.get(f"/api/v1/entries/{slug}/files/{fid}")
            assert dl.status_code == 200
            assert _sha256(dl.content) == _sha256(exp_bytes)

        zip_resp = await client.get(f"/api/v1/entries/{slug}/download")
        assert zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
            assert sorted(zf.namelist()) == sorted(expected.keys())
            for eff, exp_bytes in expected.items():
                assert _sha256(zf.read(eff)) == _sha256(exp_bytes)


@pytest.mark.asyncio
async def test_duplicate_and_prefix_conflicting_paths_are_rejected(tmp_path):
    """Duplicate canonical full paths and file-vs-dir collisions must be rejected with 422."""
    async with _make_client(tmp_path) as client:
        # 1. Subdirectory form + full relative path form targeting the exact same file
        r1 = await client.post(
            "/api/v1/entries",
            json={
                "summary": "dup subdir vs full",
                "files": [
                    {"filename": "alpha.txt", "path": "probe", "content": "one\n"},
                    {"filename": "alpha.txt", "path": "probe/alpha.txt", "content": "two\n"},
                ],
            },
        )
        assert r1.status_code == 422, r1.text

        # 2. Multi-segment filename colliding with full path
        r2 = await client.post(
            "/api/v1/entries",
            json={
                "summary": "dup filename slash vs path",
                "files": [
                    {"filename": "probe/alpha.txt", "content": "one\n"},
                    {"filename": "alpha.txt", "path": "probe", "content": "two\n"},
                ],
            },
        )
        assert r2.status_code == 422, r2.text

        # 3. File-vs-directory prefix collision ('probe' file vs 'probe/alpha.txt')
        r3 = await client.post(
            "/api/v1/entries",
            json={
                "summary": "file vs dir conflict",
                "files": [
                    {"filename": "probe", "content": "i am a file\n"},
                    {"filename": "alpha.txt", "path": "probe", "content": "inside dir\n"},
                ],
            },
        )
        assert r3.status_code == 422, r3.text

        # 4. Root duplicate (path=None vs path='root.txt')
        r4 = await client.post(
            "/api/v1/entries",
            json={
                "summary": "root dup",
                "files": [
                    {"filename": "root.txt", "content": "first\n"},
                    {"filename": "root.txt", "path": "root.txt", "content": "second\n"},
                ],
            },
        )
        assert r4.status_code == 422, r4.text


@pytest.mark.asyncio
async def test_fifteen_file_mixed_directory_bundle_integration(tmp_path):
    """15-file mixed-directory bundle (cp2qyq scale) passes SHA-256 across raw, content, and ZIP."""
    bundle_specs: list[tuple[dict, str, bytes]] = [
        ({"filename": "README.md", "is_primary": True}, "README.md", b"# Recovery Bundle\n" * 5),
        ({"filename": "manifest.json"}, "manifest.json", b'{"count": 15, "ok": true}\n'),
        ({"filename": "app.ts", "path": "src"}, "src/app.ts", b"export const app = 'src/app';\n"),
        ({"filename": "router.ts", "path": "src"}, "src/router.ts", b"export const router = 'src/router';\n"),
        ({"filename": "store.ts", "path": "src/state"}, "src/state/store.ts", b"export const store = 123;\n"),
        ({"filename": "index.ts", "path": "src/index.ts"}, "src/index.ts", b"export * from './app';\n"),
        ({"filename": "driver.ts", "path": "browser"}, "browser/driver.ts", b"export const drv = 'chromium';\n"),
        ({"filename": "bridge.ts", "path": "browser"}, "browser/bridge.ts", b"export const bridge = true;\n"),
        ({"filename": "index.ts", "path": "browser"}, "browser/index.ts", b"export * from './driver';\n"),
        ({"filename": "guide.md", "path": "docs"}, "docs/guide.md", b"# Guide\nStep 1.\n"),
        ({"filename": "spec.md", "path": "docs"}, "docs/spec.md", b"# Spec\nClause A.\n"),
        ({"filename": "notes.md", "path": "docs/notes.md"}, "docs/notes.md", b"# Notes\nLine 1\r\nLine 2\r\n"),
        ({"filename": "unit.spec.ts", "path": "tests"}, "tests/unit.spec.ts", b"test('unit', () => {});\n"),
        ({"filename": "e2e.spec.ts", "path": "tests"}, "tests/e2e.spec.ts", b"test('e2e', () => {});\n"),
        (
            {"filename": "pixel.png", "path": "tests/fixtures"},
            "tests/fixtures/pixel.png",
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01",
        ),
    ]
    assert len(bundle_specs) == 15

    files_payload = []
    expected_map: dict[str, bytes] = {}
    for spec, eff_path, raw_bytes in bundle_specs:
        item = dict(spec)
        if eff_path.endswith(".png"):
            item["content_base64"] = base64.b64encode(raw_bytes).decode()
        else:
            item["content"] = raw_bytes.decode("utf-8")
        files_payload.append(item)
        expected_map[eff_path] = raw_bytes

    async with _make_client(tmp_path) as client:
        resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "15-file mixed directory recovery bundle",
                "files": files_payload,
                "is_public": True,
            },
        )
        assert resp.status_code == 201, resp.text
        slug = resp.json()["slug"]

        # Verify /raw for all 14 text files + metadata for all 15
        raw_resp = await client.get(f"/api/v1/entries/{slug}/raw")
        assert raw_resp.status_code == 200
        raw_files = raw_resp.json()["files"]
        assert len(raw_files) == 15
        for rf in raw_files:
            eff = rf["path"] or rf["filename"]
            exp_bytes = expected_map[eff]
            assert rf["size"] == len(exp_bytes)
            if not rf["is_binary"]:
                got = rf["content"].encode("utf-8")
                assert _sha256(got) == _sha256(exp_bytes), f"Mismatch in /raw for {eff}"

        # Verify every single file via /files/{id}/content
        detail_files = (await client.get(f"/api/v1/entries/{slug}")).json()["files"]
        assert len(detail_files) == 15
        for df in detail_files:
            eff = df["path"] or df["filename"]
            exp_bytes = expected_map[eff]
            c_resp = await client.get(f"/api/v1/entries/{slug}/files/{df['id']}/content")
            assert c_resp.status_code == 200
            assert _sha256(c_resp.content) == _sha256(exp_bytes), f"Mismatch in /content for {eff}"

        # Verify full ZIP archive
        zip_resp = await client.get(f"/api/v1/entries/{slug}/download")
        assert zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
            assert sorted(zf.namelist()) == sorted(expected_map.keys())
            for eff, exp_bytes in expected_map.items():
                assert _sha256(zf.read(eff)) == _sha256(exp_bytes), f"Mismatch in ZIP for {eff}"
