#!/usr/bin/env bash
# Post-deploy public smoke test for hub.recteon.com and recteon.com.
# Usage: bash scripts/smoke-cloud.sh [HUB_URL] [PORTAL_URL]
set -euo pipefail

HUB_URL="${1:-https://hub.recteon.com}"
PORTAL_URL="${2:-https://recteon.com}"
HUB_URL="${HUB_URL%/}"
PORTAL_URL="${PORTAL_URL%/}"

PASS=0
FAIL=0

check() {
  local name="$1"
  shift
  if "$@"; then
    echo "PASS: $name"
    PASS=$((PASS + 1))
  else
    echo "FAIL: $name" >&2
    FAIL=$((FAIL + 1))
  fi
}

check "Hub /health returns 200" \
  bash -c "curl -fsS '$HUB_URL/health' >/dev/null"

check "Hub /api/v1/config/mode reports cloud" \
  bash -c "curl -fsS '$HUB_URL/api/v1/config/mode' | grep -q '\"cloud\"'"

check "Hub /metrics is blocked by Caddy (403)" \
  bash -c "code=\$(curl -s -o /dev/null -w '%{http_code}' '$HUB_URL/metrics'); [ \"\$code\" = '403' ]"

check "Hub /robots.txt disallows crawling" \
  bash -c "curl -fsS '$HUB_URL/robots.txt' | grep -q 'Disallow: /'"

check "Hub /.well-known/security.txt has Contact" \
  bash -c "curl -fsS '$HUB_URL/.well-known/security.txt' | grep -q 'Contact:'"

check "Hub OAuth discovery returns issuer" \
  bash -c "curl -fsS '$HUB_URL/.well-known/oauth-authorization-server' | grep -q '\"issuer\"'"

check "Hub MCP protected-resource metadata returns authorization_servers" \
  bash -c "curl -fsS '$HUB_URL/.well-known/oauth-protected-resource' | grep -q '\"authorization_servers\"'"

check "Hub /mcp responds (401/405 without auth)" \
  bash -c "code=\$(curl -s -o /dev/null -w '%{http_code}' -X POST '$HUB_URL/mcp'); [ \"\$code\" = '401' ] || [ \"\$code\" = '405' ]"

check "Portal $PORTAL_URL returns 200 with Referrer-Policy: no-referrer" \
  bash -c "curl -fsSI '$PORTAL_URL' | grep -qi 'referrer-policy: no-referrer'"

check "Portal /.well-known/security.txt returns Contact" \
  bash -c "curl -fsS '$PORTAL_URL/.well-known/security.txt' | grep -q 'Contact:'"

echo "Summary: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
