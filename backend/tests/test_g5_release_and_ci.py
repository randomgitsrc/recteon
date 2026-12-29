# @contract: G5-C4
"""Contract tests for G5-C4: Recteon v0.1.4 version alignment, CHANGELOG, and GitHub Release workflow."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_g5_c4_versions_and_changelog():
    versions = json.loads((REPO_ROOT / "VERSIONS.json").read_text(encoding="utf-8"))
    assert tuple(int(x) for x in versions["recteon"].split("-", 1)[0].split(".")) >= (0, 1, 5)
    assert tuple(int(x) for x in versions["mcp_server"].split("-", 1)[0].split(".")) >= (0, 1, 2)

    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [0.1.5]" in changelog


def test_g5_c4_publish_workflow_has_github_release_job():
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8"))
    jobs = workflow.get("jobs", {})
    assert "github-release" in jobs
    gh_job = jobs["github-release"]
    needs = gh_job.get("needs", [])
    if isinstance(needs, str):
        needs = [needs]
    assert "publish" in needs
    perms = gh_job.get("permissions", {})
    assert perms.get("contents") == "write"
