#!/usr/bin/env bash
# Unified Recteon Playwright E2E runner (works identically locally and in GitHub Actions).
#
# Lifecycle:
#   1. Creates an isolated temporary data directory and temporary HOME (never touches caller ~/.recteon or :8080).
#   2. Starts an ephemeral backend serving built frontend/dist on a clean localhost port.
#   3. Waits for GET /health to return 200.
#   4. Runs headless Playwright E2E specs against http://127.0.0.1:<PORT>.
#   5. Always tears down the backend and temporary data/HOME directory via trap, exiting with Playwright's status code.
#
# Usage:
#   bash scripts/run-e2e-tests.sh [playwright args / spec paths...]
#   E2E_SPEC="e2e/g3-keyboard-and-http-auth.spec.ts" bash scripts/run-e2e-tests.sh
#   E2E_PROJECT="chromium" bash scripts/run-e2e-tests.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PRODUCTION_PORT=8080
E2E_TIMEOUT="${E2E_TIMEOUT:-600}"

# Resolve Python interpreter (prefer PYTHON_BIN override, repo .venv, backend/.venv, then python3)
if [ -n "${PYTHON_BIN:-}" ] && [ -x "$PYTHON_BIN" ]; then
    PYTHON="$PYTHON_BIN"
elif [ -x "$REPO_ROOT/.venv/bin/python" ]; then
    PYTHON="$REPO_ROOT/.venv/bin/python"
elif [ -x "$REPO_ROOT/backend/.venv/bin/python" ]; then
    PYTHON="$REPO_ROOT/backend/.venv/bin/python"
else
    PYTHON="$(command -v python3)"
fi

# Resolve a clean localhost port (never allow production :8080)
if [ -n "${PORT:-}" ]; then
    if [ "$PORT" = "$PRODUCTION_PORT" ]; then
        echo "FATAL: refusing to run E2E against production port $PRODUCTION_PORT" >&2
        exit 1
    fi
    E2E_PORT="$PORT"
else
    E2E_PORT="$("$PYTHON" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); p=s.getsockname()[1]; s.close(); print(p)')"
fi

# contract: G11-C3
BASE_URL="http://127.0.0.1:${E2E_PORT}"
validate_e2e_base_url() {
    local url="$1"
    if ! printf '%s' "$url" | grep -Eq '^http://(127\.0\.0\.1|localhost):[0-9]+$'; then
        echo "FATAL: BASE_URL must match local loopback whitelist ^http://(127\\.0\\.0\\.1|localhost):[0-9]+$ (got: $url)" >&2
        return 1
    fi
    local port="${url##*:}"
    if [ "$port" = "$PRODUCTION_PORT" ]; then
        echo "FATAL: refusing to run E2E against production port $PRODUCTION_PORT ($url)" >&2
        return 1
    fi
}
validate_e2e_base_url "$BASE_URL" || exit 1

# Verify built frontend assets exist (backend/recteon/main.py serves frontend/dist automatically)
if [ ! -f "$REPO_ROOT/frontend/dist/index.html" ] && [ ! -f "$REPO_ROOT/backend/recteon/static/index.html" ]; then
    echo "FATAL: built frontend not found at frontend/dist/index.html (run 'cd frontend && npm run build' first)" >&2
    exit 1
fi

