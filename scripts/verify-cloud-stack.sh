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

# contract: G11-C4
# 1. Generate isolated .env.cloud.verify from the official template
python3 - "$REPO_ROOT/deploy/.env.cloud.example" "$ENV_FILE" "$BASE_URL" "$REPO_ROOT/VERSIONS.json" "${RECTEON_IMAGE_TAG:-}" "${MCP_IMAGE_TAG:-}" << 'PY'
import json
import re
import secrets
import sys
from pathlib import Path

template_path, out_path, base_url, versions_path, env_recteon_tag, env_mcp_tag = (
    Path(sys.argv[1]),
    Path(sys.argv[2]),
    sys.argv[3],
    Path(sys.argv[4]),
    sys.argv[5],
    sys.argv[6],
)
versions = json.loads(versions_path.read_text(encoding="utf-8"))
recteon_tag = env_recteon_tag or versions["recteon"]
mcp_tag = env_mcp_tag or versions["mcp_server"]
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
for key, val in (("RECTEON_IMAGE_TAG", recteon_tag), ("MCP_IMAGE_TAG", mcp_tag)):
    if re.search(rf"^{key}=.*$", text, re.MULTILINE):
        text = re.sub(rf"^{key}=.*$", f"{key}={val}", text, count=1, flags=re.MULTILINE)
    else:
        text = f"{key}={val}\n" + text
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
      - MCP_OAUTH_SCOPES=read,write,delete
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

echo "==> [1/7] Building official recteon & mcp-server Docker images..."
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

echo "==> [2/7] Starting isolated Cloud Compose stack (recteon + mcp-server + caddy)..."
dc up -d --wait recteon mcp-server caddy

echo "==> [3/7] Verifying Caddy routing, /health 200, cloud mode, anonymous write 401, /metrics 403, and OAuth/PRM metadata..."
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

# /llms.txt -> 200 offline local text/plain (no GitHub 302 redirect)
st, hdrs, body = fetch("/llms.txt")
assert st == 200, f"/llms.txt expected 200 offline, got {st}: {body[:200]}"
ct = next((v for k, v in hdrs.items() if k.lower() == "content-type"), "")
assert "text/plain" in ct.lower(), f"/llms.txt expected text/plain, got {ct}"
assert "Recteon" in body, f"/llms.txt missing expected content: {body[:120]}"

# /api/v1/config/mode -> cloud
st, _, body = fetch("/api/v1/config/mode")
assert st == 200 and '"cloud"' in body, f"/api/v1/config/mode failed: {st} {body}"

# Anonymous write to /api/v1/entries -> 401 in cloud mode
st, _, body = fetch(
    "/api/v1/entries",
    method="POST",
    headers={"Content-Type": "application/json"},
    data=json.dumps({"summary": "anon", "files": [{"filename": "a.md", "content": "hi"}]}).encode("utf-8"),
)
assert st == 401, f"Anonymous POST /api/v1/entries expected 401, got {st}: {body}"

# /metrics -> 403 blocked by Caddy
st, _, _ = fetch("/metrics")
assert st == 403, f"/metrics expected 403 via Caddy, got {st}"

# /.well-known/oauth-authorization-server -> recteon issuer & DCR
st, _, body = fetch("/.well-known/oauth-authorization-server")
assert st == 200, f"OAuth AS metadata expected 200, got {st}: {body}"
as_meta = json.loads(body)
assert as_meta.get("issuer") == base, f"OAuth issuer mismatch: {as_meta}"
assert as_meta.get("registration_endpoint") == f"{base}/oauth/register", f"Missing DCR endpoint: {as_meta}"
assert as_meta.get("authorization_response_iss_parameter_supported") is True, f"Missing RFC 9207 flag: {as_meta}"
assert as_meta.get("scopes_supported") == ["read", "write", "delete"], f"Unexpected AS scopes_supported: {as_meta}"

