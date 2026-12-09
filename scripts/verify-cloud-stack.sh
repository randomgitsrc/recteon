#!/usr/bin/env bash
# Production-equivalent isolated verification for the official Recteon Cloud stack:
#   deploy/docker-compose.cloud.yml + deploy/Caddyfile + Dockerfile + packages/mcp-server/Dockerfile
#
# Requires Docker + Docker Compose v2. Does NOT require public DNS, Let's Encrypt ACME,
# GitHub/Google OAuth credentials, or Cloudflare R2 credentials.
#
# Usage: bash scripts/verify-cloud-stack.sh [LISTEN_PORT]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LISTEN_PORT="${1:-18080}"
BASE_URL="http://127.0.0.1:${LISTEN_PORT}"
PROJECT_NAME="recteon-cloud-verify-$$"

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: docker is required to run verify-cloud-stack.sh" >&2
  exit 1
fi

TMP_DIR="$(mktemp -d)"
ENV_FILE="$TMP_DIR/.env.cloud.verify"
OVERRIDE_FILE="$TMP_DIR/docker-compose.verify.yml"

cleanup() {
  local exit_code=$?
  docker compose \
    -p "$PROJECT_NAME" \
    -f "$REPO_ROOT/deploy/docker-compose.cloud.yml" \
    -f "$OVERRIDE_FILE" \
    --env-file "$ENV_FILE" \
    down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$TMP_DIR"
  exit "$exit_code"
}
trap cleanup EXIT

# 1. Generate isolated .env.cloud.verify from the official template
python3 - "$REPO_ROOT/deploy/.env.cloud.example" "$ENV_FILE" "$BASE_URL" << 'PY'
import secrets
import sys
from pathlib import Path

template_path, out_path, base_url = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
text = template_path.read_text(encoding="utf-8")
replacements = {
    "RECTEON_DOMAIN=hub.recteon.com": "RECTEON_DOMAIN=127.0.0.1",
    "RECTEON_SERVER__BASE_URL=https://hub.recteon.com": f"RECTEON_SERVER__BASE_URL={base_url}",
    'RECTEON_SERVER__CORS_ORIGINS=["https://hub.recteon.com","https://recteon.com"]': f'RECTEON_SERVER__CORS_ORIGINS=["{base_url}"]',
    "RECTEON_AUTH__CAPTCHA_ENABLED=true": "RECTEON_AUTH__CAPTCHA_ENABLED=false",
    "RECTEON_OAUTH__ISSUER_URL=https://hub.recteon.com": f"RECTEON_OAUTH__ISSUER_URL={base_url}",
    "RECTEON_AUTH__SECRET_KEY=CHANGE_ME_32BYTE_HEX": f"RECTEON_AUTH__SECRET_KEY={secrets.token_hex(32)}",
    "RECTEON_AUTH__CAPTCHA_SECRET_KEY=CHANGE_ME_32BYTE_HEX": f"RECTEON_AUTH__CAPTCHA_SECRET_KEY={secrets.token_hex(32)}",
    "RECTEON_OAUTH__SIGNING_SECRET=CHANGE_ME_32BYTE_HEX": f"RECTEON_OAUTH__SIGNING_SECRET={secrets.token_hex(32)}",
}
for old, new in replacements.items():
    assert old in text, f"Expected template line not found: {old}"
    text = text.replace(old, new, 1)
out_path.write_text(text, encoding="utf-8")
PY
chmod 600 "$ENV_FILE"

# 2. Create isolated localhost-HTTP override (mounts the exact official deploy/Caddyfile)
cat > "$OVERRIDE_FILE" << EOF
services:
  recteon:
    image: recteon-verify-backend:local
    env_file: !override
      - ${ENV_FILE}
    healthcheck:
      interval: 2s
      timeout: 3s
      retries: 20
      start_period: 1s

  mcp-server:
    image: recteon-verify-mcp:local
    environment:
      - RECTEON_URL=http://recteon:8080
      - RECTEON_PUBLIC_URL=${BASE_URL}
      - RECTEON_API_KEY=\${MCP_INTROSPECTION_API_KEY:-}
      - MCP_PUBLIC_URL=${BASE_URL}
      - MCP_OAUTH_ENABLED=true
      - MCP_OAUTH_ISSUER_URL=${BASE_URL}
      - MCP_CORS_ORIGINS=${BASE_URL}
      - MCP_LOG_LEVEL=info
    healthcheck:
      interval: 2s
      timeout: 3s
      retries: 20
      start_period: 1s

  caddy:
    ports: !override
      - "127.0.0.1:${LISTEN_PORT}:80"
    environment:
      - RECTEON_DOMAIN=http://:80
