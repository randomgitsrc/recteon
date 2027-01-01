"""Real-artifact full-stack tests for Forge G7 (G7-C1, G7-C2, G7-C3, G7-C4).

# @contract: G7-C1
# @contract: G7-C2
# @contract: G7-C3
# @contract: G7-C4
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from recteon.cli import _read_file_entry, _scan_directory_local
from recteon.config import RecteonConfig, RecteonServer

# Valid minimal 1x1 red PNG
PNG_1X1_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_sample_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("hello.txt", "zip-inner-payload\n")
    return buf.getvalue()


async def _register_and_headers(client, username: str = "g7tester") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Password123!"},
    )
    assert resp.status_code in (200, 201), resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


class TestG7C1ByteExactFidelity:
    """@contract: G7-C1 / G7-C4 — CLI, REST, raw download, and ZIP byte-exactness."""

    def test_cli_read_file_entry_preserves_exact_bytes_across_artifact_types(self, tmp_path: Path):
        artifacts = {
            "utf8.txt": "你好 Recteon 🚀\n第二行\n".encode(),
            "crlf.txt": b"line1\r\nline2\r\nline3\r\n",
            "gbk.txt": "中文GBK编码内容\r\n".encode("gbk"),
            "non_utf8_no_nul.bin": bytes([0x80, 0xFF, 0xFE, 0xA1, 0xB2, 0xC3]),
            "pixel.png": PNG_1X1_BYTES,
            "archive.zip": _make_sample_zip_bytes(),
        }

        for name, raw in artifacts.items():
            p = tmp_path / name
            p.write_bytes(raw)
            entry = _read_file_entry(p, name)
            assert entry["path"] == name
            assert entry["filename"] == name
            if name in ("utf8.txt", "crlf.txt"):
                assert "content" in entry and "content_base64" not in entry
                assert entry["content"].encode("utf-8") == raw
            else:
                assert "content_base64" in entry and "content" not in entry
                assert base64.b64decode(entry["content_base64"]) == raw

    def test_cli_scan_directory_reports_skipped_files_to_stderr(self, tmp_path: Path, capsys):
        (tmp_path / "good.txt").write_text("ok", encoding="utf-8")
        broken = tmp_path / "broken_link.txt"
        broken.symlink_to(tmp_path / "does_not_exist.txt")

        files = _scan_directory_local(tmp_path, ignored_dirs={"node_modules", ".git"})
        assert [f["path"] for f in files] == ["good.txt"]
        captured = capsys.readouterr()
        assert "broken_link.txt" in captured.err

    @pytest.mark.asyncio
    async def test_rest_and_zip_roundtrip_sha256_exact_for_all_real_artifacts(self, client, test_config):
        headers = await _register_and_headers(client, "g7bytes")
        artifacts = {
            "utf8.txt": ("你好 Recteon 🚀\n第二行\n".encode(), False),
            "crlf.txt": (b"line1\r\nline2\r\nline3\r\n", False),
            "gbk.txt": ("中文GBK编码内容\r\n".encode("gbk"), True),
            "non_utf8_no_nul.bin": (bytes([0x80, 0xFF, 0xFE, 0xA1, 0xB2, 0xC3]), True),
            "pixel.png": (PNG_1X1_BYTES, True),
            "archive.zip": (_make_sample_zip_bytes(), True),
            "data.json": (b'{"ok": true, "cn": "\xe4\xb8\xad\xe6\x96\x87"}\n', False),
        }

        payload_files = []
        for name, (raw, is_bin) in artifacts.items():
            if is_bin:
                payload_files.append(
                    {
                        "path": name,
                        "filename": name,
                        "content_base64": base64.b64encode(raw).decode("ascii"),
                    }
                )
            else:
                payload_files.append(
                    {
                        "path": name,
                        "filename": name,
                        "content": raw.decode("utf-8"),
                    }
                )

        create_resp = await client.post(
            "/api/v1/entries",
            headers=headers,
            json={"summary": "G7 real artifacts", "is_public": True, "files": payload_files},
        )
        assert create_resp.status_code == 201, create_resp.text
        entry = create_resp.json()
        slug = entry["slug"]
        files_by_name = {f["filename"]: f for f in entry["files"]}

        # 1. Single-file raw download SHA-256 verification + charset check
        for name, (raw, _is_bin) in artifacts.items():
            fmeta = files_by_name[name]
            dl = await client.get(f"/api/v1/entries/{slug}/files/{fmeta['id']}")
            assert dl.status_code == 200
            assert _sha256(dl.content) == _sha256(raw), f"SHA-256 mismatch for {name}"
            if name in ("data.json", "utf8.txt"):
                inline = await client.get(f"/api/v1/entries/{slug}/files/{fmeta['id']}/content")
                assert inline.status_code == 200
                assert _sha256(inline.content) == _sha256(raw)
                assert "charset=utf-8" in inline.headers["content-type"].lower()

        # 2. ZIP archive download SHA-256 verification
        zip_resp = await client.get(f"/api/v1/entries/{slug}/download")
        assert zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
            assert set(zf.namelist()) == set(artifacts.keys())
            for name, (raw, _is_bin) in artifacts.items():
                assert _sha256(zf.read(name)) == _sha256(raw), f"ZIP SHA-256 mismatch for {name}"

        # 3. Missing disk file (both immutable blob and legacy path) must fail loudly (HTTP 500)
        pixel_sha = _sha256(PNG_1X1_BYTES)
        blob_matches = [p for p in test_config.data_dir.rglob(f"*{pixel_sha}*") if p.is_file()]
        for blob_path in blob_matches:
            blob_path.unlink()
        matches = list(test_config.data_dir.rglob("pixel.png"))
        assert len(matches) == 1
        matches[0].unlink()

        broken_zip = await client.get(f"/api/v1/entries/{slug}/download")
        assert broken_zip.status_code == 500


class TestG7C2MultiFileHtmlPresentation:
    """@contract: G7-C2 — Secure multi-file HTML rendering under opaque-origin sandbox."""

    @pytest.mark.asyncio
    async def test_render_endpoint_supports_esm_data_bridge_inline_style_srcset_and_nav(self, client):
        headers = await _register_and_headers(client, "g7html")
        index_html = """<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./styles/main.css">
