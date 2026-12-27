#!/usr/bin/env bash
# Generate deploy/.env.cloud (chmod 600) with strong random secrets.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMPLATE="$REPO_ROOT/deploy/.env.cloud.example"
TARGET="$REPO_ROOT/deploy/.env.cloud"

if [ ! -f "$TEMPLATE" ]; then
  echo "ERROR: template not found at $TEMPLATE" >&2
  exit 1
fi

if [ -f "$TARGET" ]; then
  echo "deploy/.env.cloud already exists — refusing to overwrite."
  python3 - "$TARGET" "$REPO_ROOT/VERSIONS.json" << 'PY'
import json
import re
import sys
from pathlib import Path

target = Path(sys.argv[1])
versions = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
text = target.read_text(encoding="utf-8")
missing = []
for key, ver_key in (("RECTEON_IMAGE_TAG", "recteon"), ("MCP_IMAGE_TAG", "mcp_server")):
    if not re.search(rf"^{key}=.+$", text, re.MULTILINE):
        missing.append((key, versions[ver_key]))
if missing:
    print("Lossless upgrade hint: append missing image tag(s) without regenerating secrets:")
    for key, val in missing:
        print(f"  echo '{key}={val}' >> deploy/.env.cloud")
PY
  echo "Edit it directly or remove it first if you want to regenerate secrets."
  exit 0
fi

gen_hex() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  else
    python3 -c "import secrets; print(secrets.token_hex(32))"
  fi
}

AUTH_SECRET="$(gen_hex)"
CAPTCHA_SECRET="$(gen_hex)"
OAUTH_SECRET="$(gen_hex)"

cp "$TEMPLATE" "$TARGET"
chmod 600 "$TARGET"

# contract: G11-C4
python3 - "$TARGET" "$AUTH_SECRET" "$CAPTCHA_SECRET" "$OAUTH_SECRET" "$REPO_ROOT/VERSIONS.json" "${RECTEON_IMAGE_TAG:-}" "${MCP_IMAGE_TAG:-}" << 'PY'
import json
import re
import sys
from pathlib import Path

target = Path(sys.argv[1])
auth_sec, cap_sec, oauth_sec = sys.argv[2], sys.argv[3], sys.argv[4]
versions_path = Path(sys.argv[5])
env_recteon_tag, env_mcp_tag = sys.argv[6], sys.argv[7]
versions = json.loads(versions_path.read_text(encoding="utf-8"))
recteon_tag = env_recteon_tag or versions["recteon"]
mcp_tag = env_mcp_tag or versions["mcp_server"]
text = target.read_text(encoding="utf-8")
text = text.replace("RECTEON_AUTH__SECRET_KEY=CHANGE_ME_32BYTE_HEX", f"RECTEON_AUTH__SECRET_KEY={auth_sec}", 1)
text = text.replace("RECTEON_AUTH__CAPTCHA_SECRET_KEY=CHANGE_ME_32BYTE_HEX", f"RECTEON_AUTH__CAPTCHA_SECRET_KEY={cap_sec}", 1)
text = text.replace("RECTEON_OAUTH__SIGNING_SECRET=CHANGE_ME_32BYTE_HEX", f"RECTEON_OAUTH__SIGNING_SECRET={oauth_sec}", 1)
for key, val in (("RECTEON_IMAGE_TAG", recteon_tag), ("MCP_IMAGE_TAG", mcp_tag)):
    if re.search(rf"^{key}=.*$", text, re.MULTILINE):
        text = re.sub(rf"^{key}=.*$", f"{key}={val}", text, count=1, flags=re.MULTILINE)
    else:
        text = f"{key}={val}\n" + text
target.write_text(text, encoding="utf-8")
PY

echo "Created $TARGET (mode 600) with freshly generated 32-byte secrets."
echo "Next: fill in GitHub/Google OAuth & Cloudflare R2 keys in deploy/.env.cloud."
