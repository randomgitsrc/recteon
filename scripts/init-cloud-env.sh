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
python3 - "$TARGET" "$AUTH_SECRET" "$CAPTCHA_SECRET" "$OAUTH_SECRET" "$REPO_ROOT/VERSIONS.json" "${RECTEON_IMAGE_TAG:-}" << 'PY'
import json
import re
import sys
from pathlib import Path

target = Path(sys.argv[1])
auth_sec, cap_sec, oauth_sec = sys.argv[2], sys.argv[3], sys.argv[4]
versions_path = Path(sys.argv[5])
env_tag = sys.argv[6]
image_tag = env_tag or json.loads(versions_path.read_text(encoding="utf-8"))["recteon"]
text = target.read_text(encoding="utf-8")
text = text.replace("RECTEON_AUTH__SECRET_KEY=CHANGE_ME_32BYTE_HEX", f"RECTEON_AUTH__SECRET_KEY={auth_sec}", 1)
text = text.replace("RECTEON_AUTH__CAPTCHA_SECRET_KEY=CHANGE_ME_32BYTE_HEX", f"RECTEON_AUTH__CAPTCHA_SECRET_KEY={cap_sec}", 1)
text = text.replace("RECTEON_OAUTH__SIGNING_SECRET=CHANGE_ME_32BYTE_HEX", f"RECTEON_OAUTH__SIGNING_SECRET={oauth_sec}", 1)
if re.search(r"^RECTEON_IMAGE_TAG=.*$", text, re.MULTILINE):
    text = re.sub(r"^RECTEON_IMAGE_TAG=.*$", f"RECTEON_IMAGE_TAG={image_tag}", text, count=1, flags=re.MULTILINE)
else:
    text = f"RECTEON_IMAGE_TAG={image_tag}\n" + text
target.write_text(text, encoding="utf-8")
PY

echo "Created $TARGET (mode 600) with freshly generated 32-byte secrets."
echo "Next: fill in GitHub/Google OAuth & Cloudflare R2 keys in deploy/.env.cloud."
