"""G2-C5 contract tests: CI Quality Gates (frontend Vitest unit tests + zero-warning backend ruff)."""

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


def _find_ruff() -> str | None:
    venv_ruff = REPO_ROOT / ".venv" / "bin" / "ruff"
    if venv_ruff.exists():
        return str(venv_ruff)
    return shutil.which("ruff")


# contract: G2-C5
class TestG2C5CiQualityGates:
    """Verify frontend test:unit + @vue/test-utils placement, backend ruff 0 warnings, and CI wiring."""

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
