"""G3-C7 & G3-C8 contract tests: Playwright E2E CI gate, pre-publish-only Makefile targets, and Dependabot."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
AUTO_PR_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "auto-pr.yml"
DEPENDABOT_CONFIG = REPO_ROOT / ".github" / "dependabot.yml"
MAKEFILE = REPO_ROOT / "Makefile"
RELEASE_DOC = REPO_ROOT / "docs" / "process" / "release.md"
CHANGELOG = REPO_ROOT / "CHANGELOG.md"


def _extract_make_target_body(makefile_text: str, target_name: str) -> str:
    """Extract the recipe lines (tab-indented lines) belonging to a top-level Make target."""
    pattern = re.compile(rf"^{re.escape(target_name)}:[ \t]*(?:[^\n]*)?$", re.MULTILINE)
    match = pattern.search(makefile_text)
    assert match is not None, f"Makefile target '{target_name}:' not found"
    lines = makefile_text[match.end() :].splitlines()
    body_lines: list[str] = []
    for line in lines:
        if not line:
            if body_lines:
                break
            continue
        if line.startswith("\t"):
            body_lines.append(line)
        elif line.startswith("#"):
            if body_lines:
                break
        else:
            break
    assert body_lines, f"Makefile target '{target_name}:' has an empty recipe"
    return "\n".join(body_lines)


# contract: G3-C7
class TestG3C7PlaywrightE2eCiGate:
    """Verify ci.yml defines a deterministic headless Playwright E2E job wired into auto-pr.yml."""

    def test_ci_workflow_defines_deterministic_playwright_e2e_job(self) -> None:
        workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
        jobs = workflow.get("jobs", {})

        assert "e2e" in jobs, "ci.yml must define an `e2e` job for headless Playwright E2E"
        e2e_job = jobs["e2e"]
        assert e2e_job.get("name") == "Playwright E2E"
        assert e2e_job.get("runs-on") == "ubuntu-24.04", (
            "ci.yml e2e job must pin ubuntu-24.04 so Playwright 1.60.0 installs cleanly in CI"
        )

        steps = e2e_job.get("steps", [])
        uses_list = [str(s.get("uses", "")) for s in steps]
        run_blob = "\n".join(str(s.get("run", "")) for s in steps)

        assert any("actions/setup-python" in u for u in uses_list), (
            "ci.yml e2e job must set up Python"
        )
        assert any("actions/setup-node" in u for u in uses_list), (
            "ci.yml e2e job must set up Node.js"
        )
        node_steps = [s for s in steps if "actions/setup-node" in str(s.get("uses", ""))]
        assert any(str(s.get("with", {}).get("node-version", "")) == "22" for s in node_steps), (
            "ci.yml e2e job must use Node 22"
        )
        assert ("npm run build" in run_blob or "npx vite build" in run_blob), "ci.yml e2e job must build the frontend"
        assert "playwright install --with-deps chromium" in run_blob, (
            "ci.yml e2e job must install Playwright Chromium with system dependencies"
        )
        install_pw_steps = [s for s in steps if s.get("name") == "Install Playwright Chromium"]
        assert install_pw_steps, "ci.yml e2e job must have an 'Install Playwright Chromium' step"
        assert install_pw_steps[0].get("working-directory") == "frontend", (
            "Install Playwright Chromium step must set working-directory: frontend"
        )
        assert "|| npx playwright install chromium" in str(install_pw_steps[0].get("run", "")), (
            "Install Playwright Chromium step must fall back cleanly to `npx playwright install chromium`"
        )
        assert "scripts/run-e2e-tests.sh" in run_blob, (
            "ci.yml e2e job must invoke the unified scripts/run-e2e-tests.sh runner"
        )
        for spec in (
            "g3-keyboard-and-http-auth.spec.ts",
            "debug-server.spec.ts",
            "t084-scroll-architecture.spec.ts",
            "t022-diagram-refactor.spec.ts",
            "verify-mermaid.spec.ts",
        ):
            assert spec in run_blob, f"ci.yml e2e job must run repaired spec {spec}"

        upload_steps = [
            s for s in steps if "actions/upload-artifact" in str(s.get("uses", ""))
        ]
        assert upload_steps, "ci.yml e2e job must upload Playwright report/traces on failure"
        assert any("failure()" in str(s.get("if", "")) for s in upload_steps), (
            "Playwright report/trace artifact upload must trigger on failure()"
        )

    def test_auto_pr_requires_playwright_e2e_before_and_after_merge(self) -> None:
        raw = AUTO_PR_WORKFLOW.read_text(encoding="utf-8")
        yaml.safe_load(raw)

        occurrences = raw.count('"Playwright E2E"')
        assert occurrences >= 2, (
            "auto-pr.yml must require 'Playwright E2E' in both pre-merge push CI and "
            f"post-merge main CI checks (found {occurrences} occurrences)"
        )


# contract: G3-C8
class TestG3C8ReleaseGovernanceAndDependabot:
    """Verify Makefile publish targets are pre-publish-only, Dependabot is configured, and docs are synced."""

    def test_makefile_publish_is_pre_publish_verification_only(self) -> None:
        text = MAKEFILE.read_text(encoding="utf-8")
        recipe = _extract_make_target_body(text, "publish")

        assert "twine upload" not in recipe, (
            "Makefile `publish` target must NEVER invoke `twine upload`"
        )
        assert "FORCE_LOCAL_PUBLISH" not in recipe, (
            "Makefile `publish` target must not retain a local upload bypass"
        )
        assert "twine check dist/*" in recipe, (
            "Makefile `publish` target must run `twine check dist/*` for pre-publish verification"
        )
        assert "git tag vX.Y.Z && git push origin vX.Y.Z" in recipe, (
            "Makefile `publish` target must direct maintainers to tag-driven CI OIDC release"
        )

    def test_makefile_publish_npm_is_pre_publish_verification_only(self) -> None:
        text = MAKEFILE.read_text(encoding="utf-8")
        recipe = _extract_make_target_body(text, "publish-npm")

        assert "npm publish" not in recipe, (
            "Makefile `publish-npm` target must NEVER invoke `npm publish`"
        )
        assert "FORCE_LOCAL_PUBLISH" not in recipe, (
            "Makefile `publish-npm` target must not retain a local upload bypass"
        )
        assert "npm pack --dry-run" in recipe, (
            "Makefile `publish-npm` target must run `npm pack --dry-run`"
        )
        assert "git tag mcp-vX.Y.Z && git push origin mcp-vX.Y.Z" in recipe, (
            "Makefile `publish-npm` target must direct maintainers to tag-driven CI release"
        )

    def test_makefile_has_zero_direct_upload_commands_anywhere(self) -> None:
        text = MAKEFILE.read_text(encoding="utf-8")
        publish_test_recipe = _extract_make_target_body(text, "publish-test")
        assert "twine upload" not in publish_test_recipe, (
            "Makefile `publish-test` target must NEVER invoke `twine upload`"
        )

        offending_lines: list[str] = []
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not line.startswith("	"):
                continue
            stripped = line.lstrip("	 @-+")
            if stripped.startswith("#"):
                continue
            if re.search(r"\btwine\s+upload\b|\bnpm\s+publish\b", stripped):
                offending_lines.append(f"L{lineno}: {line.strip()}")

        assert not offending_lines, (
            "Makefile must contain ZERO `twine upload` or `npm publish` executable recipe lines; "
            f"found: {offending_lines}"
        )

    def test_makefile_echo_lines_have_no_unescaped_backticks_in_double_quotes(self) -> None:
        text = MAKEFILE.read_text(encoding="utf-8")
        double_quoted_echo = re.compile(r'@?echo\s+"((?:[^"\\]|\\.)*)"')
        unescaped_backtick = re.compile(r"(?<!\\)`")

        offending_lines: list[str] = []
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not line.startswith("	"):
                continue
            for match in double_quoted_echo.finditer(line):
                quoted_body = match.group(1)
                if unescaped_backtick.search(quoted_body):
                    offending_lines.append(f"L{lineno}: {line.strip()}")

        assert not offending_lines, (
            'Makefile must contain ZERO double-quoted `@echo "..."` lines with unescaped '
            f"backticks (shell command substitution hazard); found: {offending_lines}"
        )

    def test_dependabot_config_covers_pip_npm_and_github_actions(self) -> None:
        assert DEPENDABOT_CONFIG.exists(), ".github/dependabot.yml must exist"
        config = yaml.safe_load(DEPENDABOT_CONFIG.read_text(encoding="utf-8"))

        assert config.get("version") == 2, ".github/dependabot.yml must declare version: 2"
        updates = config.get("updates", [])
        assert isinstance(updates, list) and len(updates) >= 4

        by_key = {(u.get("package-ecosystem"), u.get("directory")): u for u in updates}
        expected_targets = [
            ("pip", "/backend"),
            ("npm", "/frontend"),
            ("npm", "/packages/mcp-server"),
            ("github-actions", "/"),
        ]
        for key in expected_targets:
            assert key in by_key, f".github/dependabot.yml missing ecosystem/directory {key}"
            entry = by_key[key]
            assert entry.get("schedule", {}).get("interval") == "weekly", (
                f"Dependabot target {key} must use a weekly schedule"
            )
            pr_limit = entry.get("open-pull-requests-limit")
            assert isinstance(pr_limit, int) and 1 <= pr_limit <= 10, (
                f"Dependabot target {key} must set a sensible open-pull-requests-limit, got {pr_limit!r}"
            )

    def test_release_doc_and_changelog_reflect_oidc_release_and_dependabot(self) -> None:
        release_text = RELEASE_DOC.read_text(encoding="utf-8")
        assert "make publish" in release_text and "make publish-npm" in release_text
        assert "twine check dist/*" in release_text
        assert "npm pack --dry-run" in release_text
        assert "OIDC" in release_text
        assert ".github/dependabot.yml" in release_text

        changelog_text = CHANGELOG.read_text(encoding="utf-8")
        assert "## [Unreleased]" in changelog_text
        # G3 entries live in [Unreleased] before release and under [0.1.0] once archived.
        recent_section = changelog_text.split("## [mcp-v0.1.0]", 1)[0]
        assert "Playwright E2E" in recent_section
        assert "dependabot.yml" in recent_section
        assert "make publish" in recent_section
