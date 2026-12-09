"""G2-C6 & G2-C6.1 contract tests: Deterministic backend dependency locking (CI + Dockerfile) and drift guardrails."""

from __future__ import annotations

import re
from pathlib import Path

import tomllib
import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
PYPROJECT_TOML = BACKEND_DIR / "pyproject.toml"
REQUIREMENTS_LOCK = BACKEND_DIR / "requirements.lock"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DOCKERFILE = REPO_ROOT / "Dockerfile"


def _parse_lock_lines(lines: list[str]) -> tuple[dict[str, Version], list[str]]:
    """Parse lockfile lines into {canonical_name: Version} and collect format violations."""
    pinned: dict[str, Version] = {}
    errors: list[str] = []
    for lineno, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        req = Requirement(stripped)
        specs = list(req.specifier)
        if len(specs) != 1 or specs[0].operator != "==":
            errors.append(
                f"line {lineno}: {stripped!r} must use a single exact '==' pin"
            )
            continue
        key = canonicalize_name(req.name)
        if key in pinned:
            errors.append(f"line {lineno}: duplicate lock entry for {key!r}")
            continue
        pinned[key] = Version(specs[0].version)
    return pinned, errors


def _validate_lock_against_pyproject(
    pyproject_data: dict, lock_lines: list[str]
) -> list[str]:
    """Return all consistency/drift failures between pyproject.toml and requirements.lock."""
    pinned, errors = _parse_lock_lines(lock_lines)
    if not pinned:
        errors.append("requirements.lock contains no pinned packages")
        return errors

    project = pyproject_data.get("project", {})
    direct_reqs: list[Requirement] = [
        Requirement(r) for r in project.get("dependencies", [])
    ]
    for extra in ("test", "dev"):
        direct_reqs.extend(
            Requirement(r)
            for r in project.get("optional-dependencies", {}).get(extra, [])
        )

    for req in direct_reqs:
        key = canonicalize_name(req.name)
        if key not in pinned:
            errors.append(f"missing direct dependency in requirements.lock: {key}")
            continue
        ver = pinned[key]
        if not req.specifier.contains(ver, prereleases=True):
            errors.append(
                f"locked {key}=={ver} violates pyproject.toml constraint {req}"
            )
    return errors


def _validate_dockerfile_uses_lock(dockerfile_text: str) -> list[str]:
    """Verify Dockerfile installs ./backend using -c/--constraint backend/requirements.lock."""
    errors: list[str] = []
    pip_lines = [
        ln.strip()
        for ln in dockerfile_text.splitlines()
        if "pip install" in ln and not ln.strip().startswith("#")
    ]
    if not pip_lines:
        errors.append("Dockerfile contains no `pip install` instruction")
        return errors

    lock_pattern = re.compile(r"(-c|--constraint)\s+(\./)?backend/requirements\.lock\b")
    for line in pip_lines:
        if "./backend" in line and not lock_pattern.search(line):
            errors.append(
                f"Dockerfile installs ./backend without -c ./backend/requirements.lock: {line!r}"
            )
    return errors


# contract: G2-C6
# contract: G2-C6.1
class TestG2C6DependencyLock:
    """Verify deterministic backend lockfile coverage, mutation detection, and CI + Dockerfile enforcement."""

    def test_requirements_lock_exists_and_satisfies_pyproject(self) -> None:
        assert REQUIREMENTS_LOCK.exists(), "backend/requirements.lock must exist"
        pyproject_data = tomllib.loads(PYPROJECT_TOML.read_text(encoding="utf-8"))
        lock_lines = REQUIREMENTS_LOCK.read_text(encoding="utf-8").splitlines()
        failures = _validate_lock_against_pyproject(pyproject_data, lock_lines)
        assert failures == [], "lockfile validation failed: " + "; ".join(failures)

    def test_injected_lock_drift_turns_guard_red(self) -> None:
        pyproject_data = tomllib.loads(PYPROJECT_TOML.read_text(encoding="utf-8"))
        base_lines = REQUIREMENTS_LOCK.read_text(encoding="utf-8").splitlines()

        # 1. Dropping a direct dependency must fail
        dropped = [ln for ln in base_lines if not ln.startswith("fastapi==")]
        failures_drop = _validate_lock_against_pyproject(pyproject_data, dropped)
        assert any("fastapi" in f for f in failures_drop)

        # 2. Replacing exact pin with unbounded range must fail
        unbounded = [
            "fastapi>=0.109.0" if ln.startswith("fastapi==") else ln
            for ln in base_lines
        ]
        failures_unbounded = _validate_lock_against_pyproject(pyproject_data, unbounded)
        assert any("exact '==' pin" in f for f in failures_unbounded)

        # 3. Pinning known-broken opentelemetry-api==1.46.0 must fail
        bad_otel = [
            "opentelemetry-api==1.46.0" if ln.startswith("opentelemetry-api==") else ln
            for ln in base_lines
        ]
        failures_bad = _validate_lock_against_pyproject(pyproject_data, bad_otel)
        assert any("opentelemetry-api" in f for f in failures_bad)

    def test_ci_workflow_enforces_requirements_lock_constraints(self) -> None:
        workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
        backend_steps = workflow.get("jobs", {}).get("backend-test", {}).get("steps", [])

        setup_step = next(
            (s for s in backend_steps if str(s.get("uses", "")).startswith("actions/setup-python")),
            {},
        )
        cache_path = str(setup_step.get("with", {}).get("cache-dependency-path", ""))
        assert "backend/requirements.lock" in cache_path, (
            "ci.yml setup-python cache-dependency-path must include backend/requirements.lock"
        )

        backend_runs = "\n".join(str(s.get("run", "")) for s in backend_steps)
        assert (
            "-c requirements.lock" in backend_runs
            or "--constraint requirements.lock" in backend_runs
        ), "ci.yml backend-test must install dependencies with `-c requirements.lock`"

    def test_g2_c6_1_dockerfile_enforces_requirements_lock_and_rejects_unconstrained_install(
        self,
    ) -> None:
        dockerfile_text = DOCKERFILE.read_text(encoding="utf-8")
        failures = _validate_dockerfile_uses_lock(dockerfile_text)
        assert failures == [], "Dockerfile lockfile guard failed: " + "; ".join(failures)

        # Mutation check: removing the constraint flag must turn the guard red
        mutated = dockerfile_text.replace("-c ./backend/requirements.lock ", "")
        assert mutated != dockerfile_text
        mutated_failures = _validate_dockerfile_uses_lock(mutated)
        assert mutated_failures, "Expected unconstrained Dockerfile pip install to fail lock guard"
