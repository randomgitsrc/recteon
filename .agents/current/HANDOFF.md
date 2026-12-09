# Handoff

- Goal: `G2` — Production Readiness & Engineering Reliability (Remediation in progress)
- Completed this turn (`Gemini_Interactive`, `T012` `IMPLEMENT`, epoch 83):
  - Aligned `.github/workflows/ci.yml` with Forge upstream spec (`RELEASE-ACCEPTANCE.md`): added `proto.py verify-history --base-ref HEAD^1 --head-ref HEAD^2` on PRs targeting `main`, `proto.py check --require-release` on release PRs/branches when `RELEASE.json` is present, and new `cloud-stack-verify` job (`Cloud Stack & Docker Build`) running `bash scripts/verify-cloud-stack.sh`.
  - Hardened `.github/workflows/auto-pr.yml`: serialized main merges (`auto-pr-merge-main`, `cancel-in-progress: false`), verified all 6 named required jobs on exact pre-merge and post-merge SHAs, validated PR `headRefOid`/`baseRefName` before merge, and verified merged commit parents afterward while keeping full `test_t020_main_ci_gate.py` compatibility.
  - Cleaned stale `dev/auto-dev` and outdated CI/`ruff` references in `.agents/PLAYBOOK.md` and `AGENTS.md` and added G2 remediation engineering lessons.
  - Verification: `pytest backend/tests/test_g2_ci_quality_gates.py backend/tests/test_t020_main_ci_gate.py -q` (11 passed), `ruff check` (0 warnings).
  - Marked `T012` as `IN_REVIEW`.
- Next Entrypoint: Independent reviewer (`Gemini_Reviewer_T012`) to verify `T012` and mark `DONE`, then proceed to `T998` (convergence audit + verify Cloud CI including `Cloud Stack & Docker Build` is 100% green).
