"""BDD: pytest must never touch the real user's ~/.recteon/ directory.

Given the test suite runs with an isolated HOME,
When a test triggers secret-key or captcha-secret persistence,
Then the resolved paths must live under the pytest tmp HOME,
And nothing may be created in the real user's home directory.
"""

from __future__ import annotations

import os
from pathlib import Path

# Import at collection time on purpose: several test modules do
# `from recteon.services.admin_service import AdminService`, which binds the
# module's Path.home()-derived constants to the *real* home before any session
# fixture can rerun. Pulling it in here makes that ordering deterministic so
# the escape guard below always exercises the real-world case instead of
# silently passing because some earlier import happened to run after the
# fixture.
import recteon.services.admin_service  # noqa: F401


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


def test_no_module_level_home_path_escapes_isolation(real_user_home: Path) -> None:
    """Every module-level path constant derived from Path.home() must be redirected.

    Given the suite isolates HOME,
    When a module captured a ``Path.home()``-derived path at import time,
    Then that module attribute must no longer point into the real user home,
    And the admin backup reader must not fall back to the real config.yaml.

    The constant is read *after* forcing the module import so the result does
    not depend on which test module happened to import it during collection.
    """
    from recteon import auth as auth_module
    from recteon import config as config_module
    from recteon.services import admin_service as admin_module

    real_recteon = real_user_home / ".recteon"
    checked = {
        "recteon.auth.SECRET_KEY_FILE": auth_module.SECRET_KEY_FILE,
        "recteon.config.CONFIG_FILE": config_module.CONFIG_FILE,
        "recteon.services.admin_service.SECRET_KEY_FILE": admin_module.SECRET_KEY_FILE,
        "recteon.services.admin_service.CONFIG_FILE": admin_module.CONFIG_FILE,
    }

    escaped = {
        name: Path(str(value))
        for name, value in checked.items()
        if Path(str(value)).is_relative_to(real_recteon)
    }
    assert not escaped, (
        "import-time Path.home() constants escaped HOME isolation and still point "
        f"into the real user directory {real_recteon}: {escaped}"
    )

