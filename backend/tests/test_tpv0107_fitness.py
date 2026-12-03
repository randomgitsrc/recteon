"""TPV0107 P3 TDD tests — Architecture Fitness & Spec Invariants (b3).

Covers BDD-3, BDD-26, BDD-32, BDD-43 and P2-design §6 #1-3, #11, #12, #12d, #19.
Uses importlib.util.find_spec so every test produces pure AssertionError red-light
failures prior to P4 implementation.

[PROD_NOT_TOUCHED] — static source inspection + in-memory spec verification.
"""

from __future__ import annotations

import importlib
import importlib.util
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_PKG = REPO_ROOT / "backend" / "recteon"
P2_DESIGN_PATH = (
    REPO_ROOT
    / "agate-workspace"
    / "tasks"
    / "TPV0107-unified-auth-mcp-authorization"
    / "P2-design.md"
)


def _find_spec_safe(module_path: str):
    parts = module_path.split(".")
    for idx in range(1, len(parts)):
        if importlib.util.find_spec(".".join(parts[:idx])) is None:
            return None
    return importlib.util.find_spec(module_path)


def _require_attr(module_path: str, attr: str):
    spec = _find_spec_safe(module_path)
    assert spec is not None, f"missing module: {module_path}"
    mod = importlib.import_module(module_path)
    assert hasattr(mod, attr), f"missing symbol: {module_path}.{attr}"
    return getattr(mod, attr)


def _count_def(func_name: str) -> tuple[int, list[str]]:
    pattern = re.compile(rf"^\s*(?:async\s+)?def\s+{re.escape(func_name)}\s*\(", re.MULTILINE)
    hits: list[str] = []
    for py_file in sorted(BACKEND_PKG.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        text = py_file.read_text(encoding="utf-8")
        matches = pattern.findall(text)
        for _ in matches:
            hits.append(str(py_file.relative_to(BACKEND_PKG)))
    return len(hits), hits


def _load_authz_spec() -> dict:
    assert P2_DESIGN_PATH.is_file(), f"missing P2-design.md: {P2_DESIGN_PATH}"
    text = P2_DESIGN_PATH.read_text(encoding="utf-8")
    m = re.search(
        r"<!-- AUTHZ-SPEC-BEGIN -->\s*```yaml\n(.*?)\n```\s*<!-- AUTHZ-SPEC-END -->",
        text,
        re.DOTALL,
    )
    assert m is not None, "missing <AUTHZ-SPEC> block in P2-design.md"
    return yaml.safe_load(m.group(1))


def test_bdd_26_auth_py_isolated_from_oauth_and_uses_classify():
    """BDD-26: auth.py delegates typing to security/credential.py and has zero AS/OAuth code."""
    _require_attr("recteon.security.credential", "classify")
    auth_text = (BACKEND_PKG / "auth.py").read_text(encoding="utf-8")
    assert "classify" in auth_text, "auth.py must delegate to credential.classify"
    assert not re.search(r"oauth|grant|authorization_server", auth_text, re.IGNORECASE), (
        "auth.py must remain isolated from OAuth/AS/grant logic"
    )


def test_bdd_3_l4_decide_unique_and_scattered_checks_removed():
    """BDD-3: decide() is uniquely defined and scattered L4 patterns are zero in recteon/."""
    _require_attr("recteon.security.access_decision", "decide")
    count, files = _count_def("decide")
    assert count == 1, f"expected 1 def decide, got {count}: {files}"
    assert files == ["security/access_decision.py"]

    scattered = re.compile(r"is_public\s+or\s+is_admin|not\s+entry\.is_public\s+and\s+not\s+is_admin")
    hits: list[str] = []
    for py_file in sorted(BACKEND_PKG.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        text = py_file.read_text(encoding="utf-8")
        if scattered.search(text):
            hits.append(str(py_file.relative_to(BACKEND_PKG)))
    assert hits == [], f"scattered L4 checks still exist in: {hits}"


def test_bdd_3_classify_unique_and_looks_like_jwt_removed():
    """BDD-3: classify() is uniquely defined and _looks_like_jwt is completely removed."""
    _require_attr("recteon.security.credential", "classify")
    count, files = _count_def("classify")
    assert count == 1, f"expected 1 def classify, got {count}: {files}"
    assert files == ["security/credential.py"]

    legacy_hits: list[str] = []
    for py_file in sorted(BACKEND_PKG.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        if "_looks_like_jwt" in py_file.read_text(encoding="utf-8"):
            legacy_hits.append(str(py_file.relative_to(BACKEND_PKG)))
    assert legacy_hits == [], f"_looks_like_jwt still referenced in: {legacy_hits}"


def test_bdd_32_resource_policy_zero_is_admin_and_user_permission_unique():
    """BDD-32: resource_policy.py has zero is_admin; user_permission() is defined exactly once."""
    _require_attr("recteon.security.resource_policy", "resource_policy")
    _require_attr("recteon.security.user_permission", "user_permission")

    rp_text = (BACKEND_PKG / "security" / "resource_policy.py").read_text(encoding="utf-8")
    assert "is_admin" not in rp_text, "L4 resource_policy.py must not reference is_admin"

    count, files = _count_def("user_permission")
    assert count == 1, f"expected 1 def user_permission, got {count}: {files}"
    assert files == ["security/user_permission.py"]


def test_bdd_3_security_invariants_and_zero_expired_status():
    """BDD-3 / X1 / X2: security/ has zero 'expired' entry status; USER_ACTIONS & ACTION_TO_SCOPE match SPEC."""
    user_actions = _require_attr("recteon.security.user_permission", "USER_ACTIONS")
    action_to_scope = _require_attr("recteon.security.credential_limit", "ACTION_TO_SCOPE")
    all_scopes = _require_attr("recteon.security.credential_limit", "ALL_SCOPES")

    spec = _load_authz_spec()
    assert set(user_actions) == set(spec["actions"]["user"])
    assert set(action_to_scope.keys()) == set(spec["action_to_scope"].keys())
    assert set(all_scopes) == set(spec["scope_set"])
    # Invariants I-A, I-B, I-C
    assert set(user_actions) == set(action_to_scope.keys()) | set(
        spec["actions"]["account_only_no_scope"]
    )
    assert {v for v in action_to_scope.values() if v is not None} == set(all_scopes)
    assert set(spec["actions"]["anonymous_base"]) <= set(user_actions)

    security_dir = BACKEND_PKG / "security"
    for py_file in sorted(security_dir.glob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        assert not re.search(r"""['"]expired['"]""", text), (
            f"invalid 'expired' EntryStatus reference in {py_file.name}"
        )


def test_bdd_43_frontend_routes_contains_settings_and_oauth_authorize():
    """BDD-43: FRONTEND_ROUTES includes both 'settings' and 'oauth/authorize'."""
    from recteon.main import FRONTEND_ROUTES

    assert "settings" in FRONTEND_ROUTES, "FRONTEND_ROUTES missing 'settings'"
    assert "oauth/authorize" in FRONTEND_ROUTES, "FRONTEND_ROUTES missing 'oauth/authorize'"
    expected = frozenset(
        {"", "explore", "login", "settings", "settings/apikeys", "oauth/authorize"}
    )
    assert expected == FRONTEND_ROUTES
