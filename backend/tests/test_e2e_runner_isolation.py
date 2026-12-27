"""Regression tests proving scripts/run-e2e-tests.sh isolates caller HOME."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_e2e_runner_isolates_caller_home_and_preserves_playwright_cache(tmp_path: Path) -> None:
    """Running scripts/run-e2e-tests.sh must neither read nor mutate caller ~/.recteon."""
    # Build a minimal sandbox repo layout pointing to the real backend and real runner script
    fake_repo = tmp_path / "repo"
    (fake_repo / "scripts").mkdir(parents=True)
    (fake_repo / "frontend" / "dist").mkdir(parents=True)
    (fake_repo / "frontend" / "dist" / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
    (fake_repo / "backend").symlink_to(REPO_ROOT / "backend")
    shutil.copy2(REPO_ROOT / "scripts" / "run-e2e-tests.sh", fake_repo / "scripts" / "run-e2e-tests.sh")

    # Synthetic caller HOME with poisoned ~/.recteon/config.yaml, sentinel file, and Playwright cache dir
    caller_home = tmp_path / "caller_home"
    caller_recteon = caller_home / ".recteon"
    caller_recteon.mkdir(parents=True)
    poisoned_config = (
        "mode: cloud\n"
        "auth:\n"
        "  allow_anonymous_create: false\n"
        "  allow_registration: false\n"
        "  secret_key: caller-poisoned-secret-key\n"
        "server:\n"
        "  port: 8080\n"
    )
    (caller_recteon / "config.yaml").write_text(poisoned_config, encoding="utf-8")
    (caller_recteon / "sentinel.txt").write_text("untouched", encoding="utf-8")
    fake_pw_cache = caller_home / ".cache" / "ms-playwright"
    fake_pw_cache.mkdir(parents=True)

    # Stub npx that probes the live ephemeral backend and records PLAYWRIGHT_BROWSERS_PATH + /api/v1/config/mode
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    probe_out = tmp_path / "probe.txt"
    mode_out = tmp_path / "mode.json"
    npx_stub = fake_bin / "npx"
    npx_stub.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f'printf "PLAYWRIGHT_BROWSERS_PATH=%s\\nBASE_URL=%s\\n" "${{PLAYWRIGHT_BROWSERS_PATH:-}}" "${{BASE_URL:-}}" > "{probe_out}"\n'
        'curl -sf "${BASE_URL}/health" > /dev/null\n'
        f'curl -sf "${{BASE_URL}}/api/v1/config/mode" > "{mode_out}"\n',
        encoding="utf-8",
    )
    npx_stub.chmod(npx_stub.stat().st_mode | stat.S_IXUSR)

    env = os.environ.copy()
    env.pop("BASH_ENV", None)
    env["HOME"] = str(caller_home)
    env.pop("PLAYWRIGHT_BROWSERS_PATH", None)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    env["PYTHON_BIN"] = sys.executable

    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", str(fake_repo / "scripts" / "run-e2e-tests.sh")],
        cwd=fake_repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"run-e2e-tests.sh failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    # Caller HOME must be completely untouched: no .secret_key written, config & sentinel intact
    assert not (caller_recteon / ".secret_key").exists(), (
        "E2E runner leaked ~/.recteon/.secret_key into caller HOME"
    )
    assert (caller_recteon / "config.yaml").read_text(encoding="utf-8") == poisoned_config
    assert (caller_recteon / "sentinel.txt").read_text(encoding="utf-8") == "untouched"

    # Poisoned caller config (mode: cloud, allow_anonymous_create: false) must NOT leak into backend
    mode_payload = json.loads(mode_out.read_text(encoding="utf-8"))
    assert mode_payload["mode"] == "self-hosted", f"Caller mode leaked into backend: {mode_payload}"
    assert mode_payload["allow_anonymous_create"] is True, f"Caller auth config leaked: {mode_payload}"

    # PLAYWRIGHT_BROWSERS_PATH must have been preserved from caller's cache before backend HOME isolation
    probe_text = probe_out.read_text(encoding="utf-8")
    assert f"PLAYWRIGHT_BROWSERS_PATH={fake_pw_cache}" in probe_text
    assert "BASE_URL=http://127.0.0.1:" in probe_text
