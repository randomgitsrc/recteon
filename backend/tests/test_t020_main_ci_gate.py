"""T020 BDD tests: post-merge CI gate on `main`.

The gap: `auto-pr.yml` merges with `secrets.GITHUB_TOKEN`, and GitHub suppresses the
`push` event that such a merge creates on `main`. So a merged PR never gets its own CI
run on `main`, and the last real `main` run can stay red forever while every PR looks
green. These guards pin the two halves of the fix: `main` CI must be dispatchable, and
`auto-pr` must dispatch it and refuse to report success unless that run is green.
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
AUTO_PR_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "auto-pr.yml"

DISPATCH_CMD = 'gh workflow run ci.yml --repo "${{ github.repository }}" --ref main'


def _triggers(workflow: dict) -> dict:
    triggers = workflow.get("on")
    if triggers is None:
        triggers = workflow.get(True)
    assert isinstance(triggers, dict), "workflow triggers must be a mapping"
    return triggers


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestT020MainCiGate:
    """BDD verification for T020 (post-merge CI gate on main)."""

    def test_bdd_1_ci_workflow_is_dispatchable(self):
        """Given ci.yml, Then it accepts workflow_dispatch and push (without redundant
        pull_request triggers that produce github-actions[bot] action_required/jobs=0 noise),
        keeps the `.agents/**` path ignore, and uses cancel-in-progress concurrency."""
        workflow = yaml.safe_load(_read(CI_WORKFLOW))
        triggers = _triggers(workflow)

        assert "workflow_dispatch" in triggers, (
            "ci.yml must accept workflow_dispatch: GITHUB_TOKEN merges suppress the main "
            "push event, so main can only be verified by an explicit dispatch"
        )
        assert "push" in triggers
        assert "pull_request" not in triggers
        assert ".agents/lock.json" in triggers["push"]["paths-ignore"]
        assert workflow["concurrency"]["cancel-in-progress"] is True

    def test_bdd_2_auto_pr_verifies_main_after_merge(self):
        """Given auto-pr.yml, When a PR is merged, Then the workflow dispatches ci.yml on main,
        targets the merge commit, and fails when that run is not successful."""
        raw = _read(AUTO_PR_WORKFLOW)
        yaml.safe_load(raw)

        assert DISPATCH_CMD in raw, "auto-pr must dispatch ci.yml on main after merging"
        assert raw.index("gh pr merge") < raw.index(DISPATCH_CMD), (
            "the main dispatch must happen after the merge, otherwise there is no merge commit to verify"
        )

        merge_sha_lookup = raw[: raw.index(DISPATCH_CMD)]
        assert "--json mergeCommit" in merge_sha_lookup, (
            "the gate must read the merge commit from the PR, not reuse the PR head SHA"
        )
        assert ".mergeCommit.oid" in merge_sha_lookup, (
            "the looked-up mergeCommit field must actually be dereferenced, otherwise the SHA is empty"
        )

        post_merge = raw[raw.index(DISPATCH_CMD) :]
        assert "--commit \"$MERGE_SHA\"" in post_merge, (
            "the main run must be selected by the merge commit, not by branch name"
        )
        assert "--event workflow_dispatch" in post_merge, (
            "the gate must look at the dispatched main run, not at recycled push/PR runs"
        )
        assert 'if [ "$CONCLUSION" != "success" ]' in post_merge, (
            "a red main run must fail the workflow instead of being reported as a successful merge"
        )
        red_branch = post_merge[post_merge.index('if [ "$CONCLUSION" != "success" ]') :]
        assert "exit 1" in red_branch.split("fi")[0], (
            "the non-success branch must exit non-zero, otherwise a red main still reports a green merge"
        )

        between = raw[raw.index("gh pr merge") : raw.index(DISPATCH_CMD)]
        assert "- name:" in between, (
            "the dispatch must live in its own step: the merge step ends with `exit 0`, so anything "
            "appended to that same run block would never execute"
        )

        before_dispatch = raw[: raw.index(DISPATCH_CMD)]
        empty_sha_guard = before_dispatch[before_dispatch.index("MERGE_SHA=") :]
        assert '-z "$MERGE_SHA"' in empty_sha_guard, (
            "the merge commit lookup must be checked for emptiness: `--jq '.mergeCommit.oid // empty'` "
            "yields an empty string when the field is missing"
        )
        assert "exit 1" in empty_sha_guard.split("fi")[0], (
            "an empty merge SHA must abort instead of dispatching a run that cannot be attributed to "
            "this merge"
        )

    def test_bdd_4_dispatch_names_its_repo_explicitly(self):
        """Given auto-pr.yml, Then every `gh` call that needs a repo names it explicitly.

        The job never checks out the repository, so `gh` cannot infer the repo from a git
        remote. `gh workflow run ci.yml --ref main` failed with
        `fatal: not a git repository (or any of the parent directories): .git` and killed the
        whole post-merge gate (observed on run 47427786518, PR #5) — the merge had already
        landed, so the workflow reported a red run for a successful merge.
        """
        raw = _read(AUTO_PR_WORKFLOW)

        assert not any(step.get("uses") for step in yaml.safe_load(raw)["jobs"]["auto-pr"]["steps"]), (
            "auto-pr has no checkout step, which is exactly why every gh call must pass --repo"
        )

        gh_calls = [
            line.strip()
            for line in raw.splitlines()
            if "gh " in line and not line.strip().startswith("#")
        ]
        assert gh_calls, "expected the workflow to invoke gh at all"

        missing = [call for call in gh_calls if "--repo" not in call]
        assert not missing, (
            "these gh calls cannot resolve a repo without a checkout and will fail with "
            f"`not a git repository`: {missing}"
        )

    def test_bdd_3_auto_pr_keeps_pre_merge_gate_and_rejects_recycled_runs(self):
        """Given auto-pr.yml, Then it still requires a green push-event CI for the exact head SHA
        before merging, and refuses to merge on a run that has zero jobs."""
        raw = _read(AUTO_PR_WORKFLOW)

        pre_merge = raw[: raw.index("gh pr merge")]
        assert "--event push" in pre_merge and "ci.yml" in pre_merge
        assert 'if [ "$CONCLUSION" != "success" ]' in pre_merge, (
            "the pre-merge wait must keep failing fast on a non-success conclusion"
        )
        assert "jobs | length" in pre_merge, (
            "a completed run with zero jobs is a recycled/void signal (branch deleted) and must not be "
            "treated as evidence that CI passed"
        )

        job_count_gate = pre_merge[pre_merge.index("jobs | length") :]
        zero_job_branch = job_count_gate[job_count_gate.index('if [ "$JOBS" -eq 0 ]') :]
        assert "exit 1" in zero_job_branch.split("fi")[0], (
            "reading the job count is not enough: the zero-job branch must abort the merge, otherwise a "
            "recycled run still merges"
        )
        numeric_check = job_count_gate[: job_count_gate.index('if [ "$JOBS" -eq 0 ]')]
        assert '*[!0-9]*' in numeric_check, (
            "the job count must be validated as numeric before the comparison: `[ \"$JOBS\" -eq 0 ]` "
            "with a non-numeric value only writes an error to stderr and evaluates false, so an "
            "unreadable count would silently fall through to the merge"
        )
        assert "exit 1" in numeric_check, (
            "an unreadable job count must abort, not fall through to the merge"
        )