</head>
<body>
  <div id="hero" style="background-image: url('./img/pixel.png')"></div>
  <img id="pic" srcset="./img/pixel.png 1x, ./img/pixel.png 2x">
  <a id="detail-link" href="./detail.html">Open Detail</a>
  <div id="out">loading</div>
  <script type="module" src="./js/app.js"></script>
</body>
</html>
"""
        main_css = "body { background-image: url('../img/pixel.png'); color: #111; }\n"
        app_js = (
            "import { label } from './util.js';\n"
            "const r = await fetch('./data/metrics.json');\n"
            "const d = await r.json();\n"
            "document.getElementById('out').textContent = label(d.score);\n"
        )
        util_js = "export function label(v) { return `SCORE:${v}`; }\n"
        metrics_json = json.dumps({"score": 99})
        detail_html = "<!doctype html><html><body><h1>Detail Page</h1></body></html>"
        readme_md = "# Unreferenced doc\n"

        create_resp = await client.post(
            "/api/v1/entries",
            headers=headers,
            json={
                "summary": "G7 multi-file HTML app",
                "is_public": True,
                "files": [
                    {"path": "index.html", "filename": "index.html", "content": index_html},
                    {"path": "styles/main.css", "filename": "main.css", "content": main_css},
                    {"path": "js/app.js", "filename": "app.js", "content": app_js},
                    {"path": "js/util.js", "filename": "util.js", "content": util_js},
                    {"path": "data/metrics.json", "filename": "metrics.json", "content": metrics_json},
                    {
                        "path": "img/pixel.png",
                        "filename": "pixel.png",
                        "content_base64": base64.b64encode(PNG_1X1_BYTES).decode("ascii"),
                    },
                    {"path": "detail.html", "filename": "detail.html", "content": detail_html},
                    {"path": "README.md", "filename": "README.md", "content": readme_md},
                ],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        entry = create_resp.json()
        slug = entry["slug"]
        index_file = next(f for f in entry["files"] if f["filename"] == "index.html")

        sibling_ids = ",".join(str(f["id"]) for f in entry["files"] if f["id"] != index_file["id"])
        render_resp = await client.get(
            f"/api/v1/entries/{slug}/files/{index_file['id']}/render?inject={sibling_ids}"
        )
        assert render_resp.status_code == 200
        csp = render_resp.headers.get("content-security-policy", "")
        assert "sandbox allow-scripts allow-forms" in csp
        assert "allow-same-origin" not in csp

        html = render_resp.text
        # Importmap for ES modules + transitive module rewrite
        assert '<script type="importmap">' in html
        assert "recteon-mod:js/util.js" in html
        assert "fetch('./data/metrics.json')" in html
        # Inline style url(...) and srcset inlined as data URI
        assert "background-image: url(" in html and "data:image/png;base64," in html
        assert "srcset=\"data:image/png;base64," in html
        # Virtual asset bridge includes data/metrics.json, keeps README.md as not_injectable
        assert "data/metrics.json" in html
        assert "recteon:navigate-file" in html
        # Server-trusted diagnostics: never relay inject-report from untrusted iframe postMessage
        assert "recteon:inject-report" not in html
        report_resp = await client.get(
            f"/api/v1/entries/{slug}/files/{index_file['id']}/render-report?inject={sibling_ids}"
        )
        assert report_resp.status_code == 200
        report_json = report_resp.json()
        assert report_json["requested"] == len(entry["files"]) - 1
        assert any(item["filename"] == "README.md" and item["reason"] == "not_injectable" for item in report_json["skipped"])
        assert '"README.md"' in html


class TestG7C3SelfHostedFrictionFixes:
    """@contract: G7-C3 — Wildcard bind view URL normalization & offline local /llms.txt."""

    @pytest.mark.parametrize("wildcard_host", ["0.0.0.0", "::", "[::]"])
    def test_build_view_url_normalizes_wildcard_hosts(self, wildcard_host: str):
        cfg = RecteonConfig(server=RecteonServer(host=wildcard_host, port=9090, base_url=""))
        assert cfg.build_view_url("demo99") == "http://127.0.0.1:9090/demo99"

    def test_build_view_url_respects_explicit_base_url(self):
        cfg = RecteonConfig(server=RecteonServer(host="0.0.0.0", port=9090, base_url="https://hub.example.com/"))
        assert cfg.build_view_url("demo99") == "https://hub.example.com/demo99"

    @pytest.mark.asyncio
    async def test_llms_txt_served_locally_without_external_redirect(self, client):
        resp = await client.get("/llms.txt", follow_redirects=False)
        assert resp.status_code == 200
        assert "text/plain" in resp.headers["content-type"].lower()
        assert "Recteon" in resp.text


class TestG7CloseoutReferenceGraphAndConsistency:
    """@contract: G7-C1, G7-C2 — Reference-driven auto injection, disambiguation, and CLI/FileService parity."""

    @pytest.mark.asyncio
    async def test_multi_page_auto_inject_prevents_cross_page_pollution_and_disambiguates_basenames(self, client):
        index_html = """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="./shared/theme.css">
