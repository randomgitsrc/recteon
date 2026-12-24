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

        # 3. Missing disk file must fail loudly (HTTP 500) instead of silent skip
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
        assert "recteon:inject-report" in html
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
