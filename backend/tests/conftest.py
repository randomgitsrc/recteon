"""Shared test fixtures — single source of truth for all test files."""

import contextlib
from collections.abc import Generator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session, SQLModel, create_engine

_REAL_USER_HOME = Path.home()


@pytest.fixture(scope="session")
def real_user_home() -> Path:
    """The actual user home directory, captured before HOME is redirected."""
    return _REAL_USER_HOME


@pytest.fixture(scope="session", autouse=True)
def isolate_user_home(tmp_path_factory):
    """Redirect HOME so no test can write into the real ~/.recteon/.

    Several modules resolve their persistence paths from Path.home():
    auth.SECRET_KEY_FILE is even bound at import time, and the captcha
    secret / admin backup paths resolve lazily. Pointing HOME at a
    throwaway directory covers the lazy ones; the import-time bindings
    must be rebound explicitly.

    Note that rebinding must be done on *every* module holding an
    import-time snapshot, because ``from recteon.config import
    CONFIG_FILE`` creates an independent alias that ``setenv`` and a
    rebind of the origin module cannot reach.
    """
    fake_home = tmp_path_factory.mktemp("home")
    mp = pytest.MonkeyPatch()
    mp.setenv("HOME", str(fake_home))

    import recteon.auth as auth_module
    import recteon.services.admin_service as admin_module

    mp.setattr(auth_module, "SECRET_KEY_FILE", fake_home / ".recteon" / ".secret_key")
    mp.setattr(admin_module, "SECRET_KEY_FILE", fake_home / ".recteon" / ".secret_key")
    mp.setattr(admin_module, "CONFIG_FILE", fake_home / ".recteon" / "config.yaml")
    # admin_service imports CONFIG_FILE by value at import time, so this alias
    # keeps pointing at the real home even after recteon.config is patched by
    # isolate_config_file. Left unpatched, _read_config_file_for_backup would
    # read (and create_backup would embed) the developer's real config.yaml.

    try:
        yield fake_home
    finally:
        mp.undo()


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    """Reset rate limiter storage and enabled state between tests to prevent cross-test leakage."""
    from recteon.api.rate_limit import limiter

    if limiter._limiter and limiter._limiter.storage:
        with contextlib.suppress(Exception):
            limiter._limiter.storage.reset()
    yield
    limiter.enabled = False
    if limiter._limiter and limiter._limiter.storage:
        with contextlib.suppress(Exception):
            limiter._limiter.storage.reset()


@pytest.fixture(autouse=True)
def isolate_config_file(monkeypatch, tmp_path):
    """Isolate tests from user's config file (~/.recteon/config.yaml).

    This prevents tests from reading or writing the user's real config.
    Also isolates storage paths to prevent accidental writes to production data.
    """
    test_config_path = tmp_path / ".recteon" / "config.yaml"
    test_config_path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("recteon.config.CONFIG_FILE", test_config_path)

    test_data_dir = tmp_path / "data"
    test_db_path = tmp_path / "test.db"
    monkeypatch.setenv("RECTEON_STORAGE__DATA_DIR", str(test_data_dir))
    monkeypatch.setenv("RECTEON_STORAGE__DB_PATH", str(test_db_path))
    monkeypatch.setenv("RECTEON_SERVER__RATE_LIMIT_ENABLED", "false")
    # Speed up bcrypt hashing: rounds=4 (~1ms) vs production rounds=12 (~175ms).
    # bcrypt verify is rounds-agnostic, so cross-test verification still works.
    monkeypatch.setattr("recteon.auth.BCRYPT_ROUNDS", 4)


def pytest_configure(config):
    """Configure pytest-asyncio."""
    config.option.asyncio_mode = "auto"


@pytest.fixture
def temp_data_dir(tmp_path: Path) -> Path:
    """Provide a temporary data directory for each test."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return data_dir


@pytest.fixture
def temp_db_path(tmp_path: Path) -> Path:
    """Provide a temporary database path for each test."""
    return tmp_path / "test.db"


@pytest.fixture
def engine(temp_db_path: Path):
    """Create a test database engine with WAL mode."""
    from sqlalchemy import text

    engine = create_engine(
        f"sqlite:///{temp_db_path}",
        connect_args={"check_same_thread": False},
    )

    # Enable WAL mode and foreign keys
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.execute(text("PRAGMA busy_timeout=5000"))
        conn.execute(text("PRAGMA foreign_keys=ON"))

    # Create tables
    SQLModel.metadata.create_all(engine)

    yield engine

    engine.dispose()


@pytest.fixture
def session(engine) -> Generator[Session, None, None]:
    """Provide a database session for each test."""
    with Session(engine) as session:
        yield session
        session.rollback()


@pytest.fixture
def test_config(temp_data_dir: Path, temp_db_path: Path):
    """Provide test configuration."""
    from recteon.config import RecteonConfig

    return RecteonConfig(
        data_dir=temp_data_dir,
        db_path=temp_db_path,
        host="127.0.0.1",
        port=8080,
        log_level="DEBUG",
    )


@pytest.fixture
def app(test_config):
    """Create a test FastAPI application."""
    from recteon.main import create_app

    return create_app(
        data_dir=test_config.data_dir,
        db_path=test_config.db_path,
    )


@pytest.fixture
def app_with_rate_limit(test_config, monkeypatch):
    """Test app with rate limiting ENABLED (for rate limit tests).

    Most tests use the rate-limit-disabled `app` fixture. Rate limit tests
    (test_t054_b, test_security.TestRateLimiting) explicitly request this fixture.
    """
    monkeypatch.setenv("RECTEON_SERVER__RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RECTEON_SERVER__RATE_LIMIT_PER_MINUTE", "5")
    from recteon.main import create_app

    return create_app(
        data_dir=test_config.data_dir,
        db_path=test_config.db_path,
    )


@pytest.fixture
async def client(app) -> AsyncClient:
    """Provide an async HTTP client for API testing."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
async def client_with_rate_limit(app_with_rate_limit) -> AsyncClient:
    """HTTP client bound to app_with_rate_limit (for rate limit tests)."""
    transport = ASGITransport(app=app_with_rate_limit)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
def sample_files(temp_data_dir: Path) -> Path:
    """Create sample files for testing file operations."""
    samples_dir = temp_data_dir / "samples"
    samples_dir.mkdir()

    # Create a Python file
    (samples_dir / "main.py").write_text("def hello():\n    print('Hello, World!')\n")

    # Create a Markdown file
    (samples_dir / "README.md").write_text("# Test Project\n\nThis is a test.\n")

    # Create a JSON file
    (samples_dir / "config.json").write_text('{"name": "test", "version": "1.0.0"}\n')

    # Create a binary file
    (samples_dir / "binary.bin").write_bytes(b"\x00\x01\x02\x03\xff\xfe\xfd\xfc")

    # Create a directory with nested files
    src_dir = samples_dir / "src"
    src_dir.mkdir()
    (src_dir / "utils.py").write_text("def helper():\n    pass\n")

    return samples_dir