EOF

dc() {
  docker compose \
    -p "$PROJECT_NAME" \
    -f "$REPO_ROOT/deploy/docker-compose.cloud.yml" \
    -f "$OVERRIDE_FILE" \
    --env-file "$ENV_FILE" \
    "$@"
}

echo "==> [1/6] Building official recteon & mcp-server Docker images..."
if [ "${DOCKER_BUILDKIT_GHA_CACHE:-0}" = "1" ]; then
  if docker image inspect recteon-verify-backend:local >/dev/null 2>&1 && docker image inspect recteon-verify-mcp:local >/dev/null 2>&1; then
    echo "    Reusing BuildKit GHA-cached images already loaded into local Docker daemon."
  else
    docker buildx build --cache-from type=gha,scope=recteon-verify-backend --cache-to type=gha,mode=max,scope=recteon-verify-backend --load -t recteon-verify-backend:local -f "$REPO_ROOT/Dockerfile" "$REPO_ROOT"
    docker buildx build --cache-from type=gha,scope=recteon-verify-mcp --cache-to type=gha,mode=max,scope=recteon-verify-mcp --load -t recteon-verify-mcp:local -f "$REPO_ROOT/packages/mcp-server/Dockerfile" "$REPO_ROOT/packages/mcp-server"
  fi
else
  dc build recteon mcp-server
fi

echo "==> [2/6] Starting isolated Cloud Compose stack (recteon + mcp-server + caddy)..."
dc up -d --wait recteon mcp-server caddy

echo "==> [3/6] Verifying Caddy routing, /health 200, /metrics 403, and OAuth/PRM metadata..."
python3 - "$BASE_URL" << 'PY'
import json
import sys
import urllib.error
import urllib.request

base = sys.argv[1]

def fetch(path, method="GET", headers=None, data=None):
    req = urllib.request.Request(base + path, method=method, headers=headers or {}, data=data)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, dict(resp.headers.items()), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read().decode("utf-8", errors="replace")

# /health -> 200 ok
st, _, body = fetch("/health")
assert st == 200, f"/health expected 200, got {st}: {body}"
payload = json.loads(body)
assert payload.get("status") == "ok", f"/health status expected ok, got {payload}"
assert payload.get("checks", {}).get("database") == "ok"
assert payload.get("checks", {}).get("storage") == "ok"

# /api/v1/config/mode -> cloud
st, _, body = fetch("/api/v1/config/mode")
assert st == 200 and '"cloud"' in body, f"/api/v1/config/mode failed: {st} {body}"

# /metrics -> 403 blocked by Caddy
st, _, _ = fetch("/metrics")
assert st == 403, f"/metrics expected 403 via Caddy, got {st}"

# /.well-known/oauth-authorization-server -> recteon issuer
st, _, body = fetch("/.well-known/oauth-authorization-server")
assert st == 200, f"OAuth AS metadata expected 200, got {st}: {body}"
as_meta = json.loads(body)
assert as_meta.get("issuer") == base, f"OAuth issuer mismatch: {as_meta}"

# /.well-known/oauth-protected-resource -> mcp-server PRM with public issuer
for prm_path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
    st, _, body = fetch(prm_path)
    assert st == 200, f"{prm_path} expected 200, got {st}: {body}"
    prm = json.loads(body)
    auth_servers = prm.get("authorization_servers", [])
    assert base in auth_servers, f"{prm_path} authorization_servers missing {base}: {prm}"
    assert not any("recteon:8080" in s for s in auth_servers), f"Internal URL leaked in PRM: {prm}"