# /.well-known/oauth-protected-resource -> mcp-server PRM with public issuer & read/write scopes
for prm_path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
    st, _, body = fetch(prm_path)
    assert st == 200, f"{prm_path} expected 200, got {st}: {body}"
    prm = json.loads(body)
    assert prm.get("resource") == f"{base}/mcp", f"{prm_path} resource mismatch: {prm}"
    auth_servers = prm.get("authorization_servers", [])
    assert base in auth_servers, f"{prm_path} authorization_servers missing {base}: {prm}"
    assert not any("recteon:8080" in s for s in auth_servers), f"Internal URL leaked in PRM: {prm}"
    assert prm.get("scopes_supported") == ["read", "write", "delete"], f"{prm_path} scopes_supported mismatch: {prm}"

# Unauthenticated POST /mcp -> 401 with WWW-Authenticate resource_metadata
st, hdrs, body = fetch("/mcp", method="POST", headers={"Content-Type": "application/json"}, data=b"{}")
assert st == 401, f"Unauthenticated /mcp expected 401, got {st}: {body}"
www_auth = {k.lower(): v for k, v in hdrs.items()}.get("www-authenticate", "")
assert "resource_metadata=" in www_auth and "/.well-known/oauth-protected-resource" in www_auth, (
    f"Missing/invalid WWW-Authenticate header: {www_auth!r}"
)
print("PASS: Caddy routing, /health 200, cloud mode, anonymous write 401, /metrics 403, OAuth AS & MCP PRM verified.")
PY

echo "==> [4/7] Bootstrapping dedicated non-admin mcp-service account and testing MCP + OAuth introspection wiring..."
API_KEY="$(dc exec -T recteon python3 - --print-key-only < "$REPO_ROOT/scripts/bootstrap-mcp-service.py")"
test -n "$API_KEY"

# Verify bootstrap-mcp-service.py is idempotent on re-run
BOOTSTRAP_JSON="$(dc exec -T recteon python3 - --json < "$REPO_ROOT/scripts/bootstrap-mcp-service.py")"
python3 - "$BOOTSTRAP_JSON" << 'PY'
import json
import sys
data = json.loads(sys.argv[1])
assert data["username"] == "mcp-service", data
assert data["is_admin"] is False, data
assert data["entries_count"] == 0 and data["teams_count"] == 0, data
assert data["created_user"] is False and data["created_key"] is False, data
PY

