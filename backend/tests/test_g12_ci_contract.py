# contract: G12-C5
"""CI gate and E2E contract tests for G12-C5."""

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
E2E_SPEC = REPO_ROOT / "frontend" / "e2e" / "g12-add-files.spec.ts"


def _load_ci() -> dict:
    assert CI_WORKFLOW.exists(), f"Missing CI workflow: {CI_WORKFLOW}"
    return yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))


def _step_has_bundle_check(step: dict) -> bool:
    run = str(step.get("run", ""))
    return "check:bundle" in run or "check-bundle-budget.mjs" in run


def test_ci_frontend_build_runs_bundle_budget_gate() -> None:
    ci = _load_ci()
    steps = ci["jobs"]["frontend-build"]["steps"]
    assert any(_step_has_bundle_check(s) for s in steps), (
        "frontend-build job must run npm run check:bundle / check-bundle-budget.mjs"
    )


def test_ci_e2e_job_runs_bundle_budget_gate() -> None:
    ci = _load_ci()
    steps = ci["jobs"]["e2e"]["steps"]
    assert any(_step_has_bundle_check(s) for s in steps), (
        "e2e job must run npm run check:bundle / check-bundle-budget.mjs"
    )


def test_ci_e2e_steps_include_g12_add_files_spec() -> None:
    ci = _load_ci()
    steps = ci["jobs"]["e2e"]["steps"]

    desktop_step = next(
        (s for s in steps if s.get("name") == "Run Playwright E2E suite (Desktop Chromium, seeded)"),
        None,
    )
    mobile_step = next(
        (s for s in steps if s.get("name") == "Run Playwright E2E suite (Mobile Chrome, seeded)"),
        None,
    )

    assert desktop_step is not None, "Missing Desktop Chromium seeded E2E step"
    assert mobile_step is not None, "Missing Mobile Chrome seeded E2E step"
    assert "e2e/g12-add-files.spec.ts" in str(desktop_step.get("run", ""))
    assert "e2e/g12-add-files.spec.ts" in str(mobile_step.get("run", ""))


def test_g12_e2e_spec_contract_markers() -> None:
    assert E2E_SPEC.exists(), f"Missing E2E spec: {E2E_SPEC}"
    text = E2E_SPEC.read_text(encoding="utf-8")
    assert "contract: G12-C5" in text
    assert "action=upload" in text
    assert "sha256" in text.lower()
    assert "设计稿_验收.png" in text


def test_cloud_compose_passes_mcp_json_body_limit() -> None:
    compose_path = REPO_ROOT / "deploy" / "docker-compose.cloud.yml"
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    env_list = compose["services"]["mcp-server"]["environment"]
    assert any(str(item).startswith("MCP_JSON_BODY_LIMIT=") for item in env_list), (
        "deploy/docker-compose.cloud.yml mcp-server must pass MCP_JSON_BODY_LIMIT"
    )
