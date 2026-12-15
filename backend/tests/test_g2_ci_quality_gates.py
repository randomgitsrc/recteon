"""G2-C5 & G2-C5.1 contract tests: CI Quality Gates, Forge Delivery Gates, and Stale Branch Cleanup."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_PKG = REPO_ROOT / "frontend" / "package.json"
FRONTEND_LOCK = REPO_ROOT / "frontend" / "package-lock.json"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
AUTO_PR_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "auto-pr.yml"
PLAYBOOK_MD = REPO_ROOT / ".agents" / "PLAYBOOK.md"
AGENTS_MD = REPO_ROOT / "AGENTS.md"


def _find_ruff() -> str | None:
    venv_ruff = REPO_ROOT / ".venv" / "bin" / "ruff"
    if venv_ruff.exists():
        return str(venv_ruff)
    return shutil.which("ruff")


# contract: G2-C5
# contract: G2-C5.1
class TestG2C5CiQualityGates:
    """Verify frontend test:unit, backend ruff 0 warnings, Forge CI/Auto-PR delivery gates, and doc hygiene."""

    def test_frontend_package_json_moves_test_utils_and_defines_non_watch_unit_script(self) -> None:
        pkg = json.loads(FRONTEND_PKG.read_text(encoding="utf-8"))
        deps = pkg.get("dependencies", {})
        dev_deps = pkg.get("devDependencies", {})
        scripts = pkg.get("scripts", {})

        assert "@vue/test-utils" not in deps, "@vue/test-utils must not be in runtime dependencies"
        assert "@vue/test-utils" in dev_deps, "@vue/test-utils must be in devDependencies"

        test_unit = scripts.get("test:unit", "")
        assert "vitest run" in test_unit, (
            f"frontend/package.json scripts.test:unit must run Vitest in non-watch mode, got {test_unit!r}"
        )

    def test_frontend_package_lock_syncs_test_utils_to_dev_dependencies(self) -> None:
        lock = json.loads(FRONTEND_LOCK.read_text(encoding="utf-8"))
        root_pkg = lock.get("packages", {}).get("", {})
        assert "@vue/test-utils" not in root_pkg.get("dependencies", {})
        assert "@vue/test-utils" in root_pkg.get("devDependencies", {})

    def test_ci_workflow_enforces_frontend_vitest_and_backend_ruff(self) -> None:
        raw = CI_WORKFLOW.read_text(encoding="utf-8")
        workflow = yaml.safe_load(raw)
        jobs = workflow.get("jobs", {})

        backend_steps = jobs.get("backend-test", {}).get("steps", [])
        backend_runs = "\n".join(str(s.get("run", "")) for s in backend_steps)
        assert "ruff check recteon tests" in backend_runs, (
            "ci.yml backend-test job must enforce `ruff check recteon tests`"
        )

        frontend_steps = jobs.get("frontend-build", {}).get("steps", [])
        frontend_runs = "\n".join(str(s.get("run", "")) for s in frontend_steps)
        assert ("npm run test:unit" in frontend_runs) or ("vitest run" in frontend_runs), (
            "ci.yml frontend-build job must run non-watch Vitest unit tests"
        )

    def test_g2_c5_1_ci_workflow_enforces_forge_release_history_and_cloud_stack_gates(
        self,
    ) -> None:
        workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
        jobs = workflow.get("jobs", {})

        proto_steps = jobs.get("protocol-gate", {}).get("steps", [])
        proto_runs = "\n".join(str(s.get("run", "")) for s in proto_steps)
        assert "proto.py check --require-release" in proto_runs
        assert "proto.py verify-history --base-ref HEAD^1 --head-ref HEAD^2" in proto_runs

        cloud_job = jobs.get("cloud-stack-verify", {})
        assert cloud_job.get("name") == "Cloud Stack & Docker Build"
        cloud_runs = "\n".join(str(s.get("run", "")) for s in cloud_job.get("steps", []))
        assert "scripts/verify-cloud-stack.sh" in cloud_runs

    def test_g2_c5_1_auto_pr_serializes_merges_and_verifies_named_jobs_and_parents(
        self,
    ) -> None:
        raw = AUTO_PR_WORKFLOW.read_text(encoding="utf-8")
        workflow = yaml.safe_load(raw)

        concurrency = workflow.get("concurrency", {})
        assert concurrency.get("group") == "auto-pr-merge-main"
        assert concurrency.get("cancel-in-progress") is False

        for required_job in (
            "Forge Protocol Gate",
            "Backend Tests (pytest)",
            "Frontend Build & Type Check",
            "MCP Server Tests (vitest)",
            "Doc & Version Consistency",
            "Cloud Stack & Docker Build",
            "Playwright E2E",
        ):
            assert required_job in raw, f"auto-pr.yml missing required job check: {required_job}"

        assert "headRefOid" in raw and "baseRefName" in raw
        assert ".parents" in raw and "index($sha) != null" in raw

    def test_g2_c5_1_playbook_and_agents_have_no_stale_branch_or_ci_instructions(
        self,
    ) -> None:
        config = json.loads((REPO_ROOT / ".agents" / "config.json").read_text(encoding="utf-8"))
        integration_branch = config.get("integration_branch", "dev/auto-dev")
        stale_branch = "dev/auto-forge" if integration_branch == "dev/auto-dev" else "dev/auto-dev"
        for doc in (PLAYBOOK_MD, AGENTS_MD):
            text = doc.read_text(encoding="utf-8")
            assert stale_branch not in text, f"Stale {stale_branch} reference found in {doc.name}"
            assert integration_branch in text, f"Expected {integration_branch} in {doc.name}"
        agents_text = AGENTS_MD.read_text(encoding="utf-8")
        assert "ruff 不在 CI" not in agents_text

    def test_backend_ruff_check_passes_with_zero_warnings(self) -> None:
        ruff_bin = _find_ruff()
        assert ruff_bin is not None, "ruff executable must be installed to verify G2-C5"
        proc = subprocess.run(
            [ruff_bin, "check", "recteon", "tests"],
            cwd=str(BACKEND_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, (
            f"Expected zero ruff warnings in backend (exit={proc.returncode}):\n"
            f"{proc.stdout}\n{proc.stderr}"
        )