# Inject MCP_INTROSPECTION_API_KEY and recreate mcp-server so /oauth/introspect & /exchange are wired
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
st, body = post_mcp("at_invalid_token_for_introspection_check", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
assert st == 401, f"OAuth introspection with invalid token expected 401 (not 500), got {st}: {body}"
print("PASS: Real MCP initialize (200) and OAuth introspection wiring (401, not 500) verified.")
PY

echo "==> [5/7] Running full valid OAuth 2.1 (DCR + PKCE S256 + RFC 8707/9207) + Token Exchange + MCP tool loop + Grant revocation..."
python3 - "$BASE_URL" << 'PY'
import base64
import hashlib
import json
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

base = sys.argv[1]

def http_req(path, method="GET", headers=None, data=None):
    req = urllib.request.Request(base + path, method=method, headers=headers or {}, data=data)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw_headers = resp.headers
            set_cookies = raw_headers.get_all("Set-Cookie") or []
            return resp.status, dict(raw_headers.items()), set_cookies, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw_headers = exc.headers
        set_cookies = raw_headers.get_all("Set-Cookie") or [] if raw_headers else []
        return exc.code, dict(raw_headers.items()) if raw_headers else {}, set_cookies, exc.read().decode("utf-8", errors="replace")

def post_mcp(token, payload):
    st, _, _, body = http_req(
        "/mcp",
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        data=json.dumps(payload).encode("utf-8"),
    )
    return st, body

# a. Register and log in a test user to obtain the session cookie
username = f"oauth_verify_{secrets.token_hex(4)}"
password = f"VerifyPass_{secrets.token_hex(8)}!"

st, _, _, body = http_req(
    "/api/v1/auth/register",
    method="POST",
    headers={"Content-Type": "application/json"},
    data=json.dumps({"username": username, "password": password}).encode("utf-8"),
)
assert st == 201, f"User registration expected 201, got {st}: {body}"

st, _, set_cookies, body = http_req(
    "/api/v1/auth/login",
    method="POST",
    headers={"Content-Type": "application/json"},
    data=json.dumps({"username": username, "password": password}).encode("utf-8"),
)
assert st == 200, f"User login expected 200, got {st}: {body}"
session_cookie = next((c.split(";", 1)[0] for c in set_cookies if "__Host-recteon_token=" in c), "")
assert session_cookie.startswith("__Host-recteon_token="), f"Expected __Host-recteon_token cookie, got {set_cookies}"

# b. Dynamic Client Registration (DCR) POST /oauth/register
redirect_uri = "http://127.0.0.1:49999/callback"
st, _, _, body = http_req(
    "/oauth/register",
    method="POST",
    headers={"Content-Type": "application/json"},
    data=json.dumps(
        {
            "client_name": "Cloud Verify OAuth MCP Client",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": "read write",
        }
    ).encode("utf-8"),
)
assert st == 201, f"DCR POST /oauth/register expected 201, got {st}: {body}"
dcr_data = json.loads(body)
client_id = dcr_data["client_id"]
assert client_id.startswith("dcr_"), f"Unexpected DCR client_id: {dcr_data}"

# c. Authorization Code + PKCE S256 + RFC 8707 resource + consent approval + RFC 9207 iss
code_verifier = secrets.token_urlsafe(48)
code_challenge = base64.urlsafe_b64encode(
    hashlib.sha256(code_verifier.encode("ascii")).digest()
).rstrip(b"=").decode("ascii")
state = secrets.token_urlsafe(16)
resource = f"{base}/mcp"

consent_qs = urllib.parse.urlencode(
    {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "read write",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "resource": resource,
    }
)
st, _, _, body = http_req(
    f"/api/v1/oauth/consent-context?{consent_qs}",
    method="GET",
    headers={"Cookie": session_cookie},
)
assert st == 200, f"GET /api/v1/oauth/consent-context expected 200, got {st}: {body}"
consent_ctx = json.loads(body)
csrf_token = consent_ctx["csrf_token"]
assert consent_ctx.get("resource") == resource, f"Consent resource mismatch: {consent_ctx}"
assert sorted(consent_ctx.get("scopes", [])) == ["read", "write"], f"Consent scopes mismatch: {consent_ctx}"

st, _, _, body = http_req(
    "/api/v1/oauth/authorize/consent",
    method="POST",
    headers={
        "Cookie": session_cookie,
        "Content-Type": "application/json",
        "Origin": base,
        "X-CSRF-Token": csrf_token,
    },
    data=json.dumps({"decision": "approve", "client_id": client_id, "state": state}).encode("utf-8"),
)
assert st == 200, f"POST /api/v1/oauth/authorize/consent expected 200, got {st}: {body}"
consent_res = json.loads(body)
assert consent_res.get("decision") == "approve", f"Expected approve decision: {consent_res}"
grant_id = consent_res["grant_id"]
redirect_to = consent_res["redirect_to"]
parsed_redirect = urllib.parse.urlparse(redirect_to)
redirect_params = urllib.parse.parse_qs(parsed_redirect.query)
auth_code = (redirect_params.get("code") or [""])[0]
assert auth_code, f"Missing authorization code in redirect_to: {redirect_to}"
assert (redirect_params.get("state") or [""])[0] == state, f"State mismatch in redirect_to: {redirect_to}"
assert (redirect_params.get("iss") or [""])[0] == base, f"RFC 9207 iss mismatch in redirect_to: {redirect_to}"

# d. Token Exchange POST /oauth/token with PKCE code_verifier -> access_token (read write)
token_form = urllib.parse.urlencode(
    {
        "grant_type": "authorization_code",
        "code": auth_code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
        "resource": resource,
    }
).encode("utf-8")
st, _, _, body = http_req(
    "/oauth/token",
    method="POST",
    headers={"Content-Type": "application/x-www-form-urlencoded"},
    data=token_form,
)
assert st == 200, f"POST /oauth/token expected 200, got {st}: {body}"
token_data = json.loads(body)
access_token = token_data["access_token"]
assert access_token.startswith("at_"), f"Expected at_ access token, got: {token_data}"
granted_scopes = set((token_data.get("scope") or "").split())
assert granted_scopes == {"read", "write"}, f"Expected read/write scopes, got: {token_data}"

# e. MCP HTTP tool calls via OAuth 2.1 + Token Exchange
st, body = post_mcp(
    access_token,
    {
        "jsonrpc": "2.0",
        "id": 10,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "verify-cloud-oauth", "version": "1.0.0"},
        },
    },
)
assert st == 200 and "serverInfo" in body, f"OAuth MCP initialize failed: {st} {body}"