# Unauthenticated POST /mcp -> 401 with WWW-Authenticate resource_metadata
st, hdrs, body = fetch("/mcp", method="POST", headers={"Content-Type": "application/json"}, data=b"{}")
assert st == 401, f"Unauthenticated /mcp expected 401, got {st}: {body}"
www_auth = {k.lower(): v for k, v in hdrs.items()}.get("www-authenticate", "")
assert "resource_metadata=" in www_auth and "/.well-known/oauth-protected-resource" in www_auth, (
    f"Missing/invalid WWW-Authenticate header: {www_auth!r}"
)
print("PASS: Caddy routing, /health 200, /metrics 403, OAuth AS & MCP PRM verified.")
PY

echo "==> [4/6] Bootstrapping isolated service API key and testing real MCP + OAuth introspection wiring..."
API_KEY="$(dc exec -T recteon python3 -c "
from recteon.config import RecteonConfig
from recteon.database import init_db
from recteon.models import User
from recteon.services.apikey_service import ApiKeyService
from sqlmodel import Session
cfg = RecteonConfig()
engine = init_db(cfg.db_path, run_migrations=False)
with Session(engine) as s:
    u = User(username='cloud_verify_svc', password_hash='not-used')
    s.add(u)
    s.commit()
    s.refresh(u)
    uid = u.id
res = ApiKeyService(engine=engine).create_api_key(user_id=uid, name='mcp-introspect')
print(res.key)
")"
test -n "$API_KEY"

# Inject MCP_INTROSPECTION_API_KEY and recreate mcp-server so /oauth/introspect is wired
printf '\nMCP_INTROSPECTION_API_KEY=%s\n' "$API_KEY" >> "$ENV_FILE"
dc up -d --wait --force-recreate mcp-server

python3 - "$BASE_URL" "$API_KEY" << 'PY'
import json
import sys
import urllib.error
import urllib.request

base, api_key = sys.argv[1], sys.argv[2]

def post_mcp(token, payload):
    req = urllib.request.Request(
        base + "/mcp",
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        data=json.dumps(payload).encode("utf-8"),
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")

# 1. Valid API key -> MCP initialize succeeds (200)
st, body = post_mcp(
    api_key,
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "verify-cloud-stack", "version": "1.0.0"},
        },
    },
)
assert st == 200, f"Authenticated MCP initialize expected 200, got {st}: {body}"
assert "serverInfo" in body or "protocolVersion" in body, f"Unexpected MCP initialize body: {body}"

# 2. Invalid OAuth token -> mcp-server calls /oauth/introspect using RECTEON_API_KEY and returns 401 (NOT 500)
st, body = post_mcp("rco_invalid_token_for_introspection_check", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
assert st == 401, f"OAuth introspection with invalid token expected 401 (not 500), got {st}: {body}"
print("PASS: Real MCP initialize (200) and OAuth introspection wiring (401, not 500) verified.")
PY

echo "==> [5/6] Verifying /health returns HTTP 503 (unhealthy) on real storage failure and recovers to 200..."
dc exec -T -u root recteon chmod 555 /data
FAIL_CODE="$(curl -s -o "$TMP_DIR/health_fail.json" -w '%{http_code}' "$BASE_URL/health")"
FAIL_BODY="$(cat "$TMP_DIR/health_fail.json")"
dc exec -T -u root recteon chmod 755 /data

if [ "$FAIL_CODE" != "503" ]; then
  echo "ERROR: Expected /health HTTP 503 when /data is read-only, got $FAIL_CODE: $FAIL_BODY" >&2
  exit 1
fi
python3 - "$FAIL_BODY" << 'PY'
import json
import sys
data = json.loads(sys.argv[1])
assert data.get("status") == "unhealthy", f"Expected unhealthy status, got {data}"
assert "storage_error" in data.get("warnings", []), f"Expected storage_error warning, got {data}"
PY

RECOVER_CODE="$(curl -s -o /dev/null -w '%{http_code}' "$BASE_URL/health")"
if [ "$RECOVER_CODE" != "200" ]; then
  echo "ERROR: Expected /health to recover to HTTP 200 after chmod 755 /data, got $RECOVER_CODE" >&2
  exit 1
fi
echo "PASS: Real /health 503 unhealthy detection and recovery to 200 verified."

echo "==> [6/6] All isolated Cloud stack verification checks passed!"
