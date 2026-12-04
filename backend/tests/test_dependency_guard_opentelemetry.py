"""TPV0101 / T021 BDD-16 — dependency drift guard for opentelemetry-api.

The T021 incident: ``backend/pyproject.toml`` declared every dependency with a
lower bound only, so CI's ``pip install -e ".[test]"`` always took the newest
release.  ``opentelemetry-api`` 1.46.0 turned ``opentelemetry.logs.get_logger``'s
``instrumenting_library_version`` / ``logger_provider`` parameters keyword-only,
while ``fastapi`` 0.165.1 native telemetry still passes them positionally, so
*every* HTTP request raised ``TypeError`` and the whole backend suite went red.

The existing sqlmodel guard (``test_dependency_guard.py``) only asks "is there
any upper bound", which is too weak here: a bound of ``<2.0.0`` would satisfy it
while still admitting the known-broken 1.46.0.  This guard asserts the declared
specifier *excludes* every version known to break the build.

BDD-16 (i):   pyproject.toml declares opentelemetry-api with a bound that
              excludes the known-bad 1.46.0, and the installed version satisfies
              the declaration.
BDD-16 (ii):  a drifted requirement (no upper bound, or one that admits 1.46.0)
              turns the guard red instead of silently passing.
"""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import tomllib
from packaging.requirements import Requirement
from packaging.version import Version

BACKEND_DIR = Path(__file__).resolve().parents[1]
PYPROJECT_TOML = BACKEND_DIR / "pyproject.toml"

PACKAGE = "opentelemetry-api"

# Versions empirically proven to break this repo.  1.46.0 makes get_logger's
# version/provider positional arguments keyword-only; fastapi 0.165.1 calls it
# positionally, so any request raises TypeError.  Verified by installing 1.46.0
# into an isolated --target dir and raising a request through TestClient:
#   TypeError: get_logger() takes 1 positional argument but 3 positional
#   arguments (and 1 keyword-only argument) were given
KNOWN_BAD_VERSIONS = ("1.46.0",)


def _read_requirement() -> Requirement | None:
    """Parse the opentelemetry-api Requirement from backend/pyproject.toml."""
    with open(PYPROJECT_TOML, "rb") as fh:
        config = tomllib.load(fh)
    dependencies = config.get("project", {}).get("dependencies", [])
    for raw in dependencies:
        requirement = Requirement(raw)
        if requirement.name == PACKAGE:
            return requirement
    return None


def _installed_version() -> str | None:
    try:
        return version(PACKAGE)
    except PackageNotFoundError:
        return None


def _guard_failures(
    requirement: Requirement | None,
    installed: str | None,
    known_bad: tuple[str, ...] = KNOWN_BAD_VERSIONS,
) -> list[str]:
    """Return drift findings for a (requirement, installed) pair.

    Empty list means the guard passes.  Kept pure so the unit tests can feed an
    artificially drifted requirement without touching pyproject.toml.
    """
    failures: list[str] = []
    if requirement is None:
        return [f"pyproject.toml does not declare a {PACKAGE} dependency"]

    if not any(spec.operator in ("<", "<=", "==", "~=") for spec in requirement.specifier):
        failures.append(
            f"{PACKAGE} requirement {requirement} has no upper bound; "
            "a future release can silently break the build"
        )

    for bad in known_bad:
        if requirement.specifier.contains(Version(bad), prereleases=True):
            failures.append(
                f"{PACKAGE} requirement {requirement} still admits known-broken "
                f"{bad}; the bound must exclude it"
            )

    if installed is not None and not requirement.specifier.contains(
        Version(installed), prereleases=True
    ):
        failures.append(f"installed {PACKAGE} {installed} does not satisfy {requirement}")

    return failures


class TestBdd16OpenTelemetryDependencyGuard:
    def test_bdd_16_guard_exists_and_passes_on_fixed_repo(self):
        requirement = _read_requirement()
        assert requirement is not None, (
            f"backend/pyproject.toml must declare a {PACKAGE} dependency"
        )
        failures = _guard_failures(requirement, _installed_version())
        assert failures == [], "dependency drift guard failed: " + "; ".join(failures)

    def test_bdd_16_upper_bound_present(self):
        requirement = _read_requirement()
        assert requirement is not None
        assert any(
            spec.operator in ("<", "<=", "==", "~=") for spec in requirement.specifier
        ), f"{PACKAGE} must carry an upper bound, got {requirement}"

    def test_bdd_16_bound_excludes_known_broken_version(self):
        """The whole point of the pin: 1.46.0 must not be admitted."""
        requirement = _read_requirement()
        assert requirement is not None
        for bad in KNOWN_BAD_VERSIONS:
            assert not requirement.specifier.contains(Version(bad), prereleases=True), (
                f"{requirement} admits known-broken {PACKAGE} {bad}"
            )

    def test_bdd_16_unbounded_drift_turns_guard_red(self):
        """Dropping the upper bound must fail, not silently pass."""
        drifted = Requirement(f"{PACKAGE}>=1.44.0")
        failures = _guard_failures(drifted, _installed_version())
        assert failures, "guard accepted an unbounded requirement (drift not detected)"
        assert any("no upper bound" in failure for failure in failures)

    def test_bdd_16_too_wide_bound_still_turns_guard_red(self):
        """A bound that exists but admits 1.46.0 is still a drift.

        This is the case the sqlmodel-style "has any upper bound" check misses.
        """
        drifted = Requirement(f"{PACKAGE}>=1.44.0,<2.0.0")
        failures = _guard_failures(drifted, _installed_version())
        assert failures, "guard accepted <2.0.0 even though it admits 1.46.0"
        assert any("known-broken" in failure for failure in failures)