# Preserve Playwright browser cache path before isolating backend HOME
PLAYWRIGHT_CACHE_DIR="${PLAYWRIGHT_BROWSERS_PATH:-${HOME:-/root}/.cache/ms-playwright}"
if [ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" ] && [ -d "$PLAYWRIGHT_CACHE_DIR" ]; then
    export PLAYWRIGHT_BROWSERS_PATH="$PLAYWRIGHT_CACHE_DIR"
fi
if [ -z "${PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH:-}" ] && [ ! -d "$PLAYWRIGHT_CACHE_DIR" ]; then
    for candidate in chromium chromium-browser google-chrome; do
        if command -v "$candidate" > /dev/null 2>&1; then
            export PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH="$(command -v "$candidate")"
            break
        fi
    done
fi

# Create isolated temp data directory and isolated temp HOME, registering teardown trap
DATA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/recteon-e2e-XXXXXX")"
E2E_HOME="$DATA_DIR/home"
mkdir -p "$DATA_DIR/data" "$E2E_HOME" /tmp/e2e-results
DB_PATH="$DATA_DIR/recteon.db"
SERVER_LOG="$DATA_DIR/server.log"
SERVER_PID=""

cleanup() {
    local exit_code=$?
    if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
        kill "$SERVER_PID" 2>/dev/null || true
        for _ in $(seq 1 10); do
            if ! kill -0 "$SERVER_PID" 2>/dev/null; then
                break
            fi
            sleep 0.2
        done
        if kill -0 "$SERVER_PID" 2>/dev/null; then
            kill -9 "$SERVER_PID" 2>/dev/null || true
        fi
        wait "$SERVER_PID" 2>/dev/null || true
    fi
    rm -rf "$DATA_DIR"
    exit "$exit_code"
}
trap cleanup EXIT INT TERM

echo "=== Recteon E2E Runner ==="
echo "  Repo:     $REPO_ROOT"
echo "  Python:   $PYTHON"
echo "  Base URL: $BASE_URL"
echo "  Data dir: $DATA_DIR"
echo "  E2E HOME: $E2E_HOME"
if [ -n "${PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH:-}" ]; then
    echo "  Browser:  $PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"
fi

# Start isolated ephemeral backend serving built frontend/dist (isolated HOME prevents reading/writing caller ~/.recteon)
(
    cd "$REPO_ROOT/backend"
    unset PYTHONPATH
    HOME="$E2E_HOME" \
    XDG_CONFIG_HOME="$E2E_HOME/.config" \
    XDG_DATA_HOME="$E2E_HOME/.local/share" \
    RECTEON_STORAGE__DATA_DIR="$DATA_DIR/data" \
    RECTEON_STORAGE__DB_PATH="$DB_PATH" \
    RECTEON_PORT="$E2E_PORT" \
    RECTEON_SERVER__BASE_URL="$BASE_URL" \
    RECTEON_OAUTH__ENABLED=true \
    RECTEON_OAUTH__ALLOW_PUBLIC_CLIENTS=true \
    RECTEON_OAUTH__ISSUER_URL="$BASE_URL" \
    RECTEON_CLEANUP__INTERVAL_SECONDS=600 \
    RECTEON_AUTH__ALLOW_ANONYMOUS_CREATE=true \
    RECTEON_AUTH__ALLOW_REGISTRATION=true \
    RECTEON_AUTH__CAPTCHA_ENABLED=false \
    RECTEON_SERVER__RATE_LIMIT_ENABLED=false \
    RECTEON_DEBUG_MODE=1 \
        exec "$PYTHON" -m uvicorn recteon.main:get_app \
        --host 127.0.0.1 \
        --port "$E2E_PORT" \
        --factory \
        > "$SERVER_LOG" 2>&1
) &
SERVER_PID=$!

# Wait for /health to become ready
HEALTH_OK=0
for _ in $(seq 1 60); do
    if curl -sf "${BASE_URL}/health" > /dev/null 2>&1; then
        HEALTH_OK=1
        break
    fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
        echo "FATAL: backend exited prematurely; server log:" >&2
        tail -40 "$SERVER_LOG" >&2 || true
        exit 1
    fi
    sleep 0.5
done

if [ "$HEALTH_OK" -ne 1 ]; then
    echo "FATAL: backend did not become healthy at ${BASE_URL}/health within 30s" >&2
    tail -40 "$SERVER_LOG" >&2 || true
    exit 1
fi
echo "✓ Backend healthy at ${BASE_URL}/health (PID: $SERVER_PID)"

# contract: G11-C3
# Optionally seed ephemeral backend via scripts/seed-debug.py (alice/bob/carol/dave, teams, sample entries, OAuth client 'mcp')
if [ "${E2E_SEED:-0}" = "1" ]; then
    echo "→ Seeding ephemeral backend via scripts/seed-debug.py ${BASE_URL}"
    if ! HOME="$E2E_HOME" XDG_CONFIG_HOME="$E2E_HOME/.config" XDG_DATA_HOME="$E2E_HOME/.local/share" \
        "$PYTHON" "$REPO_ROOT/scripts/seed-debug.py" "$BASE_URL"; then
        echo "FATAL: seed-debug.py failed; server log:" >&2
        tail -40 "$SERVER_LOG" >&2 || true
        exit 1
    fi
    echo "✓ Ephemeral backend seeded"
fi

# Build Playwright argument list
PW_ARGS=()
if [ -n "${E2E_PROJECT:-}" ]; then
    PW_ARGS+=(--project="$E2E_PROJECT")
elif [ -n "${CI:-}" ]; then
    PW_ARGS+=(--project=chromium)
fi

if [ "$#" -gt 0 ]; then
    PW_ARGS+=("$@")
elif [ -n "${E2E_SPEC:-}" ]; then
    # shellcheck disable=SC2206
    PW_ARGS+=($E2E_SPEC)
else
    PW_ARGS+=(e2e/g3-keyboard-and-http-auth.spec.ts e2e/debug-server.spec.ts)
fi

cd "$REPO_ROOT/frontend"
export BASE_URL

if [ -n "${CI:-}" ]; then
    PW_REPORTER="line,github,html"
else
    PW_REPORTER="line"
fi

echo "→ Running Playwright E2E (timeout: ${E2E_TIMEOUT}s): npx playwright test ${PW_ARGS[*]} --reporter=${PW_REPORTER}"
set +e
if command -v timeout > /dev/null 2>&1; then
    timeout "$E2E_TIMEOUT" npx playwright test "${PW_ARGS[@]}" --reporter="$PW_REPORTER"
    PLAYWRIGHT_EXIT=$?
else
    npx playwright test "${PW_ARGS[@]}" --reporter="$PW_REPORTER"
    PLAYWRIGHT_EXIT=$?
fi
set -e

if [ "$PLAYWRIGHT_EXIT" -eq 124 ]; then
    echo "✗ Playwright E2E timed out after ${E2E_TIMEOUT}s" >&2
elif [ "$PLAYWRIGHT_EXIT" -ne 0 ]; then
    echo "✗ Playwright E2E failed (exit code: $PLAYWRIGHT_EXIT)" >&2
else
    echo "✓ Playwright E2E passed"
fi

exit "$PLAYWRIGHT_EXIT"