</head>
<body>
  <a href="./pages/detail.html">Detail</a>
  <script src="./js/app.js"></script>
</body>
</html>"""
        detail_html = """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="/shared/theme.css">
  <link rel="stylesheet" href="./detail.css">
</head>
<body>
  <a href="../index.html">Home</a>
  <script src="./app.js"></script>
</body>
</html>"""

        create_resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "G7 closeout multi-dir multi-page",
                "files": [
                    {"filename": "index.html", "path": "index.html", "content": index_html},
                    {"filename": "detail.html", "path": "pages/detail.html", "content": detail_html},
                    {"filename": "theme.css", "path": "shared/theme.css", "content": ".shared-theme { color: teal; }"},
                    {"filename": "detail.css", "path": "pages/detail.css", "content": ".detail-only { background: crimson; }"},
                    {"filename": "app.js", "path": "js/app.js", "content": "window.__PAGE='ROOT_APP'; fetch(new Request('./data/metrics.json'));"},
                    {"filename": "app.js", "path": "pages/app.js", "content": "window.__PAGE='DETAIL_APP';"},
                    {"filename": "metrics.json", "path": "data/metrics.json", "content": '{"score": 99}'},
                    {"filename": "unused.css", "path": "unreferenced/unused.css", "content": ".leaked-css { display: none; }"},
                    {"filename": "unused.js", "path": "unreferenced/unused.js", "content": "window.__LEAKED = true;"},
                ],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        entry = create_resp.json()
        slug = entry["slug"]
        by_path = {(f.get("path") or f["filename"]): f for f in entry["files"]}

        # 1. index.html with ?inject=auto
        idx_resp = await client.get(f"/api/v1/entries/{slug}/files/{by_path['index.html']['id']}/render?inject=auto")
        assert idx_resp.status_code == 200
        idx_html = idx_resp.text
        assert ".shared-theme" in idx_html
        assert "ROOT_APP" in idx_html
        assert "data/metrics.json" in idx_html
        assert "WrappedRequest" in idx_html
        # Zero cross-page or unreferenced CSS/JS leakage
        assert ".detail-only" not in idx_html
        assert "DETAIL_APP" not in idx_html
        assert ".leaked-css" not in idx_html
        assert "window.__LEAKED" not in idx_html

        idx_report = await client.get(f"/api/v1/entries/{slug}/files/{by_path['index.html']['id']}/render-report?inject=auto")
        assert idx_report.status_code == 200
        assert idx_report.json()["skipped"] == []

        # 2. pages/detail.html with ?inject=auto resolves /shared/theme.css + ./detail.css + ./app.js (pages/app.js)
        det_resp = await client.get(f"/api/v1/entries/{slug}/files/{by_path['pages/detail.html']['id']}/render?inject=auto")
        assert det_resp.status_code == 200
        det_html = det_resp.text
        assert ".shared-theme" in det_html
        assert ".detail-only" in det_html
        assert "DETAIL_APP" in det_html
        assert "ROOT_APP" not in det_html
        assert ".leaked-css" not in det_html
        assert "window.__LEAKED" not in det_html
        assert f'data-recteon-nav-file-id="{by_path["index.html"]["id"]}"' in det_html

    @pytest.mark.asyncio
    async def test_unreferenced_oversized_sibling_does_not_steal_auto_budget(self, client):
        huge = "z" * (2 * 1024 * 1024 + 128)
        create_resp = await client.post(
            "/api/v1/entries",
            json={
                "summary": "G7 closeout budget isolation",
                "files": [
                    {
                        "filename": "index.html",
                        "path": "index.html",
                        "content": '<!DOCTYPE html><html><head><link rel="stylesheet" href="app.css"></head><body>ok</body></html>',
                    },
                    {"filename": "app.css", "path": "app.css", "content": ".ok { color: green; }"},
                    {"filename": "unused-huge.txt", "path": "unused-huge.txt", "content": huge},
                ],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        entry = create_resp.json()
        slug = entry["slug"]
        index_id = next(f["id"] for f in entry["files"] if f["filename"] == "index.html")

        report_resp = await client.get(f"/api/v1/entries/{slug}/files/{index_id}/render-report?inject=auto")
        assert report_resp.status_code == 200
        report = report_resp.json()
        assert report["requested"] == 1
        assert report["inlined"] == 1
        assert report["skipped"] == []

    def test_cli_and_file_service_reject_hardlinks_and_symlink_dirs_consistently(self, tmp_path, capsys):
        import os

        from recteon.cli import _scan_directory_local
        from recteon.services.file_service import scan_directory

        outside = tmp_path / "outside"
        outside.mkdir()
        outside_file = outside / "secret.txt"
        outside_file.write_text("do-not-leak", encoding="utf-8")

        bundle = tmp_path / "bundle"
        bundle.mkdir()
        (bundle / "index.html").write_text("<h1>OK</h1>", encoding="utf-8")
        (bundle / "sub").mkdir()
        (bundle / "sub" / "data.json").write_text("{}", encoding="utf-8")
        os.link(outside_file, bundle / "hardlink.txt")
        os.symlink(outside, bundle / "linked_dir", target_is_directory=True)
        os.symlink(outside_file, bundle / "linked_file.txt")

        local_skipped: list[str] = []
        local_scanned = scan_directory(bundle, [bundle], [], skipped_out=local_skipped)
        remote_scanned = _scan_directory_local(bundle, [])
        captured = capsys.readouterr()

        assert sorted((f.path or f.filename) for f in local_scanned) == ["index.html", "sub/data.json"]
        assert sorted((f.get("path") or f["filename"]) for f in remote_scanned) == ["index.html", "sub/data.json"]
        assert any("hardlink.txt" in item and "hardlink" in item for item in local_skipped)
        assert any("linked_dir" in item and "symlink" in item for item in local_skipped)
        assert any("linked_file.txt" in item and "symlink" in item for item in local_skipped)
        assert "hardlink.txt (hardlink)" in captured.err
        assert "linked_dir/ (symlink directory)" in captured.err
        assert "linked_file.txt (symlink)" in captured.err
