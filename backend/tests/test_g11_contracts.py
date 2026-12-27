"""Executable contract tests for Goal G11 criteria C4, C5, and C6."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


# contract: G11-C4
def test_g11_c4_cloud_compose_requires_explicit_image_tag() -> None:
    compose = (REPO_ROOT / "deploy" / "docker-compose.cloud.yml").read_text(encoding="utf-8")
    assert "${RECTEON_IMAGE_TAG:?" in compose, (
        "docker-compose.cloud.yml must fail fast when RECTEON_IMAGE_TAG is unset"
    )
    assert "${MCP_IMAGE_TAG:?" in compose, (
        "docker-compose.cloud.yml must fail fast when MCP_IMAGE_TAG is unset"
    )
    assert ":-0.1.1" not in compose, (
        "docker-compose.cloud.yml must not fall back to a stale hardcoded tag (:-0.1.1)"
    )

    for rel in ("scripts/init-cloud-env.sh", "scripts/verify-cloud-stack.sh"):
        content = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "RECTEON_IMAGE_TAG" in content, f"{rel} must set or validate RECTEON_IMAGE_TAG"
        assert "MCP_IMAGE_TAG" in content, f"{rel} must set or validate MCP_IMAGE_TAG"


# contract: G11-C5
def test_g11_c5_cli_package_decomposition() -> None:
    legacy_cli = REPO_ROOT / "backend" / "recteon" / "cli.py"
    assert not legacy_cli.exists(), "Legacy monolithic backend/recteon/cli.py must be deleted"

    cli_dir = REPO_ROOT / "backend" / "recteon" / "cli"
    modules = sorted(cli_dir.glob("*.py"))
    assert len(modules) >= 5, f"Expected cohesive CLI submodules under {cli_dir}, found {modules}"
    for mod in modules:
        line_count = len(mod.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{mod.relative_to(REPO_ROOT)} has {line_count} lines (limit 800)"


# contract: G11-C5
def test_g11_c5_entry_service_facade_decomposition() -> None:
    facade = REPO_ROOT / "backend" / "recteon" / "services" / "entry_service.py"
    facade_lines = len(facade.read_text(encoding="utf-8").splitlines())
    assert facade_lines <= 100, (
        f"entry_service.py should be a thin facade (<= 100 lines), got {facade_lines}"
    )

    entry_dir = REPO_ROOT / "backend" / "recteon" / "services" / "entry"
    modules = sorted(entry_dir.glob("*.py"))
    assert len(modules) >= 4, (
        f"Expected cohesive entry service submodules under {entry_dir}, found {modules}"
    )
    for mod in modules:
        line_count = len(mod.read_text(encoding="utf-8").splitlines())
        assert line_count <= 700, f"{mod.relative_to(REPO_ROOT)} has {line_count} lines (limit 700)"


# contract: G11-C5
def test_g11_c5_entry_list_view_decomposition() -> None:
    view_path = REPO_ROOT / "frontend" / "src" / "views" / "EntryListView.vue"
    view_text = view_path.read_text(encoding="utf-8")
    view_lines = len(view_text.splitlines())
    assert view_lines <= 800, f"EntryListView.vue has {view_lines} lines (limit 800)"

    for symbol in (
        "useEntryListFilters",
        "useEntryListScroll",
        "EntryListToolbar",
        "EntryListFooter",
    ):
        assert symbol in view_text, f"EntryListView.vue must delegate to {symbol}"


def _extract_make_recipe(makefile_text: str, target: str) -> str:
    match = re.search(
        rf"^{re.escape(target)}:.*?(?=^[A-Za-z0-9_.-]+:|\Z)",
        makefile_text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"Makefile target '{target}' not found"
    return "\n".join(
        line for line in match.group(0).splitlines()[1:] if line.startswith("\t")
    )


# contract: G11-C6
def test_g11_c6_makefile_publish_targets_have_no_direct_upload() -> None:
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    for target in ("publish", "publish-test", "publish-npm"):
        recipe = _extract_make_recipe(makefile, target)
        assert "twine upload" not in recipe, f"Makefile '{target}' must not run twine upload"
        assert "npm publish" not in recipe, f"Makefile '{target}' must not run npm publish"


# contract: G11-C6
def test_g11_c6_mcp_duplicate_purify_removed() -> None:
    purify_ts = REPO_ROOT / "packages" / "mcp-server" / "src" / "lib" / "purify.ts"
    assert not purify_ts.exists(), "Duplicate MCP src/lib/purify.ts must be deleted"

    src_dir = REPO_ROOT / "packages" / "mcp-server" / "src"
    for ts_file in sorted(src_dir.rglob("*.ts")):
        content = ts_file.read_text(encoding="utf-8")
        assert "purifyContent" not in content, (
            f"{ts_file.relative_to(REPO_ROOT)} still references purifyContent"
        )


# contract: G11-C6
def test_g11_c6_backlog_anchors_versions_and_closes_6_and_53() -> None:
    backlog = (REPO_ROOT / "docs" / "roadmap" / "improvement-backlog.md").read_text(
        encoding="utf-8"
    )
    assert "VERSIONS.json" in backlog, "improvement-backlog.md must anchor versions to VERSIONS.json"

    lines = backlog.splitlines()
    row_6 = next((ln for ln in lines if ln.startswith("| 6 |")), "")
    row_53 = next((ln for ln in lines if ln.startswith("| 53 |")), "")
    assert "✅" in row_6, f"Backlog #6 should be marked completed, got: {row_6!r}"
    assert "✅" in row_53, f"Backlog #53 should be marked completed, got: {row_53!r}"


def test_csp_allows_data_uri_fonts_for_inlined_katex() -> None:
    """Vite inlines small KaTeX WOFF2 fonts as data: URIs; CSP font-src must allow data:."""
    main_src = (REPO_ROOT / "backend" / "recteon" / "main.py").read_text(encoding="utf-8")
    assert "font-src 'self' data:;" in main_src
