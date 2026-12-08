#!/usr/bin/env bash
set -euo pipefail

unset PYTHONPATH

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
VENV_DIR="${RECTEON_VENV_DIR:-$REPO_ROOT/.venv}"

cd "$REPO_ROOT"

if [ -z "${TMPDIR:-}" ]; then
  mkdir -p "$REPO_ROOT/.tmp"
  export TMPDIR="$REPO_ROOT/.tmp"
else
  mkdir -p "$TMPDIR"
fi

if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "[init] Creating isolated venv at $VENV_DIR ..."
  if ! python3 -m venv "$VENV_DIR" 2>/dev/null; then
    echo "[init] ensurepip unavailable; falling back to venv --without-pip ..."
    python3 -m venv --without-pip "$VENV_DIR"
  fi
fi

if ! "$VENV_DIR/bin/python" -c "import recteon, pytest" >/dev/null 2>&1; then
  echo "[init] Installing backend[test] into $VENV_DIR ..."
  if [ -x "$VENV_DIR/bin/pip" ]; then
    "$VENV_DIR/bin/pip" install --quiet -e "$REPO_ROOT/backend[test]"
  else
    pip3 --python "$VENV_DIR/bin/python" install --quiet -e "$REPO_ROOT/backend[test]"
  fi
fi

if [ ! -f "$REPO_ROOT/frontend/dist/index.html" ]; then
  echo "[init] Creating minimal SPA dist stub for backend catch-all tests ..."
  mkdir -p "$REPO_ROOT/frontend/dist"
  cat > "$REPO_ROOT/frontend/dist/index.html" <<'HTML'
<!doctype html>
<html lang="en">
  <head><meta charset="utf-8" /><title>Recteon</title></head>
  <body><div id="app"></div></body>
</html>
HTML
fi

echo "[init] Running Forge protocol state-machine check ..."
python3 "$REPO_ROOT/.agents/scripts/proto.py" check

echo "[init] Running Forge repo hygiene diagnostic (advisory; seed-data/inline-code examples may report) ..."
python3 "$REPO_ROOT/.agents/scripts/hygiene_check.py" || true

echo "[init] Running baseline smoke checks ..."
"$VENV_DIR/bin/python" "$REPO_ROOT/scripts/sync_versions.py" --check
"$VENV_DIR/bin/python" -c "import recteon, fastapi, pytest; print('[init] Python stack OK:', recteon.__version__)"

if [ -x "$VENV_DIR/bin/ruff" ]; then
  echo "[init] ruff: $("$VENV_DIR/bin/ruff" --version)"
elif command -v ruff >/dev/null 2>&1; then
  echo "[init] ruff: $(ruff --version)"
fi

if command -v node >/dev/null 2>&1; then
  echo "[init] node: $(node --version)"
fi

echo "[init] Environment bootstrap & smoke check PASSED."
