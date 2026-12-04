"""BDD: pytest must never touch the real user's ~/.recteon/ directory.

Given the test suite runs with an isolated HOME,
When a test triggers secret-key or captcha-secret persistence,
Then the resolved paths must live under the pytest tmp HOME,
And nothing may be created in the real user's home directory.
"""

from __future__ import annotations

import os
from pathlib import Path


def test_secret_key_file_resolves_under_isolated_home(real_user_home: Path) -> None:
    from recteon.auth import SECRET_KEY_FILE

    resolved = Path(str(SECRET_KEY_FILE))
    real_recteon = real_user_home / ".recteon"

    assert not resolved.is_relative_to(real_recteon), (
        f"SECRET_KEY_FILE ({resolved}) points into the real user directory {real_recteon}"
    )


def test_load_or_generate_secret_key_does_not_write_real_home(real_user_home: Path) -> None:
    from recteon.auth import _load_or_generate_secret_key

    real_recteon = real_user_home / ".recteon"
    before = set(real_recteon.iterdir()) if real_recteon.exists() else set()

    key = _load_or_generate_secret_key("")

    after = set(real_recteon.iterdir()) if real_recteon.exists() else set()

    assert key, "secret key must be non-empty"
    assert after == before, f"secret key generation wrote into real home: {after - before}"


def test_captcha_secret_does_not_write_real_home(real_user_home: Path) -> None:
    from recteon.api.captcha_router import _get_captcha_secret
    from recteon.config import RecteonConfig

    real_recteon = real_user_home / ".recteon"
    before = set(real_recteon.iterdir()) if real_recteon.exists() else set()

    config = RecteonConfig()
    secret = _get_captcha_secret(config)

    after = set(real_recteon.iterdir()) if real_recteon.exists() else set()

    assert secret, "captcha secret must be non-empty"
    assert after == before, f"captcha secret wrote into real home: {after - before}"


def test_no_real_home_env_leak(real_user_home: Path) -> None:
    home_env = os.environ.get("HOME", "")
    assert Path(home_env) != real_user_home, (
        "HOME still points at the real user directory during tests"
    )
    assert not Path(home_env).is_relative_to(real_user_home), (
        f"HOME ({home_env}) is inside the real user home ({real_user_home})"
    )
