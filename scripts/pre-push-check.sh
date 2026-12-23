#!/bin/sh
# Fast local pre-push gate (~5s) to catch Forge protocol, broken links, version drift,
# and Python lint issues before pushing to GitHub Actions.
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON="${PYTHON:-python3}"
RUFF="$REPO_ROOT/.venv/bin/ruff"
if [ ! -x "$RUFF" ]; then
  RUFF="$(command -v ruff 2>/dev/null || true)"
fi

echo "==> [1/4] Forge protocol state-machine check"
"$PYTHON" .agents/scripts/proto.py check

echo "==> [2/4] Forge repository hygiene check"
"$PYTHON" .agents/scripts/hygiene_check.py

echo "==> [3/4] Version consistency check"
"$PYTHON" scripts/sync_versions.py --check

echo "==> [4/4] Backend lint (ruff)"
if [ -n "$RUFF" ]; then
  "$RUFF" check backend/recteon backend/tests
else
  echo "WARNING: ruff not found in .venv or PATH; skipping lint check" >&2
fi

echo "✅ Pre-push gate passed."