st, body = post_mcp(
    access_token,
    {
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {
            "name": "create_entry",
            "arguments": {
                "summary": "Cloud OAuth Verify Entry",
                "files": [
                    {
                        "filename": "verify.md",
                        "content": "# Verified via OAuth 2.1 + Token Exchange\n",
                    }
                ],
                "is_public": False,
            },
        },
    },
)
assert st == 200, f"OAuth MCP create_entry HTTP expected 200, got {st}: {body}"
create_rpc = json.loads(body)
create_res = create_rpc.get("result", {})
assert not create_res.get("isError"), f"OAuth MCP create_entry returned error: {create_rpc}"
create_text = "\n".join(item.get("text", "") for item in create_res.get("content", []))
slug_match = re.search(r"Slug:\s*(\S+)", create_text)
assert slug_match, f"Could not parse Slug from create_entry output: {create_text}"
created_slug = slug_match.group(1)

st, body = post_mcp(
    access_token,
    {
        "jsonrpc": "2.0",
        "id": 12,
        "method": "tools/call",
        "params": {
            "name": "get_entry",
            "arguments": {"ref": created_slug},
        },
    },
)
assert st == 200, f"OAuth MCP get_entry HTTP expected 200, got {st}: {body}"
get_rpc = json.loads(body)
get_res = get_rpc.get("result", {})
assert not get_res.get("isError"), f"OAuth MCP get_entry returned error: {get_rpc}"
get_text = "\n".join(item.get("text", "") for item in get_res.get("content", []))
assert "Cloud OAuth Verify Entry" in get_text and "Verified via OAuth 2.1 + Token Exchange" in get_text, (
    f"get_entry read-back mismatch: {get_text}"
)

# delete_entry must be denied because `delete` scope was NOT granted
st, body = post_mcp(
    access_token,
    {
        "jsonrpc": "2.0",
        "id": 13,
        "method": "tools/call",
        "params": {
            "name": "delete_entry",
            "arguments": {"slug": created_slug, "confirm": True},
        },
    },
)
assert st == 200, f"OAuth MCP delete_entry HTTP expected 200 JSON-RPC, got {st}: {body}"
del_rpc = json.loads(body)
del_res = del_rpc.get("result", {})
assert del_res.get("isError") is True, f"Expected scope-denied isError=true for delete_entry without delete scope: {del_rpc}"

# f. Grant revocation via Recteon OAuth grants API -> immediate HTTP 401 on subsequent MCP call
st, _, _, body = http_req(
    "/api/v1/auth/oauth/grants",
    method="GET",
    headers={"Cookie": session_cookie},
)
assert st == 200, f"GET /api/v1/auth/oauth/grants expected 200, got {st}: {body}"
grants_items = json.loads(body).get("items", [])
assert any(item.get("grant_id") == grant_id for item in grants_items), f"Grant {grant_id} not listed: {grants_items}"

st, _, _, body = http_req(
    f"/api/v1/auth/oauth/grants/{grant_id}",
    method="DELETE",
    headers={"Cookie": session_cookie},
)
assert st == 200 and json.loads(body).get("revoked") is True, f"Grant revocation failed: {st} {body}"

st, body = post_mcp(
    access_token,
    {
        "jsonrpc": "2.0",
        "id": 14,
        "method": "tools/call",
        "params": {
            "name": "get_entry",
            "arguments": {"ref": created_slug},
        },
    },
)
assert st == 401, f"Revoked OAuth token expected immediate HTTP 401 on /mcp, got {st}: {body}"
print("PASS: Full OAuth 2.1 (DCR + PKCE S256 + RFC 8707/9207) + Token Exchange + MCP create/get/delete-denied + Grant revocation 401 verified.")
PY

echo "==> [6/7] Verifying /health returns HTTP 503 (unhealthy) on real storage failure and recovers to 200..."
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

echo "==> [7/7] All isolated Cloud stack verification checks passed!"
