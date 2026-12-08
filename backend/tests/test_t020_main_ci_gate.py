"""T020: exact candidate and post-merge CI obligations under Forge v7."""
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]

def load(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())

def triggers(workflow):
    return workflow.get("on", workflow.get(True))

def test_dispatch_and_state_gate():
    ci = load("ci.yml")
    on = triggers(ci)
    assert {"push", "pull_request", "workflow_dispatch", "workflow_call"} <= on.keys()
    for event in ("push", "pull_request"):
        assert set(on[event]["paths-ignore"]) == {".agents/lock.json", ".agents/archive/**"}
    assert ci["concurrency"]["cancel-in-progress"] is True
    assert set(ci["jobs"]["project-tests"]["needs"]) == {"protocol-gate", "backend-test", "frontend-build", "mcp-test", "doc-consistency"}
    output = on["workflow_call"]["outputs"]["required_checks"]["value"]
    assert "jobs.protocol-gate.result == 'success' && jobs.project-tests.result == 'success'" in output

def test_exact_candidate_before_merge():
    jobs = load("auto-pr.yml")["jobs"]
    prepare = jobs["prepare"]["steps"][-1]["run"]
    assert 'git rev-parse "$CANDIDATE^2"' in prepare
    assert '= "$SHA"' in prepare
    assert jobs["candidate-ci"]["uses"] == "./.github/workflows/ci.yml"
    assert jobs["candidate-ci"]["with"]["candidate_sha"] == "${{ needs.prepare.outputs.candidate }}"
    assert set(jobs["merge"]["needs"]) == {"prepare", "candidate-ci"}
    merge = jobs["merge"]["steps"][0]["run"]
    assert 'test "$CANDIDATE_CHECKS" = true' in merge
    assert 'if [ "$CHECKED_BASE" != "$CURRENT_BASE" ]; then' in merge
    assert "exit 1" in merge.split("if [", 1)[1].split("\nfi", 1)[0]
    assert 'gh pr merge "$PR_NUM" --repo "$REPO" --match-head-commit "$SHA" --merge --delete-branch' in merge

def test_exact_main_ci_after_merge():
    job = load("auto-pr.yml")["jobs"]["merge"]
    post = job["steps"][1]["run"]
    assert "--json mergeCommit" in post and ".mergeCommit.oid" in post
    assert 'test -n "$MERGE_SHA"' in post
    assert '.tree.sha == $tree and ([.parents[].sha] == [$base, $head])' in post
    assert 'gh workflow run ci.yml --repo "$REPO" --ref "$DEFAULT_BRANCH"' in post
    assert '--commit "$MERGE_SHA"' in post and '--event workflow_dispatch' in post
    assert 'test "$(jq -r \' .conclusion\' <<< "$RUN")" = "success"'.replace("' .", "'.") in post
    assert job["env"]["REQUIRED_JOBS"] == '["protocol-gate","project-tests"]'
    assert '($required - $passed | length) == 0' in post
    assert 'select(.conclusion == "success")' in post
    assert post.rstrip().endswith("exit 1")

def test_explicit_repository_and_reserved_staging_refs():
    workflow = load("auto-pr.yml")
    assert not any("forge/" in b for b in triggers(workflow)["push"]["branches"])
    for job in ("prepare", "merge"):
        for step in workflow["jobs"][job]["steps"]:
            for line in step.get("run", "").splitlines():
                if "gh " in line and not line.strip().startswith("#"):
                    assert '--repo "$REPO"' in line or 'gh api "repos/$REPO/' in line
